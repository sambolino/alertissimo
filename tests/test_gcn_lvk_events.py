"""Offline GraceDB endpoint and named-match replay contracts for DSL v50."""

import gzip
import io
import json
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import gracedb
from alertissimo.data_layer.transforms.skymap import credible_area, credible_level

FIXTURES = Path(__file__).parent / "fixtures/gcn/lvk"
EVENT = "S250206dm"
PIN = "Bilby.multiorder.fits,1"


def captured_notice(identifier, name):
    return json.loads(gzip.decompress((FIXTURES / identifier / "notices" / f"{name}.gz").read_bytes()))


def install_gracedb_replay(monkeypatch, root=FIXTURES):
    calls = []

    def open_capture(request, *, timeout):
        url = urlsplit(request.full_url)
        assert url.netloc == "gracedb.ligo.org"
        calls.append(request.full_url)
        parts = unquote(url.path).strip("/").split("/")
        assert parts[:2] == ["api", "superevents"]
        directory = root / parts[2]
        if len(parts) == 3:
            return io.BytesIO((directory / "superevent.json").read_bytes())
        if len(parts) == 4:
            return io.BytesIO((directory / "files.json").read_bytes())
        name = parts[4].replace(",", "_v")
        if name.endswith((".json_v0", ".json_v1", ".json_v2", ".json_v3")):
            return io.BytesIO(gzip.decompress((directory / "notices" / f"{name}.gz").read_bytes()))
        if ".xml_v" in name:
            return io.BytesIO((directory / "voevents" / name).read_bytes())
        listing = json.loads((directory / "files.json").read_bytes())
        for _, notice_name, xml_name in gracedb.notice_pairs(parts[2], listing):
            if xml_name and gracedb._map_name((directory / "voevents" / xml_name.replace(",", "_v")).read_bytes()) == parts[4]:
                from base64 import b64decode

                notice = json.loads(gzip.decompress((directory / "notices" / (notice_name.replace(",", "_v") + ".gz")).read_bytes()))
                return io.BytesIO(b64decode(notice["event"]["skymap"]))
        raise AssertionError(request.full_url)

    monkeypatch.setattr(gracedb, "urlopen", open_capture)
    return calls


@pytest.fixture
def gracedb_replay(monkeypatch):
    return install_gracedb_replay(monkeypatch)


C14 = FIXTURES.parent / "c14"


def c14_capture(monkeypatch, event):
    from alertissimo.data_layer.execution import EndpointRegistry, ExecutionResult, RegistryEndpointExecutor
    from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance

    directory = C14 / "ztf" / event
    install_gracedb_replay(monkeypatch, C14 / "gracedb" if event == "S230529ay" else FIXTURES)
    registry = EndpointRegistry()
    gracedb_executor = RegistryEndpointExecutor(registry=registry)

    class Replay:
        calls = 0

        def execute(self, broker, origin, endpoint, params=None, headers=None):
            if (broker, origin) == ("gcn", "lvk"):
                return gracedb_executor.execute(broker, origin, endpoint, params, headers)
            assert (broker, origin) == ("alerce", "ztf")
            self.calls += 1
            payload = json.loads((directory / "alerce" / endpoint / f"{params['oid']}.json").read_text())
            return ExecutionResult(payload, InternalExecutionProvenance(
                InternalExecutionId(f"c14:{event}:{self.calls}"), broker, origin, endpoint, params,
            ))

    return json.loads((directory / "summary.json").read_text()), Replay()


@pytest.mark.parametrize("event", ["S230529ay", "S250206dm"])
@pytest.mark.parametrize("selection", ["pin", "latest", "as_of"])
def test_c14_replays_stored_pairs_and_detection_note(monkeypatch, event, selection):
    capture, executor = c14_capture(monkeypatch, event)
    program = capture["programs"][selection]
    result = execute_dsl(program["dsl"], executor=executor, continue_from=None)
    assert [pair.receipt()[1][2] for pair in result.pairs] == program["pairs"]
    assert program["pairs"] == capture["expected"][selection]["first_detection"]
    note, = [note for note in program["notes"] if note.startswith("first counts detections")]
    assert note in result.run.steps[-1].warnings


