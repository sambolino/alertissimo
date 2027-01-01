"""Stored headline boundaries and public normalized confirmation (offline only)."""
from dataclasses import replace
from itertools import count
import json

import pytest

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import (
    InternalExecutionId, InternalExecutionProvenance, InternalPortfolioId,
    InternalRecordId, InternalRecordSource, Portfolio, SemanticRecord,
)
from alertissimo.data_layer.runtime import classification_headline as policy
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.data_layer.runtime.serialization import portfolio_to_dict, portfolio_to_json
from alertissimo.data_layer.presentation.portfolio_classification import classification_rows
from alertissimo.dsl.predicate_lowering import lower_expression_predicate
from alertissimo.orchestration.confirmation.confirm import confirm_step_portfolios
from alertissimo.orchestration.ir import ConfirmStep, Source
from alertissimo.orchestration.normalization import (
    ExecutionPortfolioResult, StepPortfolioResult, consolidate_portfolios,
    evaluate_portfolio_predicate, summary_object_identity,
)


def evidence(broker, producer, fields, *, execution="one", survey="ztf"):
    eid = InternalExecutionId(f"execution:{broker}:{execution}")
    source = InternalRecordSource(eid, "fixture", ".")
    return Portfolio(InternalPortfolioId(f"portfolio:{eid.value}"), (
        SemanticRecord(InternalRecordId(f"summary:{eid.value}"), f"summary@{survey}:{broker}",
                       {"identity.object_id": "ZTF20aaaaaaa"}, source),
        SemanticRecord(InternalRecordId(f"class:{eid.value}"), f"classification@{producer}:{broker}", fields, source),
    ), executions=(InternalExecutionProvenance(eid, broker, survey, "fixture"),))


def headline(p, broker="alerce"):
    return next(r for r in p.records if r.semantic_type == f"classification@headline:{broker}")


def predicate(text='classification.best.taxon = "supernova"'):
    return lower_expression_predicate(text, frozenset({"classification"}))


def test_stored_interpretation_is_pinned_and_presentation_never_loads_policy(monkeypatch):
    raw = evidence("alerce", "lc_classifier", {"best.class": "SNIa", "best.probability": 0.01})
    saved = policy.materialize_headlines(raw)
    for original in raw.records:
        enriched = next(r for r in saved.records if r.semantic_type == original.semantic_type)
        assert all(enriched.get(key) == value for key, value in original.fields.items())
        assert enriched.internal_source == original.internal_source
        if original.semantic_type.startswith("classification@"):
            assert enriched.internal_record_id != original.internal_record_id
        else:
            assert enriched == original
    assert headline(saved).get("best.taxon") == (2222,)
    before = portfolio_to_dict(saved)
    def forbidden(*args, **kwargs):
        raise AssertionError("stored results must not load the current policy")
    monkeypatch.setattr(policy, "load_policy", forbidden)
    assert policy.materialize_headlines(saved) is saved
    serialized = json.loads(portfolio_to_json(saved))
    assert classification_rows(saved) == classification_rows(serialized)
    assert portfolio_to_dict(saved) == before
    assert not any(r.get("headline") for r in classification_rows(raw))


def test_new_material_replaces_only_new_views_headline_and_retains_alternatives():
    first = policy.materialize_headlines(evidence("alerce", "stamp_classifier", {"best.class": "AGN"}))
    before = portfolio_to_dict(first)
    lc = evidence("alerce", "lc_classifier", {"best.class": "SNIa"}, execution="lc")
    merged, = consolidate_portfolios((first, lc))
    second = policy.materialize_headlines(merged)
    assert headline(first).get("best.taxon") == (2332,)
    assert headline(second).get("best.taxon") == (2222,)
    assert len([r for r in second.records if policy.is_headline_record(r)]) == 1
    assert {r.get("best.class") for r in second.records if not policy.is_headline_record(r)} >= {"AGN", "SNIa"}
    assert portfolio_to_dict(first) == before


