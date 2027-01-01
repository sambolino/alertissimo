"""Offline tests for scripts/evidence/capture_lsst_class_search.py with fake brokers."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import ClassVar

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "evidence" / "capture_lsst_class_search.py"
spec = importlib.util.spec_from_file_location("capture_lsst_class_search", SCRIPT)
capture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture)

HEADLINE = capture.ALERCE_HEADLINE
TOKEN = "fake-token-not-persisted"


def _prob(oid, top):
    return [{"oid": oid, "classifier_name": HEADLINE, "class_name": top, "ranking": 1, "probability": 0.8},
            {"oid": oid, "classifier_name": "stamp_classifier_rubin_beta", "class_name": "AGN", "ranking": 1,
             "probability": 0.7}]


class FakeAlerce:
    """The class search finds 1 and 2 (2 is not SN in the listing); over the span, 3 is a missed SN."""

    tops: ClassVar[dict[str, str]] = {"1": "SN", "2": "VS", "3": "SN", "4": "bogus"}
    mjd: ClassVar[dict[str, float]] = {"1": 61000.5, "2": 61000.1, "3": 61000.4, "4": 61000.3}

    def __init__(self):
        self.calls = []

    def _row(self, oid):
        return {"oid": oid, "lastmjd": self.mjd[oid], "classifier_name": HEADLINE, "ranking": 1,
                "class_name": self.tops[oid], "probability": 0.6}

    def query_objects(self, **params):
        self.calls.append(params)
        if params.get("page_size", 0) > 200:
            raise ValueError("Input should be less than or equal to 200")
        if params.get("class_name") and not params.get("classifier"):
            raise ValueError("class_name needs a classifier: pass classifier too.")
        if params.get("class_name") == "SN":
            return {"items": [self._row("1"), {**self._row("2"), "class_name": "SN"}]}
        assert params["lastmjd"] == [61000.1, 61000.5]
        return {"items": [self._row(o) for o in ("1", "3", "4", "2")]}

    def query_probabilities(self, survey, oid, format):
        assert survey == "lsst"
        return _prob(oid, self.tops[oid])


@pytest.fixture(autouse=True)
def _no_repository_env(monkeypatch):
    """A developer's .env must not leak tokens into these offline tests."""
    monkeypatch.setattr(capture, "load_repository_env", lambda: None)


def fake_fetch(seen):
    def fetch(method, url, params, headers):
        seen.append((method, url, dict(params), dict(headers)))
        if url.endswith("/api/v1/tags") and not params:
            return capture.Response(400, b'{"status": "error", "text": "tag is required"}')
        if url.endswith("/api/v1/tags"):
            bad = "stopdate" in params
            rows = [{"r:diaObjectId": 10, "r:midpointMjdTai": 61000.9, "r:isNegative": bad, "r:psfFlux": -5.0 if bad else 5.0,
                     "r:snr": 12.0},
                    {"r:diaObjectId": 11, "r:midpointMjdTai": 61000.8, "r:isNegative": False, "r:psfFlux": 5.0, "r:snr": 11.0},
                    {"r:diaObjectId": 10, "r:midpointMjdTai": 61000.7, "r:isNegative": False, "r:psfFlux": 5.0, "r:snr": 13.0}]
            return capture.Response(200, json.dumps(rows).encode())
        if url.endswith("/api/v1/objects"):
            return capture.Response(200, json.dumps([{"r:diaObjectId": params["diaObjectId"],
                                                      "f:main_label_classifier": 11}]).encode())
        if url.endswith("/api/query/") and "maxTai" in params["conditions"]:
            return capture.Response(400, b"1054 (42S22): Unknown column 'objects.maxTai'")
        if url.endswith("/api/query/") and "lasair-ztf" in url:
            rows = [{"objectId": "ZTF26a", "jdmax": 2461402.6, "classification": "SN"}]
            return capture.Response(200, json.dumps(rows).encode())
        if url.endswith("/api/query/"):
            rows = [{"diaObjectId": 20, "lastDiaSourceMjdTai": 61000.6, "classification": "SN"},
                    {"diaObjectId": 21, "lastDiaSourceMjdTai": 61000.2, "classification": "SN"}]
            return capture.Response(200, json.dumps(rows).encode())
        if url.endswith("/api/sherlock/object/"):
            oid = params["objectId"]
            return capture.Response(200, json.dumps({"classifications": {oid: ["SN", "near a galaxy"]}}).encode())
        raise AssertionError(url)
    return fetch


