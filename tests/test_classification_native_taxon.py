"""C3 native interpretation, scoped digests and public queries; entirely offline."""
from copy import deepcopy
from dataclasses import replace
from itertools import count
import json

import pytest
from pydantic import TypeAdapter, ValidationError

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import (
    InternalEdgeId, InternalExecutionId, InternalExecutionProvenance, InternalPortfolioId,
    InternalRecordId, InternalRecordSource, Portfolio, SemanticEdge, SemanticRecord,
)
from alertissimo.data_layer.runtime import classification_headline as policy
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.data_layer.runtime.serialization import portfolio_to_dict, portfolio_to_json
from alertissimo.data_layer.presentation.portfolio_classification import classification_rows
from alertissimo.dsl.predicate_lowering import lower_expression_predicate
from alertissimo.orchestration.ir import FilterStep, WorkflowIR
from alertissimo.orchestration.normalization import evaluate_portfolio_predicate, summary_object_identity
from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth
from alertissimo.orchestration.runtime.models import WorkflowRun


BHRF = "lc_classifier_bhrf_forced_phot"
IDS = ("ZTF20aaaaaaa", "ZTF20bbbbbbb")


def evidence(producer=BHRF, fields=None, *, broker="alerce", origin="ztf", extra=()):
    eid = InternalExecutionId("native:execution")
    source = InternalRecordSource(eid, "fixture", ".")
    records = [SemanticRecord(InternalRecordId("summary"), f"summary@{origin}:{broker}",
                              {"identity.object_id": IDS[0]}, source)]
    for index, (name, values) in enumerate(((producer, fields or {}), *extra)):
        records.append(SemanticRecord(InternalRecordId(f"native:{index}"),
                                      f"classification@{name}:{broker}", values, source))
    return Portfolio(InternalPortfolioId("native:portfolio"), tuple(records), executions=(
        InternalExecutionProvenance(eid, broker, origin, "fixture"),))


def native(p, producer=BHRF):
    return next(record for record in p.records
                if record.semantic_type.partition("@")[2].partition(":")[0] == producer)


def predicate(expression):
    return lower_expression_predicate(expression, frozenset({"classification"}))


def ranked(label, version="2.1.0", rank=1):
    return {"assessment.result.class": label, "assessment.result.rank": rank,
            "assessment.result.probability": 0.91, "provenance.producer.version": version}


def test_bhrf_tde_is_native_evidence_and_never_replaces_the_headline():
    raw = evidence(fields=ranked("TDE"), extra=(("lc_classifier", {"best.class": "AGN"}),))
    snapshot = portfolio_to_dict(raw)
    result = policy.materialize_headlines(raw)
    record = native(result)
    assert record.get("best.taxon") == (2243,)
    assert record.get("best.status") == "available"
    assert record.get("best.source_method") == BHRF
    assert record.get("best.source_version") == "2.1.0"
    assert record.get("best.basis") == "model"
    assert evaluate_portfolio_predicate(result, predicate(f'classification@{BHRF}:alerce.best.taxon = "tde"'))
    assert not evaluate_portfolio_predicate(result, predicate('classification.best.taxon = "tde"'))
    assert evaluate_portfolio_predicate(result, predicate('classification.best.taxon = "agn"'))
    assert portfolio_to_dict(raw) == snapshot


def test_native_classification_derivation_is_deterministic_and_idempotent():
    raw = evidence(fields=ranked("TDE"), extra=(("lc_classifier", {"best.class": "AGN"}),))
    edge = SemanticEdge(InternalEdgeId("native:edge"), "--related_to--",
                        raw.records[1].internal_record_id, raw.records[2].internal_record_id)
    raw = replace(raw, edges=(edge,))
    once = policy.materialize_native_classifications(raw)
    snapshot = portfolio_to_dict(once)
    assert native(once).get("best.taxon") == (2243,)
    assert native(once, "lc_classifier").get("best.taxon") == (2332,)
    assert once.edges[0].subject == native(once).internal_record_id
    assert once.edges[0].target == native(once, "lc_classifier").internal_record_id
    assert policy.materialize_native_classifications(raw) == once
    assert policy.materialize_native_classifications(once) == once
    assert portfolio_to_dict(once) == snapshot


