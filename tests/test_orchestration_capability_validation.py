"""Tests for the read-only orchestration-to-registry capability bridge."""

from dataclasses import replace
from datetime import timedelta

from alertissimo.orchestration.ir import TargetSelector
import pytest

from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraph,
    EndpointCapability,
    SemanticRecordCapability,
    build_capability_graph,
)
from alertissimo.orchestration.ir.models import (
    ClassifyStep,
    ConeSearchStep,
    FilterStep,
    GetClassificationStep,
    GetCrossmatchStep,
    GetCutoutStep,
    GetDataProductStep,
    GetForcedPhotometryStep,
    GetLightcurveStep,
    GetSpectrumStep,
    LightcurveStep,
    LookupStep,
    MatchStep,
    MethodAnalysisStep,
    NotifyStep,
    SemanticSearchStep,
    Source,
    SqlQueryStep,
    TimeContext,
    WorkflowIR,
)
from alertissimo.orchestration.validation import (
    candidate_capabilities,
    validate_step_capabilities,
    validate_workflow_capabilities,
)


def test_cone_uses_recipes_and_untranslated_sql_defers():
    graph = build_capability_graph()
    cone = ConeSearchStep(
        semantic_type="summary", ra=1, dec=2, radius=3,
        sources=[Source(broker="lasair", origin="ztf")],
    )
    sql = SqlQueryStep(
        semantic_type="summary", query="SELECT objectId",
        sources=[Source(broker="lasair", origin="ztf")],
    )
    result = validate_step_capabilities(cone, graph)
    assert result.status == "supported"
    assert {item.endpoint for item in result.candidates} == {"cone"}
    recipe, = result.source_results[0].recipes
    assert recipe.op == "cone_search"
    assert [call.endpoint for call in recipe.calls] == ["cone", "query"]
    assert result.candidates[0].operation_types == ()
    assert validate_step_capabilities(sql, graph).status == "deferred"
    assert candidate_capabilities(sql, graph) == ()


@pytest.mark.parametrize("mode", [None, "detection", "first", "last"])
def test_semantic_search_checks_record_family_and_real_alerce_lsst_source(mode):
    graph = build_capability_graph()
    supported = SemanticSearchStep(
        semantic_type="summary",
        sources=[Source(broker="alerce", origin="lsst")],
        time_context=TimeContext(mode=mode, window=timedelta(days=1), relative_to="now") if mode else None,
    )
    unsupported = supported.model_copy(update={"semantic_type": "spectrum"})
    assert validate_step_capabilities(supported, graph).status == "supported"
    assert validate_step_capabilities(unsupported, graph).status == "unsupported"
    untranslated = supported.model_copy(update={"criteria": {"untranslated": True}})
    assert validate_step_capabilities(untranslated, graph).status == "deferred"


def test_each_explicit_source_must_be_supported():
    graph = build_capability_graph()
    step = SqlQueryStep(
        semantic_type="summary", query="SELECT 1",
        sources=[Source(broker="lasair", origin="ztf"), Source(broker="alerce")],
    )
    result = validate_step_capabilities(step, graph)
    assert result.status == "unsupported"
    assert [item.status for item in result.source_results] == ["deferred", "unsupported"]


def test_full_lightcurve_does_not_accept_a_component_only_endpoint():
    component = EndpointCapability(
        "test", "ztf", "detections", "/detections", "GET",
        ("lightcurve_component",), (), (), None, False, "array",
    )
    graph = CapabilityGraph((component,), (), (), (), ())
    step = GetLightcurveStep(sources=[Source(broker="test")])
    assert validate_step_capabilities(step, graph).status == "unsupported"

    real = validate_step_capabilities(
        GetLightcurveStep(sources=[Source(broker="lasair", origin="ztf")]),
        build_capability_graph(),
    )
    assert real.status == "supported"
    assert {item.endpoint for item in real.candidates} == {"lightcurves"}


