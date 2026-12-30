"""Concrete transports.  They return metadata without interpreting payloads."""

from __future__ import annotations

import importlib
import json
import math
import os
import re
import zlib
from collections.abc import Iterator
from datetime import datetime, timezone
from http.client import HTTPException
from itertools import islice
from typing import Any, Mapping
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from alertissimo.data_layer.representations import InternalExecutionProvenance

from .ids import new_internal_execution_id
from .models import EndpointSpec, ExecutionResult, TransportResult
from .policy import ANTARES_SEARCH_RESULT_CEILING, ExecutionPolicy, ExecutionPolicyLimitError, load_execution_policy


def http_error_status(error: Exception) -> int | None:
    """Extract the status without reading response text."""
    status = getattr(getattr(error, "response", None), "status_code", None)
    if type(status) is not int:
        status = getattr(error, "code", None)
    return status if type(status) is int and 100 <= status <= 599 else None


def http_error_detail(error: Exception) -> tuple[int | None, str]:
    """Extract transport status and a bounded response detail for classification."""
    status = http_error_status(error)
    if status is None or not 400 <= status < 500:
        return status, ""
    if isinstance(error, HTTPError):
        # Peek when available so an unrelated failure leaves its body readable.
        stream = getattr(error, "fp", None)
        try:
            data = stream.peek(8192) if callable(getattr(stream, "peek", None)) else error.read(8192)
        except (OSError, ValueError):
            return status, ""
        return status, data[:8192].decode("utf-8", "replace")
    detail = getattr(getattr(error, "response", None), "text", "") or getattr(error, "message", "")
    return status, str(detail)[:8192]


def _sanitized(headers: Mapping[str, str]) -> dict[str, str]:
    secret_names = {"authorization", "proxy-authorization", "x-api-key", "api-key"}
    return {key: "<redacted>" if key.lower() in secret_names else value for key, value in headers.items()}


def _form_value(value: Any) -> Any:
    """Match provider form conventions while retaining urlencode's sequence support."""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (list, tuple)):
        return [_form_value(item) for item in value]
    return value


def _set_default_content_type(headers: dict[str, str], value: str) -> None:
    if not any(name.lower() == "content-type" for name in headers):
        headers["Content-Type"] = value


