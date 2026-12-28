"""Focused tests for the provider-independent orchestration IR."""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from alertissimo.orchestration.ir import (
    ActionStep, AggregateStep, AnalyzeStep, ClassifyStep, CompareStep,
    ConeSearchStep, ConfirmStep, ExportStep, FilterStep, FollowupRequestStep,
    GetClassificationStep, GetCrossmatchStep, GetCutoutStep, GetDataProductStep,
    GetForcedPhotometryStep, GetLightcurveStep, GetMeasurementStep, GetSpectrumStep, GetStep,
    LightcurveStep, LookupStep, MatchStep, MethodAnalysisStep, MonitorStep,
    NotifyStep, SearchStep, SemanticSearchStep, Source, SqlQueryStep, TimeContext,
    Step, TargetKind, TargetSelector, UtilityScoreStep, WorkflowIR,
)


def concrete_steps():
    """Return one valid instance of every concrete operation in the census."""
    source = Source(broker="fink", origin="ztf")
    time = TimeContext(start_time="2025-01-01T00:00:00Z", end_time="2025-01-02T00:00:00Z")
    return [
        LookupStep(
            target=TargetSelector(ids=["ZTF-object"], kind="object"),
            sources=[source],
        ),
        SemanticSearchStep(semantic_type="summary", criteria={"classification": "SN"}, time_context=time),
        ConeSearchStep(semantic_type="measurement", ra=12.5, dec=-20, radius=0.1),
        SqlQueryStep(semantic_type="classification", query="SELECT class FROM classifications"),
        FilterStep(criteria={"magnitude": {"lt": 20}}),
        GetMeasurementStep(target=TargetSelector(ids=["target"], kind="object")),
        GetLightcurveStep(target=TargetSelector(ids=["target"], kind="object"), bands=["g", "r"], time_context=time),
        GetCrossmatchStep(target=TargetSelector(ids=["target"], kind="object"), catalog="gaia", radius=1.0),
        GetCutoutStep(target=TargetSelector(ids=["target"], kind="object"), format="fits", size=30),
        GetForcedPhotometryStep(target=TargetSelector(ids=["target"], kind="object"), bands=["g"], time_context=time),
        GetClassificationStep(target=TargetSelector(ids=["target"], kind="object")),
        GetSpectrumStep(target=TargetSelector(ids=["target"], kind="object"), time_context=time),
        GetDataProductStep(target=TargetSelector(ids=["target"], kind="object"), product_type="image"),
        LightcurveStep(target=TargetSelector(ids=["target"], kind="object"), bands=["g", "r"], time_context=time),
        MatchStep(target=TargetSelector(ids=["target"], kind="object"), method="spatial", params={"radius": 1}),
        MethodAnalysisStep(target=TargetSelector(ids=["target"], kind="object"), method="periodicity", params={"period_min": 1}),
        ClassifyStep(target=TargetSelector(ids=["target"], kind="object"), method="random_forest"),
        AggregateStep(method="mean", field="photometry.flux", group_by=["band"]),
        CompareStep(
            target=TargetSelector(ids=["target"], kind="object"),
            comparison_target="classification",
            method="disagreement",
        ),
        UtilityScoreStep(target=TargetSelector(ids=["target"], kind="object"), method="followup_priority"),
        ConfirmStep(target=TargetSelector(ids=["target"], kind="object"), required_agreement=1, sources=[source]),
        MonitorStep(stream="alerts", criteria={"survey": "ztf"}),
        FollowupRequestStep(request_type="spectroscopy", target=TargetSelector(ids=["target"], kind="object"), facility="generic"),
        NotifyStep(channel="email", recipient="team@example.test", message="Candidate found"),
        ExportStep(destination="portfolio.json", format="json"),
    ]


def test_constructs_every_concrete_step():
    steps = concrete_steps()
    assert len(steps) == 25
    assert len({step.op for step in steps}) == len(steps)


