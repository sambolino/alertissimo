from pathlib import Path

import pytest
import yaml

from alertissimo.data_layer.execution import (
    EndpointRegistry,
    EndpointSpec,
    MissingEndpointCredentialError,
    RegistryEndpointExecutor,
    RestTransport,
    TransportResult,
)
from alertissimo.data_layer.representations import InternalExecutionId


REGISTRY = Path(__file__).parents[1] / "alertissimo/data_layer/providers"
DYNAMIC_TIME_SENTINELS = {"now", "today"}


def test_endpoint_yaml_cache_reuses_parsing_and_isolates_nested_spec_mutations(tmp_path, monkeypatch):
    from alertissimo.data_layer.execution import registry as owner

    directory = tmp_path / "example" / "ztf"
    directory.mkdir(parents=True)
    path = directory / "endpoints.yaml"
    path.write_text(yaml.safe_dump({
        "broker": "example", "origin": "ztf", "base_url": "https://example.invalid",
        "endpoints": {"objects": {"method": "GET", "path": "/objects",
                                   "params": {"limit": {"default": 10}}}},
    }))
    registry = EndpointRegistry(tmp_path)
    first = registry.resolve("example", "ztf", "objects")
    first.params["limit"]["default"] = 999

    def forbidden(*args, **kwargs):
        raise AssertionError("unchanged endpoint YAML must not be reparsed")

    monkeypatch.setattr(owner, "safe_load_yaml", forbidden)
    assert registry.resolve("example", "ztf", "objects").params["limit"]["default"] == 10


def test_endpoint_yaml_edits_reload_instead_of_reusing_stale_spec(tmp_path):
    directory = tmp_path / "example" / "ztf"
    directory.mkdir(parents=True)
    path = directory / "endpoints.yaml"
    document = {"endpoints": {"objects": {"method": "GET", "path": "/objects",
                                           "params": {"limit": {"default": 10}}}}}
    path.write_text(yaml.safe_dump(document))
    registry = EndpointRegistry(tmp_path)
    assert registry.resolve("example", "ztf", "objects").params["limit"]["default"] == 10
    document["endpoints"]["objects"]["params"]["limit"]["default"] = 20
    path.write_text(yaml.safe_dump(document))
    assert registry.resolve("example", "ztf", "objects").params["limit"]["default"] == 20


def test_registry_does_not_encode_dynamic_time_sentinels_as_client_defaults():
    offenders = []

    for path in sorted(REGISTRY.glob("*/*/endpoints.yaml")):
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        broker = document.get("broker")
        origin = document.get("origin")

        for endpoint, endpoint_spec in (document.get("endpoints") or {}).items():
            for name, contract in (endpoint_spec.get("params") or {}).items():
                if not isinstance(contract, dict) or "default" not in contract:
                    continue
                default = contract["default"]
                if (
                    isinstance(default, str)
                    and default.strip().lower() in DYNAMIC_TIME_SENTINELS
                ):
                    offenders.append(
                        f"{broker}/{origin}/{endpoint}.{name}={default!r}"
                    )

    assert offenders == []


@pytest.mark.parametrize(
    ("endpoint", "stop_param", "supplied"),
    [
        (
            "conesearch",
            "stopdate",
            {"ra": 124.87996115142856, "dec": -6.0205001, "radius": 300.0},
        ),
        ("latests", "stopdate", {"class": "SN candidate"}),
        ("anomaly", "stop_date", {}),
    ],
)
def test_fink_ztf_provider_owned_current_time_defaults_remain_omitted(
    endpoint, stop_param, supplied
):
    spec = EndpointRegistry(REGISTRY).resolve("fink", "ztf", endpoint)

    assert "default" not in spec.params[stop_param]
    validated = RegistryEndpointExecutor._validated_params(spec, supplied)
    assert stop_param not in validated


def test_endpoint_spec_preserves_legacy_positional_params_argument():
    spec = EndpointSpec("example", "ztf", "objects", "rest", {"limit": {}})

    assert spec.params == {"limit": {}}
    assert spec.request_encoding == "json"


