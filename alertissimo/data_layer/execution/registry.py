"""Normalization of provider endpoint declarations."""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import hashlib
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urljoin

from ..paths import PROVIDERS_ROOT
from ..runtime import safe_load_yaml
from .models import EndpointSpec, validate_output_warnings


@lru_cache(maxsize=32)
def _endpoint_document(path: Path, digest: bytes, content: bytes) -> dict:
    """Keep parsed snapshots private; each resolved spec receives a deep copy."""
    return safe_load_yaml(content, source=path) or {}


class EndpointRegistry:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root else PROVIDERS_ROOT

    def resolve(self, broker: str, origin: str, endpoint: str) -> EndpointSpec:
        path = (self.root / broker / origin / "endpoints.yaml").resolve()
        content = path.read_bytes()
        document = deepcopy(_endpoint_document(path, hashlib.sha256(content).digest(), content))
        try:
            endpoint_data = document["endpoints"][endpoint]
        except KeyError as error:
            raise KeyError(f"unknown endpoint {broker}/{origin}/{endpoint}") from error

        defaults = dict(document.get("transport_defaults") or {})
        explicit = endpoint_data.get("transport")
        if isinstance(explicit, str):
            explicit = {"kind": explicit}
        transport = {**defaults, **dict(explicit or {})}
        default_fixed = dict(defaults.get("fixed_params") or {})
        transport["fixed_params"] = {
            **default_fixed,
            **dict((explicit or {}).get("fixed_params") or {}),
        }

        # Older registries describe REST/Python calls with top-level path/method.
        top_method = endpoint_data.get("method")
        top_path = endpoint_data.get("path")
        kind = transport.get("kind")
        if not kind:
            kind = "python" if str(top_method).lower() == "python" else "rest"
        kind = "python_client" if kind in {"python", "python_client"} else kind

        module = transport.get("module")
        client = transport.get("client")
        client_method = transport.get("method")
        if kind == "python_client" and top_path and not client_method:
            dotted = str(top_path).split(".")
            module, client_method = ".".join(dotted[:-1]), dotted[-1]

        base_url = document.get("baseurl") or document.get("base_url")
        url = transport.get("url")
        if not url and top_path and kind == "rest":
            url = urljoin(f"{str(base_url).rstrip('/')}/", str(top_path).lstrip("/"))

        output = endpoint_data.get("output") or {}
        params = endpoint_data.get("params") or {}
        pagination = {name for name, declaration in params.items()
                      if (declaration or {}).get("role") == "pagination"}
        if pagination:
            size = "limit" if "offset" in pagination else "page_size"
            maximum = (params.get(size) or {}).get("auto_page_size_max")
            if size not in pagination or type(maximum) is not int or maximum <= 0:
                raise ValueError(f"{path}: {endpoint}.{size} requires a positive auto_page_size_max")
        if output.get("required_matrices") and output.get("type") != "object":
            raise ValueError("required_matrices requires an object output contract")
        cone_position = endpoint_data.get("cone_response_position")
        if cone_position is not None and (
            not isinstance(cone_position, list) or len(cone_position) != 2
            or not all(isinstance(key, str) and key for key in cone_position)
            or not {"ra", "dec", "radius"} <= params.keys()
        ):
            raise ValueError(f"{path}: {endpoint} requires two cone response fields and ra, dec, radius")
        return EndpointSpec(
            cone_response_position=tuple(cone_position) if cone_position is not None else None,
            broker=document.get("broker", broker),
            origin=document.get("origin", origin),
            endpoint=endpoint,
            transport_kind=kind,
            request_encoding=transport.get("request_encoding", "json"),
            params=params,
            fixed_params=transport["fixed_params"],
            method=transport.get("http_method") or (top_method if kind == "rest" else None),
            url=url,
            module=module,
            client=client,
            client_method=client_method,
            headers=endpoint_data.get("headers") or {},
            required_matrices=output.get("required_matrices", ()),
            output_type=output.get("type"),
            citations=_endpoint_citations(endpoint_data.get("citations", []), context=f"{path}: {endpoint}"),
            output_warnings=validate_output_warnings(
                output.get("warnings", []), source=f"{path}: {endpoint}.output.warnings",
            ),
        )


def _endpoint_citations(value, *, context):
    if (not isinstance(value, list) or any(not isinstance(key, str) or not key.strip() for key in value)
            or len(set(value)) != len(value) or ("none" in value and len(value) != 1)):
        raise ValueError(f"{context}: citations require distinct service IDs or [none]")
    return tuple(value)


def endpoint_citation_subjects(broker: str, origin: str, *, root: Path = PROVIDERS_ROOT):
    """Return the declared services, catalogues and classifiers for each physical route.

    A classifier's ``citation_sources`` entries document attribution
    without adding interpretation evidence or changing its policy digest.
    """
    pair = root / broker / origin

    def read(name):
        path = pair / name
        return safe_load_yaml(path.read_bytes(), source=path)

    endpoints = read("endpoints.yaml")["endpoints"]
    mapping = read("mappings.yaml")
    # A source without a classifier policy, such as GraceDB, has no classifiers.
    methods = read("classifiers.yaml")["classifiers"] if (pair / "classifiers.yaml").is_file() else []
    payload_routes = {payload: declaration.get("endpoint", payload)
                      for payload, declaration in mapping["payloads"].items()}
    result = {endpoint: {
        "services": set(_endpoint_citations(declaration["citations"], context=f"{pair}/{endpoint}")),
        "catalogues": set(), "classifiers": set(),
    } for endpoint, declaration in endpoints.items()}

    for path, raw_refs in mapping["mappings"].items():
        record, _, _ = path.partition(".")
        noun, _, qualifier = record.partition("@")
        producer = qualifier.partition(":")[0]
        if noun not in {"classification", "crossmatch"} or not producer:
            continue
        group = "classifiers" if noun == "classification" else "catalogues"
        routes = {payload_routes[ref.partition("#")[0]] for ref in raw_refs}
        if producer == "{producer}":
            # Templated classifiers may carry native names with no value map.
            # The inventory supplies their explicitly declared sources below.
            selector = mapping.get("transforms", {}).get(record + ".provenance.producer.id", {})
            for raw_ref, spec in selector.items():
                endpoint = payload_routes[raw_ref.partition("#")[0]]
                if endpoint in routes and spec.get("type") == "value_map":
                    values = (*spec["map"].values(), spec.get("default"))
                    result[endpoint][group].update(value for value in values if isinstance(value, str))
        else:
            for endpoint in routes:
                result[endpoint][group].add(producer)

    for method in methods:
        citation_sources = method.get("citation_sources", [])
        if (not isinstance(citation_sources, list) or
                any(not isinstance(source, str) for source in citation_sources)):
            raise ValueError(f"{pair}: classifier {method['producer']} citation_sources must be a list of references")
        for source in method.get("sources", ()):
            payload, separator, _ = source.partition("#")
            endpoint = payload_routes.get(payload, payload)
            if separator and endpoint in result:
                result[endpoint]["classifiers"].add(method["producer"])
        for source in citation_sources:
            payload, separator, field = source.partition("#")
            endpoint = payload_routes.get(payload, payload)
            if not separator or not field.strip() or endpoint not in result:
                raise ValueError(f"{pair}: classifier {method['producer']} has unknown citation source {source!r}")
            result[endpoint]["classifiers"].add(method["producer"])
    return result
