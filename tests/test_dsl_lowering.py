from datetime import timedelta

import pytest

from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraph,
    EndpointCapability,
    FieldMappingCapability,
    SemanticRecordCapability,
)
from alertissimo.dsl import (
    SurfaceLoweringError,
    compile_surface,
    compile_surface_to_ir,
    lower_surface,
    lower_surface_to_ir,
    parse_surface_script,
)
from alertissimo.orchestration.ir import (
    BooleanPredicate,
    ClassifyStep,
    DeriveColorMagnitudeStep,
    ComparisonPredicate,
    PruneStep,
    RetrieveClassificationStep,
    RetrieveCrossmatchStep,
    RetrieveLightcurveStep,
    RetrievePopulationStep,
    MatchStep,
    PredicateLiteral,
    RecencyStep,
    SemanticReference,
    Source,
    WorkflowIR,
)


class _FakeSemanticPaths:
    record_types = frozenset(
        {
            "summary",
            "measurement",
            "lightcurve",
            "crossmatch",
            "classification",
            "color_magnitude",
            "color_color",
            "spectrum",
            "data_product",
        }
    )

    def is_valid(self, semantic_path: str) -> bool:
        # The validator retains producer/channel qualifiers for rename checks.
        # This stub models only structural field availability, like the ontology.
        head, _, field = semantic_path.partition(".")
        return head.partition("@")[0] + "." + field in {
            "summary.time.last_mjd",
            "classification.best.class",
            "classification.best.probability",
        }


def _endpoint(
    broker: str,
    origin: str,
    endpoint: str,
    *operations: str,
    params: tuple[str, ...] = (),
    server_filters: tuple[str, ...] = (),
    binding_roles: tuple[str, ...] = (),
    collection_binding_roles: tuple[str, ...] = (),
) -> EndpointCapability:
    return EndpointCapability(
        broker=broker,
        origin=origin,
        endpoint=endpoint,
        path=f"/{endpoint}",
        method="GET",
        operation_types=tuple(operations),
        params=params,
        server_filters=server_filters,
        projection_param=None,
        supports_projection=False,
        output_type="array",
        binding_roles=binding_roles,
        collection_binding_roles=collection_binding_roles,
    )


def _record(
    broker: str,
    origin: str,
    semantic_record_type: str,
    *endpoints: str,
    fields: tuple[str, ...] = (),
) -> SemanticRecordCapability:
    return SemanticRecordCapability(
        broker=broker,
        origin=origin,
        semantic_record_type=semantic_record_type,
        endpoints=tuple(endpoints),
        fields=fields,
    )


def _supported_graph() -> CapabilityGraph:
    endpoints = (
        _endpoint("antares", "ztf", "cone", "spatial_search"),
        _endpoint("antares", "ztf", "object", "object_lookup"),
    )
    records = (
        _record("antares", "ztf", "summary@ztf:antares", "cone", "object"),
        _record("antares", "ztf", "crossmatch@gaia_dr3:antares", "object"),
    )
    return CapabilityGraph(endpoints, (), (), (), records)


def test_explicit_identifier_population_lowers_to_typed_lookup_step():
    workflow = lower_surface_to_ir(
        parse_surface_script(
            "objects ZTF20abc, ZTF21def from ztf via lasair\n"
            "fetch lightcurve via fink\n"
        ),
        semantic_paths=_FakeSemanticPaths(),
    )

    lookup = workflow.steps[0]
    assert isinstance(lookup, RetrievePopulationStep)
    assert lookup.target.ids == ["ZTF20abc", "ZTF21def"]
    assert lookup.target.kind == "object"
    assert [(source.broker, source.origin) for source in lookup.sources] == [
        ("lasair", "ztf")
    ]


def test_alert_spelling_lowers_to_alert_lookup_before_capability_planning():
    workflow = lower_surface_to_ir(
        parse_surface_script("alert 123456 from ztf via fink\n"),
        semantic_paths=_FakeSemanticPaths(),
    )
    lookup = workflow.steps[0]
    assert isinstance(lookup, RetrievePopulationStep)
    assert lookup.target.ids == ["123456"]
    assert lookup.target.kind == "alert"