def test_selected_best_wins_over_rank_one_and_missing_rank_does_not_invent_a_winner():
    p = evidence(fields={**ranked("AGN"), "best.class": "TDE"})
    assert native(policy.materialize_headlines(p)).get("best.taxon") == (2243,)
    p = evidence(fields={"assessment.result.class": "TDE", "assessment.result.probability": 1.0})
    record = native(policy.materialize_headlines(p))
    assert record.get("best.status") == "missing" and record.get("best.taxon") is None
    p = evidence(fields={**ranked("AGN"), "assessment.other.class": "TDE", "assessment.other.rank": 1})
    assert native(policy.materialize_headlines(p)).get("best.status") == "conflict"


def test_two_alerce_versions_keep_distinct_taxa_and_comparisons_bind_one_record():
    raw = evidence(fields=ranked("TDE", "old"), extra=((BHRF, ranked("AGN", "new")),))
    result = policy.materialize_headlines(raw)
    records = [r for r in result.records if r.semantic_type == f"classification@{BHRF}:alerce"]
    assert {(r.get("best.source_version"), r.get("best.taxon")) for r in records} == {
        ("old", (2243,)), ("new", (2332,)),
    }
    assert all(r.get("best.status") == "available" for r in records)
    assert not evaluate_portfolio_predicate(result, predicate(
        f'classification@{BHRF}:alerce.best.taxon = "tde" and '
        f'classification@{BHRF}:alerce.best.source_version = "new"'))


def test_parent_labels_use_their_own_models_children():
    raw = evidence("lc_classifier_top", ranked("Transient"),
                   extra=(("lc_classifier_bhrf_forced_phot_top", ranked("Transient")),))
    result = policy.materialize_headlines(raw)
    assert native(result, "lc_classifier_top").get("best.taxon") == (2220, 2242)
    assert native(result, "lc_classifier_bhrf_forced_phot_top").get("best.taxon") == (2220, 2242, 2243)


@pytest.mark.parametrize("broker,producer,fields,status", [
    ("lasair", "tns", {"best.class": "Other"}, "unreviewed"),
    ("fink", "fink", {"best.class": "(TNS) Galaxy"}, "recognized_no_proposition"),
    ("fink", "anomaly_detection", {"assessment.anomaly.score": 0.2}, "score_only"),
    ("fink", "anomaly", {"assessment.result.score": 0.2}, "classifier_unreviewed"),
    ("fink", "fink", {"best.class": "Unknown"}, "sentinel"),
    ("alerce", BHRF, {"best.class": "new-unmapped-label"}, "error"),
])
def test_abstaining_native_records_have_explicit_status_and_not_stays_unknown(broker, producer, fields, status):
    result = policy.materialize_headlines(evidence(producer, fields, broker=broker))
    record = native(result, producer)
    assert record.get("best.status") == status
    assert all(record.get(path) == value for path, value in fields.items())
    assert record.get("best.taxon") is None
    expression = predicate(f'classification@{producer}:{broker}.best.taxon = "supernova"')
    negated = predicate(f'not (classification@{producer}:{broker}.best.taxon = "supernova")')
    assert evaluate_portfolio_predicate_truth(result, expression) is None
    assert evaluate_portfolio_predicate_truth(result, negated) is None
    if status == "error":
        assert record.get("best.error_code") == "unmapped_label"


def test_native_exact_version_rule_is_not_relaxed():
    raw = evidence("stamp_classifier_rubin_beta_20260421", {"best.class": "SN", "provenance.producer.version": 999},
                   origin="lsst")
    record = native(policy.materialize_headlines(raw), "stamp_classifier_rubin_beta_20260421")
    assert record.get("best.status") == "unsupported_version" and not record.has("best.taxon")


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_superphot_is_queryable_only_with_input_scope_and_antares_has_no_headline(origin):
    fields = {"best.class": "SN Ia", "provenance.input_survey": origin}
    result = policy.materialize_headlines(evidence("superphot_plus", fields, broker="antares", origin=origin))
    assert native(result, "superphot_plus").get("best.taxon") == (2222,)
    assert evaluate_portfolio_predicate(result, predicate('classification@superphot_plus:antares.best.taxon = "snia"'))
    assert not evaluate_portfolio_predicate(result, predicate('classification.best.taxon = "snia"'))
    assert next(r for r in result.records if policy.is_headline_record(r)).get("best.status") == "headline_unresolved"
    for supplied in (None, "other-survey"):
        raw = evidence("superphot_plus", {"best.class": "SN Ia", "provenance.input_survey": supplied},
                       broker="antares", origin=origin)
        scoped = policy.materialize_headlines(raw)
        record = native(scoped, "superphot_plus")
        assert record.get("best.status") == "input_scope_unresolved" and record.get("best.taxon") is None
        row = next(row for row in classification_rows(scoped)
                   if row["producer"] == "superphot_plus" and row["output"] == "best")
        assert row["class"] == "SN Ia" and row["status"] == "input_scope_unresolved" and row["taxon"] is None