@pytest.mark.parametrize("label,status", [("Unknown", "sentinel"), ("(TNS) Galaxy", "recognized_no_proposition")])
def test_abstention_cannot_become_positive_under_not(label, status):
    p = policy.materialize_headlines(evidence("fink", "fink", {"best.class": label}))
    assert headline(p, "fink").get("best.status") == status
    assert not evaluate_portfolio_predicate(p, predicate())
    assert not evaluate_portfolio_predicate(p, predicate('not (classification.best.taxon = "supernova")'))


def test_unknown_vocabulary_is_visible_and_cannot_silently_filter_away():
    p = policy.materialize_headlines(evidence("alerce", "lc_classifier", {"best.class": "new-label"}))
    assert headline(p).get("best.error_code") == "unmapped_label"
    assert any(r["error"] == "unmapped_label" for r in classification_rows(p))
    assert not evaluate_portfolio_predicate(p, predicate())
    assert not evaluate_portfolio_predicate(p, predicate('not (classification.best.taxon = "supernova")'))
    assert evaluate_portfolio_predicate(p, predicate('classification.best.status = "error"'))


def test_native_predicates_do_not_match_derived_metadata_or_mix_assertions():
    p = policy.materialize_headlines(evidence("alerce", "lc_classifier", {"best.class": "SNIa", "best.probability": 0.7}))
    assert evaluate_portfolio_predicate(p, predicate('classification.best.class = "SNIa"'))
    assert not evaluate_portfolio_predicate(p, predicate('classification.best.taxon = "supernova" and classification.best.probability > 0.5'))
    assert evaluate_portfolio_predicate(p, predicate('classification.best.taxon = "supernova" and classification.best.native_probability > 0.5'))


def test_confirm_combines_own_broker_calls_before_selecting_and_deduplicates_votes():
    source = StepPortfolioResult(0, (), (evidence("fink", "fink", {"best.class": "SN candidate"}),))
    # High-probability stamp cannot vote over the preferred LC result.
    stamp = evidence("alerce", "stamp_classifier", {"best.class": "SN", "best.probability": 0.99})
    lc = evidence("alerce", "lc_classifier", {"best.class": "AGN", "best.probability": 0.01}, execution="lc")
    def own(*portfolios):
        return StepPortfolioResult(1, tuple(ExecutionPortfolioResult(p.executions[0].internal_execution_id.value, (p,)) for p in portfolios))
    step = ConfirmStep(voices=[Source(broker="alerce", origin="ztf")], where=predicate())
    assert confirm_step_portfolios(step, source, own(stamp, lc), step_index=1).portfolios == ()
    step = ConfirmStep(required_agreement=2, where=predicate(), voices=[
        Source(broker="alerce", origin="ztf"), Source(broker="fink", origin="ztf"),
    ])
    assert confirm_step_portfolios(step, source, own(stamp, stamp), step_index=1).portfolios == ()


@pytest.mark.parametrize("survey,status", [("ztf", "headline_unresolved"), ("lsst", "headline_unresolved")])
def test_antares_mixed_locus_never_invents_classifier_survey(survey, status):
    p = policy.materialize_headlines(evidence("antares", "superphot_plus", {"best.class": "SN Ia"}, survey=survey))
    assert headline(p, "antares").get("best.status") == status
    assert not evaluate_portfolio_predicate(p, predicate())


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