def test_rest_transport_encodes_get_params_in_url_without_body(monkeypatch):
    raw = b'{"objects": ["ZTF1", "ZTF2"]}'
    captured = {}

    class Headers:
        @staticmethod
        def get_content_type():
            return "application/json"

    class Response:
        status = 200
        headers = Headers()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        @staticmethod
        def read():
            return raw

    def fake_urlopen(request):
        captured["request"] = request
        return Response()

    monkeypatch.setattr("alertissimo.data_layer.execution.transports.urlopen", fake_urlopen)
    spec = EndpointSpec(
        broker="example",
        origin="ztf",
        endpoint="objects",
        transport_kind="rest",
        method="GET",
        url="https://example.test/objects",
    )

    result = RestTransport().execute(spec, {"object_ids": "ZTF1,ZTF2", "limit": 2})

    request = captured["request"]
    assert request.method == "GET"
    assert request.data is None
    assert request.full_url == (
        "https://example.test/objects?object_ids=ZTF1%2CZTF2&limit=2"
    )
    assert result.payload == {"objects": ["ZTF1", "ZTF2"]}
    assert result.url == request.full_url
    assert result.raw_size_bytes == len(raw)


def _capture_request(monkeypatch, raw=b"{}"):
    captured = {}

    class Headers:
        @staticmethod
        def get_content_type():
            return "application/json"

    class Response:
        status = 200
        headers = Headers()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self):
            return raw

    def fake_urlopen(request):
        captured["request"] = request
        return Response()

    monkeypatch.setattr(
        "alertissimo.data_layer.execution.transports.urlopen", fake_urlopen
    )
    return captured


def test_lasair_form_post_preserves_auth_and_redacts_provenance(monkeypatch):
    captured = _capture_request(monkeypatch)
    monkeypatch.setenv("LASAIR_ZTF_TOKEN", "transport-secret")

    result = RegistryEndpointExecutor(EndpointRegistry(REGISTRY)).execute(
        "lasair", "ztf", "object", {"objectId": "ZTF18abbuksn"}
    )

    request = captured["request"]
    assert request.data == b"objectId=ZTF18abbuksn&lasair_added=true"
    assert request.get_header("Content-type") == "application/x-www-form-urlencoded"
    assert request.get_header("Authorization") == "Token transport-secret"
    assert result.execution_provenance.sanitized_headers["Authorization"] == "<redacted>"
    assert "transport-secret" not in repr(result)


def test_json_remains_default_for_rest_post(monkeypatch):
    captured = _capture_request(monkeypatch)
    spec = EndpointSpec(
        broker="example",
        origin="ztf",
        endpoint="object",
        transport_kind="rest",
        method="POST",
        url="https://example.test/object",
    )

    RestTransport().execute(spec, {"active": True})

    request = captured["request"]
    assert request.data == b'{"active": true}'
    assert request.get_header("Content-type") == "application/json"


def test_explicit_content_type_header_takes_precedence(monkeypatch):
    captured = _capture_request(monkeypatch)
    spec = EndpointSpec(
        broker="example",
        origin="ztf",
        endpoint="object",
        transport_kind="rest",
        request_encoding="form",
        method="POST",
        url="https://example.test/object",
    )

    RestTransport().execute(
        spec, {"active": False}, headers={"content-type": "text/plain"}
    )

    assert captured["request"].get_header("Content-type") == "text/plain"


def test_unsupported_request_encoding_fails_before_network(monkeypatch):
    called = False

    def fake_urlopen(request):
        nonlocal called
        called = True

    monkeypatch.setattr(
        "alertissimo.data_layer.execution.transports.urlopen", fake_urlopen
    )
    spec = EndpointSpec(
        broker="example",
        origin="ztf",
        endpoint="object",
        transport_kind="rest",
        method="POST",
        url="https://example.test/object",
    )
    object.__setattr__(spec, "request_encoding", "xml")

    with pytest.raises(ValueError, match="unsupported REST request encoding: xml"):
        RestTransport().execute(spec, {})

    assert called is False


