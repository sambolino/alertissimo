"""Named populations, temporal admission, and pair material from captured broker rows."""

from dataclasses import replace
from itertools import count
import json
from pathlib import Path

import pytest

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.normalization import normalize_workflow_execution
from alertissimo.orchestration.planner.planner import PlanningError
from alertissimo.orchestration.runtime import WorkflowRun

CAPTURE = Path(__file__).parent / "fixtures/ui/sources/fink_pair"
ZTF = "ZTF18acurdih"
RUBIN = "313936986529333309"
BLOCKS = (
    f"object {ZTF} from ztf via fink as optical\n"
    f"object {RUBIN} from lsst via fink as rubin\n"
)
MATCH = "match optical, rubin where optical inside 1arcsec of rubin\n"
MEASUREMENT_MATCH = "match first optical.measurement as detection, rubin where detection inside 1arcsec of rubin\n"
COMPOSITE = "fetch lightcurve\nderive lightcurve using composite\n"
BAND = "lightcurve@composite:alertissimo.points@ztf.photometry.g.psf.mag < 19mag"


class CapturedPair:
    def __init__(self, *, oldest_rows=None):
        self.oldest_rows = oldest_rows
        self.calls = []
        self.sequence = count()

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        assert broker == "fink"
        self.calls.append((origin, endpoint, params))
        payload = json.loads((CAPTURE / f"{origin}_{endpoint}.json").read_text())
        if self.oldest_rows is not None:
            payload = payload[-self.oldest_rows:]
        return ExecutionResult(payload, InternalExecutionProvenance(
            InternalExecutionId(f"pair-replay:{next(self.sequence)}"), broker, origin, endpoint, params,
        ))


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def test_named_pair_fetches_both_surveys_and_qualifies_composite_points(graph):
    executor = CapturedPair()
    source = BLOCKS + MEASUREMENT_MATCH + COMPOSITE + "filter " + BAND
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error or validation.semantic
    run = execute_dsl(source, executor=executor, graph=graph, continue_from=None)
    pair, = run.pairs
    assert pair.receipt() == (("optical", "ztf", ZTF), ("rubin", "lsst", RUBIN))
    assert set(run.to_dict()["pairs"][0]["members"]) == {"optical", "rubin"}
    assert run.run.steps[2].pair_members == (pair.receipt(),)
    assert WorkflowRun.model_validate_json(run.run.model_dump_json()) == run.run
    assert pair.members[0].portfolio.records_of_type("lightcurve@ztf:fink")
    assert not pair.members[0].portfolio.records_of_type("lightcurve@lsst:fink")
    curve, = pair.material.records_of_type("lightcurve@composite:alertissimo")
    assert {point["provenance.origin"] for point in curve.get("points")} == {"ztf", "lsst"}
    assert {point["provenance.broker"] for point in curve.get("points")} == {"fink"}
    replay = normalize_workflow_execution(run.staged.execution, graph=graph)
    assert tuple(item.receipt() for item in replay.steps[-1].pairs) == (pair.receipt(),)
    assert {origin for origin, _, _ in executor.calls} == {"ztf", "lsst"}
    before = list(executor.calls)
    continued = execute_dsl("filter " + BAND + "\norder by optical.summary.identity.object_id",
                            graph=graph, executor=executor, continue_from=run)
    assert [item.receipt() for item in continued.pairs] == [pair.receipt()]
    assert executor.calls == before


