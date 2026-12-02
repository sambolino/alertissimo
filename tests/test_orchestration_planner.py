"""Offline endpoint-selection tests for orchestration planner v1."""

from alertissimo.orchestration.ir import TargetSelector
import pytest

from alertissimo.data_layer.execution.registry import EndpointRegistry
from alertissimo.orchestration.binding import bind_endpoint_calls
from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraph, EndpointCapability, SemanticRecordCapability, build_capability_graph,
)
from alertissimo.orchestration.ir.models import (
    ClassifyStep,
    ColorMagnitudeStep,
    ConeSearchStep,
    FilterStep,
    GetClassificationStep,
    GetCutoutStep,
    GetCrossmatchStep,
    GetDataProductStep,
    GetForcedPhotometryStep,
    GetLightcurveStep,
    GetSpectrumStep,
    LightcurveStep,
    LookupStep,
    MatchStep,
    Source,
    SqlQueryStep,
    WorkflowIR,
)
from alertissimo.orchestration.planner import (
    EndpointPlan,
    PlanningAmbiguityError,
    PlanningDeferredError,
    PlanningNotApplicableError,
    UnsupportedStepError,
    plan_step,
    plan_workflow,
)
from alertissimo.orchestration.runtime import StepRunState
from alertissimo.orchestration.validation import validate_step_capabilities


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def _assert_resolves(plans):
    registry = EndpointRegistry()
    for plan in plans:
        spec = registry.resolve(plan.broker, plan.origin, plan.endpoint)
        assert (spec.broker, spec.origin, spec.endpoint) == (
            plan.broker,
            plan.origin,
            plan.endpoint,
        )


def test_explicit_lasair_ztf_lightcurve_selects_registered_endpoint(graph):
    step = GetLightcurveStep(
        target=TargetSelector(ids=["ZTF20abc"], kind="object"),
        sources=[Source(broker="lasair", origin="ztf")],
    )
    plans = plan_step(step, graph)
    assert plans == (
        EndpointPlan(
            broker="lasair", origin="ztf", endpoint="lightcurves",
            parameter_sources={"objectIds": ("target", "ids")},
        ),
    )
    _assert_resolves(plans)


def test_explicit_alerce_lsst_forced_photometry(graph):
    plans = plan_step(
        GetForcedPhotometryStep(sources=[Source(broker="alerce", origin="lsst")]), graph
    )
    assert [(p.broker, p.origin, p.endpoint) for p in plans] == [
        ("alerce", "lsst", "query_forced_photometry")
    ]
    _assert_resolves(plans)


def test_explicit_cone_plans_and_untranslated_sql_defers(graph):
    cone = plan_step(
        ConeSearchStep(
            semantic_type="summary",
            ra=12,
            dec=-3,
            radius=0.1,
            sources=[Source(broker="lasair", origin="ztf")],
        ),
        graph,
    )
    with pytest.raises(PlanningDeferredError, match="whole-query binding"):
        plan_step(SqlQueryStep(
            semantic_type="summary",
            query="select * from objects",
            sources=[Source(broker="lasair", origin="ztf")],
        ), graph)
    assert cone[0].endpoint == "cone"
    assert [plan.endpoint for plan in cone] == ["cone", "query"]
    assert [plan.required for plan in cone] == [True, False]
    assert cone[0].parameter_sources == {
        "ra": ("ra",), "dec": ("dec",), "radius": ("radius",),
    }
    _assert_resolves(cone)


def test_classification_uses_semantic_candidates_without_guessing(graph):
    step = GetClassificationStep(sources=[Source(broker="alerce", origin="lsst")])
    candidates = validate_step_capabilities(step, graph).candidates
    if len(candidates) == 1:
        plans = plan_step(step, graph)
        assert plans[0].endpoint == candidates[0].endpoint
        _assert_resolves(plans)
    else:
        with pytest.raises(PlanningAmbiguityError):
            plan_step(step, graph)


def test_multiple_explicit_sources_each_select_one_primary_endpoint(graph):
    unconstrained = validate_step_capabilities(GetLightcurveStep(), graph).candidates
    by_source = {}
    for item in unconstrained:
        by_source.setdefault((item.broker, item.origin), []).append(item)
    unique_sources = [
        key for key, values in sorted(by_source.items()) if len(values) == 1
    ]
    assert len(unique_sources) >= 2
    selected_sources = unique_sources[:2]
    sources = [
        Source(broker=broker, origin=origin) for broker, origin in selected_sources
    ]
    plans = plan_step(GetLightcurveStep(sources=sources), graph)

    assert {(p.broker, p.origin) for p in plans} == set(selected_sources)
    for broker, origin in selected_sources:
        source_plans = [
            plan for plan in plans if (plan.broker, plan.origin) == (broker, origin)
        ]
        assert source_plans[0].endpoint == by_source[(broker, origin)][0].endpoint
    _assert_resolves(plans)

    run = plan_workflow(WorkflowIR(steps=[GetLightcurveStep(sources=sources)]), graph)
    assert len(run.steps) == 1
    assert run.steps[0].endpoint_plans == plans


