"""Offline tests for scripts/evidence/capture_lsst_class_search.py with fake brokers."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import ClassVar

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
    """Class search returns 1 and 2; the newest sample holds 1, 3 (a missed SN) and 4 (not SN)."""
    tops: ClassVar[dict[str, str]] = {"1": "SN", "2": "VS", "3": "SN", "4": "AGN"}

    def __init__(self):
        self.calls = []

    def query_objects(self, **params):
        self.calls.append(params)
        if params.get("class_name") == "SN" and params.get("classifier") == HEADLINE:
            return {"items": [{"oid": "1", "lastmjd": 61000.5}, {"oid": "2", "lastmjd": 61000.1}]}
        if params.get("class_name") == "SN":
            return {"items": [{"oid": "1", "lastmjd": 61000.5, "classifier_name": "stamp_classifier_rubin_beta"}]}
        return {"items": [{"oid": "3", "lastmjd": 61000.4}, {"oid": "1", "lastmjd": 61000.5},
                          {"oid": "4", "lastmjd": 61000.3}]}

    def query_probabilities(self, survey, oid, format):
        assert survey == "lsst"
        return _prob(oid, self.tops[oid])


def fake_fetch(seen):
    def fetch(method, url, params, headers):
        seen.append((method, url, dict(params), dict(headers)))
        if url.endswith("/api/v1/tags") and not params:
            return capture.Response(400, b'{"status": "error", "text": "tag is required"}')
        if url.endswith("/api/v1/tags"):
            rows = [{"r:diaObjectId": 10, "r:midpointMjdTai": 61000.9}, {"r:diaObjectId": 11, "r:midpointMjdTai": 61000.8},
                    {"r:diaObjectId": 10, "r:midpointMjdTai": 61000.7}]
            return capture.Response(200, json.dumps(rows).encode())
        if url.endswith("/api/v1/objects"):
            return capture.Response(200, json.dumps([{"r:diaObjectId": params["diaObjectId"],
                                                      "f:main_label_classifier": 11}]).encode())
        if url.endswith("/api/query/") and "maxTai" in params["conditions"]:
            return capture.Response(400, b"1054 (42S22): Unknown column 'objects.maxTai'")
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
    monkeypatch.setenv("LASAIR_TOKEN", TOKEN)
    seen = []
    out = capture.main(["--out", str(tmp_path / "out"), "--pause", "0"], fetch=fake_fetch(seen),
                       alerce_client=FakeAlerce())
    summary = json.loads((out / "summary.json").read_text())
    alerce = summary["alerce"]
    assert alerce["class_search_objects"] == 2 and alerce["class_search_newest_first"] is True
    assert alerce["class_search_headline_top_sn"] == 1
    assert alerce["class_search_headline_top_other"] == {"2": "VS"}
    assert alerce["any_classifier_classifiers"] == ["stamp_classifier_rubin_beta"]
    assert alerce["sample_headline_top_sn"] == 2
    assert alerce["sample_sn_missed_by_class_search"] == ["3"]
    fink = summary["fink"]
    assert fink["tag_most_likely_sn"]["objects"] == 2 and fink["tag_most_likely_sn"]["newest_first"] is True
    assert fink["tag_most_likely_sn"]["headline_labels"] == {"10": 11, "11": 11}
    assert "startdate" in next(p for m, u, p, h in seen if p.get("tag") == "most_likely_sn" and "startdate" in p)
    lasair = summary["lasair"]
    assert lasair["sn_latest"]["ok"] and lasair["sn_latest"]["newest_first"] is True
    assert lasair["sn_latest_maxTai"]["ok"] is False
    assert lasair["sn_latest"]["sherlock_lite"] == {"20": "SN", "21": "SN"}
    manifest = json.loads((out / "manifest.json").read_text())
    labels = {call["label"]: call for call in manifest["calls"]}
    assert labels["fink/tags_list"]["status"] == 400 and labels["lasair/sn_latest_maxTai"]["file"].endswith(".body")
    assert "alerce/probabilities/3" in labels
    for path in out.rglob("*"):
        if path.is_file():
            assert TOKEN not in path.read_text(errors="ignore")


def test_lasair_is_skipped_without_token_and_destination_must_be_empty(tmp_path, monkeypatch):
    monkeypatch.delenv("LASAIR_TOKEN", raising=False)
    out = capture.main(["--out", str(tmp_path / "a"), "--brokers", "lasair"], fetch=fake_fetch([]))
    assert json.loads((out / "summary.json").read_text())["lasair"] == {"skipped": "LASAIR_TOKEN is not set"}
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