@pytest.mark.parametrize("version", [48, 49, 50])
def test_continuation_refuses_stored_measurement_extrema_from_before_d18(graph, version):
    executor = CapturedPair()
    result = execute_dsl(BLOCKS + MEASUREMENT_MATCH, executor=executor, graph=graph, continue_from=None)
    stored = json.loads(result.run.model_dump_json())
    stored["workflow"]["dsl_version"] = version
    binding = stored["workflow"]["steps"][-1]["bindings"][0]
    assert binding.pop("element_domain") == "detections"
    old_run = WorkflowRun.model_validate_json(json.dumps(stored))
    previous = replace(result, staged=replace(result.staged, execution=replace(result.staged.execution, run=old_run)))

    fragment = "order by optical.summary.identity.object_id"
    before = list(executor.calls)
    message = "recompile from its DSL text"
    validation = validate_dsl(fragment, graph=graph, continue_from=previous)
    assert not validation.is_runnable
    assert message in str(validation.lowering_error)
    with pytest.raises(PlanningError, match=message):
        execute_dsl(fragment, executor=executor, graph=graph, continue_from=previous)
    assert executor.calls == before


def test_derive_acquires_the_other_members_curve_through_its_own_broker(graph):
    class MixedCapture(CapturedPair):
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            if broker == "fink":
                assert origin == "lsst"
                return super().execute(broker, origin, endpoint, params, headers)
            assert (broker, origin) == ("alerce", "ztf")
            self.calls.append((origin, endpoint, params))
            if endpoint == "query_object":
                payload = {"oid": ZTF, "meanra": 150.12453, "meandec": .8775815, "ndet": 1,
                           "firstmjd": 60000., "lastmjd": 60000.}
            else:
                assert endpoint == "query_lightcurve"
                payload = {"detections": [{"candid": "1", "mjd": 60000., "fid": 1,
                                            "magpsf": 18., "sigmapsf": .1, "isdiffpos": 1}],
                           "non_detections": []}
            return ExecutionResult(payload, InternalExecutionProvenance(
                InternalExecutionId(f"mixed:{next(self.sequence)}"), broker, origin, endpoint, params,
            ))

    executor = MixedCapture()
    source = BLOCKS.replace("ztf via fink", "ztf via alerce") + MATCH
    result = execute_dsl(source + "fetch lightcurve via alerce\nderive lightcurve using composite",
                         executor=executor, graph=graph, continue_from=None)
    pair, = result.pairs
    assert pair.receipt() == (("optical", "ztf", ZTF), ("rubin", "lsst", RUBIN))
    assert result.workflow.steps[-2].evidence_for == len(result.workflow.steps) - 1
    assert {(call[0], call[1]) for call in executor.calls} >= {("ztf", "query_lightcurve"), ("lsst", "sources")}
    curve, = pair.material.records_of_type("lightcurve@composite:alertissimo")
    assert {(p["provenance.origin"], p["provenance.broker"]) for p in curve.get("points")} == {
        ("ztf", "alerce"), ("lsst", "fink"),
    }


def test_match_time_without_time_anchors_is_refused_at_validation(graph):
    source = BLOCKS + "match optical, rubin where optical within 2d before rubin"
    result = validate_dsl(source, graph=graph, continue_from=None)
    assert not result.is_runnable
    assert "time anchors" in result.semantic.errors[0].message


def test_cross_survey_band_requires_scope_and_explicit_scope_has_the_same_ir(graph):
    base = BLOCKS + MATCH + COMPOSITE
    unqualified = validate_dsl(base + "filter " + BAND.replace("@ztf.", "."), graph=graph, continue_from=None)
    assert not unqualified.is_runnable
    assert "must name a survey" in unqualified.semantic.errors[0].message
    explicit = validate_dsl(base + 'filter any lightcurve@composite:alertissimo.points: '
                            '(provenance.origin = "ztf" and photometry.g.psf.mag < 19mag)',
                            graph=graph, continue_from=None)
    qualified = validate_dsl(base + "filter " + BAND, graph=graph, continue_from=None)
    assert explicit.is_runnable and qualified.is_runnable
    assert explicit.compilation.workflow == qualified.compilation.workflow


