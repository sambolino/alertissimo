"""Lasair/LSST temporal contracts: captured shapes, synthetic dates, offline SQL."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import count
import json
from pathlib import Path
import sqlite3

import pytest

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import (
    EndpointRegistry, ExecutionPolicy, ExecutionResult, RegistryEndpointExecutor, TransportResult,
)
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.orchestration.normalization import (
    TimeSelectionError, normalize_workflow_execution, summary_object_identity,
)
from alertissimo.orchestration.runtime import WorkflowExecutionError, WorkflowRun

CAPTURE = Path(__file__).parent / "fixtures/lasair/lsst/capture_20260813T140948Z"
RAW = json.loads((CAPTURE / "object_raw.json").read_text())
CONTEXT = json.loads((CAPTURE / "object_with_context.json").read_text())
NOW = datetime(2020, 6, 20, tzinfo=timezone.utc)
SECOND = 1 / 86400
HISTORY = {
    "A": [59018., 59019.5, 59021.], "B": [59018., 59022.],
    "C": [59019.2, 59020.], "D": [59018., 59019.8],
    "E": [59020. + 20 * SECOND], "F": [59020. - 20 * SECOND],
    "G": [59019. - 20 * SECOND], "H": [59019. + 20 * SECOND],
}
IDS = {name: str(313761042336317570 + i) for i, name in enumerate(HISTORY)}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    from astropy.utils import data, iers
    def forbidden(*args, **kwargs):
        pytest.fail("temporal execution/replay attempted external I/O")
    monkeypatch.setattr("urllib.request.urlopen", forbidden)
    monkeypatch.setattr(data, "download_file", forbidden)
    monkeypatch.setattr(iers.iers, "download_file", forbidden)
    monkeypatch.setenv("LASAIR_LSST_TOKEN", "fixture-only")


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def identities(portfolios):
    return {summary_object_identity(p) for p in portfolios}


class Transport:
    name = "offline-lsst"

    def __init__(self, population=None, *, failure=None, disorder=False, ignore_sql=False):
        self.population = deepcopy(HISTORY if population is None else population)
        self.calls, self.failure, self.disorder, self.ignore_sql = [], failure, disorder, ignore_sql

    def rows(self):
        return [{"diaObjectId": int(IDS[name]), "ra": 150., "decl": 0., "nDiaSources": len(dates),
                 "firstDiaSourceMjdTai": min(dates) + 37 * SECOND,
                 "lastDiaSourceMjdTai": max(dates) + 37 * SECOND}
                for name, dates in self.population.items()]

    def execute(self, spec, params, headers=None):
        assert (spec.broker, spec.origin, spec.method) == ("lasair", "lsst", "POST")
        assert headers["Authorization"] == "Token fixture-only"
        params = dict(params)
        self.calls.append((spec.endpoint, deepcopy(params)))
        if spec.endpoint == "cone":
            assert params["requestType"] == "all"
            payload = {"objects": [{"object": row["diaObjectId"], "separation": 0.} for row in self.rows()]}
            payload["count"] = len(payload["objects"])
            if self.failure == "missing_cone_branch":
                payload.pop("objects")
        elif spec.endpoint == "query":
            with sqlite3.connect(":memory:") as db:
                db.row_factory = sqlite3.Row
                db.execute("CREATE TABLE objects (diaObjectId INTEGER PRIMARY KEY, ra REAL, decl REAL, "
                           "nDiaSources INTEGER, firstDiaSourceMjdTai REAL, lastDiaSourceMjdTai REAL)")
                db.executemany("INSERT INTO objects VALUES (:diaObjectId,:ra,:decl,:nDiaSources,"
                               ":firstDiaSourceMjdTai,:lastDiaSourceMjdTai)", self.rows())
                conditions = params["conditions"]
                if self.ignore_sql:
                    conditions = "1=1 ORDER BY " + conditions.split(" ORDER BY ")[1]
                query = f"SELECT {params['selected']} FROM {params['tables']} WHERE {conditions}"
                rows = [dict(row) for row in db.execute(query)]
                if self.disorder and "DESC" in conditions:
                    rows.reverse()
                payload = rows[params["offset"]:params["offset"] + params["limit"]]
            if self.failure == "missing_summary":
                payload = payload[:-1]
        else:
            assert spec.endpoint == "object"
            name = next(name for name in self.population if IDS[name] == str(params["objectId"]))
            dates = self.population[name]
            summary = next(row for row in self.rows() if str(row["diaObjectId"]) == IDS[name])
            sources = [dict(RAW["diaSourcesList"][0], diaObjectId=int(IDS[name]),
                            diaSourceId=int(IDS[name]) + i, midpointMjdTai=date + 37 * SECOND)
                       for i, date in enumerate(dates)]
            forced = dict(RAW["diaForcedSourcesList"][0], diaObjectId=int(IDS[name]),
                          midpointMjdTai=59019.5 + 37 * SECOND)
            payload = {"diaObjectId": IDS[name], "diaObject": summary,
                       "diaSourcesList": sources, "diaForcedSourcesList": [forced]}
            if params.get("lasair_added", True):
                payload["lasairData"] = {**summary, "sherlock": {
                    **CONTEXT["lasairData"]["sherlock"], "classification": "SN"}}
            if self.failure == "short_history":
                payload["diaSourcesList"] = sources[:-1]
            elif self.failure == "missing_history":
                payload.pop("diaSourcesList")
            elif self.failure == "duplicate_source":
                payload["diaSourcesList"] = sources + sources[:1]
            elif self.failure == "wrong_identity":
                payload["diaObjectId"] = "999"
            elif self.failure == "captured_history":
                payload = deepcopy(RAW)
                payload["diaObjectId"] = IDS[name]
        return TransportResult(payload, method="POST", status_code=200, content_type="application/json")


class SmallPageRegistry(EndpointRegistry):
    def resolve(self, broker, origin, endpoint):
        spec = super().resolve(broker, origin, endpoint)
        if (broker, origin, endpoint) == ("lasair", "lsst", "query"):
            return replace(spec, params={**spec.params, "limit": {**spec.params["limit"], "default": 2}})
        return spec


def executor(**kwargs):
    transport = Transport(**kwargs)
    registry = SmallPageRegistry()
    result = RegistryEndpointExecutor(registry, transports={"rest": transport}, policy=ExecutionPolicy(
        2, 20, Path("controlled-lsst-policy"), 200, 1000, 1000))
    return transport, registry, result


def program(mode="", *, cone=False, latest=None, tail=""):
    return ("objects from lsst via lasair\n" + ("inside (150, 0, 5arcsec)\n" if cone else "")
            + (mode + " " if mode else "") + "within 1d\n" + tail
            + (f"latest {latest}\n" if latest is not None else ""))


@pytest.mark.parametrize("cone", [False, True])
@pytest.mark.parametrize("mode,names", [("", "ACDFH"), ("first", "CFH"), ("last", "CDFH")])
def test_window_membership_uses_tai_and_keeps_full_material(graph, cone, mode, names):
    transport, registry, engine = executor()
    source = program(mode, cone=cone)
    assert validate_dsl(source, graph=graph, continue_from=None).is_runnable
    result = execute_dsl(source, graph=graph, registry=registry, executor=engine,
                         reference_time=NOW, continue_from=None)
    assert identities(result.portfolios) == {("lsst", IDS[name]) for name in names}
    assert result.run.steps[0].endpoint_plans[0].time_selection.time_scale == "tai"
    if not mode:
        for p in result.portfolios:
            name = next(n for n in HISTORY if IDS[n] == summary_object_identity(p)[1])
            times = {r.get("time.mjd") for r in p.records if r.semantic_type == "measurement@lsst:lasair"
                     and any(k.startswith("photometry.") and k.endswith(".flux") for k in r.fields)}
            assert times == {date + 37 * SECOND for date in HISTORY[name]}
            assert any(r.get("forced_photometry.g.psf.flux") is not None or any(
                k.startswith("forced_photometry.") for k in r.fields) for r in p.records)
        assert all(p["lasair_added"] is False for name, p in transport.calls if name == "object")
    before = deepcopy(transport.calls)
    replay = normalize_workflow_execution(result.staged.execution)
    assert identities(replay.steps[-1].portfolios) == identities(result.portfolios)
    assert transport.calls == before


@pytest.mark.parametrize("cone", [False, True])
@pytest.mark.parametrize("mode,winner", [("", "A"), ("first", "C"), ("last", "C")])
def test_latest_is_after_temporal_membership_and_preserves_the_clock(graph, cone, mode, winner):
    transport, registry, engine = executor()
    result = execute_dsl(program(mode, cone=cone, latest=1), graph=graph, registry=registry,
                         executor=engine, reference_time=NOW, continue_from=None)
    assert identities(result.portfolios) == {("lsst", IDS[winner])}
    assert result.run.steps[0].endpoint_plans[0].recency_time_scale == "tai"
    walked = not cone and bool(mode)
    assert (result.run.steps[0].latest_walk is not None) == walked
    assert WorkflowRun.model_validate_json(result.run.model_dump_json()) == result.run
    before = deepcopy(transport.calls)
    assert identities(normalize_workflow_execution(result.staged.execution).steps[-1].portfolios) == identities(result.portfolios)
    child = execute_dsl("filter summary.detection_count >= 2\n", graph=graph, registry=registry,
                        executor=engine, reference_time=NOW + timedelta(days=2), continue_from=result)
    assert identities(child.portfolios) == identities(result.portfolios)
    assert transport.calls == before


def test_unwindowed_walk_has_stable_ties_across_pages_and_stops_early(graph):
    transport, registry, engine = executor(population={name: [59020. if name in "AB" else 59019.] for name in "ABCD"})
    engine.policy = replace(engine.policy, default_auto_page_size=1)
    source = "objects from lsst via lasair\nwhere summary.detection_count >= 0\nlatest 2"
    result = execute_dsl(source, graph=graph, registry=registry, executor=engine, continue_from=None)
    assert identities(result.portfolios) == {("lsst", IDS[name]) for name in "AB"}
    queries = [p for endpoint, p in transport.calls if endpoint == "query"]
    assert all(p["conditions"].endswith("ORDER BY objects.lastDiaSourceMjdTai DESC, objects.diaObjectId") for p in queries)
    assert len(queries) < 5
    assert result.run.steps[0].latest_walk.cutoff.object_id == IDS["B"]
    assert result.run.steps[0].latest_walk.exhausted_plan_indexes == ()


def test_out_of_order_recency_discards_walk_and_replays_fallback(graph):
    transport, registry, engine = executor(disorder=True)
    result = execute_dsl("objects from lsst via lasair\nwhere summary.detection_count >= 0\nlatest 1", graph=graph, registry=registry,
                         executor=engine, continue_from=None)
    assert identities(result.portfolios) == {("lsst", IDS["B"])}
    receipt = result.run.steps[0].latest_walk
    assert receipt.status == "fell_back" and receipt.discarded_execution_ids
    assert any(w.startswith("recency_order_violation:") for w in result.run.steps[0].warnings)
    assert not set(receipt.discarded_execution_ids) & {
        e.execution_id for e in result.result.steps[0].executions}
    before = deepcopy(transport.calls)
    assert identities(normalize_workflow_execution(result.staged.execution).steps[0].portfolios) == identities(result.portfolios)
    assert transport.calls == before


def test_no_order_claim_evaluates_then_ranks_with_identity_paging(graph):
    graph = replace(graph, latest_selection_capabilities=tuple(
        replace(b, order=None) if (b.broker,b.origin)==("lasair","lsst") else b
        for b in graph.latest_selection_capabilities))
    transport, registry, engine = executor()
    result = execute_dsl("objects from lsst via lasair\nwhere summary.detection_count >= 0\nlatest 1", graph=graph, registry=registry,
                         executor=engine, continue_from=None)
    assert identities(result.portfolios) == {("lsst", IDS["B"])}
    assert result.run.steps[0].latest_walk is None
    assert all(p["conditions"].endswith("ORDER BY objects.diaObjectId") for e,p in transport.calls if e=="query")


@pytest.mark.parametrize("failure", ["short_history", "missing_history", "duplicate_source", "wrong_identity", "captured_history"])
def test_unproven_history_never_becomes_a_negative(graph, failure):
    _, registry, engine = executor(population={"B": HISTORY["B"]}, failure=failure)
    with pytest.raises(TimeSelectionError):
        execute_dsl(program(), graph=graph, registry=registry, executor=engine,
                    reference_time=NOW, continue_from=None)


@pytest.mark.parametrize("failure", ["missing_summary", "missing_cone_branch"])
def test_cone_latest_requires_complete_identity_coverage(graph, failure):
    _, registry, engine = executor(failure=failure)
    with pytest.raises(ValueError):
        execute_dsl("objects from lsst via lasair\ninside (150, 0, 5arcsec)\nlatest 1", graph=graph,
                    registry=registry, executor=engine, continue_from=None)


def test_pagination_limit_fails_before_a_partial_population_is_accepted(graph):
    _, registry, engine = executor()
    engine.policy = replace(engine.policy, max_auto_pages=1)
    with pytest.raises(WorkflowExecutionError, match="execution-policy limit"):
        execute_dsl(program(), graph=graph, registry=registry, executor=engine,
                    reference_time=NOW, continue_from=None)


def test_closed_native_bounds_are_rechecked_when_sql_is_ignored(graph):
    _, registry, engine = executor(ignore_sql=True)
    result = execute_dsl(program("last", latest=1), graph=graph, registry=registry, executor=engine,
                         reference_time=NOW, continue_from=None)
    assert identities(result.portfolios) == {("lsst", IDS["C"])}


def test_plain_numeric_predicates_compare_raw_tai_values(graph):
    _, registry, engine = executor(population={"F": HISTORY["F"]})
    source = 'objects from lsst via lasair\nwhere summary.time.last_mjd > 59020\n'
    result = execute_dsl(source, graph=graph, registry=registry, executor=engine, continue_from=None)
    assert identities(result.portfolios) == {("lsst", IDS["F"])}


@pytest.mark.parametrize("cone", [False, True])
def test_classification_confirm_is_checked_before_latest(graph, cone):
    _, registry, engine = executor()
    source = program(cone=cone, tail='fetch classification via lasair\nconfirm by 1 via lasair where classification.best.taxon = "supernova"\nlatest 1\n')
    result = execute_dsl(source, graph=graph, registry=registry, executor=engine,
                         reference_time=NOW, continue_from=None)
    assert identities(result.portfolios) == {("lsst", IDS["A"])}


@pytest.mark.parametrize("cone", [False, True])
def test_empty_temporal_population_needs_no_history_calls(graph, cone):
    transport, registry, engine = executor(population={})
    result = execute_dsl(program(cone=cone, latest=1), graph=graph, registry=registry, executor=engine,
                         reference_time=NOW, continue_from=None)
    assert result.portfolios == ()
    assert [name for name, _ in transport.calls] == (["cone"] if cone else ["query"])


@pytest.mark.parametrize("walk", [True, False])
def test_mixed_ztf_utc_and_lsst_tai_latest_uses_one_comparison_scale(graph, walk):
    transport, registry, engine = executor(population={"F": HISTORY["F"]})
    sequence = count()
    class MixedExecutor:
        policy = engine.policy
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            if broker == "lasair":
                return engine.execute(broker, origin, endpoint, params, headers)
            assert (broker, origin, endpoint) == ("alerce", "ztf", "query_objects")
            payload = {"items": [{"oid": "ZTF20aaaaaaa", "meanra": 150., "meandec": 0.,
                                   "ndet": 1, "firstmjd": 59019., "lastmjd": 59020. - 10 * SECOND}],
                       "has_next": False}
            return ExecutionResult(payload, InternalExecutionProvenance(
                InternalExecutionId(f"utc-query:{next(sequence)}"), broker, origin, endpoint, params))
    if not walk:
        graph = replace(graph, latest_selection_capabilities=tuple(
            replace(binding, order=None) for binding in graph.latest_selection_capabilities))
    source = ('objects from ztf, lsst via alerce, lasair\n'
              'where summary.detection_count >= 0\nlatest 1')
    # Isolate exactly the two audited clocks; the public source list is a Cartesian
    # product, so use its canonical IR with these two explicit pairs.
    from alertissimo.orchestration.ir import RecencyStep, Source, WorkflowIR
    from alertissimo.dsl import lower_surface, parse_surface_script
    from alertissimo.orchestration.planner import plan_workflow
    from alertissimo.orchestration.pipeline import execute_staged_workflow_run
    population, latest = lower_surface(parse_surface_script(source)).workflow.steps
    assert latest == RecencyStep(count=1)
    population = population.model_copy(update={
        "sources": [Source(broker="alerce", origin="ztf"), Source(broker="lasair", origin="lsst")],
    })
    run = plan_workflow(WorkflowIR(steps=[population, latest]), graph)
    staged = execute_staged_workflow_run(run, graph=graph, registry=registry, executor=MixedExecutor())
    result = normalize_workflow_execution(staged.execution, graph=graph, registry=registry)
    assert identities(staged.normalized.steps[-1].portfolios) == {("ztf", "ZTF20aaaaaaa")}
    assert identities(result.steps[-1].portfolios) == {("ztf", "ZTF20aaaaaaa")}
    population_run = result.run.steps[0]
    assert (population_run.latest_walk is not None) == walk
    assert {p.origin: p.recency_time_scale for p in population_run.endpoint_plans} == {"ztf": "utc", "lsst": "tai"}