def test_capture_records_every_call_and_summarizes(tmp_path, monkeypatch):
    monkeypatch.delenv("LASAIR_TOKEN", raising=False)
    monkeypatch.setenv("LASAIR_LSST_TOKEN", TOKEN)
    monkeypatch.setenv("LASAIR_ZTF_TOKEN", TOKEN + "-ztf")
    seen = []
    out = capture.main(["--out", str(tmp_path / "out"), "--pause", "0"], fetch=fake_fetch(seen),
                       alerce_client=FakeAlerce())
    summary = json.loads((out / "summary.json").read_text())
    alerce = summary["alerce"]
    assert alerce["class_search_objects"] == 2 and alerce["class_search_newest_first"] is True
    assert alerce["verified_headline_top"] == {"1": "SN", "2": "VS"}
    assert alerce["any_classifier_objects"] == 0
    assert alerce["span"] == [61000.1, 61000.5] and alerce["span_truncated"] is False
    assert alerce["span_all_objects"] == 4 and alerce["span_headline_sn"] == 2
    assert alerce["span_sn_missed_by_class_search"] == ["3"]
    assert alerce["span_class_search_not_headline_sn"] == ["2"]
    fink = summary["fink"]
    assert fink["tag_most_likely_sn"]["objects"] == 2 and fink["tag_most_likely_sn"]["newest_first"] is True
    assert fink["tag_most_likely_sn"]["headline_labels"] == {"10": 11, "11": 11}
    assert fink["tag_most_likely_sn"]["is_negative"] == 0
    assert fink["tag_most_likely_sn_before_fix"]["is_negative"] == 1
    assert fink["tag_most_likely_sn_before_fix"]["negative_flux"] == 1
    assert fink["tag_most_likely_sn_until_2026-11-15"]["alerts"] == 3
    assert next(p for m, u, p, h in seen if p.get("stopdate") == "2026-11-15 00:00:00")["n"] == 5
    assert "startdate" in next(p for m, u, p, h in seen if p.get("tag") == "most_likely_sn" and "startdate" in p)
    lasair = summary["lasair"]
    assert lasair["sn_latest"]["ok"] and lasair["sn_latest"]["newest_first"] is True
    assert lasair["sn_latest_maxTai"]["ok"] is False
    assert lasair["sn_latest"]["sherlock_lite"] == {"20": "SN", "21": "SN"}
    ztf = summary["lasair_ztf"]
    assert ztf["sn_latest"]["rows"] == 1 and ztf["sn_latest"]["sherlock_lite"] == {"ZTF26a": "SN"}
    assert all(h["Authorization"] == f"Token {TOKEN}-ztf" for m, u, p, h in seen if "lasair-ztf" in u)
    manifest = json.loads((out / "manifest.json").read_text())
    labels = {call["label"]: call for call in manifest["calls"]}
    assert labels["fink/tags_list"]["status"] == 400 and labels["lasair/sn_latest_maxTai"]["file"].endswith(".body")
    assert "alerce/probabilities/2" in labels and "alerce/span_all_p1" in labels
    for path in out.rglob("*"):
        if path.is_file():
            assert TOKEN not in path.read_text(errors="ignore")


def test_lasair_is_skipped_without_token_and_destination_must_be_empty(tmp_path, monkeypatch):
    for name in ("LASAIR_TOKEN", "LASAIR_LSST_TOKEN", "LASAIR_ZTF_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    out = capture.main(["--out", str(tmp_path / "a"), "--brokers", "lasair,lasair_ztf"], fetch=fake_fetch([]))
    summary = json.loads((out / "summary.json").read_text())
    assert summary["lasair"] == {"skipped": "LASAIR_LSST_TOKEN or LASAIR_TOKEN is not set"}
    assert summary["lasair_ztf"] == {"skipped": "LASAIR_ZTF_TOKEN is not set"}
    try:
        capture.main(["--out", str(out), "--brokers", "lasair"], fetch=fake_fetch([]))
    except SystemExit as exc:
        assert "non-empty" in str(exc)
    else:
        raise AssertionError("a non-empty destination must be refused")


def test_client_errors_are_stored_as_evidence(tmp_path):
    class Broken(FakeAlerce):
        def query_objects(self, **params):
            raise ValueError("Invalid parameter: ranking")

    out = capture.main(["--out", str(tmp_path / "b"), "--brokers", "alerce"], alerce_client=Broken())
    manifest = json.loads((out / "manifest.json").read_text())
    first = manifest["calls"][0]
    assert first["status"] == 0 and "Invalid parameter" in first["error"]
    assert (out / first["file"]).read_text().startswith("ValueError")
