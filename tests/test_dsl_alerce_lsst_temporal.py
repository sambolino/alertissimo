"""ALeRCE/LSST route: TAI requests, unchanged captures, UTC comparison keys.

Controlled dates/identities replace fields on the existing captured row shapes.
No live client, clock sampling, scientific threshold or new classification rule.
"""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from itertools import count
import json
from pathlib import Path

import pytest

from stored_ir_fixtures import v45_snapshot
from pydantic import ValidationError

from alertissimo.api import DSLExecutionResult, execute_dsl, validate_dsl
from alertissimo.data_layer.execution import EndpointRegistry, ExecutionPolicy, ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.dsl import parse_surface_script
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.pipeline import execute_staged_workflow_run
from alertissimo.orchestration.planner import plan_workflow
from alertissimo.orchestration.runtime import WorkflowRun

ROOT = Path(__file__).parent / "fixtures/alerce/lsst"
OBJECT = json.loads((ROOT / "query_objects.json").read_text())[0]
DETECTION = json.loads((ROOT / "query_detections.json").read_text())[0]
PROBABILITIES = json.loads((ROOT / "query_probabilities.json").read_text())
NOW = datetime(2020, 6, 20, tzinfo=timezone.utc)
START, END = 59019., 59020.
SECOND = 1 / 86400
HISTORY = {
    "inside_start": [START + 20 * SECOND],
    "outside_start": [START - 20 * SECOND],
    "inside_end": [END - 20 * SECOND],
    "outside_end": [END + 20 * SECOND],
    "gap": [START - 1, END + 1],
    "forced_only": [START - 1, END + 1],
}


def identities(portfolios):
    return {summary_object_identity(p) for p in portfolios}


class Executor:
    def __init__(self, populations=None, *, ignore_time=False, disorder=False):
        self.populations = populations or {"lsst": HISTORY}
        self.calls, self.sequence = [], count()
        self.ignore_time, self.disorder = ignore_time, disorder
        self.policy = ExecutionPolicy(2, 20, Path("controlled-temporal-policy"), 200, 1000, 1000)
        self.ids = {(origin, name): (str(170587117485817955 + index) if origin == "lsst" else f"ZTF20{index:07d}")
                    for origin, objects in self.populations.items() for index, name in enumerate(objects)}

    def native(self, origin, value):
        return value + (37 * SECOND if origin == "lsst" else 0)

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        assert broker == "alerce"
        params = deepcopy(dict(params or {}))
        self.calls.append((origin, endpoint, params))
        objects = self.populations[origin]
        if endpoint == "query_objects":
            rows = []
            for name, dates in objects.items():
                oid = self.ids[origin, name]
                if "oid" in params and str(params["oid"]) != oid:
                    continue
                first, last = self.native(origin, min(dates)), self.native(origin, max(dates))
                if not self.ignore_time and any(
                    key in params and not (params[key][0] <= value
                        and (len(params[key]) == 1 or value <= params[key][1]))
                    for key, value in (("firstmjd", first), ("lastmjd", last))
                ):
                    continue
                if origin == "lsst":
                    row = dict(OBJECT, oid=int(oid), firstmjd=first, lastmjd=last, n_det=len(dates))
                else:
                    row = {"oid": oid, "meanra": 10., "meandec": 20., "ndet": len(dates),
                           "firstmjd": first, "lastmjd": last, "classifier": params.get("classifier", "lc_classifier"),
                           "class": "SN" if params.get("classifier") == "stamp_classifier" else "SNIa", "probability": .9}
                rows.append(row)
            if "order_by" in params:
                rows.sort(key=lambda row: (-row[params["order_by"]], str(row["oid"])), reverse=False)
            if self.disorder and len(rows) > 1:
                rows[:2] = reversed(rows[:2])
            size, page = params.get("page_size"), params.get("page", 1)
            total = len(rows)
            if size is not None:
                rows = rows[(page - 1) * size:page * size]
            if origin == "lsst":
                # Real object paging can deliver two classifier rows per OID.
                payload = [dict(row) for row in rows for _ in range(2)]
            else:
                payload = {"items": rows, "has_next": bool(size and page * size < total)}
        elif endpoint == "query_lightcurve":
            oid = str(params["oid"])
            name = next(name for name in objects if self.ids[origin, name] == oid)
            dates = objects[name]
            if origin == "lsst":
                detections = [dict(DETECTION, oid=int(oid), measurement_id=int(oid) + index,
                                   mjd=self.native(origin, date)) for index, date in enumerate(dates)]
            else:
                detections = [{"oid": oid, "candid": index + 1, "mjd": date, "fid": 1,
                               "magpsf": 19., "sigmapsf": .1} for index, date in enumerate(dates)]
            payload = {"detections": detections, "non_detections": [], "forced_photometry": []}
            if name == "forced_only" and origin == "lsst":
                payload["forced_photometry"] = [{"oid": int(oid), "mjd": self.native(origin, START + .5),
                                                 "band": 1, "psfFlux": 10., "psfFluxErr": 1.}]
            elif name == "forced_only":
                payload["non_detections"] = [{"oid": oid, "mjd": START + .5, "fid": 1, "diffmaglim": 20.}]
        elif endpoint == "query_probabilities":
            payload = deepcopy(PROBABILITIES) if origin == "lsst" else [
                {"classifier_name": "lc_classifier", "classifier_version": "fixture",
                 "class_name": "SNIa", "ranking": 1, "probability": .9}]
        else:
            raise AssertionError((origin, endpoint, params))
        return ExecutionResult(payload, InternalExecutionProvenance(
            InternalExecutionId(f"scale-route:{next(self.sequence)}"), broker, origin, endpoint, params))


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


