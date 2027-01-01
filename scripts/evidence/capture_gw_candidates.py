#!/usr/bin/env python3
"""Capture ALeRCE/ZTF data for the end-to-end replay of an LVK sky-map match (C14).

The replay runs the example program of the R14 specification, section 7, on real data
from a public broker: ZTF objects matched against an LVK event's sky map and time.
Read-only; ALeRCE is queried anonymously. It writes to a timestamped directory under
/tmp unless --out is given, and refuses a non-empty one:

    PYTHONPATH=. python scripts/evidence/capture_gw_candidates.py --event S230529ay \
        --gracedb tests/fixtures/gcn/c14/gracedb --out tests/fixtures/gcn/c14/ztf/S230529ay

The event's notices and sky maps are not downloaded here: they are read from a GraceDB
capture made by capture_gracedb.py (its manifest names the map each notice embeds).
Credible levels are computed locally with Alertissimo's own function. Three maps take
part: the pinned map (for S230529ay Bilby.multiorder.fits,0, the first Bilby map), the
latest map (that of the last notice), and the map current at a time just after the
pinned map's last notice, which is the pinned map again.

The event is S230529ay (GW230529), which ZTF observed in routine public-survey
operations from 10 hours after the merger (GCN 33900; arXiv:2405.12403). ZTF's
published candidates are asked for and included only if ALeRCE holds them; on
31 December 2026 neither ZTF23aamnpce (S230529ay) nor the two S250206dm candidates
were in ALeRCE, Fink or Lasair. The objects of the replay are public ZTF objects chosen
by stated rules, so that anyone can repeat the choice:

  inside    First detected within 2 days after the merger, inside the 95% region of
            both the pinned and the latest map. Read from ALeRCE's objects first
            detected after the merger, in order of first detection, up to --pages
            pages of 200; the earliest is taken.
  pin_only  First detected within 2 days after the merger, inside the 95% region of
            the pinned map and outside that of the latest; the earliest is taken.
  outside   First detected within 2 days after the merger, outside the 95% region of
            both maps; the one nearest the pinned map's 95% boundary (the lowest
            credible level above 0.95) is taken.
  before    Inside both regions, first detected before the merger and detected again
            within 2 days after it. Read in cones of growing radius around the
            "inside" object; the one first detected nearest before the merger is taken.

The "pin_only" and "outside" objects are taken from that listing when it holds them. A
large region can leave none there, because the survey observes the region first; they
are then read in cones of 2° on the centres of HEALPix cells (order 4, about 3.7° across)
that lie in their zone and north of declination -30°, nearest the "inside" object first,
up to --zone-cells cells. A cone answer holding objects beyond its radius is recorded
and not used (the ALeRCE client drops a coordinate of exactly 0, so none is sent). A
role no object qualifies for is reported in the README, not treated as an error: a zone
the public survey did not observe within 2 days after the merger has no such object.
Each choice is confirmed on the
object's light curve, at the position of its first detection. Objects need at least two
detections, and the "before" object at most 300, which keeps its light curve small.

Then the example program runs live through Alertissimo for the three ways of choosing
the map, and every ALeRCE call it makes is stored. GraceDB is called live by these runs;
its answers are not stored again, and summary.json records the maps the runs saw. A run
whose pairs differ from those expected when "first" is the first detection (decision
D18), a run that fails, or a capture with no object at all stops with an error after the
evidence is written.

Output:
    selection/<label>.json            the searches and light curves read for the rules
    alerce/<endpoint>/<oid>.json      every ALeRCE answer the example programs received
    manifest.json                     every call: label, client method or endpoint,
                                      parameters, status, file, SHA-256 and size
    summary.json                      the event, the maps, the chosen objects, their first
                                      measurement and first detection, their credible
                                      levels, and each program's pairs next to the pairs
                                      expected when "first" means the first measurement
                                      of any kind and when it means the first detection
    README.md                         the same, readable
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[2]
sys.path.insert(0, str(SCRIPT.parent))
sys.path.insert(0, str(ROOT))
from capture_lsst_class_search import Recorder, _rows  # noqa: E402
from client_capture import git_value, jsonable, package_version, prepare_output  # noqa: E402

# Published candidates (position from the circular) and the map to pin, per event.
EVENTS = {
    "S230529ay": {"circular": "GCN 33900", "pin": "Bilby.multiorder.fits,0",
                  "candidates": {"ZTF23aamnpce": (235.9839, 15.2248)}},
    "S250206dm": {"circular": "GCN 39228", "pin": "Bilby.multiorder.fits,1",
                  "candidates": {"ZTF25aaffzpx": (34.86083333, 47.54716667), "ZTF25aaffyzc": (7.504875, 37.16835)}},
}
ROLES = {
    "inside": "first detected after the merger, inside both regions",
    "pin_only": "first detected after the merger, inside the pinned map's region only",
    "outside": "control: first detected after the merger, outside both regions",
    "before": "control: inside both regions, first detected before the merger",
}
LEVEL = 0.95
WINDOW = 2.0  # days after the merger
PAGE = 200
CHOICES = ("pin", "latest", "as_of")
ZONE_ORDER = 4  # HEALPix cells of about 3.7°
ZONE_RADIUS = 7200  # arcsec, the cone on each zone cell
ZTF_MIN_DEC = -30.0


def _numbers(*values: Any) -> bool:
    return all(isinstance(v, (int, float)) for v in values)


def _separation(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance in degrees."""
    import math

    ra1, dec1, ra2, dec2 = map(math.radians, (*a, *b))
    value = math.sin(dec1) * math.sin(dec2) + math.cos(dec1) * math.cos(dec2) * math.cos(ra1 - ra2)
    return math.degrees(math.acos(max(-1.0, min(1.0, value))))


