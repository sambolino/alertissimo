"""GraceDB REST adapter for public LVK event and localization evidence."""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from base64 import b64decode, b64encode
from datetime import datetime
from hashlib import sha256
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from alertissimo.data_layer.transforms.skymap import credible_area
from alertissimo.data_layer.transforms.temporal import _offline_time, _require_leap_coverage

from .models import SkyMapComputation, TransportResult
from .policy import ExecutionPolicyLimitError, charge_evidence_call, load_execution_policy, physical_evidence_budget

_ROOT = "https://gracedb.ligo.org/api/superevents/"
_ID = re.compile(r"S[0-9]{6}[a-z]+")
_RANK = {kind: index for index, kind in enumerate(("earlywarning", "preliminary", "initial", "update", "retraction"))}
_NOTICE = re.compile(r"([A-Za-z_]+)\.json,(\d+)")
_VOEVENT = re.compile(r"(\d+)-([A-Za-z_]+)\.xml,(\d+)")
_MAP = re.compile(r"[A-Za-z0-9_.-]+\.multiorder\.fits,\d+")
_MAX_RESPONSE = 32 * 1024**2


def _kind(kind):
    return kind.lower().replace("_", "")


def _created(timestamp):
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00"))


def _gps_mjd(gps):
    with _offline_time() as (Time, expiry):
        mjd = float(Time(gps, format="gps").utc.mjd)
        _require_leap_coverage(mjd, expiry)
    return mjd


def _gps_range(values):
    with _offline_time() as (Time, expiry):
        times = Time([_created(value) for value in values], scale="utc")
        _require_leap_coverage(float(times[-1].mjd), expiry)
        return tuple(float(value) for value in times.gps)


def notice_pairs(identifier, listing):
    """Pair versioned JSON notices and VOEvents by their rank within each type."""
    notices, xml = {}, {}
    for filename in listing:
        if not isinstance(filename, str) or not filename.startswith(identifier + "-"):
            continue
        suffix = filename[len(identifier) + 1:]
        if match := _NOTICE.fullmatch(suffix):
            kind, version = _kind(match[1]), int(match[2])
            if kind in _RANK:
                notices.setdefault(kind, []).append((version, filename))
        elif match := _VOEVENT.fullmatch(suffix):
            sequence, kind, version = int(match[1]), _kind(match[2]), int(match[3])
            versions = xml.setdefault(kind, {})
            old = versions.get(sequence, (-1, ""))
            if version > old[0]:
                versions[sequence] = version, filename
    return tuple(
        (kind, notice, corresponding[index] if index < len(corresponding) else None)
        for kind in _RANK
        for corresponding in [tuple(filename for _, (_, filename) in sorted(xml.get(kind, {}).items()))]
        for index, (_, notice) in enumerate(sorted(notices.get(kind, ())))
    )


def _map_name(xml):
    root = ElementTree.fromstring(xml)
    for parameter in root.iter():
        if parameter.tag.rsplit("}", 1)[-1] == "Param" and parameter.get("name") == "skymap_fits":
            name = unquote(urlsplit(parameter.get("value", "")).path.rsplit("/", 1)[-1])
            if _MAP.fullmatch(name):
                return name
    return None


def _product(identifier, name, encoded, *, current=False, as_of=(), created=None):
    raw = b64decode(encoded, validate=True)
    return {
        "id": identifier, "name": name, "encoding": "base64", "type": "skymap", "format": "fits",
        "checksum": sha256(raw).hexdigest(), "size": len(raw), "payload": encoded,
        "current": current, "as_of": tuple(as_of), "notice_created": created,
    }


