"""DSL v45 clause ownership, ordered stages and summary completion."""

from datetime import datetime, timezone
from itertools import count

import pytest

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity


IDS = ("ZTF23aaklqou", "ZTF26aaonmha")
LOOKUP = "objects " + ", ".join(IDS) + " from ztf via "
MAG = "summary.photometry.g.psf.mag.mean < 19mag"


class Replay:
    def __init__(self):
        self.calls = []
        self.sequence = count()

    def execute(self, *, broker, origin, endpoint, params):
        self.calls.append((broker, endpoint, dict(params)))
        if broker == "alerce":
            oid = params["oid"]
            if endpoint == "query_object":
                data = {"oid": oid, "meanra": 10., "lastmjd": 61000. + IDS.index(oid)}
            else:
                assert endpoint == "query_magstats"
                data = [{"fid": 1, "magmean": 18. if oid == IDS[0] else 21.}]
        else:
            assert broker == "lasair"
            assert endpoint in {"objects", "query"}
            rows = IDS if endpoint == "objects" else IDS[:1]
            data = [{"objectId": oid, "ramean": 10., "decmean": 20., "jdmax": 2461000.5, "ncand": 7}
                    for oid in rows]
        return ExecutionResult(payload=data, execution_provenance=InternalExecutionProvenance(
            InternalExecutionId(f"p9:{next(self.sequence)}"), broker, origin, endpoint, params=params,
        ))


@pytest.mark.parametrize("suffix,expected,topups", [
    (f"latest 1 where {MAG}", IDS[:1], IDS),
    (f"latest 1\nwhere {MAG}", IDS[:1], IDS),
    (f"filter {MAG}\nlatest 1", IDS[:1], IDS),
    (f"latest 1\nfilter {MAG}", (), IDS[1:]),
])
def test_lookup_latest_has_an_ordered_boundary(suffix, expected, topups):
    executor = Replay()
    result = execute_dsl(LOOKUP + "alerce\n" + suffix, executor=executor, continue_from=None)
    assert result.workflow.dsl_version == 47
    assert tuple(summary_object_identity(p)[1] for p in result.portfolios) == expected
    assert tuple(params["oid"] for _, endpoint, params in executor.calls if endpoint == "query_magstats") == topups


def test_summary_completion_combines_fields_and_reuses_completed_material():
    executor = Replay()
    condition = f"{MAG} and summary.position.ra > 9"
    source = LOOKUP + f"alerce where {condition}\nfilter {MAG}"
    result = execute_dsl(source, executor=executor, continue_from=None)
    assert [endpoint for _, endpoint, _ in executor.calls] == [
        "query_object", "query_object", "query_magstats", "query_magstats",
    ]
    assert [summary_object_identity(p)[1] for p in result.portfolios] == [IDS[0]]
    replay = normalize_workflow_execution(result.staged.execution)
    assert [summary_object_identity(p)[1] for p in replay.steps[-1].portfolios] == [IDS[0]]
    assert any(r.get("photometry.g.psf.mag.mean") == 18 for r in result.portfolios[0].records)


def test_confirm_uses_its_where_and_bare_confirm_has_no_proposition():
    base = LOOKUP + "alerce, fink\nfetch classification via alerce, fink\n"
    bare = validate_dsl(base + 'filter classification.best.taxon = "supernova"\nconfirm by 2',
                        continue_from=None)
    attached = validate_dsl(base + 'confirm by 2\nwhere classification.best.taxon = "supernova"',
                            continue_from=None)
    assert bare.is_runnable and attached.is_runnable
    assert bare.compilation.workflow.steps[-1].where is None
    assert attached.compilation.workflow.steps[-1].where is not None