@pytest.mark.parametrize("origin", ["lsst", "ztf"])
@pytest.mark.parametrize("mode", ["", "first ", "last "])
@pytest.mark.parametrize("cone", [False, True])
def test_closed_edges_and_history_membership_preserve_native_values(graph, origin, mode, cone):
    executor = Executor({origin: HISTORY})
    source = f"objects from {origin} via alerce\n" + ("inside (10, 20, 5arcsec)\n" if cone else "") + mode + "within 1d"
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation
    result = execute_dsl(source, graph=graph, executor=executor, reference_time=NOW, continue_from=None)
    expected = {(origin, executor.ids[origin, name]) for name in ("inside_start", "inside_end")}
    assert identities(result.portfolios) == expected
    proof = result.run.steps[0].endpoint_plans[0].time_selection
    assert proof.time_scale == ("tai" if origin == "lsst" else "utc")
    searches = [p for _, e, p in executor.calls if e == "query_objects"]
    key = "firstmjd" if mode == "first " else "lastmjd"
    assert searches[0][key][0] == pytest.approx(executor.native(origin, START), abs=1e-11)
    if mode:
        assert searches[0][key][1] == pytest.approx(executor.native(origin, END), abs=1e-11)
        assert all(e != "query_lightcurve" for _, e, _ in executor.calls)
    else:
        for portfolio in result.portfolios:
            name = next(n for n in HISTORY if executor.ids[origin, n] == summary_object_identity(portfolio)[1])
            values = [r.get("time.mjd") for r in portfolio.records if r.semantic_type == f"measurement@{origin}:alerce"]
            assert values == [executor.native(origin, value) for value in HISTORY[name]]
    calls = deepcopy(executor.calls)
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert identities(replay.steps[-1].portfolios) == expected and executor.calls == calls


@pytest.mark.parametrize("mode", ["first ", "last "])
def test_native_windows_recheck_overbroad_responses_before_confirm_and_latest(graph, mode):
    executor = Executor(ignore_time=True)
    source = ('objects from lsst via alerce\n' + mode + 'within 1d\n'
              'fetch classification\nconfirm by 1 via alerce where classification.best.taxon = "supernova"\nlatest 1')
    result = execute_dsl(source, graph=graph, executor=executor, reference_time=NOW, continue_from=None)
    assert identities(result.portfolios) == {("lsst", executor.ids["lsst", "inside_end"])}
    assert result.run.steps[0].latest_walk.status == "completed"
    assert {str(p["oid"]) for _, e, p in executor.calls if e == "query_probabilities"} == {executor.ids["lsst", "inside_end"]}