def test_registry_resolves_lasair_rest_endpoint():
    spec = EndpointRegistry(REGISTRY).resolve("lasair", "ztf", "object")

    assert spec.transport_kind == "rest"
    assert spec.method == "POST"
    assert spec.url == "https://lasair-ztf.lsst.ac.uk/api/object/"
    assert spec.request_encoding == "form"


def test_registry_resolves_antares_python_endpoint():
    spec = EndpointRegistry(REGISTRY).resolve("antares", "ztf", "get_by_ztf_object_id")

    assert spec.transport_kind == "python_client"
    assert spec.module == "alertissimo.data_layer.execution.antares"
    assert spec.client_method == "get_by_ztf_object_id"


def test_registry_resolves_alerce_transport_python_endpoint():
    spec = EndpointRegistry(REGISTRY).resolve("alerce", "ztf", "query_objects")

    assert spec.transport_kind == "python_client"
    assert spec.module == "alerce.core"
    assert spec.client == "Alerce"
    assert spec.client_method == "query_objects"
    assert spec.fixed_params == {"survey": "ztf"}


class FixtureTransport:
    name = "fixture"

    def __init__(self, payload):
        self.payload = payload

    def execute(self, spec, params, headers=None):
        assert params["lasair_added"] is True
        assert headers is not None
        return TransportResult(
            self.payload,
            method="POST",
            url=spec.url,
            status_code=200,
            content_type="application/json",
            sanitized_headers={"Authorization": "<redacted>"},
            raw_size_bytes=42,
        )


def test_executor_adds_fixed_params_after_validating_caller_params(tmp_path):
    registry = tmp_path / "alerce" / "ztf"
    registry.mkdir(parents=True)
    (registry / "endpoints.yaml").write_text(
        """broker: alerce
origin: ztf
transport_defaults:
  kind: python
  fixed_params: {survey: ztf}
endpoints:
  object:
    transport: {module: example, method: object}
    params: {object_id: {required: true, type: string}}
"""
    )
    spec = EndpointRegistry(tmp_path).resolve("alerce", "ztf", "object")

    assert RegistryEndpointExecutor._validated_params(spec, {"object_id": "ZTF1"}) == {
        "object_id": "ZTF1", "survey": "ztf"
    }


def test_registry_endpoint_transport_overrides_default_request_encoding(tmp_path):
    registry = tmp_path / "example" / "ztf"
    registry.mkdir(parents=True)
    (registry / "endpoints.yaml").write_text(
        """broker: example
origin: ztf
baseurl: https://example.test
transport_defaults: {kind: rest, request_encoding: json}
endpoints:
  object:
    path: /object
    method: POST
    transport: {request_encoding: form}
"""
    )

    spec = EndpointRegistry(tmp_path).resolve("example", "ztf", "object")

    assert spec.request_encoding == "form"


def test_executor_preserves_payload_and_full_provenance():
    payload = {"objectId": "ZTF25aazqavg"}
    executor = RegistryEndpointExecutor(
        EndpointRegistry(REGISTRY),
        transports={"rest": FixtureTransport(payload)},
        execution_id_factory=lambda: InternalExecutionId("exec:fixed"),
    )
    result = executor.execute(
        "lasair", "ztf", "object", {"objectId": "ZTF25aazqavg"},
        headers={"Authorization": "Token secret-value"},
    )

    assert result.payload is payload
    assert result.internal_execution_id == InternalExecutionId("exec:fixed")
    assert result.execution_provenance.internal_execution_id == InternalExecutionId("exec:fixed")
    assert result.execution_provenance.broker == "lasair"
    assert result.execution_provenance.origin == "ztf"
    assert result.execution_provenance.endpoint == "object"
    assert result.execution_provenance.status == "success"
    assert result.execution_provenance.transport == "fixture"
    assert result.execution_provenance.method == "POST"
    assert result.execution_provenance.url == "https://lasair-ztf.lsst.ac.uk/api/object/"
    assert result.execution_provenance.params == {"objectId": "ZTF25aazqavg", "lasair_added": True}
    assert result.execution_provenance.response_status_code == 200
    assert result.execution_provenance.response_content_type == "application/json"
    assert result.execution_provenance.raw_size_bytes == 42
    assert result.execution_provenance.sanitized_headers["Authorization"] == "<redacted>"
    assert "secret-value" not in repr(result.execution_provenance)
    assert "secret-value" not in repr(result)