def test_hierarchies_express_operation_concepts():
    searches = [
        SemanticSearchStep(semantic_type="summary"),
        ConeSearchStep(semantic_type="measurement", ra=1, dec=2, radius=0.1),
        SqlQueryStep(semantic_type="classification", query="SELECT class FROM records"),
    ]
    assert all(isinstance(step, SearchStep) for step in searches)
    assert not issubclass(FilterStep, SearchStep)

    get_types = (GetMeasurementStep, GetLightcurveStep, GetCrossmatchStep, GetCutoutStep,
                 GetForcedPhotometryStep, GetClassificationStep, GetSpectrumStep,
                 GetDataProductStep)
    assert all(issubclass(step_type, GetStep) for step_type in get_types)
    assert not isinstance(LightcurveStep(), GetLightcurveStep)
    assert not isinstance(MatchStep(), GetCrossmatchStep)
    assert not issubclass(MatchStep, CompareStep)

    analysis_types = (MethodAnalysisStep, ClassifyStep, AggregateStep,
                      CompareStep, UtilityScoreStep)
    assert all(issubclass(step_type, AnalyzeStep) for step_type in analysis_types)
    assert all(issubclass(step_type, ActionStep) for step_type in
               (FollowupRequestStep, NotifyStep, ExportStep))


@pytest.mark.parametrize("step_type, kwargs", [
    (SemanticSearchStep, {}),
    (ConeSearchStep, {"ra": 1, "dec": 2, "radius": 0.1}),
    (SqlQueryStep, {"query": "SELECT * FROM records"}),
])
def test_every_concrete_search_requires_semantic_type(step_type, kwargs):
    with pytest.raises(ValidationError, match="semantic_type"):
        step_type(**kwargs)


def test_heterogeneous_workflow_round_trip_preserves_concrete_types():
    workflow = WorkflowIR(name="candidate workflow", steps=concrete_steps())
    reconstructed = WorkflowIR.model_validate(workflow.model_dump())
    assert [type(step) for step in reconstructed.steps] == [type(step) for step in workflow.steps]
    assert reconstructed == workflow


def test_discriminated_union_reconstructs_from_plain_dictionaries():
    workflow = WorkflowIR.model_validate({"steps": [
        {"op": "semantic_search", "semantic_type": "summary"},
        {"op": "lightcurve", "bands": ["g"]},
        {"op": "utility_score", "params": {"objective": "early spectrum"}},
    ]})
    assert isinstance(workflow.steps[0], SemanticSearchStep)
    assert isinstance(workflow.steps[1], LightcurveStep)
    assert isinstance(workflow.steps[2], UtilityScoreStep)


def test_classification_retrieval_and_execution_remain_distinct():
    workflow = WorkflowIR(steps=[GetClassificationStep(), ClassifyStep(method="model-v1")])
    reconstructed = WorkflowIR.model_validate(workflow.model_dump())
    assert type(reconstructed.steps[0]) is GetClassificationStep
    assert type(reconstructed.steps[1]) is ClassifyStep
    assert [step.op for step in reconstructed.steps] == ["get_classification", "classify"]


def test_method_analysis_supports_open_algorithm_vocabulary():
    step = MethodAnalysisStep(method="periodicity")
    assert step.method == "periodicity"
    assert step.sources == []


@pytest.mark.parametrize(
    ("kind", "identifier"),
    [("object", "ZTF24abc"), ("alert", "alert:survey:123")],
)
def test_lookup_requires_explicit_supported_identifier_kind(kind, identifier):
    step = LookupStep(target=TargetSelector(ids=[identifier], kind=kind))
    assert step.target.ids == [identifier]
    assert step.target.kind == kind


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_required_strings_are_rejected(value):
    with pytest.raises(ValidationError):
        LookupStep(target=TargetSelector(ids=[value], kind="object"))
    with pytest.raises(ValidationError):
        MethodAnalysisStep(method=value)


@pytest.mark.parametrize("kind", [None, "source", "detection"])
def test_lookup_rejects_unimplemented_target_kinds(kind):
    with pytest.raises(ValidationError, match="object.*alert"):
        LookupStep(target=TargetSelector(ids=["id"], kind=kind))


def test_source_requires_broker_or_origin():
    with pytest.raises(ValidationError, match="broker or origin"):
        Source()
    assert Source(broker="fink").origin is None
    assert Source(origin="ztf").broker is None


def test_time_context_rejects_reversed_range():
    with pytest.raises(ValidationError, match="start_time"):
        TimeContext(start_time=datetime(2025, 1, 2, tzinfo=timezone.utc),
                    end_time=datetime(2025, 1, 1, tzinfo=timezone.utc))