@pytest.mark.parametrize("walk", [True, False])
def test_global_latest_compares_ztf_utc_with_lsst_tai_and_replays_without_calls(graph, walk, monkeypatch):
    from astropy.utils import data
    attempts = []
    def no_network(*args, **kwargs):
        attempts.append((args, kwargs))
        raise AssertionError("execution and replay must be offline")
    monkeypatch.setattr(data, "download_file", no_network)
    monkeypatch.setattr("astropy.utils.iers.iers.download_file", no_network)
    effective = graph if walk else replace(graph, latest_selection_capabilities=tuple(
        replace(binding, order=None) for binding in graph.latest_selection_capabilities))
    executor = Executor({"ztf": {"newer": [END - 10 * SECOND]}, "lsst": {"older": [END - 20 * SECOND]}})
    # Raw TAI would make the older LSST object look 27 seconds newer than ZTF.
    assert executor.native("lsst", END - 20 * SECOND) > END - 10 * SECOND
    source = "objects from ztf, lsst via alerce\nlatest 1"
    result = execute_dsl(source, graph=effective, executor=executor, continue_from=None)
    assert identities(result.portfolios) == {("ztf", executor.ids["ztf", "newer"])}
    plans = result.run.steps[0].endpoint_plans
    assert {p.origin: p.recency_time_scale for p in plans} == {"ztf": "utc", "lsst": "tai"}
    assert all("recency_time_scale" not in p.model_dump() for p in plans if p.origin == "ztf")
    assert any(p.model_dump().get("recency_time_scale") == "tai" for p in plans)
    calls = deepcopy(executor.calls)
    saved = WorkflowRun.model_validate_json(result.run.model_dump_json())
    assert saved == result.run
    replay = normalize_workflow_execution(result.staged.execution, graph=effective)
    assert identities(replay.steps[-1].portfolios) == identities(result.portfolios)
    child = execute_dsl("filter exists summary.identity.object_id", graph=effective, executor=executor, continue_from=result)
    assert identities(child.portfolios) == identities(result.portfolios) and executor.calls == calls
    assert attempts == []


def test_plain_numeric_mjd_predicates_keep_raw_tai_values(graph):
    executor = Executor()
    threshold = END + 10 * SECOND  # inside_end's TAI value is END + 17s.
    source = f"objects from lsst via alerce\nwhere summary.time.last_mjd >= {threshold}"
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert ("lsst", executor.ids["lsst", "inside_end"]) in identities(result.portfolios)
    assert executor.calls[0][2]["lastmjd"] == [threshold]
    for portfolio in result.portfolios:
        name = next(n for n in HISTORY if executor.ids["lsst", n] == summary_object_identity(portfolio)[1])
        assert all(r.get("time.last_mjd") == executor.native("lsst", max(HISTORY[name]))
                   for r in portfolio.records if r.semantic_type == "summary@lsst:alerce")


def test_version_fourteen_run_loads_and_continues_without_scale_fields(graph):
    source = "objects from ztf via alerce\nlatest 1"
    validation = validate_dsl(source, graph=graph, continue_from=None)
    legacy = WorkflowIR.model_validate(v45_snapshot(validation.compilation.workflow, 14))
    executor = Executor({"ztf": {"one": [END]}})
    staged = execute_staged_workflow_run(plan_workflow(legacy, graph), EndpointRegistry(), executor, graph=graph)
    parent = DSLExecutionResult(source=source, surface=parse_surface_script(source),
        compilation=validation.compilation.model_copy(update={"workflow": legacy}), staged=staged, result=staged.normalized)
    assert "recency_time_scale" not in parent.run.model_dump_json()
    assert WorkflowRun.model_validate_json(parent.run.model_dump_json()) == parent.run
    calls = deepcopy(executor.calls)
    child = execute_dsl("filter exists summary.identity.object_id", graph=graph, executor=executor, continue_from=parent)
    assert child.workflow.dsl_version == 49 and executor.calls == calls


def test_current_run_is_refused_by_version_fourteen_runtime(graph, monkeypatch):
    from alertissimo.orchestration.ir import models
    current = execute_dsl("objects from lsst via alerce\nlatest 1", graph=graph, executor=Executor(), continue_from=None)
    assert current.workflow.dsl_version == 49
    snapshot = current.run.model_dump_json()
    monkeypatch.setattr(models, "CURRENT_DSL_VERSION", 14)
    with pytest.raises(ValidationError, match="newer than supported version 14"):
        WorkflowRun.model_validate_json(snapshot)