def _dynamic_crossmatch_graph() -> CapabilityGraph:
    endpoints = (
        _endpoint("lasair", "ztf", "cone", "cone_search"),
        _endpoint("lasair", "ztf", "object", "object_lookup"),
    )
    records = (
        _record("lasair", "ztf", "summary@ztf:lasair", "cone", "object"),
        _record("lasair", "ztf", "crossmatch@{producer}:lasair", "object"),
    )
    return CapabilityGraph(endpoints, (), (), (), records)


def _alerce_graph() -> CapabilityGraph:
    endpoints = (
        _endpoint(
            "alerce",
            "lsst",
            "query_objects",
            "object_search",
            "classification_filter",
            params=("classifier", "class_name", "probability"),
            server_filters=("classifier", "class_name", "probability"),
        ),
    )
    # Local verification requires returned leaf mappings, as well as the record
    # family and the server's classifier-selector parameter.
    fields = tuple(FieldMappingCapability(
        broker="alerce", origin="lsst",
        semantic_path=f"classification@{{producer}}:alerce.{path}",
        semantic_record_type="classification@{producer}:alerce", relative_field_path=path,
        payload_key="query_objects", raw_field=raw, raw_ref=f"query_objects#{raw}",
        endpoint="query_objects", payload_path="[]",
    ) for path, raw in (
        ("best.class", "class_name"), ("best.probability", "probability"),
        ("provenance.producer.name", "classifier"),
    ))
    records = (
        _record("alerce", "lsst", "summary@lsst:alerce", "query_objects"),
        _record(
            "alerce",
            "lsst",
            "classification@{producer}:alerce",
            "query_objects",
            fields=tuple(field.relative_field_path for field in fields),
        ),
    )
    return CapabilityGraph(endpoints, (), fields, (), records)


def _lower(script: str):
    return lower_surface(
        parse_surface_script(script),
        semantic_paths=_FakeSemanticPaths(),
    )


def _assert_reference_literal(
    predicate,
    *,
    semantic_type: str,
    field_path: str,
    operator: str,
    value,
    producer: str | None = None,
    channel: str | None = None,
):
    assert isinstance(predicate, ComparisonPredicate)
    assert predicate.operator == operator
    assert predicate.left == SemanticReference(
        semantic_type=semantic_type,
        field_path=field_path,
        producer=producer,
        channel=channel,
    )
    assert predicate.right == PredicateLiteral(value=value)


def test_latest_lowers_to_recency_after_the_population():
    compilation = _lower(
        """objects from lsst, ztf via fink
within 7d
latest 100
"""
    )

    search, latest = compilation.workflow.steps
    assert isinstance(search, RetrievePopulationStep)
    assert [(source.origin, source.broker) for source in search.sources] == [
        ("lsst", "fink"),
        ("ztf", "fink"),
    ]
    assert search.interval.start.offset == -timedelta(days=7)
    assert search.interval.start.anchor.kind == "now"
    assert latest == RecencyStep(count=100)


def test_inside_lowers_to_summary_cone_search_with_selection_and_radius_conversion():
    compilation = _lower(
        """objects from lsst via fink
inside (34, 33, 0.5deg)
latest 25
"""
    )

    step = compilation.workflow.steps[0]
    assert isinstance(step, RetrievePopulationStep)
    assert step.semantic_type == "summary"
    assert step.cone.radius.value == 1800.0
    assert compilation.workflow.steps[-1] == RecencyStep(count=25)
    assert step.sources[0].origin == "lsst"
    assert step.sources[0].broker == "fink"


def test_inside_without_unit_is_rejected_instead_of_guessing():
    with pytest.raises(SurfaceLoweringError) as exc:
        _lower("objects from lsst\ninside (34, 33, 0.5)\n")

    assert exc.value.code == "ambiguous_angle_unit"