def test_confirm_assembles_its_own_proposition_material_and_retains_it():
    executor = Replay()
    source = LOOKUP + f"alerce\nconfirm by 1 via alerce where summary.position.ra > 9 and {MAG}"
    result = execute_dsl(source, executor=executor, continue_from=None)
    assert [step.op for step in result.workflow.steps] == ["population", "confirm"]
    assert result.workflow.steps[0].condition is None
    assert [p.endpoint for p in result.run.steps[-1].endpoint_plans] == ["query_object", "query_magstats"]
    assert tuple(summary_object_identity(p)[1] for p in result.portfolios) == IDS[:1]
    assert any(r.get("photometry.g.psf.mag.mean") == 18 for r in result.portfolios[0].records)
    receipt = result.staged.execution.steps[-1]
    assert {e.execution_provenance.endpoint for e in receipt.executions} == {"query_object", "query_magstats"}


@pytest.mark.parametrize("suffix", [
    "where any lightcurve.points.photometry.g.psf.mag < 19mag",
    "filter any lightcurve.points.photometry.g.psf.mag < 19mag\nfetch lightcurve",
])
def test_conditions_fetch_a_lightcurve_at_their_own_stage(suffix):
    result = validate_dsl(LOOKUP + "alerce\n" + suffix, continue_from=None)
    assert result.is_runnable, result.lowering_error
    evidence = result.compilation.workflow.steps[1]
    assert evidence.op == "get_lightcurve"
    assert evidence.evidence_for == 1
    assert evidence.where is not None


def test_with_where_attaches_on_either_line():
    source = LOOKUP + "alerce\nfetch lightcurve"
    condition = "where any points.photometry.g.psf.mag < 19mag"
    inline = validate_dsl(source + " " + condition, continue_from=None)
    block = validate_dsl(source + "\n" + condition, continue_from=None)
    assert inline.is_runnable and block.is_runnable
    assert inline.compilation.workflow == block.compilation.workflow


@pytest.mark.parametrize("owner", ["filter summary.position.ra > 1", "order by summary.position.ra",
                                   "export as json", "match on position inside 1arcsec"])
def test_where_after_a_non_owner_explains_attachment(owner):
    result = validate_dsl(LOOKUP + f"alerce\n{owner}\nwhere summary.position.ra > 2", continue_from=None)
    assert "where belongs to a search, latest, confirm, or fetch clause" in str(result.parse_error)


def test_native_filter_preserves_source_text_and_bounds_the_lasair_call():
    executor = Replay()
    text = "objects.ncand > 3"
    result = execute_dsl(LOOKUP + f'lasair\nfilter native "{text}"', executor=executor, continue_from=None)
    assert [summary_object_identity(p)[1] for p in result.portfolios] == [IDS[0]]
    _, endpoint, params = executor.calls[-1]
    assert endpoint == "query"
    assert params["conditions"] == f'({text}) AND (objects.objectId IN ("{IDS[0]}","{IDS[1]}"))'
    assert len(result.workflow.steps) == 1
    assert result.workflow.steps[0].native_query.text == text
    receipt = result.staged.execution.steps[-1].executions[-1].execution_provenance
    assert receipt.params["native_text"] == text
    replay = normalize_workflow_execution(result.staged.execution)
    assert [summary_object_identity(p)[1] for p in replay.steps[-1].portfolios] == [IDS[0]]


def test_native_filter_on_multiple_brokers_requires_a_named_broker():
    base = LOOKUP + "alerce, lasair"
    result = validate_dsl(base + '\nfilter native "objects.ncand > 3"', continue_from=None)
    issue, = result.semantic.errors
    assert issue.message == 'name the broker: `native via lasair "…"`'
    assert result.capabilities is None
    assert validate_dsl(base + '\nfilter native via lasair "objects.ncand > 3"',
                        continue_from=None).is_runnable
    parent = execute_dsl(base, executor=Replay(), continue_from=None)
    continuation = validate_dsl('filter native "objects.ncand > 3"', continue_from=parent)
    assert [item.message for item in continuation.semantic.errors] == [issue.message]
    assert continuation.capabilities is None