def test_event_fetch_reuses_the_named_population_with_a_pinned_map(monkeypatch):
    capture, executor = c14_capture(monkeypatch, "S230529ay")
    pinned = capture["programs"]["pin"]
    source = pinned["dsl"].replace("match merger", "fetch data_product\nmatch merger")
    assert source != pinned["dsl"]
    result = execute_dsl(source, executor=executor, continue_from=None)
    assert [pair.receipt()[1][2] for pair in result.pairs] == pinned["pairs"]
    (fetch,) = (receipt for step, receipt in zip(result.workflow.steps, result.run.steps)
                if step.op == "get_data_product")
    (plan,) = fetch.endpoint_plans
    owner = result.run.steps[plan.execution_reuse_from.step_index]
    assert fetch.execution_ids == owner.execution_ids


def test_lookup_yields_four_records_and_records_the_latest_map(gracedb_replay):
    run = execute_dsl(f"event {EVENT} from lvk via gcn", continue_from=None)
    portfolio, = run.portfolios
    records = {row.semantic_type: row for row in portfolio.records}
    assert set(records) == {"summary@lvk:gcn", "measurement@lvk:gcn", "classification@lvk:gcn", "data_product@lvk:gcn"}
    assert records["summary@lvk:gcn"].get("identity.object_id") == EVENT
    measurement = records["measurement@lvk:gcn"]
    assert measurement.get("localization.skymap") == "Bilby.offline1.multiorder.fits,0"
    assert measurement.get("localization.area_90") == pytest.approx(547, abs=.6)
    from astropy.time import Time

    assert measurement.get("time.mjd") == pytest.approx(Time(captured_notice(EVENT, "S250206dm-update.json_v3")["event"]["time"]).mjd, abs=1e-8)
    sky = records["data_product@lvk:gcn"]
    assert sky.get("checksum")
    assert sky.get("current") is True
    assert len(gracedb_replay) == 4
    receipt, = portfolio.executions
    assert [item["endpoint"] for item in receipt.params["gracedb_calls"]] == ["superevent", "files", "file", "file"]


def test_retraction_leaves_empty_result_and_a_note(gracedb_replay):
    result = execute_dsl("event S251017di from lvk via gcn", continue_from=None)
    assert result.portfolios == ()
    assert any("retracted" in warning for warning in result.run.steps[0].warnings)


def test_latest_version_within_same_notice_type(gracedb_replay):
    row, = gracedb.GraceDB().superevent("S251028cu").payload
    assert row["skymap"] == "bayestar.multiorder.fits,1"


@pytest.mark.parametrize(("notice", "area", "first", "second"), [
    ("S250206dm-preliminary.json_v1", 1543, .922, .231),
    ("S250206dm-update.json_v0", 1626, .851, .086),
    ("S250206dm-update.json_v2", 910, .936, .308),
    ("S250206dm-update.json_v3", 547, .976, .686),
])
def test_captured_localization_area_and_candidate_levels(notice, area, first, second):
    encoded = captured_notice(EVENT, notice)["event"]["skymap"]
    assert credible_area(encoded, .9) == pytest.approx(area, abs=.6)
    assert credible_level(encoded, 34.86083333, 47.54716667) == pytest.approx(first, abs=.0006)
    assert credible_level(encoded, 7.504875, 37.16835) == pytest.approx(second, abs=.0006)


def test_event_search_and_monitor_contracts():
    result = validate_dsl(
        "events from lvk via gcn within 30d where measurement.gravitational_wave.significant = true",
        continue_from=None,
    )
    assert result.is_runnable, result.lowering_error
    result = validate_dsl("events from lvk via gcn\nlatest 2", continue_from=None)
    assert result.is_runnable, result.lowering_error
    deferred = validate_dsl("events from lvk via gcn\nmonitor live", continue_from=None)
    assert not deferred.is_runnable
    assert any("GCN Kafka credentials" in issue.message for issue in deferred.semantic.errors)


