"""Offline tests for scripts/evidence/capture_gracedb.py with a fake GraceDB."""

from __future__ import annotations

import base64
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "evidence" / "capture_gracedb.py"
spec = importlib.util.spec_from_file_location("capture_gracedb", SCRIPT)
capture_gracedb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture_gracedb)

BASE = "https://gracedb.example/api/"
FILES = BASE + "superevents/S1/files/"
BAYESTAR = b"SIMPLE  = T bayestar" + b"\0" * 1000
BILBY = b"SIMPLE  = T bilby" + b"\0" * 1000
BILBY_FILE = b"SIMPLE  = T bilby, different header" + b"\0" * 1000


def _voevent(sequence: int, kind: str, skymap: str | None) -> bytes:
    param = (f'<Group type="GW_SKYMAP" name="x"><Param name="skymap_fits" dataType="string" '
             f'value="{FILES}{skymap}" ucd="meta.ref.url"/></Group>') if skymap else ""
    return f'<voe:VOEvent><What><Param name="Pkt_Ser_Num" value="{sequence}"/>{param}</What></voe:VOEvent>'.encode()


def _notice(alert_type: str, skymap: bytes | None) -> bytes:
    event = {"time": "2025-02-06T21:25:44.000Z", "skymap": base64.b64encode(skymap).decode()} if skymap else None
    return json.dumps({"alert_type": alert_type, "time_created": "2025-02-06T21:26:02Z",
                       "urls": {"gracedb": "https://gracedb.example/superevents/S1/view/"}, "event": event}).encode()


def _fake_server():
    listing_names = [
        "S1-preliminary.json", "S1-preliminary.json,0", "S1-update.json,0", "S1-retraction.json,0",
        "S1-1-Preliminary.xml", "S1-1-Preliminary.xml,0", "S1-2-Update.xml,0", "S1-3-Retraction.xml,0",
        "bayestar.multiorder.fits,0", "Bilby.multiorder.fits,0", "Bilby.multiorder.fits,1", "em_bright.json,0",
    ]
    routes = {
        BASE + "superevents/S1/": json.dumps({"superevent_id": "S1", "t_0": 1422912362.0}).encode(),
        FILES: json.dumps({name: FILES + name for name in listing_names}).encode(),
        FILES + "S1-preliminary.json,0": _notice("PRELIMINARY", BAYESTAR),
        FILES + "S1-update.json,0": _notice("UPDATE", BILBY),
        FILES + "S1-retraction.json,0": _notice("RETRACTION", None),
        FILES + "S1-1-Preliminary.xml,0": _voevent(1, "Preliminary", "bayestar.multiorder.fits,0"),
        FILES + "S1-2-Update.xml,0": _voevent(2, "Update", "Bilby.multiorder.fits,1"),
        FILES + "S1-3-Retraction.xml,0": _voevent(3, "Retraction", None),
        FILES + "bayestar.multiorder.fits,0": BAYESTAR,
        FILES + "Bilby.multiorder.fits,0": b"bilby-v0",
        FILES + "Bilby.multiorder.fits,1": BILBY_FILE,
        BASE + "superevents/?query=S1%2A&count=50": json.dumps(
            {"superevents": [{"superevent_id": "S1"}], "links": {"next": BASE + "superevents/?page=2"}}).encode(),
        BASE + "superevents/?page=2": json.dumps({"superevents": [{"superevent_id": "S1b"}], "links": {}}).encode(),
    }
    seen = []

    def fetch(url):
        seen.append(url)
        if url in routes:
            return capture_gracedb.Response(200, "OK", [("Content-Type", "application/json")], routes[url])
        return capture_gracedb.Response(404, "Not Found", [], b"{}")

    return fetch, seen