def test_order_by_lowers_only_to_result_view_not_workflow_step():
    compilation = _lower(
        "objects from lsst\norder by summary.time.last_mjd desc\n"
    )

    assert len(compilation.workflow.steps) == 1
    assert isinstance(compilation.workflow.steps[0], RetrievePopulationStep)
    assert compilation.view.order_by[0].expression == "summary@lsst.time.last_mjd"
    assert compilation.view.order_by[0].direction == "desc"


def test_workflow_only_compatibility_helper_refuses_to_drop_result_view():
    surface = parse_surface_script(
        "objects from lsst\norder by summary.time.last_mjd desc\n"
    )

    with pytest.raises(SurfaceLoweringError) as exc:
        lower_surface_to_ir(surface, semantic_paths=_FakeSemanticPaths())

    assert exc.value.code == "result_view_present"


def test_general_where_is_candidate_search_predicate_not_filter_step():
    compilation = _lower(
        "objects from lsst\nwhere summary.time.last_mjd > 60000\n"
    )

    assert len(compilation.workflow.steps) == 1
    search = compilation.workflow.steps[0]
    assert isinstance(search, RetrievePopulationStep)
    _assert_reference_literal(
        search.where,
        semantic_type="summary",
        field_path="time.last_mjd",
        operator=">",
        value=60000,
    )


@pytest.mark.parametrize("production_ontology", [False, True])
def test_scoped_classification_preserves_retrieval_and_condition_stage(production_ontology):
    from alertissimo.data_layer.semantic_model import SemanticPathModel
    paths = SemanticPathModel.from_ontology() if production_ontology else _FakeSemanticPaths()
    compilation = lower_surface(parse_surface_script(
        "objects from lsst via alerce\n"
        'fetch classification from lc_classifier where best.class = "SN" AND '
        "best.probability >= 0.8\n"
    ), semantic_paths=paths)

    assert [type(step) for step in compilation.workflow.steps] == [
        RetrievePopulationStep,
        RetrieveClassificationStep,
    ]
    search = compilation.workflow.steps[0]
    condition = search.where
    assert isinstance(condition, BooleanPredicate)
    assert condition.operator == "and"
    _assert_reference_literal(
        condition.operands[0],
        semantic_type="classification",
        field_path="best.class",
        operator="=",
        value="SN",
        producer="lc_classifier",
        channel="alerce",
    )
    _assert_reference_literal(
        condition.operands[1],
        semantic_type="classification",
        field_path="best.probability",
        operator=">=",
        value=0.8,
        producer="lc_classifier",
        channel="alerce",
    )
    classification = compilation.workflow.steps[1]
    assert classification.where is None and classification.evidence_for == 0
    assert classification.classifier == "lc_classifier"
    assert [(source.origin, source.broker) for source in classification.sources] == [
        ("lsst", "alerce")
    ]


def test_inline_with_where_has_scoped_filter_semantics():
    compilation = _lower(
        "objects from lsst via alerce\n"
        'fetch classification from lc_classifier where best.class = "LPV" AND '
        "best.probability >= 0.8\n"
    )

    condition = compilation.workflow.steps[0].where
    assert isinstance(condition, BooleanPredicate)
    _assert_reference_literal(
        condition.operands[0],
        semantic_type="classification",
        field_path="best.class",
        operator="=",
        value="LPV",
        producer="lc_classifier",
        channel="alerce",
    )
    classification = compilation.workflow.steps[1]
    assert classification.classifier == "lc_classifier"
    assert classification.where is None and classification.evidence_for == 0