class Executor:
    """Controlled broker-native payloads; differing candidate outcomes are deliberate."""
    def __init__(self):
        self.calls, self.sequence = [], count()
    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = dict(params or {})
        self.calls.append((broker, endpoint, params))
        if broker == "alerce" and endpoint == "query_object":
            payload = {"oid": params["oid"], "meanra": 10., "meandec": 20., "ndet": 2}
        elif broker == "alerce" and endpoint == "query_probabilities":
            payload = [{"classifier_name": "lc_classifier", "classifier_version": v,
                        "class_name": label, "probability": 0.9, "ranking": 1}
                       for v, label in (("old", "AGN"), ("new", "SNIa"))]
        elif broker == "alerce" and endpoint == "query_objects":
            label = "SNIa" if params["classifier"] == "lc_classifier" else "AGN"
            payload = {"items": [{"oid": params["oid"], "classifier": params["classifier"],
                                  "class": label, "probability": 0.1}], "total": 1}
        elif broker == "fink":
            payload = [{"i:objectId": oid, "i:candid": 1, "i:jd": 2459000.5,
                        "i:ra": 10., "i:dec": 20., "v:classification": "SN candidate"}
                       for oid in params["objectId"].split(",")]
        else:
            assert broker == "lasair"
            payload = [{"objectId": oid, "objectData": {"ramean": 10., "decmean": 20.},
                        "sherlock": {"classification": "SN", "classificationReliability": 3}, "candidates": []}
                       for oid in params["objectIds"].split(",")]
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            InternalExecutionId(f"headline-integration:{next(self.sequence)}"), broker, origin, endpoint, params))


def test_public_confirm_uses_composed_alerce_recipe_and_broker_local_headlines(graph, monkeypatch):
    source = ('objects ZTF20aaaaaaa from ztf via alerce\n'
              'fetch classification via alerce\n'
              'confirm by 2 via alerce, fink, lasair where classification.best.taxon = "supernova"\n')
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [summary_object_identity(p) for p in result.portfolios] == [("ztf", "ZTF20aaaaaaa")]
    assert len([c for c in executor.calls if c[:2] == ("alerce", "query_objects")]) == 4
    p, = result.portfolios
    assert {r.get("best.broker") for r in p.records if policy.is_headline_record(r)} == {"alerce", "fink", "lasair"}
    supporters = {r.get("best.broker") for r in p.records if policy.is_headline_record(r)
                  and policy.compare_taxa(r.get("best.taxon"), policy.resolve_taxon("supernova")) is True}
    assert supporters == {"alerce", "fink", "lasair"}
    assert headline(p, "lasair").get("best.native_score") == 3
    assert headline(p, "lasair").get("best.native_probability") is None
    before, call_count = result.to_dict(), len(executor.calls)
    def changed_policy(*args, **kwargs):
        raise AssertionError("continuation must keep the prior interpretation")
    monkeypatch.setattr(policy, "load_policy", changed_policy)
    continued = execute_dsl('filter classification.best.taxon = "supernova"',
                            graph=graph, executor=executor, continue_from=result)
    assert len(continued.portfolios) == 1
    assert result.to_dict() == before and len(executor.calls) == call_count
    # Every native call for this survivor remains intact, including alternative
    # labels that would fail if evaluated as independent headline candidates.
    assert continued.result.steps[-1].executions == result.result.steps[-1].executions
    assert continued.portfolios == result.portfolios
    # The final normalizer and staged executor must use the same material rule.
    from alertissimo.orchestration.normalization.normalize import _filter_candidate_view
    normalized = _filter_candidate_view(continued.workflow.steps[-1], continued.run.steps[-1],
                                        list(result.result.steps))
    assert normalized.executions == result.result.steps[-1].executions
    assert normalized.portfolios == result.portfolios


def test_unaudited_negative_taxon_discovery_is_not_silently_broadened(graph):
    result = validate_dsl('objects from ztf via alerce\nfetch classification where classification.best.taxon != "supernova"',
                          graph=graph, continue_from=None)
    assert not result.is_runnable