def test_named_unbounded_population_is_only_probed_inside_match(graph):
    from test_dsl_counterpart_match import Executor, IDS

    for headers in (
        f"objects {IDS[0]}, {IDS[1]} from ztf via alerce as optical\nobjects from lsst via alerce as rubin\n",
        f"objects from lsst via alerce as rubin\nobjects {IDS[0]}, {IDS[1]} from ztf via alerce as optical\n",
    ):
        executor = Executor()
        result = execute_dsl(headers + MATCH, executor=executor, graph=graph, continue_from=None)
        assert [pair.receipt() for pair in result.pairs] == [(("optical", "ztf", IDS[0]), ("rubin", "lsst", IDS[0]))]
        lookup_calls = [params for _, origin, endpoint, params in executor.calls if origin == "lsst"]
        assert len(lookup_calls) == 2 and all(params["radius"] == 1 for params in lookup_calls)
        assert len(result.staged.execution.steps[2].executions) == 2


def test_named_detection_probe_preserves_one_skip_note_in_continuation(graph):
    from test_dsl_counterpart_match import Executor, IDS

    class WithLimits(Executor):
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            if (broker, origin, endpoint) != ("alerce", "ztf", "query_lightcurve"):
                return super().execute(broker, origin, endpoint, params, headers)
            self.calls.append((broker, origin, endpoint, params))
            oid = params["oid"]
            payload = {
                "detections": [{"oid": oid, "candid": 123, "mjd": 59002.0, "fid": 1,
                                "ra": 120.0 + IDS.index(oid), "dec": -6.0, "magpsf": 19.0}],
                "non_detections": [{"oid": oid, "mjd": 58999.0, "fid": 1, "diffmaglim": 21.0}],
            }
            return ExecutionResult(payload, InternalExecutionProvenance(
                InternalExecutionId(f"limits:{next(self.serial)}"), broker, origin, endpoint, params,
            ))

    source = (f"objects {IDS[0]}, {IDS[1]} from ztf via alerce as optical\n"
              "fetch lightcurve\nobjects from lsst via alerce as rubin\n"
              + MEASUREMENT_MATCH)
    executor = WithLimits()
    result = execute_dsl(source, executor=executor, graph=graph, continue_from=None)
    expected = [(("optical", "ztf", IDS[0]), ("rubin", "lsst", IDS[0]))]
    assert [pair.receipt() for pair in result.pairs] == expected
    note = "first counts detections as alerce reports them; 2 upper limits skipped"
    match_index = len(result.run.steps) - 1
    assert result.run.steps[match_index].warnings.count(note) == 1
    calls = list(executor.calls)
    assert sum(origin == "lsst" for _, origin, _, _ in calls) == 2

    continued = execute_dsl("order by optical.summary.identity.object_id",
                            graph=graph, executor=executor, continue_from=result)
    assert [pair.receipt() for pair in continued.pairs] == expected
    assert continued.run.steps[match_index].warnings.count(note) == 1
    assert executor.calls == calls


def test_named_measurement_bindings_can_compare_relative_time(graph):
    source = (BLOCKS.replace("as optical\n", "as optical\nfetch measurement\n")
              .replace("as rubin\n", "as rubin\nfetch measurement\n")
              + "match first optical.measurement as a, any rubin.measurement as b where a before b")
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.semantic or validation.lowering_error
    assert validate_dsl(source.replace("a before b", "a within 7d of b"), graph=graph,
                        continue_from=None).is_runnable
    run = execute_dsl(source, executor=CapturedPair(), graph=graph, continue_from=None)
    assert len(run.pairs) == 1
    assert [name for name, _ in run.pairs[0].bindings] == ["a", "b"]