def test_fully_qualified_filter_uses_explicit_classification_requirement():
    compilation = _lower(
        "objects from lsst via alerce\n"
        "fetch classification from lc_classifier\n"
        'filter classification@lc_classifier.best.class = "SN" and '
        "classification@lc_classifier.best.probability >= 0.8\n"
    )

    assert [type(step) for step in compilation.workflow.steps] == [
        RetrievePopulationStep,
        RetrieveClassificationStep,
    ]
    condition = compilation.workflow.steps[-1].where
    assert isinstance(condition, BooleanPredicate)
    _assert_reference_literal(
        condition.operands[0],
        semantic_type="classification",
        field_path="best.class",
        operator="=",
        value="SN",
        producer="lc_classifier",
        channel="alerce",
    )
    assert compilation.workflow.steps[1].classifier == "lc_classifier"


def test_explicit_with_deduplicates_repeating_the_same_product():
    compilation = _lower(
        "objects from lsst via alerce\n"
        'fetch classification from lc_classifier where best.class = "SN"\n'
        "fetch classification from lc_classifier\n"
    )

    assert sum(
        isinstance(step, RetrieveClassificationStep)
        for step in compilation.workflow.steps
    ) == 1


def test_second_pass_scoped_with_enriches_then_filters_current_candidates():
    compilation = _lower(
        "objects from lsst via alerce\n"
        "filter summary.time.last_mjd > 60000\n"
        'fetch classification from lc_classifier where best.class = "SN" AND '
        "best.probability >= 0.8\n"
    )

    assert [type(step) for step in compilation.workflow.steps] == [
        RetrievePopulationStep,
        RetrieveClassificationStep,
    ]
    first_filter = compilation.workflow.steps[0]
    _assert_reference_literal(
        first_filter.where,
        semantic_type="summary",
        field_path="time.last_mjd",
        operator=">",
        value=60000,
    )
    scoped_filter = compilation.workflow.steps[-1]
    assert isinstance(scoped_filter.where, BooleanPredicate)
    _assert_reference_literal(
        scoped_filter.where.operands[0],
        semantic_type="classification",
        field_path="best.class",
        operator="=",
        value="SN",
        producer="lc_classifier",
        channel="alerce",
    )


def test_with_crossmatch_preserves_fixed_origin_and_local_broker_override():
    compilation = _lower(
        "objects from lsst via fink\n"
        "fetch crossmatch from gaia_dr3 via antares\n"
    )

    step = compilation.workflow.steps[1]
    assert isinstance(step, RetrieveCrossmatchStep)
    assert step.catalog == "gaia_dr3"
    assert [(source.origin, source.broker) for source in step.sources] == [
        ("lsst", "antares")
    ]


def test_classification_using_method_lowers_to_local_classify():
    compilation = _lower(
        "objects from ztf via antares\n"
        "derive classification using alertissimo:clasMeV2\n"
    )

    _, evidence, step = compilation.workflow.steps
    assert isinstance(evidence, RetrieveLightcurveStep)
    assert evidence.evidence_for == 2
    assert isinstance(step, ClassifyStep)
    assert step.method == "alertissimo:clasMeV2"
    assert "sources" not in type(step).model_fields


def test_color_magnitude_requirement_lowers_to_local_derivation():
    compilation = _lower(
        "objects from lsst\nderive color-magnitude g-r vs r\n"
    )

    step = compilation.workflow.steps[-1]
    assert isinstance(step, DeriveColorMagnitudeStep)
    assert step.color == "g-r"
    assert step.magnitude_field == "r"


def test_match_between_candidate_origins_keeps_candidates_as_working_context():
    compilation = _lower("objects from lsst, ztf\nmatch on position inside 1arcsec\n")
    population, match = compilation.workflow.steps
    assert isinstance(match, MatchStep)
    assert [binding.set for binding in match.bindings] == [population.name, population.name]
    assert match.where.region.radius.value == 1


def test_external_match_uses_counterpart_population_without_mutating_candidates():
    compilation = _lower(
        "objects from lsst via fink\n"
        "match from ztf on position inside 2deg\n"
    )
    population, counterpart, match = compilation.workflow.steps
    assert isinstance(match, MatchStep)
    assert [(source.origin, source.broker) for source in population.sources] == [("lsst", "fink")]
    assert [(source.origin, source.broker) for source in counterpart.sources] == [("ztf", "fink")]
    assert counterpart.where is None and counterpart.target is None
    assert [binding.set for binding in match.bindings] == [population.name, counterpart.name]


