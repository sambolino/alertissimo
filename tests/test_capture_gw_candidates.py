"""Offline tests for scripts/evidence/capture_gw_candidates.py with a fake ALeRCE.

The event is S250206dm from the GraceDB capture of #515, whose maps the script reads
through that capture's manifest; GraceDB calls made by the example programs are served
from it as in test_gcn_lvk_events.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from test_gcn_lvk_events import gracedb_replay  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "evidence" / "capture_gw_candidates.py"
spec = importlib.util.spec_from_file_location("capture_gw_candidates", SCRIPT)
capture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture)

GRACEDB = ROOT / "tests" / "fixtures" / "gcn" / "lvk"
PIN, LATEST = "Bilby.multiorder.fits,1", "Bilby.offline1.multiorder.fits,0"
T0 = 60712.892713414  # S250206dm, from the captured t_0
# Positions and first detections. ZTF25aaff* are the GCN 39228 candidates. I* lie inside both 95%
# regions, P1 inside the pinned map's region only, P0 and O* outside both (O1 nearest the boundary,
# then O2, then O3 far away), B* inside both near I1. E0 was first detected before the merger.
OBJECTS = {
    "ZTF25aaffzpx": (34.86083333, 47.54716667, 60714.159),
    "ZTF25aaffyzc": (7.504875, 37.16835, 60714.138),
    "ZTF25I1": (7.9, 37.5, T0 + 0.3),
    "ZTF25I2": (8.2, 37.0, T0 + 0.9),
    "ZTF25P0": (34.9, 47.5, T0 + 0.2),
    "ZTF25P1": (34.5, 47.8, T0 + 0.7),
    "ZTF25O1": (55.0, 57.0, T0 + 0.5),
    "ZTF25O2": (17.0, 47.0, T0 + 0.6),
    "ZTF25O3": (200.0, -30.0, T0 + 0.2),
    "ZTF25E0": (7.6, 37.3, T0 - 0.2),
    "ZTF24B0": (7.2, 36.8, T0 - 5),
    "ZTF24B1": (7.9, 37.5, T0 - 10),
    "ZTF24B2": (8.2, 37.0, T0 - 30),
}
NDET = {"ZTF25O1": 1, "ZTF24B0": 500}
LISTING = ("ZTF25E0", "ZTF25O3", "ZTF25P0", "ZTF25I1", "ZTF25O1", "ZTF25O2", "ZTF25P1", "ZTF25I2")


class ObjectNotFoundError(Exception):
    pass


class FakeAlerce:
    """zone=True leaves P* and O* out of the listing and answers each zone cone with one object at its
    centre; ignore=True answers zone cones with the whole listing, as ALeRCE does when it drops the cone."""

    def __init__(self, *, before=True, published=False, zone=False, ignore=False):
        self.before, self.published, self.zone, self.ignore = before, published, zone, ignore
        self.objects = dict(OBJECTS)

    def _row(self, oid):
        ra, dec, first = self.objects[oid]
        last = T0 + 100 if oid.startswith("ZTF24") else first + 1
        return {"oid": oid, "meanra": ra, "meandec": dec, "firstmjd": first, "lastmjd": last, "ndet": NDET.get(oid, 5)}

    def query_object(self, survey, oid, format):
        if oid.startswith("ZTF25aaff") and not self.published:
            raise ObjectNotFoundError({"Error code": 404})
        return self._row(oid)

    def query_objects(self, **params):
        assert params["survey"] == "ztf" and params["page_size"] <= 200
        if "radius" not in params:
            assert params["firstmjd"] == [pytest.approx(T0), pytest.approx(T0 + 2)]
            assert (params["order_by"], params["order_mode"]) == ("firstmjd", "ASC")
            hidden = ("ZTF25P", "ZTF25O") if self.zone or self.ignore else ()
            return {"items": [self._row(o) for o in LISTING if not o.startswith(hidden)]}
        if params["order_mode"] == "ASC":  # a cone on a zone cell
            assert params["radius"] == 7200 and params["firstmjd"] == [pytest.approx(T0), pytest.approx(T0 + 2)]
            assert params["ra"] != 0 and params["dec"] != 0
            if self.ignore:
                return {"items": [self._row(o) for o in LISTING]}
            oid = f"ZTF25Z{len(self.objects)}"
            self.objects[oid] = (params["ra"], params["dec"], T0 + 0.4)
            return {"items": [self._row(oid)]}
        assert (params["ra"], params["dec"]) == OBJECTS["ZTF25I1"][:2]  # around the "inside" object
        assert params["order_by"] == "firstmjd" and params["firstmjd"][1] == pytest.approx(T0)
        if not self.before:
            return {"items": []}
        return {"items": [self._row("ZTF24B0")] if params["radius"] == 1800
                else [self._row(o) for o in ("ZTF24B2", "ZTF24B1")]}

    def lightcurve(self, oid):
        ra, dec, first = self.objects[oid]
        times = [first] + ([T0 + 1] if oid == "ZTF24B2" else [])  # B2 is detected again after the merger
        detections = [{"oid": oid, "candid": str(i), "mjd": t, "fid": 1, "ra": ra, "dec": dec, "magpsf": 18.5,
                       "sigmapsf": 0.1} for i, t in enumerate(times)]
        # Upper limits before the first detection, as ZTF light curves carry them.
        limits = [{"oid": oid, "mjd": T0 - 1.5, "fid": 1, "diffmaglim": 20.3}] if oid.startswith("ZTF25") else []
        return {"detections": detections, "non_detections": limits}

    def query_lightcurve(self, survey, oid, format):
        assert survey == "ztf"
        return self.lightcurve(oid)


class Inner:
    """The registry executor for GraceDB; ALeRCE endpoints answered by the fake (or a changed copy)."""

    def __init__(self, fake, lightcurve=None):
        from alertissimo.data_layer.execution.executor import RegistryEndpointExecutor

        self.fake, self.registry = fake, RegistryEndpointExecutor()
        self.lightcurve = lightcurve or fake.lightcurve

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        if broker == "gcn":
            return self.registry.execute(broker, origin, endpoint, params, headers)
        from alertissimo.data_layer.execution.models import ExecutionResult
        from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance

        assert (broker, origin) == ("alerce", "ztf")
        oid = params["oid"]
        payload = {"query_object": self.fake._row, "query_lightcurve": self.lightcurve}.get(endpoint, lambda _: [])(oid)
        return ExecutionResult(payload, InternalExecutionProvenance(
            InternalExecutionId(f"{endpoint}:{oid}"), broker, origin, endpoint, params))


def run(tmp_path, fake, inner=None):
    return capture.main(["--event", "S250206dm", "--gracedb", str(GRACEDB), "--out", str(tmp_path / "c14")],
                        alerce_client=fake, inner_executor=inner or Inner(fake))


def test_the_event_reads_its_maps_from_the_gracedb_capture():
    event = capture.Event(GRACEDB, "S250206dm", PIN)
    assert (event.pin, event.latest, event.as_of) == (PIN, LATEST, "2025-02-07T02:47Z")
    assert event.merger_mjd == pytest.approx(T0)
    assert capture.levels(event.maps, 34.86083333, 47.54716667)[PIN] == pytest.approx(.936, abs=.0006)
    with pytest.raises(SystemExit, match="are the same map"):
        capture.Event(GRACEDB, "S250206dm", LATEST)
    with pytest.raises(SystemExit, match="no notice of S250206dm embeds Bilby.multiorder.fits,9"):
        capture.Event(GRACEDB, "S250206dm", "Bilby.multiorder.fits,9")


def test_roles_follow_the_stated_rules_and_runs_match_first_detections(tmp_path, gracedb_replay):  # noqa: F811
    out = run(tmp_path, FakeAlerce())
    summary = json.loads((out / "summary.json").read_text())
    assert summary["maps"] == {"pin": PIN, "latest": LATEST, "as_of": "2025-02-07T02:47Z"}
    assert summary["selection"]["published_candidates"] == {"ZTF25aaffzpx": "not found", "ZTF25aaffyzc": "not found"}
    # E0 precedes the merger; I1 is the earliest inside both; P1 is the only one inside the pinned map only;
    # O1 is nearest the boundary but has one detection, so O2 is taken.
    assert summary["selection"]["chosen"] == {
        "inside": "ZTF25I1", "pin_only": "ZTF25P1", "outside": "ZTF25O2", "before": "ZTF24B2"}
    assert summary["selection"]["inside"]["considered"] == 2
    assert "pin_only_cells" not in summary["selection"]  # the listing held them; no zone search
    # B0 has 500 detections; B1 has no detection after the merger, so B2 is taken.
    tried = summary["selection"]["before_r3600"]["tried"]
    assert [(t["oid"], t["reason"]) for t in tried] == [
        ("ZTF24B1", "no detection within 2 days after the merger"), ("ZTF24B2", None)]
    assert set(summary["objects"]) == {"ZTF25I1", "ZTF25P1", "ZTF25O2", "ZTF24B2"}
    assert summary["objects"]["ZTF25I1"]["first_measurement"]["kind"] == "non-detection"
    assert summary["expected"]["pin"] == {"first_measurement": [], "first_detection": ["ZTF25I1", "ZTF25P1"]}
    assert summary["expected"]["latest"]["first_detection"] == ["ZTF25I1"]
    assert summary["expected"]["as_of"]["first_detection"] == ["ZTF25I1", "ZTF25P1"]
    assert summary["mismatches"] == []
    for choice in capture.CHOICES:
        assert summary["programs"][choice]["pairs"] == summary["expected"][choice]["first_detection"]
    assert "as of 2025-02-07T02:47Z" in summary["programs"]["as_of"]["dsl"]
    assert any("upper limit" in note for note in summary["programs"]["pin"]["notes"])  # D18's note
    manifest = json.loads((out / "manifest.json").read_text())
    files = {call["file"] for call in manifest["calls"]}
    for oid in summary["objects"]:
        assert f"alerce/query_object/{oid}.json" in files
        assert f"alerce/query_lightcurve/{oid}.json" in files
    assert "selection/candidates/ZTF25aaffzpx.body" in files
    assert all((out / name).is_file() for name in files)
    readme = (out / "README.md").read_text()
    assert "| ZTF25P1 | first detected after the merger, inside the pinned map's region only |" in readme
    assert "ZTF25aaffzpx not found in ALeRCE" in readme and "Mismatch" not in readme


def test_published_candidates_join_the_replay_when_alerce_has_them(tmp_path, gracedb_replay):  # noqa: F811
    out = run(tmp_path, FakeAlerce(published=True))
    summary = json.loads((out / "summary.json").read_text())
    assert summary["objects"]["ZTF25aaffzpx"]["role"] == "candidate (GCN 39228)"
    assert summary["programs"]["pin"]["pairs"] == ["ZTF25I1", "ZTF25P1", "ZTF25aaffyzc", "ZTF25aaffzpx"]
    assert summary["programs"]["latest"]["pairs"] == ["ZTF25I1", "ZTF25aaffyzc"]


def test_a_run_that_disagrees_with_the_light_curves_stops_the_capture(tmp_path, gracedb_replay):  # noqa: F811
    fake = FakeAlerce()

    def changed(oid):
        value = fake.lightcurve(oid)
        return {**value, "detections": []} if oid == "ZTF25P1" else value
    with pytest.raises(SystemExit, match=r"pairs not as expected \['pin', 'as_of'\]"):
        run(tmp_path, fake, Inner(fake, changed))
    assert "**Mismatch:** pin, as_of" in (tmp_path / "c14" / "README.md").read_text()


def test_roles_missing_from_the_listing_are_read_on_their_zone_cells(tmp_path, gracedb_replay):  # noqa: F811
    fake = FakeAlerce(zone=True)
    out = run(tmp_path, fake)
    summary = json.loads((out / "summary.json").read_text())
    maps = capture.Event(GRACEDB, "S250206dm", PIN).maps
    for role in ("pin_only", "outside"):
        cells = summary["selection"][f"{role}_cells"]
        assert cells and all(c["dec"] >= -30 for c in cells)
        assert [c["distance_deg"] for c in cells] == sorted(c["distance_deg"] for c in cells)
        oid = summary["selection"]["chosen"][role]
        assert summary["selection"][f"{role}_cell{cells[0]['cell']}"]["chosen"] == oid  # the nearest cell
    first = summary["selection"]["pin_only_cells"][0]
    levels = capture.levels(maps, first["ra"], first["dec"])
    assert levels[PIN] <= .95 < levels[LATEST]
    assert summary["programs"]["pin"]["pairs"] == ["ZTF25I1", summary["selection"]["chosen"]["pin_only"]]
    assert summary["programs"]["latest"]["pairs"] == ["ZTF25I1"]


def test_a_cone_answered_with_objects_beyond_its_radius_is_not_used(tmp_path, gracedb_replay):  # noqa: F811
    out = run(tmp_path, FakeAlerce(ignore=True))
    summary = json.loads((out / "summary.json").read_text())
    assert summary["selection"]["ignored_cones"]
    assert summary["selection"]["chosen"]["pin_only"] is None and summary["selection"]["chosen"]["outside"] is None
    readme = (out / "README.md").read_text()
    assert "No object qualified for: pin_only, outside" in readme
    assert "answered these cone searches with objects beyond their radius" in readme


def test_maps_that_agree_in_ztf_sky_leave_no_pin_only_role(tmp_path, gracedb_replay, monkeypatch):  # noqa: F811
    real = capture.Selection.zone_cells

    def cells(self, region, anchor, limit):
        probe = region({PIN: 0.5, LATEST: 0.99})  # true only for the pinned-only zone
        return [] if probe else real(self, region, anchor, limit)
    monkeypatch.setattr(capture.Selection, "zone_cells", cells)
    out = run(tmp_path, FakeAlerce(zone=True))
    summary = json.loads((out / "summary.json").read_text())
    assert summary["selection"]["chosen"]["pin_only"] is None
    assert summary["selection"]["chosen"]["outside"] is not None
    assert "no object can be inside the pinned map's region only" in (out / "README.md").read_text()


def test_a_missing_role_is_reported_and_the_capture_completes(tmp_path, gracedb_replay):  # noqa: F811
    out = run(tmp_path, FakeAlerce(before=False))
    summary = json.loads((out / "summary.json").read_text())
    assert summary["selection"]["chosen"]["before"] is None
    assert "No object qualified for: before" in (out / "README.md").read_text()


def test_refuses_a_non_empty_destination(tmp_path):
    (tmp_path / "c14").mkdir()
    (tmp_path / "c14" / "x").write_text("x")
    with pytest.raises(SystemExit, match="non-empty"):
        run(tmp_path, FakeAlerce())