def test_unconstrained_multiple_candidates_are_ambiguous_and_deterministic(graph):
    step = GetLightcurveStep()
    with pytest.raises(PlanningAmbiguityError) as first:
        plan_step(step, graph)
    with pytest.raises(PlanningAmbiguityError) as second:
        plan_step(step, graph)
    assert str(first.value) == str(second.value)
    assert "/" in str(first.value)


def test_unsupported_deferred_and_local_statuses_are_distinct(graph):
    with pytest.raises(UnsupportedStepError, match="get_spectrum"):
        plan_step(GetSpectrumStep(), graph)
    lookup = LookupStep(
        target=TargetSelector(ids=["ZTF20abc"], kind="object"),
        sources=[Source(broker="antares", origin="ztf")],
    )
    assert plan_step(lookup, graph)[0].endpoint == "get_by_ztf_object_id"
    with pytest.raises(UnsupportedStepError, match="lookup"):
        plan_step(
            LookupStep(
                target=TargetSelector(ids=["123"], kind="alert"),
                sources=[Source(broker="antares", origin="ztf")],
            ),
            graph,
        )
    for step in (
        ClassifyStep(),
        FilterStep(criteria={}),
        MatchStep(),
    ):
        with pytest.raises(PlanningNotApplicableError):
            plan_step(step, graph)

    assert plan_step(LightcurveStep(), graph) == ()
    assert plan_step(
        ColorMagnitudeStep(color="g-r", magnitude_field="photometry.r.psf.mag"),
        graph,
    ) == ()


def test_workflow_planning_preserves_step_boundaries_and_fails_on_local_steps(graph):
    workflow = WorkflowIR(
        steps=[
            LookupStep(
                target=TargetSelector(ids=["ZTF20abc"], kind="object"),
                sources=[Source(broker="lasair", origin="ztf")],
            ),
            GetLightcurveStep(
                target=TargetSelector(ids=["ZTF20abc"], kind="object"),
                sources=[Source(broker="lasair", origin="ztf")],
            ),
            ColorMagnitudeStep(
                color="g-r", magnitude_field="photometry.r.psf.mag"
            ),
        ]
    )
    run = plan_workflow(workflow, graph)
    assert [step.state for step in run.steps] == [
        StepRunState.PLANNED,
        StepRunState.PLANNED,
        StepRunState.PLANNED,
    ]
    assert [[item.endpoint for item in step.endpoint_plans] for step in run.steps] == [
        ["object"],
        ["lightcurves"],
        [],
    ]
    _assert_resolves(
        tuple(plan for step_run in run.steps for plan in step_run.endpoint_plans)
    )
    with pytest.raises(PlanningNotApplicableError):
        plan_workflow(WorkflowIR(steps=[FilterStep(criteria={})]), graph)


def test_fink_lsst_lightcurve_includes_forced_photometry_by_default(graph):
    step = GetLightcurveStep(
        target=TargetSelector(ids=["A", "B"], kind="object"),
        sources=[Source(broker="fink", origin="lsst")],
    )
    plans = plan_step(step, graph)

    assert [(p.broker, p.origin, p.endpoint) for p in plans] == [
        ("fink", "lsst", "sources"),
        ("fink", "lsst", "fp"),
    ]
    _assert_resolves(plans)


def test_multi_target_planning_uses_collection_capable_endpoints(graph):
    cases = [
        (GetForcedPhotometryStep, "fink", "lsst", "fp"),
        (GetLightcurveStep, "fink", "ztf", "objects"),
        (GetLightcurveStep, "lasair", "ztf", "lightcurves"),
    ]
    for step_type, broker, origin, endpoint in cases:
        plans = plan_step(
            step_type(
                target=TargetSelector(ids=["A", "B"], kind="object"),
                sources=[Source(broker=broker, origin=origin)],
            ),
            graph,
        )
        assert len(plans) == 1
        assert plans[0].endpoint == endpoint

    fanout = plan_step(
        GetLightcurveStep(
            target=TargetSelector(ids=["1", "2"], kind="object"),
            sources=[Source(broker="alerce", origin="lsst")],
        ),
        graph,
    )
    assert [plan.endpoint for plan in fanout] == ["query_lightcurve"]