class LasairTopicConsumer:
    """Read one saved filter, acknowledging only explicitly processed offsets."""

    timeout = 20

    def __init__(self, spec, topic, group, *, live):
        self.spec = spec
        self.topic = topic
        self.group = group
        self.live = live
        self.offsets = {}
        self.consumer = None

    def __enter__(self):
        try:
            self.kafka = importlib.import_module("confluent_kafka")
        except ModuleNotFoundError as error:
            if error.name != "confluent_kafka":
                raise
            raise RuntimeError("Lasair topics require the kafka extra: pip install 'alertissimo[kafka]'") from error
        self.consumer = self.kafka.Consumer({
            "bootstrap.servers": os.environ.get(f"LASAIR_{self.spec.origin.upper()}_KAFKA_BOOTSTRAP_SERVERS",
                                                 self.spec.url),
            "group.id": self.group,
            "auto.offset.reset": "error",
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "allow.auto.create.topics": False,
            "enable.partition.eof": True,
        })
        try:
            if self.live:
                self.consumer.subscribe([self.topic], on_assign=self._start_live)
        except BaseException:
            self.consumer.close()
            raise
        return self

    def __exit__(self, *_):
        self.consumer.close()

    def _partition(self, partition, offset=None):
        if offset is None:
            return self.kafka.TopicPartition(self.topic, partition)
        return self.kafka.TopicPartition(self.topic, partition, offset)

    def _unknown_topic(self, error):
        return error.code() in (self.kafka.KafkaError.UNKNOWN_TOPIC_OR_PART, self.kafka.KafkaError._UNKNOWN_TOPIC)

    def _commit(self, offsets):
        if offsets:
            positions = [self._partition(partition, offset) for partition, offset in sorted(offsets.items())]
            for item in self.consumer.commit(offsets=positions, asynchronous=False):
                if item.error is not None:
                    raise self.kafka.KafkaException(item.error)

    def _start_live(self, consumer, partitions):
        committed = consumer.committed(partitions, timeout=self.timeout)
        assigned, initial = [], {}
        for item in committed:
            if item.error is not None:
                raise self.kafka.KafkaException(item.error)
            offset = item.offset
            if offset < 0:
                _, offset = self._watermarks(item)
                initial[item.partition] = offset
            assigned.append(self._partition(item.partition, offset))
        consumer.assign(assigned)
        # Pin the starting position even when delivery of the first message fails.
        self._commit(initial)

    def _watermarks(self, partition):
        bounds = self.consumer.get_watermark_offsets(partition, timeout=self.timeout)
        if bounds is None:
            raise TimeoutError(f"Lasair topic {self.topic!r} did not return partition boundaries")
        return bounds

    def _batch_boundaries(self, start_time):
        metadata = self.consumer.list_topics(self.topic, timeout=self.timeout)
        topic = metadata.topics.get(self.topic)
        if topic is None or (topic.error is not None and self._unknown_topic(topic.error)):
            # Lasair creates the Kafka topic when the filter first returns data.
            return {}
        if topic.error is not None:
            raise self.kafka.KafkaException(topic.error)
        partitions = [self._partition(partition) for partition in sorted(topic.partitions)]
        committed = self.consumer.committed(partitions, timeout=self.timeout)
        watermarks = {part.partition: self._watermarks(part) for part in partitions}
        requested = []
        for item in committed:
            if item.error is not None:
                raise self.kafka.KafkaException(item.error)
            if item.offset < 0:
                requested.append(self._partition(item.partition, int(start_time.timestamp() * 1000)))
        initial = {}
        if requested:
            for item in self.consumer.offsets_for_times(requested, timeout=self.timeout):
                if item.error is not None:
                    raise self.kafka.KafkaException(item.error)
                low, high = watermarks[item.partition]
                initial[item.partition] = high if item.offset < 0 else min(max(item.offset, low), high)
        assign, stop = [], {}
        for item in committed:
            low, high = watermarks[item.partition]
            start = initial.get(item.partition, item.offset)
            if not low <= start <= high:
                raise ValueError(f"Lasair topic {self.topic!r} partition {item.partition} no longer contains "
                                 f"committed offset {start}; available offsets are {low} through {high}")
            if start < high:
                stop[item.partition] = high
                assign.append(self._partition(item.partition, start))
        if assign:
            self.consumer.assign(assign)
        # A restart must reuse this window's lower offset even before any delivery.
        self._commit(initial)
        return stop

    def read(self, *, limit, start_time=None):
        """Read a batch snapshot prefix or a group of already queued live messages."""
        started = datetime.now(timezone.utc)
        self.offsets = {}
        payload = []
        raw_size = 0
        stop = self._batch_boundaries(start_time) if not self.live else {}
        while len(payload) < limit and (self.live or stop):
            timeout = (0 if payload else 1) if self.live else self.timeout
            record = self.consumer.poll(timeout=timeout)
            if record is None:
                if self.live:
                    break
                raise TimeoutError(f"Lasair topic {self.topic!r} did not finish reading the batch snapshot")
            error = record.error()
            if error is not None:
                if self.live and self._unknown_topic(error):
                    break
                if error.code() != self.kafka.KafkaError._PARTITION_EOF:
                    raise self.kafka.KafkaException(error)
                if self.live:
                    continue
            partition, offset = record.partition(), record.offset()
            if not self.live and (partition not in stop or offset >= stop[partition]):
                if partition in stop:
                    self.offsets[partition] = stop.pop(partition)
                    self.consumer.pause([self._partition(partition)])
                continue
            if error is not None:
                continue
            raw = record.value()
            try:
                item = json.loads(raw)
            except (TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Lasair topic {self.topic!r} delivered invalid JSON at {partition}:{offset}") from exc
            if not isinstance(item, dict):
                raise ValueError(f"Lasair topic {self.topic!r} expected a JSON object at {partition}:{offset}")
            raw_size += len(raw)
            payload.append(item)
            self.offsets[partition] = offset + 1
            if not self.live and offset + 1 == stop[partition]:
                stop.pop(partition)
                self.consumer.pause([self._partition(partition)])
        warnings = ()
        if stop and len(payload) == limit:
            warnings = (f"Lasair topic {self.topic!r} reached {limit} messages; remaining offsets will be read next batch.",)
        return ExecutionResult(tuple(payload), InternalExecutionProvenance(
            new_internal_execution_id(), self.spec.broker, self.spec.origin, self.spec.endpoint,
            params={"topic": self.topic, "group_id": self.group, "next_offsets": dict(self.offsets),
                    "warnings": warnings},
            status="success", transport="kafka", response_content_type="application/json", raw_size_bytes=raw_size,
            started_at=started.isoformat(), finished_at=datetime.now(timezone.utc).isoformat(),
        ))

    def acknowledge(self):
        self._commit(self.offsets)


def lasair_topic_object_ids(receipt):
    """Read survey IDs from filter projections, including Rubin's full-alert shape."""
    origin = receipt.execution_provenance.origin
    field = "objectId" if origin == "ztf" else "diaObjectId"
    found = {}
    for item in receipt.payload:
        oid = item.get(field)
        if oid is None and origin == "lsst":
            alert = item.get("alert")
            obj = alert.get("diaObject") if isinstance(alert, dict) else None
            if isinstance(obj, dict):
                oid = obj.get(field)
        if origin == "ztf":
            if isinstance(oid, str) and re.fullmatch(r"ZTF[0-9]{2}[a-z]{7}", oid):
                found[oid] = None
                continue
        elif ((type(oid) is int and oid > 0)
              or (isinstance(oid, str) and re.fullmatch(r"[0-9]{1,19}", oid) and int(oid) > 0)):
            found[str(int(oid))] = None
            continue
        raise ValueError(f"Lasair topic {receipt.execution_provenance.params['topic']!r} requires valid {field}; "
                         f"include objects.{field} in the saved filter's projection")
    return tuple(found)


class RestTransport:
    name = "rest"

    def execute(
        self,
        spec: EndpointSpec,
        params: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
    ) -> TransportResult:
        method = (spec.method or "GET").upper()
        url = spec.url
        if url is None:
            raise ValueError("REST endpoint has no URL")

        request_headers = dict(headers or {})
        body = None

        if method in {"GET", "DELETE"}:
            query = urlencode(dict(params), doseq=True)
            if query:
                separator = "&" if "?" in url else "?"
                url = f"{url}{separator}{query}"
        else:
            if spec.request_encoding == "json":
                body = json.dumps(dict(params)).encode("utf-8")
                _set_default_content_type(request_headers, "application/json")
            elif spec.request_encoding == "form":
                form_params = {
                    key: _form_value(value) for key, value in params.items()
                }
                body = urlencode(form_params, doseq=True).encode("utf-8")
                _set_default_content_type(
                    request_headers, "application/x-www-form-urlencoded"
                )
            else:
                raise ValueError(
                    f"unsupported REST request encoding: {spec.request_encoding}"
                )

        request = Request(
            url,
            data=body,
            headers=request_headers,
            method=method,
        )
        with urlopen(request) as response:  # noqa: S310 - registry URLs are trusted configuration
            raw = response.read()
            content_type = response.headers.get_content_type()
            payload = json.loads(raw) if content_type == "application/json" else raw
            return TransportResult(
                payload=payload,
                method=request.method,
                url=request.full_url,
                status_code=response.status,
                content_type=content_type,
                sanitized_headers=_sanitized(request_headers),
                raw_size_bytes=len(raw),
            )


class PythonClientTransport:
    name = "python_client"

    def __init__(self, policy: ExecutionPolicy | None = None) -> None:
        self.policy = policy

    def execute(
        self,
        spec: EndpointSpec,
        params: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
    ) -> TransportResult:
        del headers
        module = importlib.import_module(spec.module or "")
        target: Any = getattr(module, spec.client)() if spec.client else module
        method = getattr(target, spec.client_method or "")
        payload = method(**dict(params))
        if isinstance(payload, TransportResult):
            return payload
        # Exhaust lazy client work inside execution, retaining one replayable
        # snapshot. Iterator failures must fail this call, not normalization.
        if spec.output_type == "iterator":
            if not isinstance(payload, (Iterator, list, tuple)):
                raise TypeError(f"{spec.broker}/{spec.origin}/{spec.endpoint}: expected a row iterator")
            policy = self.policy or load_execution_policy()
            ceiling = policy.client_iterator_result_ceiling
            antares_search = (spec.broker, spec.endpoint) == ("antares", "search")
            if antares_search:
                ceiling = min(ceiling, ANTARES_SEARCH_RESULT_CEILING)
            rows = tuple(islice(payload, ceiling))
            if len(rows) == ceiling:
                route = f"{spec.broker}/{spec.origin}/{spec.endpoint}"
                unit = "loci" if antares_search else "rows"
                raise ExecutionPolicyLimitError(
                    f"{route} reached the client iterator result ceiling of {ceiling} "
                    f"{unit}. Please narrow your search."
                )
            payload = rows
        elif isinstance(payload, Iterator):
            payload = tuple(payload)
        return TransportResult(payload=payload, method="python")


def client_raw_json(*, client_module, client_name, client_method,
                    request_parameters=None, parameter_value_maps=None, response_key_from=None, **params):
    """Call a declared one-response requests-based client, retaining physical JSON.

    Some clients convert a JSON response to tables even for format=json. The
    response hook avoids that conversion, preserving units, nulls and native
    catalogue structure. Module/class/method selection remains declarative.
    """
    if request_parameters is not None:
        params = {name: params[name] for name in request_parameters if name in params}
    client = getattr(importlib.import_module(client_module), client_name)()
    for name, values in (parameter_value_maps or {}).items():
        if name in params:
            params[name] = values[params[name]]

    class CapturedResponse(Exception):
        pass

    captured = []
    def capture(response, *args, **kwargs):
        response.raise_for_status()
        captured.append(response.json())
        raise CapturedResponse()

    client.session.hooks.setdefault("response", []).append(capture)
    try:
        getattr(client, client_method)(**params)
    except CapturedResponse:
        payload = captured[0]
        if response_key_from and isinstance(payload, dict):
            return [{params[response_key_from]: payload}]
        return payload
    finally:
        client.session.hooks["response"].remove(capture)
        client.session.close()
    raise ValueError("raw JSON client method produced no physical response")


def _latest_stamp_source(rows, *, oid, identity, epoch, owners):
    """Choose one time-ordered source before requesting any cutout material."""
    if not isinstance(rows, list) or not rows:
        raise ValueError("cutout source history is empty or malformed")
    sources = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("cutout source history contains a malformed row")
        if any(key in row and str(row[key]) != str(oid) for key in owners):
            raise ValueError("cutout source history contains a different object identity")
        source_id, mjd = row.get(identity), row.get(epoch)
        if type(source_id) is int:
            number = source_id
        elif isinstance(source_id, str) and source_id.isascii() and source_id.isdecimal():
            number = int(source_id)
        else:
            raise ValueError("cutout source history contains an invalid source ID")
        if number <= 0 or type(mjd) not in (int, float) or not math.isfinite(mjd) or mjd <= 0:
            raise ValueError("cutout source history contains an invalid source ID or observation time")
        sources.append((mjd, number, source_id))
    # A stable tie break among detections from the same epoch.
    mjd, _, source_id = max(sources, key=lambda item: item[:2])
    return source_id, mjd


def alerce_latest_stamp_arrays(*, oid, survey, source_field):
    """Keep the ALeRCE detection response and request the selected native stamp ID."""
    from alerce.core import Alerce
    from numpy.ma import masked_invalid

    client = Alerce()
    try:
        detections = client.query_detections(oid, format="json", survey=survey)
        source_id, mjd = _latest_stamp_source(
            detections, oid=oid, identity=source_field, epoch="mjd", owners=("oid", "diaObjectId"),
        )
        try:
            stamps = client.get_stamps(oid, measurement_id=int(source_id), format="numpy", survey=survey)
        except Exception as error:
            raise RuntimeError(f"latest {survey} source {source_id} stamp request failed ({type(error).__name__})") from error
        if not isinstance(stamps, (list, tuple)) or len(stamps) != 3:
            raise ValueError(f"latest {survey} source {source_id} has no complete archive stamp triplet")
        planes = {role: masked_invalid(image).tolist()
                  for role, image in zip(("science", "template", "difference"), stamps)}
    finally:
        client.session.close()
    return {"object_id": oid, "source_id": source_id, "mjd": mjd,
            "type": "cutout", "format": "json", "detections": detections, **planes}


def fink_lsst_latest_stamp_arrays(*, diaObjectId):
    """Resolve Rubin source identity through Fink, retaining both REST responses."""
    from .registry import EndpointRegistry

    registry = EndpointRegistry()
    transport = RestTransport()
    sources = registry.resolve("fink", "lsst", "sources")
    rows = transport.execute(sources, {"diaObjectId": str(diaObjectId),
                                      "columns": "r:diaObjectId,r:diaSourceId,r:midpointMjdTai",
                                      "output-format": "json"}).payload
    if isinstance(rows, list) and any(not isinstance(row, Mapping) or "r:diaObjectId" not in row for row in rows):
        raise ValueError("Fink source history does not identify the object")
    source_id, mjd = _latest_stamp_source(
        rows, oid=diaObjectId, identity="r:diaSourceId", epoch="r:midpointMjdTai", owners=("r:diaObjectId",),
    )
    cutouts = registry.resolve("fink", "lsst", "cutouts")
    params = {"diaSourceId": str(source_id), "kind": "All", "output-format": "array"}
    try:
        stamps = transport.execute(cutouts, params).payload
    except Exception as error:
        raise RuntimeError(f"latest LSST source {source_id} stamp request failed ({type(error).__name__})") from error
    if not isinstance(stamps, dict) or not {"b:cutoutScience", "b:cutoutTemplate", "b:cutoutDifference"} <= stamps.keys():
        raise ValueError(f"latest LSST source {source_id} has no complete archive stamp triplet")
    return {**stamps, "object_id": diaObjectId, "source_id": source_id, "mjd": mjd,
            "type": "cutout", "format": "json", "sources": rows}


def _archive_url(uri, prefixes):
    return (isinstance(uri, str) and uri.startswith(tuple(prefixes))
            and not any(char.isspace() or char == "\\" for char in uri))


class _ArchiveRedirects(HTTPRedirectHandler):
    def __init__(self, prefixes):
        self.prefixes = prefixes

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _archive_url(newurl, self.prefixes):
            raise ValueError("redirect outside the declared image archive")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _image_link_evidence(uri, *, prefixes, image_format):
    if not uri:
        return {"status": "missing_link"}
    if not _archive_url(uri, prefixes):
        return {"status": "unrecognized_archive", "uri": uri}
    # The object API token is scoped to object lookup. The image check only
    # reads a bounded prefix and verifies actual bytes, including empty FITS
    # responses that still carry a successful status and a FITS media type.
    try:
        request = Request(uri, headers={"Range": "bytes=0-511", "Accept-Encoding": "identity"})
        opener = build_opener(_ArchiveRedirects(prefixes))
        with opener.open(request, timeout=10) as response:
            prefix = response.read(512)
            evidence = {"uri": uri, "resolved_uri": response.geturl(), "http_status": response.status}
        if prefix.startswith(b"\x1f\x8b"):
            prefix = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(prefix, 80)
    except HTTPError as error:
        error.close()
        return {"status": "http_error", "uri": uri, "http_status": error.code}
    except (HTTPException, OSError, ValueError, zlib.error) as error:
        return {"status": type(error).__name__, "uri": uri}
    if image_format == "fits":
        valid = len(prefix) >= 80 and prefix.startswith(b"SIMPLE  =")
    else:
        valid = len(prefix) >= 24 and prefix.startswith(b"\x89PNG\r\n\x1a\n") and prefix[12:16] == b"IHDR"
    status = "verified" if valid else "unexpected_content" if prefix else "empty_response"
    return {**evidence, "status": status}


def _latest_image_links(*, oid, source_id, mjd, links, prefixes, image_format):
    """Build URI products for proven links and retain evidence for every role."""
    products = []
    checks = {}
    mime_type = "application/fits" if image_format == "fits" else "image/png"
    for role in ("science", "template", "difference"):
        urls = list(dict.fromkeys(links.get(role, ())))
        if len(urls) > 1:
            check = {"status": "ambiguous_link", "uris": urls}
        else:
            check = _image_link_evidence(urls[0] if urls else None, prefixes=prefixes, image_format=image_format)
        checks[role] = check
        if check["status"] == "verified":
            products.append({"object_id": oid, "source_id": source_id, "mjd": mjd, "type": "cutout",
                             "role": role, "format": "fits" if image_format == "fits" else "image",
                             "mime_type": mime_type, "uri": check["resolved_uri"]})
    if not products:
        failures = []
        for role, check in checks.items():
            reason = f"HTTP {check['http_status']}" if check["status"] == "http_error" else check["status"]
            failures.append(f"{role}={reason}")
        raise ValueError(f"latest source {source_id} has no verified cutout links ({', '.join(failures)})")
    return {"products": products, "link_checks": checks}


def lasair_latest_image_links(*, objectId, survey, archive_urls):
    """Get the latest source's advertised image links from the Lasair object response."""
    from .executor import RegistryEndpointExecutor
    from .registry import EndpointRegistry

    spec = EndpointRegistry().resolve("lasair", survey, "object")
    headers = RegistryEndpointExecutor._resolved_headers(spec, None)
    obj = RestTransport().execute(spec, {"objectId": str(objectId), "lasair_added": True}, headers).payload
    ztf = survey == "ztf"
    owner = "objectId" if ztf else "diaObjectId"
    if not isinstance(obj, dict) or str(obj.get(owner)) != str(objectId):
        raise ValueError("Lasair object response does not identify the requested object")
    source_field = "candid" if ztf else "diaSourceId"
    raw_rows = obj.get("candidates" if ztf else "diaSourcesList")
    if not isinstance(raw_rows, list) or any(not isinstance(row, Mapping) for row in raw_rows):
        raise ValueError("Lasair object response lacks a valid source history")
    rows = [row for row in raw_rows if row.get(source_field) is not None] if ztf else raw_rows
    source_id, epoch = _latest_stamp_source(
        rows, oid=objectId, identity=source_field, epoch="jd" if ztf else "midpointMjdTai", owners=(owner,),
    )
    if ztf:
        advertised = [row.get("image_urls") for row in rows if str(row[source_field]) == str(source_id)]
    else:
        context = obj.get("lasairData")
        images = context.get("imageUrls") if isinstance(context, Mapping) else None
        if not isinstance(images, list):
            images = []
        advertised = [row for row in images
                      if isinstance(row, Mapping) and str(row.get(source_field)) == str(source_id)]
    links = {role: [item[role.capitalize()] for item in advertised if isinstance(item, Mapping)
                    and isinstance(item.get(role.capitalize()), str)]
             for role in ("science", "template", "difference")}
    result = _latest_image_links(oid=objectId, source_id=source_id, mjd=epoch - 2400000.5 if ztf else epoch,
                                 links=links, prefixes=archive_urls, image_format="fits")
    return {**result, "object_response": obj}