class GraceDB:
    def __init__(self, policy=None):
        self.policy = policy or load_execution_policy()
        self.calls = []
        self.notes = []
        self.event_catalogue = {}
        self.instruments = set()
        self.skymap_computations = {}
        self.responses = {}

    def _get(self, endpoint, url):
        parts = urlsplit(url)
        if (parts.scheme, parts.netloc) != ("https", "gracedb.ligo.org") or not parts.path.startswith("/api/superevents/"):
            raise ValueError("unexpected GraceDB URL")
        if url not in self.responses:
            budget = physical_evidence_budget.get()
            if self.calls and budget is not None:
                charge_evidence_call(budget)
            limit = self.policy.evidence_max_calls
            if limit is not None and len(self.calls) >= limit:
                raise ExecutionPolicyLimitError("GraceDB event evidence exceeds evidence_max_calls; narrow your search")
            self.calls.append({"endpoint": endpoint, "url": url})
            with urlopen(Request(url, headers={"Accept": "*/*"}), timeout=60) as response:
                raw = response.read(_MAX_RESPONSE + 1)
            if len(raw) > _MAX_RESPONSE:
                raise ExecutionPolicyLimitError("GraceDB response exceeds the payload limit")
            self.responses[url] = raw
        return self.responses[url]

    @staticmethod
    def _event_url(identifier):
        if not isinstance(identifier, str) or not _ID.fullmatch(identifier):
            raise ValueError("expected a public LVK superevent ID such as S250206dm")
        return f"{_ROOT}{identifier}/"

    def files(self, superevent_id):
        return json.loads(self._get("files", self._event_url(superevent_id) + "files/"))

    def file(self, superevent_id, filename):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:,\d+)?", filename):
            raise ValueError("invalid GraceDB filename")
        return self._get("file", self._event_url(superevent_id) + "files/" + quote(filename, safe=","))

    def _notice(self, identifier, entry):
        _, name, _ = entry
        notice = json.loads(self.file(identifier, name))
        instruments = (notice.get("event") or {}).get("instruments") or ()
        if isinstance(instruments, (tuple, list)):
            self.instruments.update(code for code in instruments if isinstance(code, str))
        return notice

    def _notice_product(self, identifier, entry, notice, *, current=False, as_of=()):
        _, name, xml = entry
        encoded = (notice.get("event") or {}).get("skymap")
        if not encoded:
            return None
        version = _map_name(self.file(identifier, xml)) if xml else None
        if version is None:
            self.notes.append(f"{identifier}: no versioned sky map named by the VOEvent for {name}")
        return _product(identifier, version, encoded, current=current, as_of=as_of,
                        created=notice.get("time_created"))

    def _event(self, detail, map_versions, map_times):
        identifier = detail["superevent_id"]
        listing = self.files(identifier)
        notices = notice_pairs(identifier, listing)
        retracted = bool(notices and notices[-1][0] == "retraction")
        self.event_catalogue[identifier] = {
            "id": identifier, "mjd": _gps_mjd(detail["t_0"]), "far": detail.get("far"),
            "retracted": retracted, "notices": notices,
            "map_files": tuple(sorted(name for name in listing if _MAP.fullmatch(name))),
        }
        if retracted:
            self.notes.append(f"{identifier}: retracted ({notices[-1][1]})")
            return None
        if notices:
            latest = self._notice(identifier, notices[-1])
            product = self._notice_product(identifier, notices[-1], latest, current=True)
        else:
            latest, product = {}, None
        products = [product] if product else []
        for version in dict.fromkeys(map_versions):
            if product and version == product["name"]:
                continue
            if not _MAP.fullmatch(version) or version not in listing:
                continue
            matching = next((entry for entry in reversed(notices)
                             if entry[2] and _map_name(self.file(identifier, entry[2])) == version), None)
            if matching is not None:
                pinned = self._notice_product(identifier, matching, self._notice(identifier, matching))
                if pinned is not None:
                    products.append(pinned)
                    continue
            self.notes.append(f"{identifier}: pinned map {version} read from its public file")
            products.append(_product(identifier, version, b64encode(self.file(identifier, version)).decode("ascii")))
        if map_times and notices:
            snapshots = [(entry, self._notice(identifier, entry)) for entry in notices]
            for timestamp in dict.fromkeys(map_times):
                eligible = [(entry, notice) for entry, notice in snapshots
                            if _created(notice["time_created"]) <= _created(timestamp)]
                if eligible:
                    entry, notice = max(reversed(eligible), key=lambda item: _created(item[1]["time_created"]))
                    selected = self._notice_product(identifier, entry, notice, as_of=(timestamp,))
                    if selected is not None:
                        for existing in products:
                            if existing["checksum"] == selected["checksum"] and existing["name"] == selected["name"]:
                                existing["as_of"] = (*existing["as_of"], timestamp)
                                break
                        else:
                            products.append(selected)
        event = latest.get("event") or {}
        area_50 = area_90 = None
        if product is not None:
            area_50 = credible_area(product["payload"], .5)
            area_90 = credible_area(product["payload"], .9)
            computation = SkyMapComputation("credible_area", product["name"], product["checksum"])
            self.skymap_computations[computation] = None
        return {
            "id": identifier, "mjd": self.event_catalogue[identifier]["mjd"], "far": detail.get("far"),
            "significant": event.get("significant"), "notice_type": latest.get("alert_type"),
            "pipeline": event.get("pipeline"), "search": event.get("search"), "group": event.get("group"),
            "instruments": event.get("instruments"), "classification": event.get("classification") or {},
            "properties": event.get("properties") or {}, "maps": products,
            "localization_type": "skymap" if product else None, "skymap": product["name"] if product else None,
            "area_50": area_50, "area_90": area_90,
        }

    def _result(self, rows, url):
        maps = tuple({key: product[key] for key in ("id", "name", "checksum", "size", "notice_created")}
                     for row in rows for product in row["maps"])
        return TransportResult(
            payload=rows, method="GET", url=url, status_code=200,
            receipt_params={"gracedb_calls": tuple(self.calls), "sky_maps": maps,
                            "event_catalogue": tuple(self.event_catalogue.values()),
                            "lvk_instruments": tuple(sorted(self.instruments)),
                            "skymap_computations": tuple(map(asdict, self.skymap_computations))},
            warnings=tuple(self.notes),
        )

    def superevent(self, superevent_id, map_versions=(), map_times=()):
        url = self._event_url(superevent_id)
        event = self._event(json.loads(self._get("superevent", url)), map_versions, map_times)
        return self._result([event] if event is not None else [], url)

    def superevents(self, time_range=None, far_lt=None, map_versions=(), map_times=(), latest_count=None):
        query = ["is_public: True"]
        if time_range is not None:
            start, end = _gps_range(time_range)
            query.append(f"t_0: {start} .. {end}")
        if far_lt is not None:
            query.append(f"far < {float(far_lt)}")
        url = _ROOT + "?" + urlencode({"query": " ".join(query), "count": 100, "sort": "-t_0"})
        next_url, visited, ids, rows = url, set(), set(), []
        cutoff = None
        while next_url:
            if next_url in visited or len(visited) >= self.policy.max_auto_pages:
                raise ExecutionPolicyLimitError("GraceDB pagination did not finish within max_auto_pages; narrow your search")
            visited.add(next_url)
            page = json.loads(self._get("superevents", next_url))
            for detail in page["superevents"]:
                if cutoff is not None and detail["t_0"] < cutoff:
                    return self._result(rows, url)
                identifier = detail["superevent_id"]
                if identifier not in ids:
                    ids.add(identifier)
                    event = self._event(detail, map_versions, map_times)
                    if event is not None:
                        rows.append(event)
                        if latest_count is not None and len(rows) == latest_count:
                            cutoff = detail["t_0"]
            next_url = page.get("links", {}).get("next")
        return self._result(rows, url)