def test_named_member_and_local_paths_keep_their_scope(graph):
    source = BLOCKS.replace("as optical\n", f'as optical\nwhere optical.summary.identity.object_id = "{ZTF}"\n')
    validation = validate_dsl(source + MEASUREMENT_MATCH + f'filter optical.summary.identity.object_id = "{ZTF}"',
                              graph=graph, continue_from=None)
    assert validation.is_runnable, validation.semantic or validation.lowering_error
    result = execute_dsl(source + MEASUREMENT_MATCH + f'filter optical.summary.identity.object_id = "{ZTF}"',
                         executor=CapturedPair(), graph=graph, continue_from=None)
    assert len(result.pairs) == 1
    assert not execute_dsl(source + MEASUREMENT_MATCH + f'filter rubin.summary.identity.object_id = "{ZTF}"',
                           executor=CapturedPair(), graph=graph, continue_from=None).pairs


@pytest.mark.parametrize("form,lower,upper", [
    ("within 2d before now", -2, 0),
    ("within 2d after now", 0, 2),
    ("within 2d of now", -2, 2),
])
def test_directional_windows_bind_one_reference_clock(graph, form, lower, upper):
    from datetime import datetime, timedelta, timezone

    from alertissimo.data_layer.transforms.temporal import resolve_time_context
    from alertissimo.orchestration.ir.steps import endpoint_time_context

    check = validate_dsl("objects from ztf via alerce\n" + form, graph=graph, continue_from=None)
    assert check.is_runnable, check.lowering_error or check.semantic
    interval = check.compilation.workflow.steps[0].interval
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    bounds = resolve_time_context(endpoint_time_context(check.compilation.workflow.steps[0]), now)
    assert bounds["start"] == now + timedelta(days=lower)
    assert bounds["end"] == now + timedelta(days=upper)
    assert interval.start.anchor.kind == interval.end.anchor.kind == "now"


def test_version_47_loads_without_changing_legacy_match_shape(graph):
    from test_dsl_counterpart_match import program
    validation = validate_dsl(program(), graph=graph, continue_from=None)
    workflow = validation.compilation.workflow
    raw = workflow.model_dump(mode="json")
    prior = WorkflowIR.model_validate({**raw, "dsl_version": 47})
    assert prior == workflow and not prior.steps[-1].pairwise
    assert "pairwise" not in raw["steps"][-1]


def test_named_measurement_arithmetic_replays_the_captured_pair(graph):
    source = (
        BLOCKS.replace("as optical\n", "as optical\nfetch measurement\n")
        .replace("as rubin\n", "as rubin\nfetch measurement\n")
        + "match first optical.measurement as a, first rubin.measurement as b "
        "where a.time.mjd - b.time.mjd < 0d"
    )
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error or validation.semantic
    where = validation.compilation.workflow.steps[-1].where
    assert where.left.epoch_difference
    assert tuple(ref.set_name for ref in where.left.operands) == ("a", "b")

    run = execute_dsl(source, executor=CapturedPair(oldest_rows=3), graph=graph, continue_from=None)
    assert [pair.receipt() for pair in run.pairs] == [(("optical", "ztf", ZTF), ("rubin", "lsst", RUBIN))]
    replay = normalize_workflow_execution(run.staged.execution, graph=graph)
    assert tuple(pair.receipt() for pair in replay.steps[-1].pairs) == tuple(pair.receipt() for pair in run.pairs)
    inverse = source.replace("< 0d", "> 0d")
    assert not execute_dsl(inverse, executor=CapturedPair(oldest_rows=3), graph=graph, continue_from=None).pairs



def test_arithmetic_refuses_conflicting_point_qualifiers(graph):
    points = "lightcurve@composite:alertissimo.points@"
    magnitude = ".photometry.g.psf.mag"
    program = BLOCKS + MATCH + COMPOSITE + (
        f"filter {points}ztf{magnitude} - {points}lsst{magnitude} > 0.5mag"
    )
    result = validate_dsl(program, graph=graph, continue_from=None)
    assert not result.is_runnable
    assert any("same survey and broker" in issue.message for issue in result.semantic.errors)
    compatible = validate_dsl(program.replace("points@lsst", "points@ztf"), graph=graph, continue_from=None)
    assert compatible.is_runnable, compatible.lowering_error or compatible.semantic