def test_cone_normalized_selection_precedes_latest(graph):
    result = validate_dsl('objects from ztf via alerce\ninside (10, 20, 5arcsec)\n'
                          'fetch classification where classification.best.taxon = "supernova"\nlatest 1',
                          graph=graph, continue_from=None)
    assert result.is_runnable, result.lowering_error
    # Validate the actual lowered operations without fetching any provider data.
    from alertissimo.dsl import lower_surface, parse_surface_script
    workflow = lower_surface(parse_surface_script(
        'objects from ztf via alerce\ninside (10, 20, 5arcsec)\n'
        'fetch classification where classification.best.taxon = "supernova"\nlatest 1'), graph=graph).workflow
    assert [step.op for step in workflow.steps] == ["population", "get_classification", "latest"]
    population, evidence, latest = workflow.steps
    assert population.condition is not None and latest.count == 1
    assert evidence.where is None and evidence.evidence_for == 0
    assert workflow.local_retrieval_condition(1) == population.condition


def test_bounded_discovery_filters_taxon_before_global_latest(graph):
    class ConeExecutor(Executor):
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            params = dict(params or {})
            if endpoint == "query_objects" and "ra" in params:
                self.calls.append((broker, endpoint, params))
                payload = {"items": [
                    {"oid": oid, "meanra": 10., "meandec": 20., "ndet": 2,
                     "firstmjd": 59000., "lastmjd": last}
                    for oid, last in (("ZTF20aaaaaaa", 59001.), ("ZTF20bbbbbbb", 59002.))
                ], "total": 2}
                return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
                    InternalExecutionId(f"headline-integration:{next(self.sequence)}"), broker, origin, endpoint, params))
            result = super().execute(broker, origin, endpoint, params, headers)
            if endpoint == "query_objects" and params.get("oid") == "ZTF20bbbbbbb":
                result.payload["items"][0]["class"] = "AGN"
            return result
    executor = ConeExecutor()
    result = execute_dsl('objects from ztf via alerce\ninside (10, 20, 5arcsec)\n'
                         'fetch classification where classification.best.taxon = "supernova"\nlatest 1',
                         graph=graph, executor=executor, continue_from=None)
    assert [summary_object_identity(p) for p in result.portfolios] == [("ztf", "ZTF20aaaaaaa")]
    assert {params["oid"] for _, endpoint, params in executor.calls if endpoint == "query_probabilities"} == {
        "ZTF20aaaaaaa", "ZTF20bbbbbbb",
    }


@pytest.mark.parametrize("text", [
    'classification.best.taxon = "snia"',
    'classification.best.taxon != "snia"',
    'not (classification.best.taxon = "snia")',
    'not (classification.best.taxon != "snia")',
])
def test_broad_cats_prediction_remains_unknown_under_not_and_inequality(text):
    p = policy.materialize_headlines(evidence("fink", "fink", {"best.class": 11}, survey="lsst"))
    assert not evaluate_portfolio_predicate(p, predicate(text))
    assert evaluate_portfolio_predicate(p, predicate('classification.best.taxon = "supernova"'))


def test_unmapped_label_abstains_in_confirmation():
    seed = evidence("fink", "fink", {"best.class": "SN candidate"})
    drift = evidence("alerce", "lc_classifier", {"best.class": "new-label"})
    source = StepPortfolioResult(0, (), (seed,))
    own = StepPortfolioResult(1, (ExecutionPortfolioResult(drift.executions[0].internal_execution_id.value, (drift,)),))
    step = ConfirmStep(voices=[Source(broker="alerce", origin="ztf")], where=predicate())
    assert confirm_step_portfolios(step, source, own, step_index=1).portfolios == ()


def test_saved_workflow_codes_survive_alias_dictionary_changes(monkeypatch):
    from alertissimo.orchestration.ir import WorkflowIR
    from alertissimo.dsl import lower_surface, parse_surface_script
    workflow = lower_surface(parse_surface_script(
        'objects ZTF20aaaaaaa from ztf via alerce\nfetch classification where classification.best.taxon = "supernova"'
    )).workflow
    saved = workflow.model_dump(mode="json")
    from copy import deepcopy
    changed = deepcopy(policy.load_taxonomy())
    next(a for a in changed["aliases"] if a["alias"] == "supernova")["codes"] = [2332]
    monkeypatch.setattr(policy, "load_taxonomy", lambda: changed)
    restored = WorkflowIR.model_validate(saved)
    assert restored == workflow
    p = policy.materialize_headlines(evidence("alerce", "lc_classifier", {"best.class": "SNIa"}))
    from alertissimo.orchestration.ir import ComparisonPredicate
    predicates = [step.condition for step in restored.steps if isinstance(step.condition, ComparisonPredicate)]
    assert predicates and all(evaluate_portfolio_predicate(p, pred) for pred in predicates)