@pytest.mark.parametrize("kwargs", [
    {"ra": 0, "dec": 0, "radius": 0}, {"ra": 360, "dec": 0, "radius": 1},
    {"ra": -0.1, "dec": 0, "radius": 1}, {"ra": 1, "dec": 90.1, "radius": 1},
    {"ra": 1, "dec": -90.1, "radius": 1},
])
def test_cone_search_rejects_invalid_coordinates_or_radius(kwargs):
    with pytest.raises(ValidationError):
        ConeSearchStep(semantic_type="measurement", **kwargs)


def test_crossmatch_radius_must_be_positive():
    with pytest.raises(ValidationError):
        GetCrossmatchStep(radius=-1)


def test_confirmation_validates_required_agreement():
    with pytest.raises(ValidationError):
        ConfirmStep(required_agreement=0)
    with pytest.raises(ValidationError, match="distinct explicit broker count"):
        ConfirmStep(required_agreement=2, sources=[Source(broker="fink")])
    assert ConfirmStep(required_agreement=3).sources == []


def test_target_collection_validation_and_round_trip():
    step = GetLightcurveStep(target=TargetSelector(ids=["B", "A"], kind="object"))
    assert step.model_dump()["target"] == {"ids": ["B", "A"], "kind": "object"}
    assert "target_id" not in step.model_dump() and "target_ids" not in step.model_dump()
    workflow = WorkflowIR(steps=[step])
    restored = WorkflowIR.model_validate(workflow.model_dump())
    assert restored == workflow

    for invalid in ([], [""], ["A", "A"]):
        with pytest.raises(ValidationError):
            TargetSelector(ids=invalid)


@pytest.mark.parametrize("kind", ["object", "alert", "source", "detection", None])
def test_target_selector_kinds_round_trip(kind):
    selector = TargetSelector(ids=["one"], kind=kind)
    assert TargetSelector.model_validate(selector.model_dump()) == selector


def test_target_selector_rejects_unknown_kind():
    with pytest.raises(ValidationError):
        TargetSelector(ids=["one"], kind="unknown")


def test_followup_target_and_discriminated_workflow_serialization():
    workflow = WorkflowIR(steps=[
        FollowupRequestStep(
            request_type="spectroscopy",
            target=TargetSelector(ids=["A", "B"], kind=None),
        )
    ])
    dumped = workflow.model_dump()
    assert dumped["steps"][0]["target"] == {"ids": ["A", "B"], "kind": None}
    assert WorkflowIR.model_validate(dumped) == workflow


def test_target_step_is_not_public():
    import alertissimo.orchestration.ir as ir
    import alertissimo.orchestration.ir.models as models

    assert not issubclass(TargetSelector, Step)
    assert not hasattr(ir, "TargetStep")
    assert not hasattr(models, "TargetStep")
    assert "TargetStep" not in ir.__all__
    assert "TargetStep" not in models.__all__
    assert ir.TargetSelector is TargetSelector
    assert ir.TargetKind is TargetKind


@pytest.mark.parametrize(
    "constructor",
    [
        lambda: GetLightcurveStep(target_id="A"),
        lambda: GetLightcurveStep(target_ids=["A", "B"]),
        lambda: FollowupRequestStep(request_type="spectroscopy", target_id="A"),
    ],
)
def test_legacy_target_construction_is_rejected(constructor):
    with pytest.raises(ValidationError):
        constructor()


def test_compare_preserves_entity_and_comparison_targets():
    step = CompareStep(
        target=TargetSelector(ids=["ZTF18abbuksn"], kind="object"),
        comparison_target="classification",
        method="disagreement",
    )
    dumped = step.model_dump()
    assert dumped["target"] == {"ids": ["ZTF18abbuksn"], "kind": "object"}
    assert dumped["comparison_target"] == "classification"
    assert CompareStep.model_validate(dumped) == step

    workflow = WorkflowIR(steps=[step])
    restored = WorkflowIR.model_validate(workflow.model_dump())
    assert restored == workflow
    assert isinstance(restored.steps[0], CompareStep)
    assert restored.steps[0].comparison_target == "classification"