def test_older_saved_run_continues_only_when_its_meaning_is_unchanged():
    from dataclasses import replace
    import json

    from pydantic import ValidationError

    from alertissimo.orchestration.runtime.models import WorkflowRun
    from stored_ir_fixtures import v45_snapshot

    executor = Replay()
    result = execute_dsl(LOOKUP + "alerce", executor=executor, continue_from=None)
    raw = result.run.model_dump(mode="json")
    raw["workflow"] = v45_snapshot(result.workflow, 15)
    loaded = WorkflowRun.model_validate_json(json.dumps(raw))
    staged = replace(
        result.staged, execution=replace(result.staged.execution, run=loaded),
        normalized=replace(result.staged.normalized, run=loaded),
    )
    parent = replace(result, staged=staged, result=staged.normalized,
                     compilation=result.compilation.model_copy(update={"workflow": loaded.workflow}))
    calls = list(executor.calls)
    child = execute_dsl("filter exists summary.identity.object_id", executor=executor, continue_from=parent)
    assert child.workflow.dsl_version == 47
    assert child.workflow.steps[:len(loaded.workflow.steps)] == loaded.workflow.steps
    assert {summary_object_identity(p) for p in child.portfolios} == {("ztf", oid) for oid in IDS}
    assert executor.calls == calls

    raw["workflow"]["steps"].append({
        "op": "filter", "predicate": {"kind": "exists", "reference": {
            "kind": "reference", "semantic_type": "crossmatch", "field_path": "redshift.value",
        }},
    })
    with pytest.raises(ValidationError, match="version 16; recompile from its DSL text"):
        WorkflowRun.model_validate_json(json.dumps(raw))


def test_native_search_on_first_line_uses_its_named_channel():
    result = validate_dsl('native via lasair "objects.ncand > 3" from ztf via lasair, alerce',
                          continue_from=None)
    assert result.is_runnable
    assert {(plan.origin, plan.broker) for plan in result.plan.steps[0].endpoint_plans} == {("ztf", "lasair")}


def test_bare_dates_close_the_window_at_the_end_of_the_final_utc_day():
    result = validate_dsl("objects from ztf via alerce\nwithin 2026-12-01, 2026-12-10", continue_from=None)
    assert result.is_runnable
    context = result.compilation.workflow.steps[0].interval
    assert context.start.anchor.at == datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert context.end.anchor.at == datetime(2026, 12, 10, 23, 59, 59, 999999, tzinfo=timezone.utc)
    refused = validate_dsl('objects from ztf via alerce\nwithin ["2026-12-01", "2026-12-10"]',
                           continue_from=None)
    assert "without brackets" in str(refused.parse_error)


@pytest.mark.parametrize("left,right", [
    ("where summary.position.ra > 9", "filter summary.position.ra > 9"),
    ("fetch lightcurve where any points.photometry.g.psf.mag < 19mag",
     "fetch lightcurve\nfilter any lightcurve.points.photometry.g.psf.mag < 19mag"),
    (f"latest 1 where {MAG}", f"filter {MAG}\nlatest 1"),
    (f"where {MAG} and summary.position.ra > 9", f"where summary.position.ra > 9 and {MAG}"),
])
def test_v46_equivalent_clauses_compile_to_the_same_workflow(left, right):
    def workflow(suffix):
        validated = validate_dsl(LOOKUP + "alerce\n" + suffix, continue_from=None)
        assert validated.is_runnable, validated
        return validated.compilation.workflow

    assert workflow(left).model_dump_json() == workflow(right).model_dump_json()


def test_native_where_and_filter_keep_the_unowned_conjunct_at_the_same_boundary():
    base = LOOKUP + "alerce, lasair\nfetch lightcurve via alerce"
    native = 'native via lasair "objects.ncand > 3"'
    dissolved = validate_dsl(base + "\nfilter " + native, continue_from=None)
    attached = validate_dsl(base + " where " + native, continue_from=None)
    assert attached.is_runnable and dissolved.is_runnable
    assert attached.compilation.workflow.model_dump_json() == dissolved.compilation.workflow.model_dump_json()
    _, enrichment, prune = attached.compilation.workflow.steps
    assert [source.broker for source in enrichment.sources] == ["alerce"]
    assert enrichment.where is None
    assert prune.where.source.broker == "lasair"
    assert prune.where.text == "objects.ncand > 3"