class StubOptical:
    """Synthetic measurements at the two published sky positions and times."""

    def __init__(self):
        from alertissimo.data_layer.execution.executor import RegistryEndpointExecutor

        self.registry_executor = RegistryEndpointExecutor()
        self.calls = []

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        if broker == "gcn":
            return self.registry_executor.execute(broker, origin, endpoint, params, headers)
        from alertissimo.data_layer.execution.models import ExecutionResult
        from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance

        self.calls.append((endpoint, params))
        assert (broker, origin) == ("alerce", "ztf")
        ids = {
            "ZTF25aaffzpx": (34.86083333, 47.54716667, 60714.159),
            "ZTF25aaffyzc": (7.504875, 37.16835, 60714.138),
        }
        oid = params.get("oid")
        if endpoint == "query_objects":
            payload = {"items": [{"oid": key, "meanra": ra, "meandec": dec, "firstmjd": epoch, "lastmjd": epoch}
                                 for key, (ra, dec, epoch) in ids.items()]}
        elif endpoint == "query_object":
            ra, dec, epoch = ids[oid]
            payload = {"oid": oid, "meanra": ra, "meandec": dec, "firstmjd": epoch, "lastmjd": epoch}
        elif endpoint == "query_lightcurve":
            ra, dec, epoch = ids[oid]
            payload = {
                "detections": [{"oid": oid, "candid": 42, "mjd": epoch, "fid": 1,
                                "ra": ra, "dec": dec, "magpsf": 18.5}],
                "non_detections": [{"oid": oid, "mjd": date, "fid": 1, "diffmaglim": 21.0}
                                   for date in (60712.5, epoch + 0.1)],
            }
        else:
            payload = []
        return ExecutionResult(payload, InternalExecutionProvenance(InternalExecutionId(str(len(self.calls))),
                               broker, origin, endpoint, params))


@pytest.mark.parametrize(("pin", "optical"), [
    ("", {"ZTF25aaffyzc"}),
    (' "Bilby.multiorder.fits,1"', {"ZTF25aaffzpx", "ZTF25aaffyzc"}),
    (" as of 2025-02-07T12:00Z", {"ZTF25aaffzpx", "ZTF25aaffyzc"}),
])
@pytest.mark.parametrize("element", ["first", "last"])
def test_match_pins_replay_the_selected_map(gracedb_replay, pin, optical, element):
    program = (
        "objects ZTF25aaffzpx, ZTF25aaffyzc from ztf via alerce as optical\n"
        f"event {EVENT} from lvk via gcn as merger\n"
        f"match merger, {element} optical.measurement as a\n"
        f"  where a inside merger.skymap{pin} at 95%\n"
        "    and a within 2d after merger"
    )
    result = execute_dsl(program, executor=StubOptical(), continue_from=None)
    assert {pair.members[1].portfolio.records_of_type("summary@ztf:alerce")[0].get("identity.object_id")
            for pair in result.pairs} == optical
    note = f"{element} counts detections as alerce reports them; 4 upper limits skipped"
    assert note in result.run.steps[-1].warnings
    from alertissimo.orchestration.normalization import normalize_workflow_execution

    replay = normalize_workflow_execution(result.staged.execution)
    assert note in replay.run.steps[-1].warnings
    assert tuple(pair.receipt() for pair in replay.steps[-1].pairs) == tuple(pair.receipt() for pair in result.pairs)