BHRF_VOICE = "lc_classifier_bhrf_forced_phot"


class ProducerVoiceExecutor(Executor):
    def __init__(self, *, headline_label="SNIa", producer_label="SNII"):
        super().__init__()
        self.headline_label, self.producer_label = headline_label, producer_label

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        result = super().execute(broker, origin, endpoint, params, headers)
        if broker == "alerce" and endpoint == "query_probabilities":
            result.payload.append({
                "classifier_name": "lc_classifier_BHRF_forced_phot",
                "classifier_version": "fixture", "class_name": self.producer_label,
                "probability": 0.6, "ranking": 1,
            })
        if broker == "alerce" and endpoint == "query_objects" and params["classifier"] == "lc_classifier":
            result.payload["items"][0]["class"] = self.headline_label
        return result


@pytest.mark.parametrize("headline_label,quorum,expected", [
    ("SNIa", 2, 1), ("AGN", 2, 0), ("AGN", 1, 1),
])
def test_public_confirm_counts_explicit_producer_and_headline_separately_with_one_recipe(
    graph, headline_label, quorum, expected,
):
    executor = ProducerVoiceExecutor(headline_label=headline_label)
    source = ('object ZTF20aaaaaaa from ztf via fink\n'
              'fetch classification via alerce\n'
              f'confirm by {quorum} via alerce, {BHRF_VOICE}:alerce where classification.best.taxon = "supernova"')
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert len(result.portfolios) == expected
    calls = [call for call in executor.calls if call[0] == "alerce"]
    assert len(calls) == 6  # The explicit product and one shared confirmation recipe.
    if expected:
        portfolio, = result.portfolios
        record = next(record for record in portfolio.records
                      if record.semantic_type == f"classification@{BHRF_VOICE}:alerce")
        assert record.get("best.taxon") == (2224,)
        assert any(record.semantic_type == "classification@headline:alerce" for record in portfolio.records)
        before, count_before = result.to_dict(), len(executor.calls)
        restored = type(result.workflow).model_validate_json(result.workflow.model_dump_json())
        assert restored == result.workflow
        child = execute_dsl('filter classification.best.taxon = "supernova"',
                            graph=graph, executor=executor, continue_from=result)
        assert result.to_dict() == before and len(executor.calls) == count_before
        assert len(child.portfolios) == expected


def test_two_explicit_alerce_classifier_voices_can_support_when_headline_opposes():
    from alertissimo.orchestration.validation import validate_step_capabilities

    raw = evidence("alerce", "lc_classifier", {"best.class": "AGN"})
    bhrf = evidence("alerce", BHRF_VOICE, {"best.class": "SNII"}, execution="bhrf")
    stamp = evidence("alerce", "stamp_classifier", {"best.class": "SN"}, execution="stamp")
    source = StepPortfolioResult(0, (), (raw,))
    own = StepPortfolioResult(1, tuple(ExecutionPortfolioResult(
        p.executions[0].internal_execution_id.value, (p,),
    ) for p in (raw, bhrf, stamp)))
    step = ConfirmStep(required_agreement=2, where=predicate(), voices=[
        Source(broker="alerce", origin="ztf", producer=BHRF_VOICE),
        Source(broker="alerce", origin="ztf", producer="stamp_classifier"),
    ])
    assert validate_step_capabilities(step, build_capability_graph()).status == "supported"
    result = confirm_step_portfolios(step, source, own, step_index=1)
    assert len(result.portfolios) == 1
    assert headline(result.portfolios[0]).get("best.taxon") == (2332,)