class CapturingTransport:
    name = "capture"

    def __init__(self):
        self.calls = []

    def execute(self, spec, params, headers=None):
        self.calls.append((spec, params, headers))
        return TransportResult(payload={}, sanitized_headers=headers or {})


@pytest.mark.parametrize(
    ("origin", "variable"),
    (("ztf", "LASAIR_ZTF_TOKEN"), ("lsst", "LASAIR_LSST_TOKEN")),
)
def test_executor_resolves_lasair_raw_token_from_origin_environment(
    monkeypatch, origin, variable
):
    monkeypatch.delenv("LASAIR_ZTF_TOKEN", raising=False)
    monkeypatch.delenv("LASAIR_LSST_TOKEN", raising=False)
    monkeypatch.setenv(variable, "raw-secret")
    transport = CapturingTransport()
    executor = RegistryEndpointExecutor(
        EndpointRegistry(REGISTRY), transports={"rest": transport}
    )

    result = executor.execute("lasair", origin, "object", {"objectId": "ID1"})

    assert transport.calls[0][2] == {"Authorization": "Token raw-secret"}
    assert result.execution_provenance.sanitized_headers == {
        "Authorization": "<redacted>"
    }
    assert "raw-secret" not in repr(result)


def test_explicit_header_overrides_environment(monkeypatch):
    monkeypatch.setenv("LASAIR_ZTF_TOKEN", "environment-secret")
    transport = CapturingTransport()
    executor = RegistryEndpointExecutor(
        EndpointRegistry(REGISTRY), transports={"rest": transport}
    )

    executor.execute(
        "lasair", "ztf", "object", {"objectId": "ID1"},
        headers={"Authorization": "Token explicit-secret"},
    )

    assert transport.calls[0][2] == {"Authorization": "Token explicit-secret"}


def test_missing_required_credential_fails_before_transport(monkeypatch):
    monkeypatch.delenv("LASAIR_ZTF_TOKEN", raising=False)
    transport = CapturingTransport()
    executor = RegistryEndpointExecutor(
        EndpointRegistry(REGISTRY), transports={"rest": transport}
    )

    with pytest.raises(MissingEndpointCredentialError, match="LASAIR_ZTF_TOKEN") as error:
        executor.execute("lasair", "ztf", "object", {"objectId": "ID1"})

    assert transport.calls == []
    assert "Token " not in str(error.value)


def test_public_endpoint_does_not_resolve_headers():
    transport = CapturingTransport()
    executor = RegistryEndpointExecutor(
        EndpointRegistry(REGISTRY), transports={"rest": transport}
    )

    executor.execute("fink", "ztf", "objects", {"objectId": "ZTF1"})

    assert transport.calls[0][2] is None


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_alerce_equatorial_cone_is_shifted_and_refuses_outside_rows(origin):
    from alertissimo.data_layer.execution.executor import EndpointPaginationError

    class ConeTransport:
        outside = False

        def execute(self, spec, params):
            assert params["ra"] == 1e-6
            assert params["dec"] == 1e-6
            assert params["radius"] == 2
            rows = [{"oid": "near", "meanra": 0.0, "meandec": 0.0}]
            if self.outside:
                rows.append({"oid": "far", "meanra": 180.0, "meandec": 60.0})
            return TransportResult({"items": rows} if origin == "ztf" else rows)

    transport = ConeTransport()
    executor = RegistryEndpointExecutor(transports={"python_client": transport})
    params = {"ra": -0.0, "dec": 0.0, "radius": 2, "page": 1}
    result = executor.execute("alerce", origin, "query_objects", params)
    assert result.execution_provenance.params["dec"] == 1e-6
    assert params["dec"] == 0.0

    transport.outside = True
    with pytest.raises(EndpointPaginationError, match="cone response contains an object outside the requested radius"):
        executor.execute("alerce", origin, "query_objects", params)