def test_scoped_digests_ignore_other_classifiers_but_track_their_own_entry():
    original = policy.load_policy("alerce", "ztf")
    raw = evidence(fields=ranked("TDE"), extra=(("lc_classifier", {"best.class": "SNIa"}),))
    def digests(inventory):
        return (policy.derive_headline_fields(raw, broker="alerce", origin="ztf", policy=inventory)["best.policy_digest"],
                policy.derive_native_fields(native(raw), broker="alerce", origin="ztf", policy=inventory)["best.policy_digest"])
    first = digests(original)
    changed = deepcopy(original)
    next(m for m in changed["classifiers"] if m["producer"] == BHRF)["description"] += " Reviewed note."
    second = digests(changed)
    assert second[0] == first[0] and second[1] != first[1]
    changed = deepcopy(original)
    next(m for m in changed["classifiers"] if m["producer"] == "lc_classifier")["description"] += " Reviewed note."
    third = digests(changed)
    assert third[0] != first[0] and third[1] == first[1]
    changed = deepcopy(original)
    changed["classifiers"].reverse()
    assert digests(changed) == first
    changed["headline"].reverse()
    assert digests(changed)[0] != first[0]


def test_digest_taxonomy_scope_includes_used_ancestors_not_unrelated_nodes_or_aliases(monkeypatch):
    raw = evidence(fields=ranked("TDE"))
    inventory = policy.load_policy("alerce", "ztf")
    taxonomy = deepcopy(policy.load_taxonomy())
    def digests():
        return (policy.derive_headline_fields(raw, broker="alerce", origin="ztf", policy=inventory)["best.policy_digest"],
                policy.derive_native_fields(native(raw), broker="alerce", origin="ztf", policy=inventory)["best.policy_digest"])
    first = digests()
    monkeypatch.setattr(policy, "load_taxonomy", lambda: taxonomy)
    next(node for node in taxonomy["nodes"] if node["code"] == 9300)["name"] += " note"
    taxonomy["aliases"][0]["note"] = "Aliases resolve before execution."
    assert digests() == first
    next(node for node in taxonomy["nodes"] if node["code"] == 2243)["name"] += " note"
    second = digests()
    assert second[0] == first[0] and second[1] != first[1]
    next(node for node in taxonomy["nodes"] if node["code"] == 2000)["name"] += " note"
    assert digests()[0] != first[0] and digests()[1] != second[1]


def test_new_ids_remap_edges_pin_interpretation_and_keep_json_presentation_pure(monkeypatch):
    raw = evidence(fields=ranked("TDE"))
    edge = SemanticEdge(InternalEdgeId("edge"), "--derived_from--", raw.records[1].internal_record_id,
                        raw.records[0].internal_record_id)
    raw = replace(raw, edges=(edge,))
    before = portfolio_to_dict(raw)
    saved = policy.materialize_headlines(raw)
    assert saved.edges[0].subject == native(saved).internal_record_id
    assert saved.edges[0].target == raw.records[0].internal_record_id
    assert saved.edges[0].internal_edge_id != edge.internal_edge_id
    assert portfolio_to_dict(raw) == before
    serialized = json.loads(portfolio_to_json(saved))
    def forbidden(*args, **kwargs):
        raise AssertionError("stored interpretations and presentation must not reload policy")
    monkeypatch.setattr(policy, "load_policy", forbidden)
    assert policy.materialize_headlines(saved) is saved
    assert classification_rows(saved) == classification_rows(serialized)
    row = next(row for row in classification_rows(saved) if row["producer"] == BHRF and row["output"] == "best")
    assert row["class"] == "TDE" and "2243" in row["taxon"] and row["status"] == "available"