def test_bhrf_voice_abstains_on_lsst_even_when_same_broker_headline_supports(graph):
    from alertissimo.orchestration.validation import validate_step_capabilities

    ztf = evidence("alerce", "lc_classifier", {"best.class": "SNIa"}, execution="ztf-lc")
    ztf_bhrf = evidence("alerce", BHRF_VOICE, {"best.class": "SNII"}, execution="ztf-bhrf")
    lsst = evidence("alerce", "stamp_classifier_rubin_beta_20260421",
                    {"best.class": "SN", "provenance.producer.version": 201},
                    execution="lsst", survey="lsst")
    source = StepPortfolioResult(0, (), (ztf, lsst))
    snapshots = tuple(portfolio_to_dict(p) for p in source.portfolios)
    own = StepPortfolioResult(1, tuple(ExecutionPortfolioResult(
        p.executions[0].internal_execution_id.value, (p,),
    ) for p in (ztf, ztf_bhrf, lsst)))
    step = ConfirmStep(required_agreement=2, where=predicate(), voices=[
        Source(broker="alerce", origin=origin, producer=producer)
        for origin in ("ztf", "lsst") for producer in (None, BHRF_VOICE)
    ])
    assert validate_step_capabilities(step, graph).status == "supported"
    result = confirm_step_portfolios(step, source, own, step_index=1)
    assert [summary_object_identity(p)[0] for p in result.portfolios] == ["ztf"]
    assert tuple(portfolio_to_dict(p) for p in source.portfolios) == snapshots


@pytest.mark.parametrize("scope,expected", [(None, 0), ("other-survey", 0), ("ztf", 1)])
def test_superphot_explicit_voice_needs_proven_input_scope_and_headline_still_abstains(scope, expected):
    alerce = evidence("alerce", "lc_classifier", {"best.class": "SNIa"})
    antares = evidence("antares", "superphot_plus",
                      {"best.class": "SN Ia", "provenance.input_survey": scope})
    source = StepPortfolioResult(0, (), (alerce,))
    own = StepPortfolioResult(1, tuple(ExecutionPortfolioResult(
        p.executions[0].internal_execution_id.value, (p,),
    ) for p in (alerce, antares)))
    step = ConfirmStep(required_agreement=2, where=predicate(), voices=[
        Source(broker="alerce", origin="ztf"),
        Source(broker="antares", origin="ztf", producer="superphot_plus"),
    ])
    result = confirm_step_portfolios(step, source, own, step_index=1)
    assert len(result.portfolios) == expected
    default = step.model_copy(update={"voices": [
        Source(broker="alerce", origin="ztf"), Source(broker="antares", origin="ztf"),
    ]})
    assert confirm_step_portfolios(default, source, own, step_index=1).portfolios == ()


@pytest.mark.parametrize("condition", [
    'classification.best.taxon = "supernova"',
    'not (classification.best.taxon = "agn")',
])
def test_duplicate_versions_and_unknown_producer_evidence_never_add_voices(condition):
    drift = evidence("alerce", BHRF_VOICE, {"best.class": "unreviewed drift"})
    source = StepPortfolioResult(0, (), (drift,))
    own = StepPortfolioResult(1, (ExecutionPortfolioResult(
        drift.executions[0].internal_execution_id.value, (drift,),
    ),))
    step = ConfirmStep(where=predicate(condition), voices=[
        Source(broker="alerce", origin="ztf", producer=BHRF_VOICE),
    ])
    assert confirm_step_portfolios(step, source, own, step_index=1).portfolios == ()
    known = evidence("alerce", BHRF_VOICE, {"best.class": "SNII"}, execution="known")
    duplicate = StepPortfolioResult(1, (
        ExecutionPortfolioResult(known.executions[0].internal_execution_id.value, (known, known)),
    ))
    quorum = ConfirmStep(required_agreement=2, where=predicate(condition), voices=[
        Source(broker="alerce", origin="ztf", producer=BHRF_VOICE),
        Source(broker="alerce", origin="ztf"),
    ])
    assert confirm_step_portfolios(quorum, source, duplicate, step_index=1).portfolios == ()