@pytest.mark.parametrize(
    ("broker", "origin", "endpoint"),
    [
        ("lasair", "lsst", "object"),
        ("antares", "ztf", "get_by_ztf_object_id"),
        ("antares", "lsst", "get_by_lsst_dia_object_id"),
    ],
)
def test_object_history_endpoints_can_realize_full_lightcurves(
    broker, origin, endpoint
):
    result = validate_step_capabilities(
        GetLightcurveStep(sources=[Source(broker=broker, origin=origin)]),
        build_capability_graph(),
    )
    assert result.status == "supported"
    assert {item.endpoint for item in result.candidates} == {endpoint}


def test_alerce_lsst_classification_retrieval_is_supported():
    graph = build_capability_graph()
    classification = validate_step_capabilities(
        GetClassificationStep(sources=[Source(broker="alerce", origin="lsst")]), graph
    )
    assert classification.status == "supported"


def test_lasair_ztf_classification_uses_targeted_semantic_recipes():
    classification = validate_step_capabilities(
        GetClassificationStep(sources=[Source(broker="lasair", origin="ztf")]),
        build_capability_graph(),
    )
    assert classification.status == "supported"
    assert {item.endpoint for item in classification.candidates} == {"objects"}
    assert all(
        "target_id" in item.binding_roles
        for item in classification.candidates
    )


@pytest.mark.parametrize("origin,primary,associations", [
    ("ztf", "objects", "sherlock_objects"),
    ("lsst", "object", "sherlock_object"),
])
@pytest.mark.parametrize("target_count", [1, 2])
def test_lasair_crossmatch_candidates_keep_the_full_recipe_at_each_cardinality(
    origin, primary, associations, target_count,
):
    graph = build_capability_graph()
    ids = ["A", "B"] if origin == "ztf" else ["313761042336317573", "313761042336317574"]
    step = GetCrossmatchStep(
        target=TargetSelector(ids=ids[:target_count], kind="object"),
        sources=[Source(broker="lasair", origin=origin)],
    )
    result = validate_step_capabilities(step, graph)
    assert result.status == "supported"
    assert {item.endpoint for item in result.candidates} == {primary}
    assert candidate_capabilities(step, graph) == result.candidates
    source_result, = result.source_results
    recipe, = source_result.recipes
    assert recipe.op == "get_crossmatch"
    assert [call.endpoint for call in recipe.calls] == [primary, associations]
    assert all(call.required for call in recipe.calls)
    # Batching describes physical calls, not competing semantic candidates.
    sherlock = next(item for item in graph.endpoints_for("lasair", origin)
                    if item.endpoint == associations)
    assert sherlock.collection_binding_roles == (("target_id",) if origin == "ztf" else ())


def test_lasair_sherlock_compiled_binding_roles():
    graph = build_capability_graph()
    capabilities = {
        (item.origin, item.endpoint): item
        for item in graph.endpoint_capabilities
        if item.broker == "lasair" and item.endpoint.startswith("sherlock_object")
    }
    assert capabilities[("ztf", "sherlock_object")].binding_roles == ("target_id",)
    assert capabilities[("ztf", "sherlock_object")].collection_binding_roles == ()
    assert capabilities[("ztf", "sherlock_objects")].binding_roles == ("target_id",)
    assert capabilities[("ztf", "sherlock_objects")].collection_binding_roles == ("target_id",)
    assert capabilities[("lsst", "sherlock_object")].binding_roles == ("target_id",)
    assert capabilities[("lsst", "sherlock_object")].collection_binding_roles == ()


def test_classification_retrieval_requires_semantic_capability():
    non_classification = EndpointCapability(
        "test", "ztf", "object", "/object", "GET",
        ("object_lookup",), (), (), None, False, "object",
    )
    graph = CapabilityGraph((non_classification,), (), (), (), ())
    result = validate_step_capabilities(
        GetClassificationStep(sources=[Source(broker="test")]), graph
    )
    assert result.status == "unsupported"