def test_unqualified_best_container_keeps_native_existence_meaning():
    result = policy.materialize_headlines(evidence(fields=ranked("TDE")))
    assert not evaluate_portfolio_predicate(result, predicate('classification.best exists'))
    assert evaluate_portfolio_predicate(result, predicate(f'classification@{BHRF}:alerce.best exists'))


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


class Executor:
    def __init__(self):
        self.calls, self.sequence = [], count()

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        assert (broker, origin) == ("alerce", "ztf")
        params = deepcopy(dict(params or {}))
        self.calls.append((endpoint, params))
        oid = params.get("oid")
        def summary(oid):
            return {"oid": oid, "meanra": 10., "meandec": 20., "ndet": 2,
                    "firstmjd": 59000., "lastmjd": 60000.}
        if endpoint == "query_object":
            payload = summary(oid)
        elif endpoint == "query_objects":
            items = [summary(item) for item in str(oid).split(",")] if oid else [summary(item) for item in IDS]
            for row in items:
                if "classifier" in params:
                    row.update(classifier=params["classifier"], probability=0.8,
                               **{"class": "AGN" if params["classifier"] == "lc_classifier" else "SN"})
            payload = {"items": items, "total": len(items)}
        else:
            assert endpoint == "query_probabilities"
            label = "TDE" if oid == IDS[0] else "AGN"
            payload = [{"classifier_name": "lc_classifier_BHRF_forced_phot", "classifier_version": version,
                        "class_name": label, "probability": 0.9, "ranking": 1}
                       for version in ("2.0.0", "2.1.0")]
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            InternalExecutionId(f"native-public:{next(self.sequence)}"), broker, origin, endpoint, params=params))


@pytest.mark.parametrize("placement", ["where", "filter"])
def test_qualified_native_taxon_runs_through_public_facade_and_continuation(graph, placement):
    start = "objects " + ", ".join(IDS) + " from ztf via alerce\n"
    condition = f'classification@{BHRF}:alerce.best.taxon = "tde"'
    source = start + (("with classification\nfilter " if placement == "filter" else "with classification where ") + condition)
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    assert validation.compilation.workflow.dsl_version == 45
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [summary_object_identity(p)[1] for p in result.portfolios] == [IDS[0]]
    records = [r for p in result.portfolios for r in p.records if r.semantic_type == f"classification@{BHRF}:alerce"]
    assert len(records) == 2 and all(r.get("best.taxon") == (2243,) for r in records)
    before, calls = result.to_dict(), deepcopy(executor.calls)
    child = execute_dsl("filter " + condition, graph=graph, executor=executor, continue_from=result)
    assert [summary_object_identity(p)[1] for p in child.portfolios] == [IDS[0]]
    assert child.workflow.dsl_version == 45 and executor.calls == calls and result.to_dict() == before
    assert WorkflowIR.model_validate_json(child.workflow.model_dump_json()) == child.workflow
    assert all("taxon" not in str(params) for _, params in executor.calls)


def test_bounded_and_audited_unbounded_native_taxon_plan_with_local_verification(graph):
    condition = f'classification@{BHRF}:alerce.best.taxon = "tde"'
    executor = Executor()
    source = 'objects from ztf via alerce\ninside (10, 20, 5arcsec)\nwith classification where ' + condition
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [summary_object_identity(p)[1] for p in result.portfolios] == [IDS[0]]
    validation = validate_dsl('objects from ztf via alerce\nwith classification where ' + condition, graph=graph, continue_from=None)
    assert validation.is_runnable, validation
    assert [step.op for step in validation.compilation.workflow.steps] == ["semantic_search", "get_classification", "filter"]
    assert validation.plan.steps[0].endpoint_plans[0].predicate_realization.params == {
        "classifier": "lc_classifier_BHRF_forced_phot", "class_name": "TDE", "ranking": 1}
    assert executor.calls and all("taxon" not in str(params) for _, params in executor.calls)