def test_classifier_from_another_origin_cannot_validate_an_lsst_only_program(graph):
    from alertissimo.orchestration.ir import RetrievePopulationStep, TargetSelector, WorkflowIR
    from alertissimo.orchestration.validation import validate_workflow_capabilities

    workflow = WorkflowIR(steps=[
        RetrievePopulationStep(target=TargetSelector(ids=["123456"], kind="object"),
                   sources=[Source(broker="alerce", origin="lsst")]),
        ConfirmStep(voices=[Source(broker="alerce", producer=BHRF_VOICE)]),
    ])
    result = validate_workflow_capabilities(workflow, graph)[-1]
    assert result.status == "unsupported" and BHRF_VOICE in result.reason


def test_completed_producer_confirmation_stays_pinned_in_continuation(graph, monkeypatch):
    executor = ProducerVoiceExecutor()
    result = execute_dsl(
        'object ZTF20aaaaaaa from ztf via fink\n'
        'fetch classification via alerce\n'
        f'confirm by 2 via alerce, {BHRF_VOICE}:alerce where classification.best.taxon = "supernova"',
        graph=graph, executor=executor, continue_from=None,
    )
    snapshot, calls = result.to_dict(), len(executor.calls)

    def forbidden(*args, **kwargs):
        raise AssertionError("completed producer confirmations must keep their pinned interpretation")

    monkeypatch.setattr(policy, "load_policy", forbidden)
    validation = validate_dsl('filter classification.best.taxon = "supernova"',
                              graph=graph, continue_from=result)
    assert validation.is_runnable, validation.lowering_error
    child = execute_dsl('filter classification.best.taxon = "supernova"',
                         graph=graph, executor=executor, continue_from=result)
    assert len(child.portfolios) == 1
    assert result.to_dict() == snapshot and len(executor.calls) == calls


def test_producer_voice_cannot_borrow_an_explicitly_qualified_other_classifier_assertion():
    bhrf = evidence("alerce", BHRF_VOICE, {"best.class": "AGN"}, execution="bhrf-only")
    lc = evidence("alerce", "lc_classifier", {"best.class": "SNIa"}, execution="foreign-lc")
    source = StepPortfolioResult(0, (), (bhrf,))
    own = StepPortfolioResult(1, tuple(ExecutionPortfolioResult(
        p.executions[0].internal_execution_id.value, (p,),
    ) for p in (bhrf, lc)))
    step = ConfirmStep(where=predicate('classification@lc_classifier:alerce.best.taxon = "supernova"'),
                       voices=[Source(broker="alerce", origin="ztf", producer=BHRF_VOICE)])
    assert confirm_step_portfolios(step, source, own, step_index=1).portfolios == ()


def test_available_status_and_producer_condition_share_one_version_witness():
    known = evidence("alerce", BHRF_VOICE, {"best.class": "SNII"}, execution="known-version")
    drift = evidence("alerce", BHRF_VOICE, {"best.class": "unreviewed drift"}, execution="drift-version")
    source = StepPortfolioResult(0, (), (known,))
    own = StepPortfolioResult(1, tuple(ExecutionPortfolioResult(
        p.executions[0].internal_execution_id.value, (p,),
    ) for p in (known, drift)))
    step = ConfirmStep(where=predicate('classification.best.class = "unreviewed drift"'),
                       voices=[Source(broker="alerce", origin="ztf", producer=BHRF_VOICE)])
    assert confirm_step_portfolios(step, source, own, step_index=1).portfolios == ()