class Event:
    """The event as stored by a GraceDB capture: merger time and the maps of its notices."""

    def __init__(self, gracedb: Path, name: str, pin: str):
        from astropy.time import Time

        manifest = json.loads((gracedb / "manifest.json").read_text())
        entry = next((e for e in manifest["events"] if e["superevent_id"] == name), None)
        if entry is None:
            raise SystemExit(f"ERROR: {name} is not in the GraceDB capture {gracedb}")
        t_0 = json.loads((gracedb / name / "superevent.json").read_text())["t_0"]
        self.name, self.merger_mjd = name, float(Time(t_0, format="gps").utc.mjd)
        carried = [n for n in entry["notices"] if n.get("skymap") and n.get("embedded_is_named_skymap")]
        if not carried:
            raise SystemExit(f"ERROR: no notice of {name} embeds a named sky map")
        maps, sha = {}, {}
        for notice in carried:
            if notice["skymap"] not in maps:
                document = json.loads(gzip.decompress((gracedb / notice["file"]).read_bytes()))
                maps[notice["skymap"]] = document["event"]["skymap"]
                sha[notice["skymap"]] = hashlib.sha256(maps[notice["skymap"]].encode()).hexdigest()
        self.pin, self.latest = pin, carried[-1]["skymap"]
        if pin not in maps:
            raise SystemExit(f"ERROR: no notice of {name} embeds {pin}; maps: {sorted(maps)}")
        if sha[pin] == sha[self.latest]:
            raise SystemExit(f"ERROR: {pin} and the latest map {self.latest} are the same map")
        self.maps = {pin: maps[pin], self.latest: maps[self.latest]}
        # As of the next whole minute after the last notice carrying the pinned map.
        last_pin = max(n["time_created"] for n in carried if n["skymap"] == pin)
        after = [n["time_created"] for n in carried if n["time_created"] > last_pin and n["skymap"] != pin]
        moment = datetime.strptime(last_pin, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        moment = (moment + timedelta(minutes=1)).replace(second=0)
        if after and moment.strftime("%Y-%m-%dT%H:%M:%SZ") >= min(after):
            raise SystemExit(f"ERROR: no whole minute separates {pin} from the next map of {name}")
        self.as_of = moment.strftime("%Y-%m-%dT%H:%MZ")
        self.map_of = {"pin": pin, "latest": self.latest, "as_of": pin}

    def program(self, objects: list[str], choice: str) -> str:
        how = {"pin": f' "{self.pin}"', "latest": "", "as_of": f" as of {self.as_of}"}[choice]
        return (f"objects {', '.join(objects)} from ztf via alerce as optical\n"
                f"event {self.name} from lvk via gcn as merger\n"
                "match merger, first optical.measurement as a\n"
                f"  where a inside merger.skymap{how} at 95%\n"
                "    and a within 2d after merger")


def levels(maps: dict[str, str], ra: Any, dec: Any) -> dict[str, float | None]:
    from alertissimo.data_layer.transforms.skymap import credible_level

    if not isinstance(ra, (int, float)) or not isinstance(dec, (int, float)):
        return {name: None for name in maps}
    return {name: credible_level(encoded, float(ra), float(dec)) for name, encoded in maps.items()}


def points(lightcurve: Any) -> tuple[list[dict], list[dict]]:
    """Detections and non-detections of an ALeRCE/ZTF light curve, each sorted by time."""
    value = lightcurve if isinstance(lightcurve, dict) else {}
    def timed(rows):
        return sorted((r for r in _rows(rows) if isinstance(r.get("mjd"), (int, float))), key=lambda r: r["mjd"])
    return timed(value.get("detections")), timed(value.get("non_detections"))


def describe(lightcurve: Any, maps: dict[str, str], t0: float) -> dict[str, Any]:
    """First measurement of any kind, first detection, and the levels at that detection."""
    detections, limits = points(lightcurve)
    first = min(detections[:1] + limits[:1], key=lambda r: r["mjd"], default=None)
    detection = detections[0] if detections else None
    return {
        "first_measurement": None if first is None else {
            "mjd": first["mjd"], "kind": "detection" if first is detection else "non-detection"},
        "first_detection": None if detection is None else {
            "mjd": detection["mjd"], "ra": detection.get("ra"), "dec": detection.get("dec")},
        "detected_within_window": any(t0 < r["mjd"] <= t0 + WINDOW for r in detections),
        "levels": levels(maps, (detection or {}).get("ra"), (detection or {}).get("dec")),
        "detections": len(detections), "non_detections": len(limits),
    }


def _inside(level: float | None) -> bool:
    return level is not None and level <= LEVEL


def _outside(level: float | None) -> bool:
    return level is not None and level > LEVEL


class Selection:
    def __init__(self, rec: Recorder, client: Any, event: Event, pages: int, tries: int):
        self.rec, self.client, self.event, self.pages, self.tries = rec, client, event, pages, tries
        self.maps, self.t0 = event.maps, event.merger_mjd
        self.log: dict[str, Any] = {}
        self.lightcurves: dict[str, Any] = {}

    def search(self, label: str, **params: Any) -> list[dict]:
        cone = "radius" in params
        if cone:  # the ALeRCE client drops a coordinate of exactly 0 and then searches the whole sky
            params = {**params, **{k: params[k] if abs(params[k]) > 1e-9 else 1e-6 for k in ("ra", "dec")}}
        rows = []
        for page in range(1, self.pages + 1):
            query = {"survey": "ztf", "format": "json", "page": page, "page_size": PAGE, **params}
            got = _rows(self.rec.client(f"selection/{label}_p{page}", self.client.query_objects, "query_objects", query))
            if cone and any(_separation((params["ra"], params["dec"]), (r.get("meanra"), r.get("meandec")))
                            > params["radius"] / 3600 + 0.01 for r in got if _numbers(r.get("meanra"), r.get("meandec"))):
                self.log.setdefault("ignored_cones", []).append(label)  # rows beyond the radius: not a cone answer
                return []
            rows += got
            if len(got) < PAGE:
                return rows
        self.log.setdefault("truncated_searches", []).append(label)
        return rows

    def lightcurve(self, oid: str) -> Any:
        if oid not in self.lightcurves:
            self.lightcurves[oid] = self.rec.client(
                f"selection/lightcurves/{oid}", self.client.query_lightcurve, "query_lightcurve",
                {"survey": "ztf", "oid": oid, "format": "json"})
        return self.lightcurves[oid]

    def verify(self, role: str, ranked: list[dict], accept) -> str | None:
        tried = self.log.setdefault(role, {"considered": len(ranked), "tried": []})
        for row in ranked[:self.tries]:
            oid = str(row["oid"])
            facts = describe(self.lightcurve(oid), self.maps, self.t0)
            reason = accept(facts)
            tried["tried"].append({"oid": oid, "accepted": reason is None, "reason": reason, **facts})
            if reason is None:
                tried["chosen"] = oid
                return oid
        return None

    def at_mean(self, row: dict) -> dict[str, float | None]:
        return levels(self.maps, row.get("meanra"), row.get("meandec"))

    def regions(self) -> dict[str, Any]:
        pin, latest = self.event.pin, self.event.latest
        return {
            "inside": lambda found: _inside(found[pin]) and _inside(found[latest]),
            "pin_only": lambda found: _inside(found[pin]) and _outside(found[latest]),
            "outside": lambda found: _outside(found[pin]) and _outside(found[latest]),
        }

    def after_accept(self, region):
        t0 = self.t0

        def accept(facts):
            detection = facts["first_detection"]
            if detection is None or not t0 < detection["mjd"] <= t0 + WINDOW:
                return "first detection is not within 2 days after the merger"
            if not region(facts["levels"]):
                return "first detection is not in the required region"
            return None
        return accept

    def after_rows(self, rows: list[dict], region) -> list[dict]:
        t0 = self.t0
        return [r for r in rows if isinstance(r.get("firstmjd"), (int, float)) and t0 < r["firstmjd"] <= t0 + WINDOW
                and (r.get("ndet") or 0) >= 2 and region(self.at_mean(r))]

    def inside(self) -> str | None:
        """The earliest object first detected after the merger inside both regions, from the listing."""
        t0, region = self.t0, self.regions()["inside"]
        self.listing = self.search("first_detected_after_merger", firstmjd=[t0, t0 + WINDOW], order_by="firstmjd",
                                   order_mode="ASC")
        ranked = sorted(self.after_rows(self.listing, region), key=lambda r: (r["firstmjd"], str(r["oid"])))
        return self.verify("inside", ranked, self.after_accept(region))

    def zone_cells(self, region, anchor: tuple[float, float], limit: int) -> list[dict]:
        """Centres of order-4 HEALPix cells in a region and in ZTF's sky, nearest the anchor first."""
        from astropy.coordinates import ICRS
        from astropy_healpix import HEALPix

        grid = HEALPix(nside=2 ** ZONE_ORDER, order="nested", frame=ICRS())
        lon, lat = grid.healpix_to_lonlat(list(range(grid.npix)))
        cells = []
        for cell, (ra, dec) in enumerate(zip(lon.deg, lat.deg)):
            ra, dec = float(ra), float(dec)
            if dec >= ZTF_MIN_DEC and region(levels(self.maps, ra, dec)):
                cells.append({"cell": cell, "ra": round(ra, 6), "dec": round(dec, 6),
                              "distance_deg": round(_separation(anchor, (ra, dec)), 3)})
        return sorted(cells, key=lambda c: (c["distance_deg"], c["cell"]))[:limit]

    def zone(self, role: str, anchor: tuple[float, float], limit: int) -> str | None:
        """An object of a role from the listing, or else read in cones on the cells of its zone, nearest the anchor first."""
        t0, region = self.t0, self.regions()[role]
        if role == "outside":
            rank = lambda r: (self.at_mean(r)[self.event.pin], str(r["oid"]))  # noqa: E731
        else:
            rank = lambda r: (r["firstmjd"], str(r["oid"]))  # noqa: E731
        chosen = self.verify(role, sorted(self.after_rows(getattr(self, "listing", []), region), key=rank),
                             self.after_accept(region))
        if chosen:
            return chosen
        cells = self.zone_cells(region, anchor, limit)
        self.log[f"{role}_cells"] = cells
        for cell in cells:
            label = f"{role}_cell{cell['cell']}"
            rows = self.search(label, ra=cell["ra"], dec=cell["dec"], radius=ZONE_RADIUS,
                               firstmjd=[t0, t0 + WINDOW], order_by="firstmjd", order_mode="ASC")
            chosen = self.verify(label, sorted(self.after_rows(rows, region), key=rank), self.after_accept(region))
            if chosen:
                return chosen
        return None

    def before(self, anchor: tuple[float, float], radii: list[int]) -> str | None:
        t0, inside = self.t0, self.regions()["inside"]

        def keep(row):
            first, last, ndet = row.get("firstmjd"), row.get("lastmjd"), row.get("ndet") or 0
            return (isinstance(first, (int, float)) and isinstance(last, (int, float))
                    and first < t0 < last and 2 <= ndet <= 300 and inside(self.at_mean(row)))

        def accept(facts):
            detection = facts["first_detection"]
            if detection is None or not detection["mjd"] < t0:
                return "first detection is not before the merger"
            if not facts["detected_within_window"]:
                return "no detection within 2 days after the merger"
            if not inside(facts["levels"]):
                return "first detection is not inside both 95% regions"
            return None
        for radius in radii:
            rows = self.search(f"before_r{radius}", ra=anchor[0], dec=anchor[1], radius=radius,
                               firstmjd=[t0 - 365, t0], lastmjd=[t0, t0 + 3650], order_by="firstmjd",
                               order_mode="DESC")
            ranked = sorted((r for r in rows if keep(r)), key=lambda r: (-r["firstmjd"], str(r["oid"])))
            chosen = self.verify(f"before_r{radius}", ranked, accept)
            if chosen:
                return chosen
        return None

    def published(self, oid: str) -> bool:
        """Whether ALeRCE holds a published candidate; the answer is stored either way."""
        found = self.rec.client(f"selection/candidates/{oid}", self.client.query_object, "query_object",
                                {"survey": "ztf", "oid": oid, "format": "json"})
        self.log.setdefault("published_candidates", {})[oid] = "found" if found else "not found"
        return bool(found)


class RecordingExecutor:
    """Alertissimo's registry executor; every ALeRCE answer is stored for the replay."""

    def __init__(self, rec: Recorder, inner: Any = None):
        if inner is None:
            from alertissimo.data_layer.execution.executor import RegistryEndpointExecutor
            inner = RegistryEndpointExecutor()
        self.rec, self.inner, self.gracedb = rec, inner, []

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        result = self.inner.execute(broker, origin, endpoint, params, headers)
        if broker != "alerce":
            self.gracedb.append({"broker": broker, "origin": origin, "endpoint": endpoint,
                                 "params": jsonable(dict(params or {}))})
            return result
        key = str((params or {}).get("oid") or hashlib.sha256(
            json.dumps(jsonable(dict(params or {})), sort_keys=True).encode()).hexdigest()[:12])
        body = json.dumps(jsonable(result.payload)).encode()
        label = f"alerce/{endpoint}/{key}"
        stored = next((c for c in self.rec.calls if c["label"] == label), None)
        if stored is None:
            self.rec.store(label, {"transport": "registry", "broker": broker, "origin": origin, "endpoint": endpoint,
                                   "params": jsonable(dict(params or {}))}, 200, body)
        elif stored["sha256"] != hashlib.sha256(body).hexdigest():
            stored.setdefault("changed_between_runs", True)
        return result


def optical_ids(result: Any) -> list[str]:
    found = set()
    for pair in result.pairs:
        for member in pair.members:
            for record in member.portfolio.records_of_type("summary@ztf:alerce"):
                if record.get("identity.object_id") is not None:
                    found.add(str(record.get("identity.object_id")))
    return sorted(found)


def expected(event: Event, objects: dict[str, dict], choice: str, reading: str) -> list[str]:
    """Pairs the program should give if "first" means the first measurement or the first detection."""
    t0, keep = event.merger_mjd, []
    for oid, facts in objects.items():
        first = facts["first_measurement"] if reading == "first_measurement" else facts["first_detection"]
        if first is None or (reading == "first_measurement" and first["kind"] != "detection"):
            continue  # a non-detection has no position, so "inside" is unknown
        if t0 < first["mjd"] <= t0 + WINDOW and _inside(facts["levels"].get(event.map_of[choice])):
            keep.append(oid)
    return sorted(keep)


def run_programs(rec: Recorder, event: Event, objects: list[str], inner: Any = None) -> dict[str, Any]:
    from alertissimo.api import execute_dsl, validate_dsl

    runs = {}
    executor = RecordingExecutor(rec, inner)
    for choice in CHOICES:
        source = event.program(objects, choice)
        validation = validate_dsl(source, continue_from=None)
        if not validation.is_runnable:
            runs[choice] = {"dsl": source, "status": "not_runnable",
                            "reason": str(validation.lowering_error or validation.parse_error or validation.semantic)}
            continue
        try:
            result = execute_dsl(source, executor=executor, continue_from=None)
        except Exception as exc:  # noqa: BLE001 - kept as evidence
            runs[choice] = {"dsl": source, "status": "error", "reason": f"{type(exc).__name__}: {exc}"[:2000]}
            continue
        maps = sorted({(r.get("archive_id"), r.get("checksum"), r.get("current"))
                       for p in result.portfolios for r in p.records_of_type("data_product@lvk:gcn")}, key=str)
        notes = sorted({str(w) for step in result.run.steps for w in step.warnings})
        runs[choice] = {"dsl": source, "status": "ok", "pairs": optical_ids(result), "notes": notes,
                        "maps_seen": [{"archive_id": a, "checksum": c, "current": cur} for a, c, cur in maps]}
    runs["gracedb_calls"] = executor.gracedb
    return runs


def _level(value: float | None) -> str:
    return "—" if value is None else f"{value:.3f}"


def readme(summary: dict[str, Any], calls: list[dict]) -> str:
    event, maps = summary["event"], summary["maps"]
    found = summary["selection"].get("published_candidates", {})
    lines = [
        f"# ALeRCE/ZTF capture for the end-to-end replay of {event} (C14)", "",
        f"Captured at **{summary['captured_at']}** with `scripts/evidence/capture_gw_candidates.py` at commit "
        f"`{summary['git_commit']}`, anonymously, through the ALeRCE client {summary['alerce_client_version']}. "
        "The event's notices and sky maps come from the GraceDB capture next to this one and are not stored "
        "again; the script's docstring states the rules that chose the objects.", "",
        f"ZTF's published candidates ({summary['circular']}): "
        + (", ".join(f"{oid} {state} in ALeRCE" for oid, state in found.items()) or "none")
        + ". A candidate found in ALeRCE joins the replay.", "",
        f"The merger time is MJD {summary['merger_mjd']:.6f} (UTC). Credible levels are those of the first "
        f"detection's position, in the pinned map `{maps['pin']}` and in the latest map `{maps['latest']}`; "
        f"the map current as of {maps['as_of']} is the pinned map.", "",
        "| Object | Role | First measurement | First detection | Detections | Limits | Level, pinned | Level, latest |",
        "|---|---|---|---|---:|---:|---:|---:|",
    ]
    for oid, facts in summary["objects"].items():
        first, detection = facts["first_measurement"], facts["first_detection"]
        fm = f"{first['kind']} at MJD {first['mjd']:.3f}" if first else "none"
        fd = f"MJD {detection['mjd']:.3f}" if detection else "none"
        lines.append(f"| {oid} | {facts['role']} | {fm} | {fd} | {facts['detections']} | {facts['non_detections']} | "
                     f"{_level(facts['levels'].get(maps['pin']))} | {_level(facts['levels'].get(maps['latest']))} |")
    lines += ["", "Pairs each program gave, and the pairs expected under each reading of `first optical.measurement` "
              "(D18 chose the first detection):", "",
              "| Map | Pairs | Expected, first measurement of any kind | Expected, first detection |", "|---|---|---|---|"]
    for choice in CHOICES:
        run = summary["programs"].get(choice, {})
        got = ", ".join(run.get("pairs", [])) or ("none" if run.get("status") == "ok" else run.get("status", "?"))
        exp = summary["expected"][choice]
        lines.append(f"| {choice} | {got} | {', '.join(exp['first_measurement']) or 'none'} | "
                     f"{', '.join(exp['first_detection']) or 'none'} |")
    missing = [role for role, oid in summary["selection"]["chosen"].items() if oid is None]
    if missing:
        lines += ["", "No object qualified for: " + ", ".join(missing) + ". The searches and light curves read for "
                  "them are under selection/; an empty cone means ZTF's public data hold no object first detected "
                  "there within 2 days after the merger."]
    if summary["selection"].get("ignored_cones"):
        lines += ["", "ALeRCE answered these cone searches with objects beyond their radius, so their rows were not "
                  "used: " + ", ".join(summary["selection"]["ignored_cones"]) + "."]
    if summary["selection"].get("pin_only_cells") == []:
        lines += ["", "The pinned and the latest map agree at 95% everywhere north of declination -30°, "
                  "so no object can be inside the pinned map's region only."]
    if summary["mismatches"]:
        lines += ["", "**Mismatch:** " + ", ".join(summary["mismatches"])
                  + " gave pairs other than those expected when first is the first detection."]
    notes = summary["programs"].get("pin", {}).get("notes") or []
    if notes:
        lines += ["", "Notes of the pinned run:", ""] + [f"- {note}" for note in notes]
    lines += ["", "The program, with the map pinned:", "", "```dsl", summary["programs"].get("pin", {}).get("dsl", ""),
              "```", "", "## Checksums (raw responses)", "", "```text"]
    lines += [f"{c['sha256']}  {c['bytes']:>9}  {c['status']:>3}  {c['file']}" for c in calls]
    return "\n".join(lines + ["```", ""])


def main(argv: list[str] | None = None, *, alerce_client: Any = None, inner_executor: Any = None) -> Path:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--event", default="S230529ay", choices=sorted(EVENTS))
    parser.add_argument("--gracedb", default="tests/fixtures/gcn/c14/gracedb",
                        help="directory of a GraceDB capture holding the event")
    parser.add_argument("--out", help="empty output directory (default: /tmp/gw-candidates-capture-TIMESTAMP)")
    parser.add_argument("--pages", type=int, default=10, help="pages of 200 objects read per search")
    parser.add_argument("--tries", type=int, default=10, help="light curves read per role before giving up")
    parser.add_argument("--radii", default="1800,3600,7200", help="cone radii in arcsec for the 'before' object")
    parser.add_argument("--zone-cells", type=int, default=8,
                        help="zone cells searched for the 'pin_only' and 'outside' objects")
    args = parser.parse_args(argv)
    setting = EVENTS[args.event]
    event = Event(Path(args.gracedb), args.event, setting["pin"])
    if alerce_client is None:
        try:
            from alerce.core import Alerce
        except ImportError as exc:
            raise SystemExit("ERROR: install the repository-supported alerce client") from exc
        alerce_client = Alerce()
    out, captured_at = prepare_output(args.out, "gw-candidates")
    rec = Recorder(out)
    selection = Selection(rec, alerce_client, event, args.pages, args.tries)

    roles = {oid: f"candidate ({setting['circular']})" for oid in setting["candidates"] if selection.published(oid)}
    chosen = {"inside": selection.inside()}
    if chosen["inside"]:
        detection = describe(selection.lightcurve(chosen["inside"]), event.maps, event.merger_mjd)["first_detection"]
        anchor = (detection["ra"], detection["dec"])
    else:
        anchor = next(iter(setting["candidates"].values()))
    chosen["pin_only"] = selection.zone("pin_only", anchor, args.zone_cells)
    chosen["outside"] = selection.zone("outside", anchor, args.zone_cells)
    chosen["before"] = selection.before(anchor, [int(r) for r in args.radii.split(",")])
    selection.log["chosen"] = chosen
    roles.update({oid: ROLES[role] for role, oid in chosen.items() if oid})
    if not roles:
        raise SystemExit("ERROR: no object qualified for any role; the capture stops")

    objects = {oid: {"role": role, **describe(selection.lightcurve(oid), event.maps, event.merger_mjd)}
               for oid, role in roles.items()}
    runs = run_programs(rec, event, list(roles), inner_executor)
    programs = {k: v for k, v in runs.items() if k != "gracedb_calls"}
    expect = {choice: {reading: expected(event, objects, choice, reading)
                       for reading in ("first_measurement", "first_detection")} for choice in CHOICES}
    summary = {
        "captured_at": captured_at, "git_commit": git_value("rev-parse", "HEAD"),
        "alerce_client_version": package_version("alerce"), "event": event.name, "circular": setting["circular"],
        "merger_mjd": event.merger_mjd, "maps": {"pin": event.pin, "latest": event.latest, "as_of": event.as_of},
        "level": LEVEL, "window_days": WINDOW, "objects": objects, "selection": selection.log,
        "programs": programs, "gracedb_calls": runs["gracedb_calls"], "expected": expect,
        "mismatches": [c for c in CHOICES if programs.get(c, {}).get("status") == "ok"
                       and programs[c]["pairs"] != expect[c]["first_detection"]],
    }
    manifest = {"captured_at": captured_at, "script": SCRIPT.name, "git_commit": summary["git_commit"],
                "alerce_client_version": summary["alerce_client_version"], "calls": rec.calls}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    (out / "capture_date.txt").write_text(captured_at + "\n")
    (out / "README.md").write_text(readme(summary, rec.calls))
    print((out / "README.md").read_text())
    failed = [c for c in CHOICES if programs.get(c, {}).get("status") != "ok"]
    if failed or summary["mismatches"]:
        raise SystemExit(f"ERROR: incomplete capture in {out}: programs not run {failed}, "
                         f"pairs not as expected {summary['mismatches']}")
    print(f"Capture complete: {out}")
    return out


if __name__ == "__main__":
    main()