def test_compare_comparison_target_validation_and_deferred_entity_context():
    assert CompareStep(comparison_target="classification").target is None
    with pytest.raises(ValidationError):
        CompareStep(comparison_target="  ")
    with pytest.raises(ValidationError):
        CompareStep(target="classification")


@pytest.mark.parametrize("producer", [None, "lc_classifier_bhrf_forced_phot"])
def test_confirm_producer_source_round_trip_and_unset_wire_omission(producer):
    import json
    from pydantic import TypeAdapter

    source = Source(broker="alerce", origin="ztf", producer=producer)
    workflow = WorkflowIR(steps=[ConfirmStep(sources=[source])])
    raw = workflow.model_dump(mode="json")
    assert workflow.dsl_version == 45
    assert ("producer" in raw["steps"][0]["sources"][0]) is (producer is not None)
    assert WorkflowIR.model_validate(raw) == workflow
    assert WorkflowIR.model_validate_json(json.dumps(raw)) == workflow
    assert TypeAdapter(list[WorkflowIR]).validate_json(json.dumps([raw])) == [workflow]


@pytest.mark.parametrize("step", [item for item in concrete_steps() if not isinstance(item, ConfirmStep)],
                         ids=lambda item: item.op)
def test_classifier_producer_is_rejected_on_every_non_confirm_source(step):
    raw = step.model_dump()
    raw["sources"] = [{"broker": "alerce", "origin": "ztf", "producer": "lc_classifier"}]
    with pytest.raises(ValidationError, match="permitted only in ConfirmStep"):
        type(step).model_validate(raw)


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5, 6])
def test_producer_voice_older_workflow_requires_recompile_on_all_load_paths(version):
    import json
    from pydantic import TypeAdapter
    from alertissimo.orchestration.runtime.models import WorkflowRun

    raw = {"dsl_version": version, "steps": [{"op": "confirm", "sources": [{
        "broker": "alerce", "origin": "ztf", "producer": "lc_classifier",
    }]}]}
    adapter = TypeAdapter(list[WorkflowIR])
    for load in (
        lambda: WorkflowIR(**raw),
        lambda: WorkflowIR.model_validate(raw),
        lambda: WorkflowIR.model_validate_json(json.dumps(raw)),
        lambda: WorkflowRun.model_validate({"workflow": raw, "steps": []}),
        lambda: adapter.validate_python([raw]),
        lambda: adapter.validate_json(json.dumps([raw])),
    ):
        with pytest.raises(ValidationError, match="meaning changed in version 7; recompile"):
            load()


def test_version_six_runtime_refuses_version_seven_producer_workflow(monkeypatch):
    from alertissimo.orchestration.ir import models

    saved = WorkflowIR(steps=[ConfirmStep(sources=[
        Source(broker="alerce", origin="ztf", producer="lc_classifier"),
    ])], dsl_version=7).model_dump_json()
    monkeypatch.setattr(models, "CURRENT_DSL_VERSION", 6)
    with pytest.raises(ValidationError, match="newer than supported"):
        WorkflowIR.model_validate_json(saved)


def test_v46_retrieval_owns_sources_and_confirmation_owns_voices():
    from alertissimo.orchestration.ir import steps

    source = Source(broker="lasair", origin="ztf")
    voice = Source(broker="fink", origin="ztf", producer="supernnova")
    population = steps.RetrievePopulationStep(
        sources=[source],
        target=TargetSelector(ids=["ZTF1"], kind="object"),
        where={"kind": "native", "form": "query", "source": source, "text": "  SELECT *\nFROM objects "},
    )
    assert isinstance(population, steps.RetrieveStep)
    assert population.where.text == "  SELECT *\nFROM objects "

    confirm = steps.ConfirmStep(voices=[source, voice], required_agreement=2)
    assert confirm.voices == [source, voice]
    with pytest.raises(ValidationError, match="distinct voice count"):
        steps.ConfirmStep(voices=[source, source], required_agreement=2)
    with pytest.raises(ValidationError, match="extra"):
        steps.ConfirmStep(voices=[source], sources=[source])
    with pytest.raises(ValidationError, match="extra"):
        steps.ExportStep(sources=[])
    with pytest.raises(ValidationError, match="ConfirmStep voices"):
        steps.RetrieveSummaryStep(sources=[voice])
    with pytest.raises(ValidationError, match="sources, target and where"):
        steps.RetrievePopulationStep()
    with pytest.raises(ValidationError, match="target kind"):
        steps.RetrievePopulationStep(target=TargetSelector(ids=["source"], kind="source"))
    assert steps.RetrieveMeasurementStep(target=TargetSelector(ids=["source"], kind="source"))