def test_other_retrieval_rules_use_explicit_and_semantic_registry_evidence():
    graph = build_capability_graph()
    forced = validate_step_capabilities(
        GetForcedPhotometryStep(sources=[Source(broker="alerce", origin="lsst")]), graph
    )
    crossmatch = validate_step_capabilities(
        GetCrossmatchStep(sources=[Source(broker="lasair", origin="ztf")]), graph
    )
    assert forced.status == crossmatch.status == "supported"
    assert {item.endpoint for item in forced.candidates} == {"query_forced_photometry"}
    recipe, = forced.source_results[0].recipes
    assert recipe.op == "get_forced_photometry"
    assert recipe.calls[0].endpoint == "query_forced_photometry"
    assert {item.endpoint for item in crossmatch.candidates} == {"objects"}
    recipe, = crossmatch.source_results[0].recipes
    assert recipe.op == "get_crossmatch"
    assert [call.endpoint for call in recipe.calls] == ["objects", "sherlock_objects"]
    assert all(call.required for call in recipe.calls)
    assert all(item.operation_types == () for item in crossmatch.candidates)


def test_known_and_missing_data_products_report_cleanly():
    graph = build_capability_graph()
    cutout = validate_step_capabilities(
        GetCutoutStep(sources=[Source(broker="fink", origin="ztf")]), graph
    )
    spectrum = validate_step_capabilities(GetSpectrumStep(), graph)
    assert cutout.status == "supported"
    assert {item.endpoint for item in cutout.candidates} == {"cutouts_array"}
    assert spectrum.status == "unsupported"
    assert "no compatible" in spectrum.source_results[0].reason


def test_typed_lookup_is_supported_or_rejected_from_exact_capabilities():
    graph = build_capability_graph()
    lookup = validate_step_capabilities(
        LookupStep(
            target=TargetSelector(ids=["ZTF20abc"], kind="object"),
            sources=[Source(broker="lasair", origin="ztf")],
        ),
        graph,
    )
    assert lookup.status == "supported"
    assert {item.endpoint for item in lookup.candidates} == {"object"}

    alert = validate_step_capabilities(
        LookupStep(
            target=TargetSelector(ids=["123"], kind="alert"),
            sources=[Source(broker="lasair", origin="ztf")],
        ),
        graph,
    )
    assert alert.status == "unsupported"
    assert alert.candidates == ()


def test_local_steps_are_not_falsely_rejected():
    graph = build_capability_graph()

    local_steps = [
        FilterStep(criteria={"x": 1}), LightcurveStep(), MatchStep(),
        MethodAnalysisStep(method="periodogram"), ClassifyStep(),
        NotifyStep(channel="email", message="done"),
    ]
    assert {
        validate_step_capabilities(step, graph).status for step in local_steps
    } == {"not_applicable"}


def test_classify_is_not_applicable_to_provider_capability_validation():
    result = validate_step_capabilities(ClassifyStep(), build_capability_graph())
    assert result.status == "not_applicable"


def test_workflow_validation_preserves_step_order():
    graph = build_capability_graph()
    workflow = WorkflowIR(steps=[
        ConeSearchStep(semantic_type="summary", ra=1, dec=2, radius=3),
        ClassifyStep(),
        GetSpectrumStep(),
    ])
    results = validate_workflow_capabilities(workflow, graph)
    assert [item.operation for item in results] == [
        "cone_search", "classify", "get_spectrum"
    ]
    assert [item.status for item in results] == [
        "supported", "not_applicable", "unsupported"
    ]


def test_multi_target_prefers_collection_but_allows_singular_fanout():
    graph = build_capability_graph()
    supported = validate_step_capabilities(
        GetLightcurveStep(target=TargetSelector(ids=["A", "B"], kind="object"), sources=[Source(broker="fink", origin="lsst")]), graph
    )
    fanned_out = validate_step_capabilities(
        GetLightcurveStep(target=TargetSelector(ids=["1", "2"], kind="object"), sources=[Source(broker="alerce", origin="lsst")]), graph
    )
    assert supported.status == "supported"
    assert {item.endpoint for item in supported.candidates} == {"sources"}
    assert fanned_out.status == "supported"
    assert {item.endpoint for item in fanned_out.candidates} == {"query_lightcurve"}


