import json
from pathlib import Path

import pytest

from tools.audit_payload_mapping_coverage import _leaf_paths, audit_payload

FIXTURE_ROOT = Path(__file__).parent / "fixtures"
FIXTURES = FIXTURE_ROOT / "lasair"
# Raw leaf-audit evidence is independent of the reviewed classifier fixture inventory.
CAPTURE_FIXTURES = FIXTURE_ROOT / "payload_coverage"
CAPTURE_ENDPOINTS = {
    ("alerce", "lsst"): ("query_object",),
    ("antares", "lsst"): ("cone_search", "get_by_lsst_dia_object_id"),
    ("antares", "ztf"): ("cone_search", "get_by_ztf_object_id"),
    ("fink", "lsst"): ("sources",),
    ("fink", "ztf"): ("objects",),
    ("lasair", "lsst"): ("object", "sherlock_object"),
    ("lasair", "ztf"): ("objects", "sherlock_objects"),
}
ENDPOINTS = {
    "ztf": ("object", "objects", "lightcurves", "cone", "query", "sherlock_objects", "sherlock_position"),
    "lsst": ("object", "cone", "query", "sherlock_object", "sherlock_position"),
}


@pytest.mark.parametrize(
    ("origin", "endpoint"),
    [(origin, endpoint) for origin, endpoints in ENDPOINTS.items() for endpoint in endpoints],
)
def test_every_registered_lasair_endpoint_fixture_is_fully_accounted(origin, endpoint):
    path = FIXTURES / origin / f"{endpoint}.json"
    report = audit_payload(
        json.loads(path.read_text()), broker="lasair", origin=origin,
        endpoint=endpoint, payload_file=str(path),
    )
    assert "Unaccounted leaves: 0" in report
    assert "Unaccounted leaves:\n  (none)" in report
    assert "Portfolio records:" in report


@pytest.mark.parametrize(
    ("broker", "origin", "endpoint"),
    [(broker, origin, endpoint)
     for (broker, origin), endpoints in CAPTURE_ENDPOINTS.items() for endpoint in endpoints],
)
def test_trimmed_december_capture_is_fully_accounted(broker, origin, endpoint):
    path = CAPTURE_FIXTURES / broker / origin / f"{endpoint}.json"
    capture = json.loads(path.read_text(encoding="utf-8"))
    assert (capture["broker"], capture["origin"], capture["endpoint"]) == (broker, origin, endpoint)
    report = audit_payload(
        capture["payload"], broker=broker, origin=origin, endpoint=endpoint,
        payload_file=str(path), request_params=capture["params"],
    )
    assert "Observed leaves: 0\n" not in report, report
    assert "Unaccounted leaves:\n  (none)" in report, report


def test_alerce_ztf_query_object_fixture_is_fully_accounted():
    path = FIXTURE_ROOT / "alerce" / "ztf" / "query_object.json"
    report = audit_payload(
        json.loads(path.read_text(encoding="utf-8")), broker="alerce", origin="ztf",
        endpoint="query_object", payload_file=str(path),
    )
    assert "Observed leaves: 0\n" not in report, report
    assert "Unaccounted leaves:\n  (none)" in report, report


@pytest.mark.parametrize("tag", ["nan", "+inf", "-inf"])
def test_audit_unwraps_nonfinite_capture_values_without_hiding_unaccounted_leaves(tag):
    payload = json.loads((FIXTURES / "ztf" / "object.json").read_text(encoding="utf-8"))
    candidate = payload["candidates"][0]
    candidate["magpsf"] = {"__capture_float__": tag}
    candidate["new_measure"] = [{"__capture_float__": tag}]
    report = audit_payload(payload, broker="lasair", origin="ztf", endpoint="object")

    assert "Unaccounted leaves:\n  candidates#new_measure.0\n" in report, report
    assert "Unaccounted leaves: 1\n" in report, report
    assert "__capture_float__" not in report
    assert candidate["magpsf"] == {"__capture_float__": tag}


def test_recursive_audit_reports_concrete_unaccounted_candidate_leaf():
    payload = json.loads((FIXTURES / "ztf" / "object.json").read_text())
    payload["candidates"][0]["unexpected_leaf"] = 1
    report = audit_payload(payload, broker="lasair", origin="ztf", endpoint="object")
    assert "candidates#unexpected_leaf" in report
    assert "object#candidates" not in report


def test_scalar_classification_array_leaves_keep_indices():
    assert _leaf_paths({"_value": ["SN", "description"]}) == {
        "_value.0", "_value.1",
    }


def test_query_fixture_scope_is_explicitly_projection_specific():
    # Query columns are caller-selected; this fixture audits only its known projection.
    report = audit_payload(
        json.loads((FIXTURES / "ztf" / "query.json").read_text()),
        broker="lasair", origin="ztf", endpoint="query",
    )
    assert "Unaccounted leaves: 0" in report