@pytest.mark.parametrize("radius_cap", [None, 1000])
def test_event_relative_time_bounds_the_optical_fallback(gracedb_replay, monkeypatch, radius_cap):
    if radius_cap is not None:
        from dataclasses import replace
        from alertissimo.data_layer.execution import EndpointRegistry

        resolve = EndpointRegistry.resolve

        def with_cap(self, broker, origin, endpoint):
            spec = resolve(self, broker, origin, endpoint)
            if (broker, origin, endpoint) == ("alerce", "ztf", "query_objects"):
                return replace(spec, params={**spec.params, "radius": {**spec.params["radius"], "max": radius_cap}})
            return spec

        monkeypatch.setattr(EndpointRegistry, "resolve", with_cap)
    executor = StubOptical()
    result = execute_dsl(
        "objects from ztf via alerce as optical\n"
        f"event {EVENT} from lvk via gcn as merger\n"
        "match merger, first optical.measurement as a where a inside merger.skymap at 95% and a within 2d after merger",
        executor=executor, continue_from=None,
    )
    pair, = result.pairs
    assert pair.receipt()[1] == ("optical", "ztf", "ZTF25aaffyzc")
    search, = [params for endpoint, params in executor.calls if endpoint == "query_objects"]
    assert search["lastmjd"][0] == pytest.approx(60712.892713414)
    computations = result.run.steps[-1].skymap_computations
    expected = {"credible_level"} if radius_cap is None else {"credible_level", "cone_cover"}
    assert {item.operation for item in computations} == expected
    assert {item.map_name for item in computations} == {"Bilby.offline1.multiorder.fits,0"}


def test_search_follows_next_link_and_excludes_retracted_event(gracedb_replay, monkeypatch):
    from urllib.parse import parse_qs

    actual = gracedb.urlopen
    epoch = "2025-10-17T00:00:00Z"
    search_urls = []

    def search_then_replay(request, *, timeout):
        url = urlsplit(request.full_url)
        if url.path == "/api/superevents/":
            search_urls.append(request.full_url)
            args = parse_qs(url.query)
            if args.get("page") == ["2"]:
                detail = json.loads((FIXTURES / "S251028cu" / "superevent.json").read_text())
                page = {"superevents": [detail], "links": {"next": None}}
            else:
                assert "t_0:" in args["query"][0] and "far <" in args["query"][0]
                detail = json.loads((FIXTURES / "S251017di" / "superevent.json").read_text())
                page = {"superevents": [detail], "links": {"next": request.full_url + "&page=2"}}
            return io.BytesIO(json.dumps(page).encode())
        return actual(request, timeout=timeout)

    monkeypatch.setattr(gracedb, "urlopen", search_then_replay)
    result = execute_dsl(
        f"events from lvk via gcn within {epoch}, 2025-10-29T00:00:00Z "
        "where measurement.gravitational_wave.far < 1Hz",
        continue_from=None,
    )
    assert len(search_urls) == 2
    assert [p.records_of_type("summary@lvk:gcn")[0].get("identity.object_id") for p in result.portfolios] == ["S251028cu"]
    assert any("S251017di: retracted" in warning for warning in result.run.steps[0].warnings)


def test_fink_skymap_search_still_checks_captured_map_locally(gracedb_replay):
    from astropy.time import Time
    from alertissimo.data_layer.execution.models import ExecutionResult
    from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance

    rows = [
        {"r:diaObjectId": oid, "r:diaSourceId": int(oid), "r:ra": ra, "r:dec": dec, "r:band": "g",
         "r:midpointMjdTai": float(Time(60714.14, format="mjd", scale="utc").tai.mjd), "r:psfFlux": 1200.0,
         "credible_level": .8}
        for oid, ra, dec in [("313936986529333309", 34.86083333, 47.54716667),
                             ("313936986529333310", 7.504875, 37.16835)]
    ]
    calls = []

    class Optical(StubOptical):
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            if broker == "gcn":
                return super().execute(broker, origin, endpoint, params, headers)
            assert (broker, origin) == ("fink", "lsst")
            calls.append((endpoint, params))
            if endpoint == "skymap":
                assert (params["event_name"], params["credible_level"], params["n_day_before"], params["n_day_after"]) == (
                    EVENT, .95, 0.0, 2.0,
                )
                payload = rows
            elif endpoint == "sources":
                payload = [row for row in rows if row["r:diaObjectId"] in params["diaObjectId"].split(",")]
            else:
                assert endpoint == "fp"
                oid = "313936986529333310"
                payload = [{"r:diaObjectId": oid, "r:diaForcedSourceId": 130,
                            "r:midpointMjdTai": float(Time(60712.5, format="mjd", scale="utc").tai.mjd),
                            "r:band": "g", "r:psfFlux": 1200.0},
                           {"r:diaObjectId": oid, "r:diaForcedSourceId": 131,
                            "r:midpointMjdTai": float(Time(60712.6, format="mjd", scale="utc").tai.mjd)}]
            return ExecutionResult(payload, InternalExecutionProvenance(
                InternalExecutionId(f"fink:{len(calls)}"), broker, origin, endpoint, params,
            ))

    result = execute_dsl(
        "objects from lsst via fink as optical\n"
        f"event {EVENT} from lvk via gcn as merger\n"
        "match merger, first optical.measurement as a where a inside merger.skymap at 95% and a within 2d after merger",
        executor=Optical(), continue_from=None,
    )
    pair, = result.pairs
    assert pair.receipt()[1] == ("optical", "lsst", "313936986529333310")
    assert [endpoint for endpoint, _ in calls] == ["skymap", "sources", "fp"]
    records = pair.members[1].portfolio.records_of_type("measurement@lsst:fink")
    assert any(record.get("forced_photometry.g.psf.flux") == 1200.0 for record in records)
    assert any(str(record.get("identity.source_id")) == "131" for record in records)
    assert not any("upper limit" in warning for warning in result.run.steps[-1].warnings)
    assert any("did not report a map version" in warning for warning in result.run.steps[-1].warnings)


