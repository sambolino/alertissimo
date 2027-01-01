"""Fixed provider caveats disclose incomplete cones without changing admission."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import shutil

import pytest
import yaml

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import EndpointRegistry, RegistryEndpointExecutor, TransportResult
from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.runtime.capability_graph import CapabilityGraphError, build_capability_graph
from alertissimo.orchestration.binding import bind_workflow_run
from alertissimo.orchestration.incremental import IncrementalExecutionError
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.runtime import WorkflowExecutionError, WorkflowRun, execute_workflow_run

FIXTURES = Path(__file__).parent / "fixtures/fink"


EXPECTED_CAVEATS = {
    'ztf': 'provider_truncation_possible: fink/ztf/conesearch; Fink limits cone-scan alert rows per HEALPix pixel (n=10000 sent) before grouping and spatial filtering, without an overflow flag; the result may be incomplete.',
    'lsst': 'provider_truncation_possible: fink/lsst/conesearch; Fink limits cone scans to 100 rows per HEALPix pixel before grouping and filtering, and live checks found objects known to Fink by ID missing from cone results even below that limit; the result may be incomplete.',
}


def rows(origin, endpoint):
    name = "objects_core" if origin == "ztf" and endpoint == "objects" else endpoint
    return json.loads((FIXTURES / origin / f"{name}.json").read_text())[:1]


def cone(origin):
    row = rows(origin, "conesearch")[0]
    prefix = "i" if origin == "ztf" else "r"
    return f'objects from {origin} via fink\ninside ({row[prefix+":ra"]},{row[prefix+":dec"]},600arcsec)\n'


class Transport:
    def __init__(self, *, empty=False, failure=False):
        self.empty, self.failure, self.calls = empty, failure, []

    def execute(self, spec, params, headers=None):
        self.calls.append((spec.origin, spec.endpoint, dict(params)))
        if self.failure:
            raise RuntimeError("controlled cone failure")
        return TransportResult([] if self.empty else deepcopy(rows(spec.origin, spec.endpoint)))


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def caveats(run):
    return [warning for step in run.steps for warning in step.warnings
            if warning.startswith("provider_truncation_possible:")]


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("empty", [False, True])
@pytest.mark.parametrize("engine", ["staged", "independent"])
def test_cones_keep_fixed_caveat_even_when_empty_and_replay_without_calls(graph, origin, empty, engine):
    transport = Transport(empty=empty)
    runner = RegistryEndpointExecutor(transports={"rest": transport})
    source = cone(origin)
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable
    if engine == "staged":
        result = execute_dsl(source, graph=graph, executor=runner, continue_from=None)
        execution = result.staged.execution
    else:
        plan = validation.plan
        execution = execute_workflow_run(plan, bind_workflow_run(plan, EndpointRegistry()), runner)
    expected = (EXPECTED_CAVEATS[origin],)
    assert EndpointRegistry().resolve("fink", origin, "conesearch").output_warnings == expected
    assert caveats(execution.run) == list(expected)
    assert f"fink/{origin}/conesearch" in expected[0]
    assert "may be incomplete" in expected[0]
    assert transport.calls[0][2]["n"] == (10000 if origin == "ztf" else 100)
    count = len(transport.calls)
    replay = normalize_workflow_execution(execution, graph=graph)
    assert caveats(replay.run) == list(expected)
    assert bool(replay.steps[0].portfolios) is not empty
    assert len(transport.calls) == count
    assert WorkflowRun.model_validate_json(execution.run.model_dump_json()) == execution.run


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_cone_continuation_preserves_caveat_and_never_rediscovers(graph, origin):
    transport = Transport()
    runner = RegistryEndpointExecutor(transports={"rest": transport})
    initial = execute_dsl(cone(origin), graph=graph, executor=runner, continue_from=None)
    snapshot = initial.run.model_dump_json()
    count = len(transport.calls)
    continued = execute_dsl("fetch lightcurve via fink\n", graph=graph, executor=runner, continue_from=initial)
    assert transport.calls[count:]
    assert all(endpoint != "conesearch" for _, endpoint, _ in transport.calls[count:])
    assert caveats(continued.run) == caveats(initial.run)
    assert initial.run.model_dump_json() == snapshot
    assert {summary_object_identity(p) for p in continued.portfolios} == {
        summary_object_identity(p) for p in initial.portfolios}


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_id_bounded_lookup_has_no_cone_caveat(graph, origin):
    row = rows(origin, "objects")[0]
    oid = row["i:objectId" if origin == "ztf" else "r:diaObjectId"]
    transport = Transport()
    result = execute_dsl(f"objects {oid} from {origin} via fink\n", graph=graph,
                         executor=RegistryEndpointExecutor(transports={"rest": transport}), continue_from=None)
    assert result.portfolios and caveats(result.run) == []
    assert [endpoint for _, endpoint, _ in transport.calls] == ["objects"]


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("clause", ["within 7d", "first within 7d", "last within 7d", "latest 1"])
def test_caveat_and_mitigation_never_admit_temporal_or_latest_cones(graph, origin, clause):
    validation = validate_dsl(cone(origin) + clause + "\n", graph=graph, continue_from=None)
    assert validation.is_valid and not validation.is_runnable


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_repeated_calls_of_one_route_emit_only_one_caveat(graph, origin):
    plan = validate_dsl(cone(origin), graph=graph, continue_from=None).plan
    binding, = bind_workflow_run(plan, EndpointRegistry())
    repeated = replace(binding, bound_calls=binding.bound_calls * 2, plan_indexes=(0, 0))
    transport = Transport(empty=True)
    result = execute_workflow_run(plan, (repeated,), RegistryEndpointExecutor(transports={"rest": transport}))
    assert len(transport.calls) == 2 and len(caveats(result.run)) == 1


def test_fixed_caveat_never_suppresses_a_required_call_failure(graph):
    with pytest.raises(WorkflowExecutionError, match="controlled cone failure"):
        execute_dsl(cone("ztf"), graph=graph, continue_from=None,
                    executor=RegistryEndpointExecutor(transports={"rest": Transport(failure=True)}))


def test_unrelated_acquisition_warning_still_blocks_continuation(graph):
    initial = execute_dsl(cone("ztf"), graph=graph, continue_from=None,
                          executor=RegistryEndpointExecutor(transports={"rest": Transport()}))
    owner = initial.run.steps[0]
    unsafe_run = initial.run.model_copy(update={"steps": (owner.model_copy(update={
        "warnings": owner.warnings + ("supplementary endpoint plan failed: controlled",),
    }),)})
    unsafe = replace(initial, result=replace(initial.result, run=unsafe_run), staged=replace(
        initial.staged, execution=replace(initial.staged.execution, run=unsafe_run),
        normalized=replace(initial.staged.normalized, run=unsafe_run),
    ))
    with pytest.raises(IncrementalExecutionError, match="incomplete supplementary"):
        execute_dsl('filter summary.identity.object_id != "absent"\n', graph=graph, continue_from=unsafe)


@pytest.mark.parametrize("value", [None, "provider_truncation_possible: fixed", {}, [""], [42],
                                   ["unreviewed_prefix: fixed"], ["provider_truncation_possible:"],
                                   ["provider_truncation_possible: fixed\nnext line"]])
def test_output_warning_loader_rejects_malformed_or_unknown_caveats(tmp_path, value):
    destination = tmp_path / "fink/ztf"
    shutil.copytree(PROVIDERS_ROOT / "fink/ztf", destination)
    path = destination / "endpoints.yaml"
    document = yaml.safe_load(path.read_text())
    document["endpoints"]["conesearch"]["output"]["warnings"] = value
    path.write_text(yaml.safe_dump(document, sort_keys=False))
    with pytest.raises(ValueError, match="output.warnings.*known prefixes"):
        EndpointRegistry(tmp_path).resolve("fink", "ztf", "conesearch")
    with pytest.raises(CapabilityGraphError, match="output.warnings.*known prefixes"):
        build_capability_graph(tmp_path)


def test_fixed_truncation_caveats_are_declared_only_for_the_two_fink_cones():
    declared = set()
    for path in PROVIDERS_ROOT.glob("*/*/endpoints.yaml"):
        doc = yaml.safe_load(path.read_text())
        for endpoint, spec in doc["endpoints"].items():
            warnings = spec.get("output", {}).get("warnings", ())
            if any(warning.startswith("provider_truncation_possible:") for warning in warnings):
                declared.add((doc["broker"], doc["origin"], endpoint))
    assert declared == {("fink", "ztf", "conesearch"), ("fink", "lsst", "conesearch")}


def test_counterpart_cone_calls_share_one_fixed_caveat_and_replay_it(graph):
    from test_dsl_counterpart_match import Executor, program
    executor = Executor("ztf")
    initial = execute_dsl(program("ztf", "fink"), graph=graph, executor=executor, continue_from=None)
    assert len([c for c in executor.calls if c[2] == "conesearch"]) == 2
    assert len(caveats(initial.run)) == 1
    assert "fink/lsst/conesearch" in caveats(initial.run)[0]
    calls = deepcopy(executor.calls)
    replay = normalize_workflow_execution(initial.staged.execution, graph=graph)
    assert caveats(replay.run) == caveats(initial.run) and executor.calls == calls
    child = execute_dsl("filter exists summary.identity.object_id\n", graph=graph,
                        executor=executor, continue_from=initial)
    assert caveats(child.run) == caveats(initial.run) and executor.calls == calls


@pytest.mark.parametrize("capture,counts,alerce_count,misses", [
    ("dense_1.json", (123, 129, 129), 132, 3),
    ("dense_2.json", (134, 134, 134), 146, 12),
    ("dense_3.json", (98, 105, 105), 118, 13),
])
def test_supplied_xmm_lss_id_lists_keep_omissions_when_the_scan_limit_increases(capture, counts, alerce_count, misses):
    # Unchanged maintainer-supplied comparison lists, not fabricated API payloads.
    # ID-lookup recovery is a reported live finding; its receipts are not here.
    data = json.loads((FIXTURES / "lsst/cone_comparison" / capture).read_text())
    fink = [set(data["fink"][str(n)]) for n in (10, 30, 100)]
    alerce = set(data["alerce"])
    assert tuple(map(len, fink)) == counts
    assert len(alerce) == alerce_count
    assert fink[1] == fink[2]
    assert fink[2] <= alerce
    assert len(alerce - fink[2]) == misses


def test_documented_multibroker_cone_can_request_fink_classification_for_the_union(graph):
    source = ("objects from lsst via alerce, lasair, fink\n"
              "inside (34.40, -4.40, 600arcsec)\n"
              "fetch classification via fink\n")
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    roots = validation.plan.steps[0].endpoint_plans
    assert {(p.broker, p.origin) for p in roots} == {("alerce", "lsst"), ("lasair", "lsst"), ("fink", "lsst")}
    assert all(p.broker == "fink" for p in validation.plan.steps[-1].endpoint_plans)