def test_listing_parsers():
    listing = {"S1-update.json,0": "", "S1-preliminary.json,1": "", "S1-preliminary.json,0": "",
               "S1-preliminary.json": "", "S1-retraction.json,0": "", "S1-earlywarning.json,0": "",
               "S1-2-Update.xml,0": "", "S1-1-Preliminary.xml,0": "", "S1-1-Preliminary.xml": ""}
    assert [n for n, _, _ in capture_gracedb.notice_files("S1", listing)] == [
        "S1-earlywarning.json,0", "S1-preliminary.json,0", "S1-preliminary.json,1",
        "S1-update.json,0", "S1-retraction.json,0"]
    assert [(s, k) for _, s, k, _ in capture_gracedb.voevent_files("S1", listing)] == [(1, "preliminary"), (2, "update")]
    assert capture_gracedb.voevent_skymap_url(_voevent(2, "Update", "Bilby.multiorder.fits,1")) == \
        FILES + "Bilby.multiorder.fits,1"
    assert capture_gracedb.voevent_skymap_url(_voevent(3, "Retraction", None)) is None


def test_capture_pairs_notices_with_voevents_and_dedupes_embedded_maps(tmp_path):
    fetch, seen = _fake_server()
    out = tmp_path / "capture"
    assert capture_gracedb.main(["S1", "--search", "S1*", "--out", str(out), "--base", BASE], fetch=fetch) == 0
    manifest = json.loads((out / "manifest.json").read_text())
    notices = {n["type"]: n for n in manifest["events"][0]["notices"]}
    assert notices["preliminary"]["voevent"] == "S1-1-Preliminary.xml,0"
    assert notices["preliminary"]["skymap"] == "bayestar.multiorder.fits,0"
    assert notices["preliminary"]["embedded_is_named_skymap"] is True
    assert notices["update"]["skymap"] == "Bilby.multiorder.fits,1"
    assert notices["update"]["embedded_is_named_skymap"] is False
    assert notices["update"]["embedded_skymap_sha256"] == hashlib.sha256(BILBY).hexdigest()
    assert "skymap" not in notices["retraction"] and "embedded_skymap_sha256" not in notices["retraction"]

    maps = {m["name"]: m for m in manifest["events"][0]["skymaps"]}
    assert set(maps) == {"bayestar.multiorder.fits,0", "Bilby.multiorder.fits,1"}  # only maps a VOEvent names
    assert maps["bayestar.multiorder.fits,0"]["file"] is None  # identical to the embedded map: not stored twice
    assert maps["bayestar.multiorder.fits,0"]["identical_to_embedded_in"] == ["S1-preliminary.json,0"]
    stored = (out / maps["Bilby.multiorder.fits,1"]["file"]).read_bytes()
    assert stored == gzip.compress(BILBY_FILE, mtime=0)
    assert FILES + "Bilby.multiorder.fits,0" not in seen and FILES + "S1-preliminary.json" not in seen
    assert gzip.decompress((out / notices["update"]["file"]).read_bytes()) == _notice("UPDATE", BILBY)
    assert manifest["searches"] == [{"query": "S1*", "pages": 2, "superevent_ids": ["S1", "S1b"]}]
    readme = (out / "README.md").read_text()
    assert "| S1 | update,0 | 2025-02-06T21:26:02Z | S1-2-Update.xml,0 | Bilby.multiorder.fits,1 | no |" in readme
    assert "(not stored: " + FILES + "bayestar.multiorder.fits,0)" in readme


def test_all_maps_failures_and_non_empty_destination(tmp_path):
    fetch, seen = _fake_server()
    out = tmp_path / "capture"
    status = capture_gracedb.main(["S1", "S404", "--no-search", "--all-maps", "--out", str(out), "--base", BASE],
                                  fetch=fetch)
    assert FILES + "Bilby.multiorder.fits,0" in seen
    assert status == 1  # S404 answered 404, and the capture says so
    assert [e["status"] for e in json.loads((out / "manifest.json").read_text())["events"]] == [200, 404]
    assert capture_gracedb.main(["S1", "--no-search", "--out", str(out), "--base", BASE], fetch=fetch) == 2