def test_temporal_counterpart_matching_is_still_deferred():
    with pytest.raises(SurfaceLoweringError, match="time anchors"):
        _lower("objects from lsst via fink\nmatch from icecube within 3d on position inside 2deg\n")


def test_ranked_by_remains_preserved_but_outside_the_beta_dsl():
    with pytest.raises(SurfaceLoweringError) as exc:
        _lower("objects from lsst\nranked by followup utility\n")

    assert exc.value.code == "ranking_semantics_deferred"
    assert "not part of the beta DSL" in str(exc.value)
    assert "`derive <product> using <method>`" in str(exc.value)
    assert "`order by <attribute path>`" in str(exc.value)


def test_search_selection_classifier_and_predicate_round_trip_through_workflow_union():
    workflow = WorkflowIR(
        steps=[
            RetrievePopulationStep(
                sources=[Source(broker="alerce", origin="lsst")],
                where=ComparisonPredicate(
                    operator=">",
                    left=SemanticReference(
                        semantic_type="summary", field_path="time.last_mjd"
                    ),
                    right=PredicateLiteral(value=60000),
                ),
            ),
            RecencyStep(count=5),
            RetrieveClassificationStep(classifier="lc_classifier"),
        ]
    )

    restored = WorkflowIR.model_validate(workflow.model_dump())
    assert restored == workflow
    assert restored.steps[1] == RecencyStep(count=5)
    assert restored.steps[0].where == workflow.steps[0].where
    assert restored.steps[2].classifier == "lc_classifier"


def test_compile_supports_alerce_dynamic_classifier_when_selector_is_registered():
    from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
    surface = parse_surface_script(
        "objects from lsst via alerce\n"
        'fetch classification from lc_classifier where best.class = "SN" AND '
        "best.probability >= 0.8\n"
    )

    compilation = compile_surface(
        surface,
        graph=build_capability_graph(),
        semantic_paths=_FakeSemanticPaths(),
    )

    assert isinstance(compilation.workflow.steps[0], RetrievePopulationStep)
    assert isinstance(compilation.workflow.steps[1], RetrieveClassificationStep)
    assert compilation.workflow.steps[1].classifier == "lc_classifier"


def test_compile_runs_capabilities_before_lowering_exact_crossmatch_requirement():
    surface = parse_surface_script(
        "objects from ztf via antares\n"
        "inside (34, 33, 0.5deg)\n"
        "fetch crossmatch from gaia_dr3\n"
    )

    compilation = compile_surface(
        surface,
        graph=_supported_graph(),
        semantic_paths=_FakeSemanticPaths(),
    )

    assert isinstance(compilation.workflow.steps[0], RetrievePopulationStep)
    assert isinstance(compilation.workflow.steps[1], RetrieveCrossmatchStep)
    assert compilation.workflow.steps[1].catalog == "gaia_dr3"


def test_compile_refuses_dynamic_crossmatch_capability_that_is_only_deferred():
    surface = parse_surface_script(
        "objects from ztf via lasair\n"
        "inside (34, 33, 0.5deg)\n"
        "fetch crossmatch from gaia_dr3\n"
    )

    with pytest.raises(SurfaceLoweringError) as exc:
        compile_surface(
            surface,
            graph=_dynamic_crossmatch_graph(),
            semantic_paths=_FakeSemanticPaths(),
        )

    assert exc.value.code == "deferred_capability"


def test_compile_surface_to_ir_refuses_to_discard_order_view():
    surface = parse_surface_script(
        "objects from lsst\norder by summary.time.last_mjd desc\n"
    )

    with pytest.raises(SurfaceLoweringError) as exc:
        compile_surface_to_ir(
            surface,
            graph=CapabilityGraph((), (), (), (), ()),
            semantic_paths=_FakeSemanticPaths(),
        )

    assert exc.value.code == "unsupported_capability"