def test_multi_target_multiple_sources_remain_one_plan_each_without_supplements(graph):
    step = GetLightcurveStep(
        target=TargetSelector(ids=["A", "B"], kind="object"),
        sources=[
            Source(broker="fink", origin="ztf"),
            Source(broker="lasair", origin="ztf"),
        ],
    )
    plans = plan_step(step, graph)
    assert [(p.broker, p.endpoint) for p in plans] == [
        ("fink", "objects"),
        ("lasair", "lightcurves"),
    ]


def test_legacy_lightcurve_does_not_invent_a_supplement_from_multiple_endpoints():
    primary = EndpointCapability(
        "test", "lsst", "lightcurve", "/lc", "GET",
        ("lightcurve",), (), (), None, False, "array",
        ("target_id",), ("target_id",),
    )
    forced_a = EndpointCapability(
        "test", "lsst", "fp_a", "/fp-a", "GET",
        ("forced_photometry",), (), (), None, False, "array",
        ("target_id",), ("target_id",),
    )
    forced_b = EndpointCapability(
        "test", "lsst", "fp_b", "/fp-b", "GET",
        ("forced_photometry",), (), (), None, False, "array",
        ("target_id",), ("target_id",),
    )
    graph = CapabilityGraph((primary, forced_a, forced_b), (), (), (), ())
    step = GetLightcurveStep(
        target=TargetSelector(ids=["A", "B"], kind="object"),
        sources=[Source(broker="test", origin="lsst")],
    )

    assert plan_step(step, graph) == (
        EndpointPlan(broker="test", origin="lsst", endpoint="lightcurve"),
    )


def test_legacy_lightcurve_does_not_invent_a_supplement_for_any_target_cardinality():
    primary = EndpointCapability(
        "test", "lsst", "lightcurve", "/lc", "GET",
        ("lightcurve",), (), (), None, False, "array",
        ("target_id",), ("target_id",),
    )
    forced = EndpointCapability(
        "test", "lsst", "fp", "/fp", "GET",
        ("forced_photometry",), (), (), None, False, "object",
        ("target_id",), (),
    )
    graph = CapabilityGraph((primary, forced), (), (), (), ())
    source = [Source(broker="test", origin="lsst")]

    assert [
        p.endpoint
        for p in plan_step(
            GetLightcurveStep(
                target=TargetSelector(ids=["A"], kind="object"), sources=source
            ),
            graph,
        )
    ] == ["lightcurve"]
    assert [p.endpoint for p in plan_step(GetLightcurveStep(sources=source), graph)] == [
        "lightcurve"
    ]
    assert [
        p.endpoint
        for p in plan_step(
            GetLightcurveStep(
                target=TargetSelector(ids=["A", "B"], kind="object"), sources=source
            ),
            graph,
        )
    ] == ["lightcurve"]


def test_legacy_constrained_lightcurve_does_not_invent_a_supplement():
    primary = EndpointCapability(
        "test", "lsst", "lightcurve", "/lc", "GET",
        ("lightcurve",), (), (), None, False, "array",
        ("target_id",), ("target_id",),
    )
    forced = EndpointCapability(
        "test", "lsst", "fp", "/fp", "GET",
        ("forced_photometry",), (), (), None, False, "array",
        ("target_id",), ("target_id",),
    )
    graph = CapabilityGraph((primary, forced), (), (), (), ())
    step = GetLightcurveStep(
        target=TargetSelector(ids=["A"], kind="object"),
        sources=[Source(broker="test", origin="lsst")],
        bands=["g"],
    )

    assert plan_step(step, graph) == (
        EndpointPlan(broker="test", origin="lsst", endpoint="lightcurve"),
    )


def test_verified_cutout_json_mode_plans_for_one_or_many_object_targets(graph):
    source = [Source(broker="fink", origin="ztf")]
    for ids in (["A"], ["A", "B"]):
        plan, = plan_step(GetCutoutStep(
            target=TargetSelector(ids=ids, kind="object"), sources=source,
        ), graph)
        assert plan.endpoint == "cutouts_array"
        assert plan.execution_reuse_from is None
        assert plan.parameter_sources == {"objectId": ("target", "ids")}


def test_singular_data_product_can_be_fanned_out_for_multiple_targets():
    capability = EndpointCapability(
        "test", "ztf", "product", "/product", "GET",
        ("data_product_lookup",), (), (), None, False, "object",
        ("target_id",), (),
    )
    graph = CapabilityGraph((capability,), (), (), (), ())
    step = GetDataProductStep(
        target=TargetSelector(ids=["A", "B"], kind="object"),
        sources=[Source(broker="test")],
    )
    assert validate_step_capabilities(step, graph).status == "supported"
    assert plan_step(step, graph)[0].endpoint == "product"