def test_v46_native_query_source_is_checked_inside_the_condition_tree():
    from alertissimo.orchestration.ir import NativeQuery, RetrievePopulationStep
    from alertissimo.orchestration.ir.predicates import NotPredicate

    origin = Source(origin="ztf")
    broker = Source(broker="lasair", origin="ztf")
    other = Source(broker="fink", origin="ztf")
    native = NativeQuery(form="topic", text="saved_filter", source=origin)
    with pytest.raises(ValidationError, match="among the step's sources"):
        RetrievePopulationStep(sources=[broker], where=NotPredicate(operand=native))
    with pytest.raises(ValidationError, match="explicit broker"):
        RetrievePopulationStep(sources=[origin, broker, other], where=NotPredicate(operand=native))


def test_v46_operation_values_and_measurement_scope():
    from alertissimo.orchestration.ir import Bound, Cone, Instant, Position, Quantity, SkyMap, Subject
    from alertissimo.orchestration.ir import PruneStep, QuantifierPredicate, TemporalRelation

    measurement = Subject(grain="measurement")
    now = Bound(anchor=Instant(kind="now"))
    relation = TemporalRelation(subject=measurement, end=now)
    with pytest.raises(ValidationError, match="requires a quantifier"):
        PruneStep(where=relation)
    assert PruneStep(where=QuantifierPredicate(quantifier="any", subject=measurement, operand=relation))
    assert PruneStep(where=TemporalRelation(subject=Subject(grain="measurement", element="last"), end=now))
    with pytest.raises(ValidationError, match="measurement grain"):
        Subject(grain="object", element="first")
    with pytest.raises(ValidationError, match="at least one bound"):
        TemporalRelation(subject=measurement)
    with pytest.raises(ValidationError, match="timezone-aware"):
        Instant(kind="at", at=datetime(2026, 12, 12))
    with pytest.raises(ValidationError, match="Instant.of"):
        Instant(kind="of")
    with pytest.raises(ValidationError, match="Instant.at"):
        Instant(kind="previous_run", at=datetime(2026, 12, 12, tzinfo=timezone.utc))
    with pytest.raises(ValidationError, match="at most one"):
        SkyMap(of=Subject(grain="object"), level=0.9, version="v1",
               as_of=datetime(2026, 12, 12, tzinfo=timezone.utc))
    with pytest.raises(ValidationError, match="angular quantity"):
        Cone(center=Position(ra=40, dec=-30), radius=Quantity(value=1, unit="day"))


def test_v46_match_binds_both_spatial_subjects_and_expression_round_trips():
    from alertissimo.orchestration.ir import (
        Binding, ComparisonPredicate, Cone, Expression, PredicateLiteral, Quantity,
        SpatialRelation, Subject, WorkflowIRV46,
    )
    from alertissimo.orchestration.ir import steps

    spatial = SpatialRelation(
        subject=Subject(set="right", grain="object"),
        region=Cone(center=Subject(set="left", grain="object"), radius=Quantity(value=1, unit="arcsec")),
    )
    left = Binding(set="population", alias="left", grain="object")
    right = Binding(set="counterparts", alias="right", grain="object")
    with pytest.raises(ValidationError, match="must name a binding"):
        steps.MatchStep(bindings=[left, Binding(set="unrelated", grain="object")], where=spatial)
    with pytest.raises(ValidationError, match="must be distinct"):
        steps.MatchStep(bindings=[left, left], where=spatial)

    one = PredicateLiteral(value=1)
    two = PredicateLiteral(value=2)
    expr = Expression(operator="plus", operands=[one, one])
    prune = steps.PruneStep(where=ComparisonPredicate(operator="=", left=expr, right=two))
    workflow = WorkflowIRV46(steps=[steps.MatchStep(bindings=[left, right], where=spatial), prune])
    assert WorkflowIRV46.model_validate_json(workflow.model_dump_json()) == workflow