def test_inclusive_mass_tie_break_and_capped_cone_cover():
    from base64 import b64encode
    from astropy.io import fits
    from astropy_healpix import healpix_to_lonlat
    import numpy as np
    from alertissimo.data_layer.transforms.skymap import cone_cover

    hdu = fits.BinTableHDU.from_columns([
        fits.Column(name="UNIQ", format="K", array=np.arange(15, 3, -1)),
        fits.Column(name="PROBDENSITY", format="D", array=np.full(12, 1 / (4 * np.pi))),
    ])
    hdu.header["ORDERING"] = "NUNIQ"
    hdu.header["COORDSYS"] = "C"
    buffer = io.BytesIO()
    hdu.writeto(buffer)
    encoded = b64encode(buffer.getvalue()).decode("ascii")
    ra, dec = healpix_to_lonlat([5, 6], nside=1, order="nested")
    assert credible_level(encoded, ra.degree[0], dec.degree[0]) == pytest.approx(.5)
    assert credible_level(encoded, ra.degree[1], dec.degree[1]) == pytest.approx(7 / 12)
    count, centres = cone_cover(encoded, .09, 18000, 1024)
    assert count == len(centres) != 0


@pytest.mark.parametrize(("notice", "count"), [
    ("S250206dm-preliminary.json_v0", 90),
    ("S250206dm-preliminary.json_v1", 57),
    ("S250206dm-initial.json_v0", 57),
    ("S250206dm-update.json_v0", 65),
    ("S250206dm-update.json_v1", 65),
    ("S250206dm-update.json_v2", 38),
    ("S250206dm-update.json_v3", 23),
])
def test_greedy_cone_counts_on_captured_maps(notice, count):
    from alertissimo.data_layer.transforms.skymap import cone_cover

    encoded = captured_notice(EVENT, notice)["event"]["skymap"]
    measured, centres = cone_cover(encoded, .90, 18000, 50)
    assert measured == count
    assert len(centres) == (count if count <= 50 else 0)
    assert cone_cover(encoded, .90, 1000, 50) == (None, ())



def test_event_json_exports_metadata_without_inline_map(gracedb_replay):
    from alertissimo.data_layer.runtime.serialization import render_export

    result = execute_dsl(f"event {EVENT} from lvk via gcn", continue_from=None)
    document = render_export("json", (result,), result.portfolios)
    exported = json.loads(document)
    sky_map, = [record for record in exported["portfolios"][0]["records"]
                if record["semantic_type"] == "data_product@lvk:gcn"]
    assert sky_map["fields"]["archive_id"] == "Bilby.offline1.multiorder.fits,0"
    assert "payload" not in sky_map["fields"]
    assert "lvk_alerts" in exported["citations"]["references"]
    assert exported["citations"]["groups"]["skymap_producers"] == {}
    assert "astropy2022" in exported["citations"]["references"]