def test_tai_walk_stops_early_with_stable_ties_and_replay(graph):
    population = {f"object-{i}": [END-i//2*SECOND] for i in range(100)}
    executor = Executor({"lsst": population})
    result = execute_dsl("objects from lsst via alerce\nlatest 1", graph=graph, executor=executor, continue_from=None)
    expected = {("lsst", min(executor.ids.values()))}
    assert identities(result.portfolios) == expected
    assert len(executor.calls) < 10 and all(endpoint == "query_objects" for _, endpoint, _ in executor.calls)
    receipt = result.run.steps[0].latest_walk
    assert receipt.status == "completed" and receipt.cutoff.mjd == pytest.approx(END, abs=1e-11)
    assert receipt.exhausted_plan_indexes == ()
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert identities(replay.steps[-1].portfolios) == expected


def test_rubin_latest_walk_uses_the_declared_page_size_ceiling(graph):
    executor = Executor({"lsst": {f"object-{i}": [END-i*SECOND] for i in range(205)}})
    executor.policy = replace(executor.policy, default_auto_page_size=1000)
    result = execute_dsl("objects from lsst via alerce\nlatest 1", graph=graph,
                         executor=executor, continue_from=None)
    assert result.run.steps[0].latest_walk.status == "completed"
    assert identities(result.portfolios) == {("lsst", executor.ids["lsst", "object-0"])}
    assert [params["page_size"] for _, _, params in executor.calls] == [200]


def test_out_of_order_tai_pages_fall_back_and_discarded_calls_stay_out_of_replay(graph):
    population = {f"object-{i}": [END-i*SECOND] for i in range(8)}
    executor = Executor({"lsst": population}, disorder=True)
    result = execute_dsl("objects from lsst via alerce\nlatest 1", graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == {("lsst", executor.ids["lsst", "object-0"])}
    receipt = result.run.steps[0].latest_walk
    assert receipt.status == "fell_back" and receipt.discarded_execution_ids
    assert any("recency_order_violation: alerce/lsst/query_objects" in w for w in result.run.steps[0].warnings)
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert identities(replay.steps[-1].portfolios) == identities(result.portfolios)


def test_tai_walk_page_cap_fails_without_truncated_success(graph):
    from alertissimo.data_layer.execution import ExecutionPolicyLimitError
    from alertissimo.orchestration.runtime import WorkflowExecutionError
    executor = Executor({"lsst": {f"object-{i}": [END-i*SECOND] for i in range(8)}})
    executor.policy = replace(executor.policy, max_auto_pages=1)
    with pytest.raises((ExecutionPolicyLimitError, WorkflowExecutionError), match="narrow your search"):
        execute_dsl("objects from lsst via alerce\nlatest 20", graph=graph, executor=executor, continue_from=None)


def test_native_time_proof_cannot_disagree_with_its_request_clock(tmp_path):
    import shutil
    import yaml
    from alertissimo.data_layer.paths import PROVIDERS_ROOT
    from alertissimo.data_layer.runtime.capability_graph import CapabilityGraphError
    root = tmp_path / "providers"
    destination = root / "alerce/lsst"
    shutil.copytree(PROVIDERS_ROOT / "alerce/lsst", destination)
    path = destination / "capabilities.yaml"
    document = yaml.safe_load(path.read_text())
    native = next(r for r in document["recipes"]["semantic_search"] if r.get("time_selection", {}).get("mode") == "first")
    native["time_selection"]["time_scale"] = "utc"
    path.write_text(yaml.safe_dump(document))
    with pytest.raises(CapabilityGraphError, match="request encoder time_scale must agree"):
        build_capability_graph(root)



def test_unused_time_encoder_options_still_validate_their_scale(tmp_path):
    import shutil
    import yaml
    from alertissimo.data_layer.paths import PROVIDERS_ROOT
    from alertissimo.data_layer.runtime.capability_graph import CapabilityGraphError
    root = tmp_path / "providers"
    destination = root / "alerce/lsst"
    shutil.copytree(PROVIDERS_ROOT / "alerce/lsst", destination)
    endpoints = destination / "endpoints.yaml"
    document = yaml.safe_load(endpoints.read_text())
    document["endpoints"]["query_objects"]["params"]["firstmjd"]["binding"]["adapter_options"]["time_scale"] = "tt"
    endpoints.write_text(yaml.safe_dump(document))
    capabilities = destination / "capabilities.yaml"
    document = yaml.safe_load(capabilities.read_text())
    for op in ("semantic_search", "cone_search"):
        document["recipes"][op] = [r for r in document["recipes"][op] if "time_selection" not in r]
    capabilities.write_text(yaml.safe_dump(document))
    with pytest.raises(CapabilityGraphError, match="time_scale must be utc or tai"):
        build_capability_graph(root)