def test_superphot_reference_reaches_capability_validation_without_inventing_input_scope(graph):
    validation = validate_dsl('object 123456 from lsst via antares\nwith classification\n'
                              'filter classification@superphot_plus:antares.best.taxon = "snia"',
                              graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("field", ["best.taxon", "best.status", "best"])
def test_old_native_interpretation_workflows_are_refused_on_all_loading_paths(version, field):
    expression = f'classification@{BHRF}:alerce.{field} exists'
    pred = predicate(expression)
    raw = {"steps": [FilterStep(predicate=pred).model_dump(mode="json")], "dsl_version": version}
    adapter = TypeAdapter(list[WorkflowIR])
    loaders = (
        lambda: WorkflowIR(**raw), lambda: WorkflowIR.model_validate(raw),
        lambda: WorkflowIR.model_validate_json(json.dumps(raw)),
        lambda: WorkflowRun.model_validate({"workflow": raw, "steps": []}),
        lambda: WorkflowRun.model_validate_json(json.dumps({"workflow": raw, "steps": []})),
        lambda: adapter.validate_python([raw]), lambda: adapter.validate_json(json.dumps([raw])),
    )
    for load in loaders:
        with pytest.raises(ValidationError, match="this workflow's meaning changed in version 6; recompile from its DSL text"):
            load()


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("expression", [
    'classification.best.taxon = "supernova"',
    'classification@lc_classifier_bhrf_forced_phot:alerce.best.class = "TDE"',
    'classification@lc_classifier_bhrf_forced_phot:alerce.assessment.result.probability > 0.8',
])
def test_older_fixed_headline_paths_load_but_literal_output_paths_require_recompilation(version, expression):
    raw = {"steps": [FilterStep(predicate=predicate(expression)).model_dump(mode="json")], "dsl_version": version}
    if '.assessment.' in expression:
        with pytest.raises(ValidationError, match='spelling contract changed in version 22; recompile from its DSL text'):
            WorkflowIR.model_validate_json(json.dumps(raw))
        return
    loaded = WorkflowIR.model_validate_json(json.dumps(raw))
    assert loaded.dsl_version == version


def test_version_five_runtime_refuses_version_six_workflow(monkeypatch):
    from alertissimo.orchestration.ir import models
    saved = WorkflowIR(steps=[FilterStep(predicate=predicate(f'classification@{BHRF}:alerce.best.taxon = "tde"'))],
                       dsl_version=6)
    monkeypatch.setattr(models, "CURRENT_DSL_VERSION", 5)
    with pytest.raises(ValidationError, match="newer than supported"):
        WorkflowIR.model_validate_json(saved.model_dump_json())


@pytest.mark.parametrize("expression", [
    'classification.best.policy_digest exists',
    'classification@headline:alerce.best.policy_digest exists',
    'classification@headline:alerce.best.evidence_digest exists',
    'count(classification@lc_classifier_bhrf_forced_phot:alerce where best.status = "available") >= 1',
])
def test_version_five_digest_or_relative_native_interpretation_queries_need_recompilation(expression):
    raw = {"steps": [FilterStep(predicate=predicate(expression)).model_dump(mode="json")], "dsl_version": 5}
    if expression.startswith("count("):
        del raw["steps"][0]["predicate"]["left"]["combine"]
    with pytest.raises(ValidationError, match="meaning changed in version 6; recompile"):
        WorkflowIR.model_validate_json(json.dumps(raw))


def test_old_continuation_reports_recompile_without_calls_or_implicit_upgrade(graph):
    executor = Executor()
    parent = execute_dsl(f"object {IDS[0]} from ztf via alerce\nwith classification", graph=graph,
                         executor=executor, continue_from=None)
    legacy = WorkflowIR.model_validate({**parent.workflow.model_dump(), "dsl_version": 5})
    legacy_run = parent.run.model_copy(update={"workflow": legacy})
    legacy_result = replace(parent.result, run=legacy_run)
    legacy_staged = replace(parent.staged,
                            execution=replace(parent.staged.execution, run=legacy_run),
                            normalized=legacy_result)
    parent = replace(parent, compilation=parent.compilation.model_copy(update={"workflow": legacy}),
                     staged=legacy_staged, result=legacy_result)
    # Continuation uses the staged execution's canonical workflow, not compilation
    # or the separately exposed result. Keep every view of this fixture coherent.
    assert parent.workflow is parent.run.workflow is parent.staged.run.workflow is legacy
    assert parent.staged.normalized is parent.result
    calls = deepcopy(executor.calls)
    validation = validate_dsl(f'filter classification@{BHRF}:alerce.best.taxon = "tde"',
                              graph=graph, continue_from=parent)
    assert validation.is_valid and not validation.is_runnable
    assert "meaning changed in version 6; recompile" in str(validation.lowering_error)
    assert parent.workflow.dsl_version == 5 and executor.calls == calls


def test_pre_c3_stored_headline_is_not_reinterpreted_without_new_evidence(monkeypatch):
    raw = evidence("lc_classifier", {"best.class": "SNIa"})
    fields = policy.derive_headline_fields(raw, broker="alerce", origin="ztf")
    fields["best.policy_digest"] = "stored-pre-c3-full-inventory-hash"
    fields["best.evidence_digest"] = policy._headline_fingerprint(raw, "alerce", "ztf")
    legacy = replace(raw, records=raw.records + (SemanticRecord(InternalRecordId("stored-headline"),
                                                               "classification@headline:alerce", fields),))
    snapshot = portfolio_to_dict(legacy)
    def forbidden(*args, **kwargs):
        raise AssertionError("old stored results must remain pinned")
    monkeypatch.setattr(policy, "load_policy", forbidden)
    assert policy.materialize_headlines(legacy) is legacy
    assert portfolio_to_dict(legacy) == snapshot


def test_explicit_producer_retrieval_serves_its_native_condition_without_soft_duplicate(graph):
    from alertissimo.orchestration.ir import GetClassificationStep
    source = (f'object {IDS[0]} from ztf via alerce\nwith classification from {BHRF}\n'
              f'where classification@{BHRF}:alerce.best.taxon = "tde"')
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    retrievals = [step for step in validation.compilation.workflow.steps if isinstance(step, GetClassificationStep)]
    assert len(retrievals) == 1 and retrievals[0].evidence_for is None
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [summary_object_identity(p)[1] for p in result.portfolios] == [IDS[0]]
    assert sum(endpoint == "query_probabilities" for endpoint, _ in executor.calls) == 1
    assert not any(policy.is_headline_record(record) for p in result.portfolios for record in p.records)


def test_reused_raw_material_keeps_its_existing_native_interpretation(monkeypatch):
    from alertissimo.orchestration.normalization import consolidate_portfolios
    raw = evidence(fields=ranked("TDE"))
    stored = policy.materialize_headlines(raw)
    merged, = consolidate_portfolios((stored, raw))
    def forbidden(*args, **kwargs):
        raise AssertionError("equivalent reused raw material must reuse its pinned interpretation")
    monkeypatch.setattr(policy, "load_policy", forbidden)
    result = policy.materialize_headlines(merged)
    records = [record for record in result.records if record.semantic_type == f"classification@{BHRF}:alerce"]
    assert records == [native(stored)]


def test_unversioned_native_interpretation_load_is_refused_and_current_construction_is_explicit():
    steps = [FilterStep(predicate=predicate(f'classification@{BHRF}:alerce.best.taxon = "tde"'))]
    assert WorkflowIR(steps=steps).dsl_version == 45
    raw = {"steps": [step.model_dump(mode="json") for step in steps]}
    with pytest.raises(ValidationError, match="meaning changed in version 6; recompile"):
        WorkflowIR.model_validate(raw)
    with pytest.raises(ValidationError, match="meaning changed in version 6; recompile"):
        WorkflowIR.model_validate_json(json.dumps(raw))


@pytest.mark.parametrize("reference", [
    'classification@lc_classifier_bhrf_forced_phot.best.taxon',
    'classification@ztf:alerce.lc_classifier_bhrf_forced_phot.best.taxon',
])
def test_no_alternate_native_taxon_reference_form_is_admitted(graph, reference):
    validation = validate_dsl(f'object {IDS[0]} from ztf via alerce\nwith classification\nfilter {reference} = "tde"',
                              graph=graph, continue_from=None)
    assert not validation.is_runnable