def test_batch_monitor_binds_gracedb_search_window(gracedb_replay, monkeypatch, tmp_path):
    from contextlib import closing
    from datetime import datetime, timezone
    from urllib.parse import parse_qs

    import alertissimo.api as api

    now = datetime(2025, 2, 6, 22, tzinfo=timezone.utc)
    monkeypatch.setattr(api, "_monitor_now", lambda: now)
    source_open = gracedb.urlopen
    windows = []

    def capture_search(request, *, timeout):
        parts = urlsplit(request.full_url)
        if parts.path != "/api/superevents/":
            return source_open(request, timeout=timeout)
        query, = parse_qs(parts.query)["query"]
        windows.append(query)
        detail = json.loads((FIXTURES / EVENT / "superevent.json").read_text())
        return io.BytesIO(json.dumps({"superevents": [detail], "links": {"next": None}}).encode())

    monkeypatch.setattr(gracedb, "urlopen", capture_search)
    availability = tmp_path / "availability.json"
    availability.write_text("{}")
    with closing(api.monitor_dsl("events from lvk via gcn\nmonitor batch every 1h",
                                 state_path=tmp_path / "state.json", availability_path=availability)) as monitor:
        batch = next(monitor)
    assert len(windows) == 1 and "t_0:" in windows[0]
    assert [item.records_of_type("summary@lvk:gcn")[0].get("identity.object_id") for item in batch.portfolios] == [EVENT]



def test_skymap_as_of_requires_a_fixed_timestamp():
    program = (
        "object ZTF25aaffyzc from ztf via alerce as optical\n"
        f"event {EVENT} from lvk via gcn as merger\n"
        'match merger, optical where optical inside merger.skymap as of "now" at 90%'
    )
    result = validate_dsl(program, continue_from=None)
    assert not result.is_runnable
    assert any("requires a fixed timestamp" in issue.message for issue in result.semantic.errors)


@pytest.mark.parametrize("population,endpoint", [
    ("event S230529ay from lvk via gcn", "superevent"),
    ("events from lvk via gcn within 2023-05-20T00:00:00Z, 2023-06-05T00:00:00Z\nlatest 1", "superevents"),
])
def test_event_fetch_reuses_the_population_receipt(monkeypatch, population, endpoint):
    from alertissimo.data_layer.execution import RegistryEndpointExecutor

    root = Path(__file__).parent / "fixtures" / "gcn" / "c14" / "gracedb"
    http_calls = install_gracedb_replay(monkeypatch, root)
    open_capture = gracedb.urlopen

    def with_search(request, *, timeout):
        if urlsplit(request.full_url).path == "/api/superevents/":
            http_calls.append(request.full_url)
            detail = json.loads((root / "S230529ay" / "superevent.json").read_text())
            return io.BytesIO(json.dumps({"superevents": [detail], "links": {"next": None}}).encode())
        return open_capture(request, timeout=timeout)

    monkeypatch.setattr(gracedb, "urlopen", with_search)
    registry_executor = RegistryEndpointExecutor()
    calls = []

    class Executor:
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            calls.append((broker, origin, endpoint))
            return registry_executor.execute(broker, origin, endpoint, params, headers)

    source = (population + "\nfetch summary\nfetch classification\nfetch measurement\nfetch data_product")
    result = execute_dsl(source, executor=Executor(), continue_from=None)
    assert calls == [("gcn", "lvk", endpoint)]
    assert http_calls
    portfolio, = result.portfolios
    assert {record.semantic_type for record in portfolio.records} == {
        f"{noun}@lvk:gcn" for noun in ("summary", "classification", "measurement", "data_product")
    }
    owner = result.run.steps[0]
    for step, receipt, binding in zip(result.workflow.steps, result.run.steps, result.staged.bindings):
        if not step.op.startswith("get_"):
            continue
        plan, = receipt.endpoint_plans
        assert plan.endpoint == endpoint
        assert plan.execution_reuse_from.model_dump() == {"step_index": 0, "plan_index": 0}
        assert receipt.execution_ids == owner.execution_ids
        (placeholder,) = binding.bound_calls
        assert placeholder.endpoint_plan == plan
        assert not placeholder.params