def test_adjacent_prunes_fold_only_the_owned_conjunct():
    source = LOOKUP + ("alerce, lasair\nfetch lightcurve via alerce\n"
                       "filter summary.position.ra > 9\n"
                       'filter native via lasair "objects.ncand > 3"')
    result = validate_dsl(source, continue_from=None)
    assert result.is_runnable, result.lowering_error
    _, enrichment, prune = result.compilation.workflow.steps
    assert enrichment.where.left.field_path == "position.ra"
    assert prune.where.source.broker == "lasair"
    assert prune.where.text == "objects.ncand > 3"


def test_same_broker_native_condition_folds_into_enrichment():
    base = LOOKUP + "lasair\nfetch lightcurve via lasair"
    native = 'native via lasair "objects.ncand > 3"'
    attached = validate_dsl(base + " where " + native, continue_from=None)
    separate = validate_dsl(base + "\nfilter " + native, continue_from=None)
    assert attached.is_runnable and separate.is_runnable
    assert attached.compilation.workflow.model_dump_json() == separate.compilation.workflow.model_dump_json()
    _, enrichment = attached.compilation.workflow.steps
    assert enrichment.where.source.broker == "lasair"
    assert attached.plan.steps[-1].endpoint_plans[-1].native_filter_text == "objects.ncand > 3"


@pytest.mark.parametrize("enrichment_broker", ["alerce", "lasair"])
def test_retrieval_native_where_replays_the_query_over_working_objects(enrichment_broker):
    class NativeReplay(Replay):
        def execute(self, *, broker, origin, endpoint, params):
            if endpoint in {"query_lightcurve", "lightcurves"}:
                self.calls.append((broker, endpoint, dict(params)))
                payload = {"detections": [], "non_detections": []} if broker == "alerce" else []
                return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
                    InternalExecutionId(f"p10b:{next(self.sequence)}"), broker, origin, endpoint, params=params,
                ))
            return super().execute(broker=broker, origin=origin, endpoint=endpoint, params=params)

    text = "objects.ncand > 3"
    source = LOOKUP + f'alerce, lasair\nfetch lightcurve via {enrichment_broker} where native via lasair "{text}"'
    executor = NativeReplay()
    result = execute_dsl(source, executor=executor, continue_from=None)
    assert tuple(summary_object_identity(portfolio)[1] for portfolio in result.portfolios) == IDS[:1]
    assert result.staged.execution.steps[-1].executions[-1].execution_provenance.params["native_text"] == text
    assert executor.calls[-1][1] == "query"
    assert executor.calls[-1][2]["conditions"] == f'({text}) AND (objects.objectId IN ("{IDS[0]}","{IDS[1]}"))'
    from alertissimo.orchestration.local_semantics import finalize_local_semantics

    replay = finalize_local_semantics(normalize_workflow_execution(result.staged.execution))
    assert tuple(summary_object_identity(item)[1] for item in replay.steps[-1].portfolios) == IDS[:1]
    assert [(record.semantic_type, record.fields) for record in replay.steps[-1].portfolios[0].records] == [
        (record.semantic_type, record.fields) for record in result.portfolios[0].records
    ]


def test_canonicalisation_retains_an_unowned_disjunction_as_one_conjunct():
    from alertissimo.dsl.lowering import _canonical_steps
    from alertissimo.orchestration.ir import (
        BooleanPredicate, ExistsPredicate, NativeQuery, PruneStep,
        RetrieveLightcurveStep, SemanticReference, Source,
    )

    alerce = Source(broker="alerce", origin="ztf")
    lasair = Source(broker="lasair", origin="ztf")
    plain = ExistsPredicate(reference=SemanticReference(semantic_type="summary", field_path="position.ra"))
    other = ExistsPredicate(reference=SemanticReference(semantic_type="summary", field_path="position.dec"))
    native = NativeQuery(form="query", text="objects.ncand > 3", source=lasair)
    disjunction = BooleanPredicate(operator="or", operands=(other, native))
    retrieval, prune = _canonical_steps([
        RetrieveLightcurveStep(sources=[alerce]),
        PruneStep(where=plain),
        PruneStep(where=disjunction),
    ])
    assert retrieval.where == plain
    assert prune.where.operator == "or"
    assert all(operand in prune.where.operands for operand in disjunction.operands)
