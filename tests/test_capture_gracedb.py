"""Offline tests for scripts/capture_gracedb.py with a fake GraceDB."""

from __future__ import annotations

import base64
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "capture_gracedb.py"
spec = importlib.util.spec_from_file_location("capture_gracedb", SCRIPT)
capture_gracedb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture_gracedb)

BASE = "https://gracedb.example/api/"
FILES = BASE + "superevents/S1/files/"
MAP_V1 = b"SIMPLE  = T" + b"\0" * 400_000


def _fake_server():
    notice_v0 = {"alert_type": "PRELIMINARY", "urls": {"skymap": FILES + "bayestar.multiorder.fits,0"},
                 "event": {"skymap": base64.b64encode(b"embedded").decode()}}
    notice_v1 = {"alert_type": "UPDATE", "urls": {"skymap": FILES + "Bilby.multiorder.fits,1"}, "event": {}}
    retraction = {"alert_type": "RETRACTION", "event": None}
    listing = {
        "S1-preliminary.json": FILES + "S1-preliminary.json",
        "S1-preliminary.json,0": FILES + "S1-preliminary.json,0",
        "S1-update.json,0": FILES + "S1-update.json,0",
        "S1-retraction.json,0": FILES + "S1-retraction.json,0",
        "bayestar.multiorder.fits,0": FILES + "bayestar.multiorder.fits,0",
        "Bilby.multiorder.fits,0": FILES + "Bilby.multiorder.fits,0",
        "Bilby.multiorder.fits,1": FILES + "Bilby.multiorder.fits,1",
        "em_bright.json,0": FILES + "em_bright.json,0",
    }
    pages = {
        BASE + "superevents/?query=S1%2A&count=50": {"superevents": [{"superevent_id": "S1"}],
                                                      "links": {"next": BASE + "superevents/?page=2"}},
        BASE + "superevents/?page=2": {"superevents": [{"superevent_id": "S1b"}], "links": {}},
    }
    routes = {
        BASE + "superevents/S1/": json.dumps({"superevent_id": "S1", "t_0": 1422912362.0}).encode(),
        FILES: json.dumps(listing).encode(),
        FILES + "S1-preliminary.json,0": json.dumps(notice_v0).encode(),
        FILES + "S1-update.json,0": json.dumps(notice_v1).encode(),
        FILES + "S1-retraction.json,0": json.dumps(retraction).encode(),
        FILES + "bayestar.multiorder.fits,0": b"bayestar-v0",
        FILES + "Bilby.multiorder.fits,0": b"bilby-v0",
        FILES + "Bilby.multiorder.fits,1": MAP_V1,
    }
    routes.update({url: json.dumps(body).encode() for url, body in pages.items()})
    seen = []

    def fetch(url):
        seen.append(url)
        if url in routes:
            return capture_gracedb.Response(200, "OK", [("Content-Type", "application/json")], routes[url])
        return capture_gracedb.Response(404, "Not Found", [], b"{}")

    return fetch, seen


def test_notices_are_versioned_and_ordered():
    listing = {"S1-update.json,0": "", "S1-preliminary.json,1": "", "S1-preliminary.json,0": "",
               "S1-preliminary.json": "", "S1-retraction.json,0": "", "S1-initial.json,0": ""}
    names = [name for name, _, _ in capture_gracedb.notice_files("S1", listing)]
    assert names == ["S1-preliminary.json,0", "S1-preliminary.json,1", "S1-initial.json,0",
                     "S1-update.json,0", "S1-retraction.json,0"]


def test_capture_writes_notices_named_maps_and_manifest(tmp_path):
    fetch, seen = _fake_server()
    status = capture_gracedb.main(["S1", "--search", "S1*", "--out", str(tmp_path), "--base", BASE], fetch=fetch)
    assert status == 0
    root = tmp_path / "S1"
    assert json.loads((root / "superevent.json").read_text())["t_0"] == 1422912362.0
    assert (root / "notices" / "S1-update.json_v0.gz").exists()
    # Only the maps the notices name are fetched by default; Bilby,0 is not.
    assert sorted(p.name for p in (root / "skymaps").glob("*.gz")) == [
        "Bilby.multiorder.fits_v1.gz", "bayestar.multiorder.fits_v0.gz"]
    assert FILES + "Bilby.multiorder.fits,0" not in seen
    assert FILES + "S1-preliminary.json" not in seen  # the unversioned alias is not fetched twice
    stored = (root / "skymaps" / "Bilby.multiorder.fits_v1.gz").read_bytes()
    assert gzip.decompress(stored) == MAP_V1
    assert stored == gzip.compress(MAP_V1, mtime=0)  # deterministic
    assert (root / "skymaps" / "Bilby.multiorder.fits_v1.gz.headers").read_text().startswith("HTTP/1.1 200 OK")

    manifest = json.loads((tmp_path / "manifest.json").read_text())
    event = manifest["events"][0]
    assert [n["type"] for n in event["notices"]] == ["preliminary", "update", "retraction"]
    assert event["notices"][0]["embedded_skymap_sha256"] == hashlib.sha256(b"embedded").hexdigest()
    by_file = {r["file"]: r for r in manifest["requests"]}
    assert by_file["S1/skymaps/Bilby.multiorder.fits_v1.gz"]["sha256"] == hashlib.sha256(MAP_V1).hexdigest()
    assert manifest["searches"] == [{"query": "S1*", "pages": 2, "superevent_ids": ["S1", "S1b"]}]
    readme = (tmp_path / "README.md").read_text()
    assert "| S1 | preliminary,0, update,0, retraction,0 |" in readme


def test_all_maps_and_failures(tmp_path):
    fetch, seen = _fake_server()
    status = capture_gracedb.main(["S1", "S404", "--no-search", "--all-maps", "--out", str(tmp_path),
                                   "--base", BASE], fetch=fetch)
    assert FILES + "Bilby.multiorder.fits,0" in seen
    assert status == 1  # S404 answered 404, and the capture says so
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert [e["status"] for e in manifest["events"]] == [200, 404]