def test_product_response_evidence_is_required_before_physical_fanout():
    graph = build_capability_graph()
    one = GetCutoutStep(target=TargetSelector(ids=["A"], kind="object"), sources=[Source(broker="fink", origin="ztf")])
    many = GetCutoutStep(target=TargetSelector(ids=["A", "B"], kind="object"), sources=one.sources)
    for step in (one, many):
        result = validate_step_capabilities(step, graph)
        assert result.status == "supported"
        endpoint, = result.candidates
        assert endpoint.endpoint == "cutouts_array"
        assert endpoint.output_type == "object"
        assert endpoint.output_format_params == ()

    # Neither several target IDs nor mapped product fields can establish an
    # unverified response shape or a dynamically selected image format.
    for change in ({"output_type": "data_product"}, {"output_format_params": ("output-format",)}):
        unverified = replace(graph, endpoint_capabilities=tuple(
            replace(endpoint, **change)
            if (endpoint.broker, endpoint.origin, endpoint.endpoint) == ("fink", "ztf", "cutouts_array")
            else endpoint for endpoint in graph.endpoint_capabilities
        ))
        for step in (one, many):
            result = validate_step_capabilities(step, unverified)
            assert result.status == "deferred"
            assert result.candidates == ()
            assert "response shape/mode" in result.source_results[0].reason

    singular_product = EndpointCapability(
        "test", "ztf", "product", "/product", "GET",
        ("data_product_lookup",), (), (), None, False, "object",
        ("target_id",), (),
    )
    product_graph = CapabilityGraph((singular_product,), (), (), (), ())
    product = GetDataProductStep(
        target=TargetSelector(ids=["A", "B"], kind="object"), sources=[Source(broker="test", origin="ztf")]
    )
    product_result = validate_step_capabilities(product, product_graph)
    assert product_result.status == "supported"
    assert {item.endpoint for item in product_result.candidates} == {"product"}


def _semantic_target_graph(noun):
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
    return CapabilityGraph((singular, collection), (), (), (), records)


@pytest.mark.parametrize(("step_type", "noun"), [
    (GetClassificationStep, "classification"),
    (GetCrossmatchStep, "crossmatch"),
])
def test_semantic_gets_filter_singular_candidates_for_multiple_targets(step_type, noun):
    graph = _semantic_target_graph(noun)
    source = [Source(broker="test", origin="ztf")]
    scalar = validate_step_capabilities(step_type(target=TargetSelector(ids=["A"], kind="object"), sources=source), graph)
    many = validate_step_capabilities(step_type(target=TargetSelector(ids=["A", "B"], kind="object"), sources=source), graph)
    assert {item.endpoint for item in scalar.candidates} == {f"{noun}_one", f"{noun}_many"}
    assert {item.endpoint for item in many.candidates} == {f"{noun}_many"}

    singular_graph = CapabilityGraph((graph.endpoint_capabilities[0],), (), (), (), (
        graph.semantic_record_capabilities[0].__class__(
            "test", "ztf", noun, (f"{noun}_one",), ()
        ),
    ))
    fanned_out = validate_step_capabilities(step_type(target=TargetSelector(ids=["A", "B"], kind="object"), sources=source), singular_graph)
    assert fanned_out.status == "supported"
    assert {item.endpoint for item in fanned_out.candidates} == {f"{noun}_one"}


def test_multi_target_spectrum_retains_semantic_absence_reason():
    result = validate_step_capabilities(GetSpectrumStep(target=TargetSelector(ids=["A", "B"], kind="object")), build_capability_graph())
    assert result.status == "unsupported"
    assert result.source_results[0].reason == "no compatible registered endpoint capability found"


def test_missing_temporal_context_defers_only_a_family_the_recipe_can_produce():
    graph = build_capability_graph()
    graph = replace(graph, recipe_capabilities=tuple(
        recipe for recipe in graph.recipe_capabilities
        if (recipe.broker, recipe.origin, recipe.op) != ("alerce", "lsst", "semantic_search")
        or recipe.time_selection is not None
    ))
    summary = SemanticSearchStep(semantic_type="summary", sources=[Source(broker="alerce", origin="lsst")])
    result = validate_step_capabilities(summary, graph)
    assert result.status == "deferred"
    assert "matching time_context mode" in result.source_results[0].reason
    absent = validate_step_capabilities(summary.model_copy(update={"semantic_type": "spectrum"}), graph)
    assert absent.status == "unsupported" and absent.candidates == ()