def test_multi_target_spectrum_planning_reports_missing_capability(graph):
    with pytest.raises(UnsupportedStepError) as caught:
        plan_step(
            GetSpectrumStep(
                target=TargetSelector(ids=["A", "B"], kind="object")
            ),
            graph,
        )
    assert "no compatible registered endpoint capability found" in str(caught.value)
    assert "multi-target binding" not in str(caught.value)


@pytest.mark.parametrize(("step_type", "noun"), [
    (GetClassificationStep, "classification"),
    (GetCrossmatchStep, "crossmatch"),
])
def test_semantic_target_planning_uses_only_collection_candidate(step_type, noun):
    singular = EndpointCapability(
        "test", "ztf", f"{noun}_one", "/one", "GET",
        ("context_lookup",), (), (), None, False, "object",
        ("target_id",), (),
    )
    collection = EndpointCapability(
        "test", "ztf", f"{noun}_many", "/many", "GET",
        ("context_lookup",), (), (), None, False, "array",
        ("target_id",), ("target_id",),
    )
    records = (SemanticRecordCapability(
        "test", "ztf", noun, (singular.endpoint, collection.endpoint), (),
    ),)
    graph = CapabilityGraph((singular, collection), (), (), (), records)
    source = [Source(broker="test", origin="ztf")]
    with pytest.raises(PlanningAmbiguityError):
        plan_step(
            step_type(
                target=TargetSelector(ids=["A"], kind="object"), sources=source
            ),
            graph,
        )
    assert plan_step(
        step_type(
            target=TargetSelector(ids=["A", "B"], kind="object"), sources=source
        ),
        graph,
    )[0].endpoint == f"{noun}_many"


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("target_count", [1, 2])
def test_lasair_crossmatch_plans_full_recipe_with_survey_target_encoding(graph, origin, target_count):
    ids = ("A", "B") if origin == "ztf" else ("313761042336317573", "313761042336317574")
    ids = ids[:target_count]
    context, associations, parameter = (
        ("objects", "sherlock_objects", "objectIds") if origin == "ztf"
        else ("object", "sherlock_object", "objectId")
    )
    step = GetCrossmatchStep(
        target=TargetSelector(ids=list(ids), kind="object"),
        sources=[Source(broker="lasair", origin=origin)],
    )
    capability = validate_step_capabilities(step, graph)
    assert capability.status == "supported"
    # A candidate names the recipe's primary endpoint; required calls belong to
    # that one recipe rather than competing as endpoint alternatives.
    assert {item.endpoint for item in capability.candidates} == {context}
    source_result, = capability.source_results
    recipe, = source_result.recipes
    assert [call.endpoint for call in recipe.calls] == [context, associations]
    assert all(call.required for call in recipe.calls)

    plans = plan_step(step, graph)
    assert [plan.endpoint for plan in plans] == [context, associations]
    assert all(plan.required for plan in plans)
    assert plans[1].request_params["lite"] is False
    _assert_resolves(plans)
    for plan in plans:
        # LSST object context is singular; its Sherlock route explicitly binds
        # CSV despite the singular endpoint name. ZTF batches both calls.
        expected_ids = [",".join(ids)] if origin == "ztf" or plan.endpoint == associations else list(ids)
        calls = bind_endpoint_calls(step, plan, EndpointRegistry())
        assert [call.params[parameter] for call in calls] == expected_ids
        if plan.endpoint == associations:
            assert all(call.params["lite"] is False for call in calls)


@pytest.mark.parametrize("match,reason", [
    (MatchStep(sources=[Source(origin="ztf", broker="fink")],
               params={"candidate_origins": ["ztf"], "counterpart_origin": "ztf",
                       "predicate": "position inside 1arcsec"}), "opposite ZTF/LSST"),
    (MatchStep(params={"candidate_origins": ["ztf"], "max_time_delta": 3,
                       "predicate": "position inside 1arcsec"}), "object-level time anchors"),
    (MatchStep(params={"candidate_origins": ["ztf"], "predicate": "probability above 0.9"}), "position inside"),
    (MatchStep(method="position", params={"candidate_origins": ["ztf"],
                                         "max_angular_separation_arcsec": 0}), "must be positive"),
])
def test_canonical_workflow_admission_reuses_the_match_runtime_contract(graph, match, reason):
    workflow = WorkflowIR(steps=[
        LookupStep(target=TargetSelector(ids=["ZTF20abc"], kind="object"),
                   sources=[Source(broker="alerce", origin="ztf")]), match,
    ])
    with pytest.raises(PlanningDeferredError, match=reason):
        plan_workflow(workflow, graph)
