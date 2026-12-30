from dataclasses import replace

import pytest

from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraph,
    EndpointCapability,
    FieldMappingCapability,
    SemanticRecordCapability,
    build_capability_graph,
)
from alertissimo.dsl.capability_validation import SurfaceCapabilityValidationError
from alertissimo.dsl import (
    SurfaceCapabilityStatus,
    parse_surface_script,
    validate_surface_capabilities,
)


class _FakeSemanticPaths:
    record_types = frozenset(
        {
            "summary",
            "lightcurve",
            "crossmatch",
            "classification",
            "color_magnitude",
            "data_product",
        }
    )

    def is_valid(self, semantic_path: str) -> bool:
        return True


def _endpoint(
    broker: str,
    origin: str,
    endpoint: str,
    *operations: str,
    params: tuple[str, ...] = (),
    server_filters: tuple[str, ...] = (),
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


def _graph() -> CapabilityGraph:
    # Synthetic generic discovery keeps these tests focused on requirements.
    # Lookup-only production endpoints are covered by candidate-resolver tests.
    endpoints = (
        _endpoint("fink", "lsst", "objects", "object_summary", "object_search"),
        _endpoint("fink", "lsst", "conesearch", "spatial_search"),
        _endpoint("fink", "lsst", "sources", "lightcurve"),
        _endpoint("fink", "ztf", "objects", "object_summary", "object_search"),
        _endpoint("antares", "ztf", "object", "object_lookup", "object_search"),
        _endpoint("antares", "ztf", "cone", "cone_search"),
        _endpoint("lasair", "ztf", "object", "object_lookup", "object_search"),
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
    # The scoped classifier tests ask whether this same discovery response can
    # evaluate class/probability locally. Record names and server parameter names
    # alone do not prove those leaves; declare the synthetic returned fields too.
    classification_fields = tuple(FieldMappingCapability(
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
        _record("fink", "lsst", "summary@lsst:fink", "objects", "conesearch"),
        _record("fink", "lsst", "classification@fink", "objects"),
        _record("fink", "ztf", "summary@ztf:fink", "objects"),
        _record("antares", "ztf", "summary@ztf:antares", "object", "cone"),
        _record("antares", "ztf", "crossmatch@gaia_dr3:antares", "object"),
        _record("lasair", "ztf", "summary@ztf:lasair", "object"),
        _record("lasair", "ztf", "crossmatch@{producer}:lasair", "object"),
        _record("alerce", "lsst", "summary@lsst:alerce", "query_objects"),
        _record(
            "alerce",
            "lsst",
            "classification@{producer}:alerce",
            "query_objects",
            fields=tuple(field.relative_field_path for field in classification_fields),
        ),
    )
    return CapabilityGraph(
        endpoint_capabilities=endpoints,
        payload_capabilities=(),
        field_mapping_capabilities=classification_fields,
        transform_capabilities=(),
        semantic_record_capabilities=records,
    )


def _validate(script: str):
    return validate_surface_capabilities(
        parse_surface_script(script),
        graph=_graph(),
        semantic_paths=_FakeSemanticPaths(),
    )


def test_requirement_inherits_default_broker_and_matches_qualified_record():
    report = _validate(
        "objects from ztf via antares\nfetch crossmatch from gaia_dr3\n"
    )

    requirement = next(
        check for check in report.checks if check.subject == "requirement"
    )
    assert report.status is SurfaceCapabilityStatus.SUPPORTED
    assert requirement.origin == "ztf"
    assert requirement.broker == "antares"
    assert requirement.producer == "gaia_dr3"
    assert {
        evidence.semantic_record_type for evidence in requirement.evidence
    } == {"crossmatch@gaia_dr3:antares"}


def test_requirement_via_overrides_broker_but_never_candidate_origin():
    report = _validate(
        "objects from ztf via fink\nfetch crossmatch from gaia_dr3 via antares\n"
    )

    requirement = next(
        check for check in report.checks if check.subject == "requirement"
    )
    assert requirement.status is SurfaceCapabilityStatus.SUPPORTED
    assert requirement.origin == "ztf"
    assert requirement.broker == "antares"
    assert {evidence.origin for evidence in requirement.evidence} == {"ztf"}


def test_missing_qualified_producer_is_unsupported():
    report = _validate(
        "objects from ztf via antares\nfetch crossmatch from erosita\n"
    )

    requirement = next(
        check for check in report.checks if check.subject == "requirement"
    )
    assert requirement.status is SurfaceCapabilityStatus.UNSUPPORTED
    assert report.status is SurfaceCapabilityStatus.UNSUPPORTED


def test_dynamic_crossmatch_producer_mapping_remains_deferred_not_wildcard():
    report = _validate(
        "objects from ztf via lasair\nfetch crossmatch from gaia_dr3\n"
    )

    requirement = next(
        check for check in report.checks if check.subject == "requirement"
    )
    assert requirement.status is SurfaceCapabilityStatus.DEFERRED
    assert "dynamic producer mapping" in requirement.reason
    assert requirement.evidence == ()


def test_dynamic_classification_producer_is_supported_with_explicit_classifier_selector():
    from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
    surface = parse_surface_script(
        "objects from lsst via alerce\n"
        'fetch classification from lc_classifier where best.class = "SN" AND '
        "best.probability >= 0.8\n"
    )
    report = validate_surface_capabilities(surface, graph=build_capability_graph())

    requirement = next(
        check for check in report.checks if check.subject == "requirement"
    )
    assert report.status is SurfaceCapabilityStatus.SUPPORTED
    assert requirement.status is SurfaceCapabilityStatus.SUPPORTED
    assert requirement.producer == "lc_classifier"
    assert {
        evidence.semantic_record_type for evidence in requirement.evidence
    } == {"classification@{producer}:alerce"}


def test_capability_validation_refuses_scoped_classifier_leaf_absent_from_all_mappings():
    graph = _graph()
    graph = replace(graph, field_mapping_capabilities=tuple(
        field for field in graph.field_mapping_capabilities if field.relative_field_path != "best.probability"
    ))
    with pytest.raises(SurfaceCapabilityValidationError, match="undeliverable_condition_path"):
        validate_surface_capabilities(parse_surface_script(
            "objects from lsst via alerce\n"
            'fetch classification from lc_classifier where best.class = "SN" AND best.probability >= 0.8\n'
        ), graph=graph, semantic_paths=_FakeSemanticPaths())


def test_fully_qualified_scoped_where_preserves_classification_capability():
    from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
    source = ("objects from lsst via alerce\n"
              'fetch classification from lc_classifier where classification@lc_classifier.best.class = "SN" and '
              "classification@lc_classifier.best.probability >= 0.8\n")
    report = validate_surface_capabilities(parse_surface_script(source), graph=build_capability_graph())

    requirements = [
        check for check in report.checks if check.subject == "requirement"
    ]
    assert len(requirements) == 1
    assert requirements[0].producer == "lc_classifier"
    assert requirements[0].status is SurfaceCapabilityStatus.SUPPORTED


def test_unowned_lightcurve_uses_the_shared_ir_compatibility_resolver():
    report = _validate("objects from lsst via fink\nfetch lightcurve\n")

    requirement = next(
        check for check in report.checks if check.subject == "requirement"
    )
    assert requirement.status is SurfaceCapabilityStatus.SUPPORTED
    assert requirement.evidence[0].endpoints == ("sources",)


@pytest.mark.parametrize(
    ("origin", "broker", "endpoint"),
    [
        ("lsst", "lasair", "object"),
        ("ztf", "antares", "get_by_ztf_object_id"),
        ("lsst", "antares", "get_by_lsst_dia_object_id"),
    ],
)
def test_provider_object_histories_support_dsl_lightcurve_requirements(
    origin, broker, endpoint
):
    report = validate_surface_capabilities(
        parse_surface_script(
            f"objects from {origin} via {broker}\nfetch lightcurve via {broker}\n"
        ),
        graph=build_capability_graph(),
        semantic_paths=_FakeSemanticPaths(),
    )
    requirement = next(
        check for check in report.checks if check.subject == "requirement"
    )
    assert requirement.status is SurfaceCapabilityStatus.SUPPORTED
    assert requirement.evidence[0].endpoints == (endpoint,)


def test_unregistered_local_classifier_is_rejected_before_capability_validation():
    with pytest.raises(SurfaceCapabilityValidationError, match="unknown_local_classifier"):
        _validate("objects from ztf via antares\nderive classification using alertissimo:clasMeV2\n")


def test_inside_requires_registered_spatial_object_capability():
    report = _validate(
        "objects from lsst via fink\ninside (34, 33, 0.5deg)\n"
    )

    candidate = next(
        check for check in report.checks if check.subject == "candidates"
    )
    assert candidate.status is SurfaceCapabilityStatus.SUPPORTED
    assert candidate.evidence[0].endpoints == ("conesearch",)


def test_each_fixed_candidate_origin_is_checked_independently():
    report = _validate("objects from lsst, ztf via antares\n")

    candidates = [
        check for check in report.checks if check.subject == "candidates"
    ]
    assert [(check.origin, check.status) for check in candidates] == [
        ("lsst", SurfaceCapabilityStatus.UNSUPPORTED),
        ("ztf", SurfaceCapabilityStatus.SUPPORTED),
    ]


def test_match_counterpart_checks_external_origin_without_mutating_candidates():
    report = _validate(
        "objects from lsst via fink\n"
        "match from icecube on position within 2deg\n"
    )

    counterpart = next(
        check for check in report.checks if check.subject == "match_counterpart"
    )
    local = next(
        check for check in report.checks if check.subject == "match_local"
    )
    assert counterpart.origin == "icecube"
    assert counterpart.status is SurfaceCapabilityStatus.DEFERRED
    assert local.status is SurfaceCapabilityStatus.DEFERRED


def test_real_registry_exposes_exact_gaia_crossmatch_via_antares_ztf():
    graph = build_capability_graph()
    surface = parse_surface_script(
        "objects from ztf via antares\nfetch crossmatch from gaia_dr3\n"
    )

    report = validate_surface_capabilities(surface, graph=graph)

    requirement = next(
        check for check in report.checks if check.subject == "requirement"
    )
    assert requirement.status is SurfaceCapabilityStatus.SUPPORTED
    assert "crossmatch@gaia_dr3:antares" in {
        evidence.semantic_record_type for evidence in requirement.evidence
    }


def test_real_registry_rejects_unregistered_erosita_crossmatch_via_antares():
    graph = build_capability_graph()
    surface = parse_surface_script(
        "objects from ztf via antares\nfetch crossmatch from erosita\n"
    )

    report = validate_surface_capabilities(surface, graph=graph)

    requirement = next(
        check for check in report.checks if check.subject == "requirement"
    )
    assert requirement.status is SurfaceCapabilityStatus.UNSUPPORTED


def test_real_alerce_lsst_classifier_selector_supports_scoped_classification():
    graph = build_capability_graph()
    surface = parse_surface_script(
        "objects from lsst via alerce\n"
        'fetch classification from lc_classifier where best.class = "SN" AND '
        "best.probability >= 0.8\n"
    )

    report = validate_surface_capabilities(surface, graph=graph)

    requirement = next(
        check for check in report.checks if check.subject == "requirement"
    )
    assert requirement.status is SurfaceCapabilityStatus.SUPPORTED
    assert requirement.producer == "lc_classifier"


@pytest.mark.parametrize("clause,subject,reason", [
    ("match within 3d on position inside 1arcsec", "match_local", "object-level time anchors"),
])
def test_surface_reports_unexecutable_intent_as_deferred(clause, subject, reason):
    graph = build_capability_graph()
    report = validate_surface_capabilities(parse_surface_script(
        "objects ZTF20abc from ztf via alerce\n" + clause), graph=graph)
    check, = (check for check in report.checks if check.subject == subject)
    assert check.status is SurfaceCapabilityStatus.DEFERRED
    assert reason in check.reason and check.clause_index == 0


def test_executable_local_match_is_supported_by_the_same_runtime_contract():
    report = validate_surface_capabilities(parse_surface_script(
        "objects ZTF20abc from ztf via alerce\nmatch on position inside 1arcsec"),
        graph=build_capability_graph())
    check, = (check for check in report.checks if check.subject == "match_local")
    assert check.status is SurfaceCapabilityStatus.SUPPORTED


@pytest.mark.parametrize("direction", ["", " asc", " desc"])
def test_retained_ranked_by_is_outside_beta_and_explains_derive_then_order(direction):
    """Parsing preserves future intent; beta admission never promises execution."""
    from alertissimo.api import validate_dsl
    from alertissimo.dsl import RankedByClause, SurfaceLoweringError, lower_surface

    text = "objects ZTF20abc from ztf via alerce\nranked by chance coincidence" + direction
    surface = parse_surface_script(text)
    clause, = surface.clauses
    assert isinstance(clause, RankedByClause)
    assert clause.criterion == "chance coincidence"
    message = ("not part of the beta DSL; derive with `derive <product> using <method>`, "
               "then sort with `order by <attribute path>`")
    validation = validate_dsl(text, continue_from=None)
    assert not validation.is_runnable
    assert message in str(validation.lowering_error)
    ranking, = (check for check in validation.capabilities.checks if check.subject == "ranking")
    assert ranking.status is SurfaceCapabilityStatus.UNSUPPORTED
    assert message in ranking.reason
    with pytest.raises(SurfaceLoweringError, match="not part of the beta DSL"):
        lower_surface(surface)


@pytest.mark.parametrize('tail,stage,reason', [
    ('filter count(lightcurve.points as p where p.photometry.g.psf.mag < 19) >= 1', 'parse', 'expression syntax'),
    ('filter count(lightcurve.points where abs(photometry.g.psf.mag) < 19mag) >= 1',
     'parse', 'expression syntax'),
    ('filter count(lightcurve.points where any lightcurve.points.time.mjd > 60000) >= 1',
     'semantic', 'value quantifiers require an absolute collection'),
    ('match within 3d on position inside 1arcsec', 'lowering', 'time anchors'),
    ('match from icecube on position inside 1arcsec', 'lowering', 'counterpart'),
    ('order by summary.detection_count desc\nlimit 10', 'parse', 'unknown DSL clause'),
    ('ranked by chance coincidence', 'lowering', 'not part of the beta DSL'),
])
def test_post_beta_boundary_never_reaches_provider_execution(tail, stage, reason):
    from alertissimo.api import execute_dsl, validate_dsl
    from alertissimo.dsl import DSLParseError, SurfaceLoweringError

    class NoCalls:
        def execute(self, *args, **kwargs):
            pytest.fail('a post-beta program must be rejected before provider calls')

    base = 'objects ZTF18abbuksn from ztf via alerce\nfetch lightcurve via alerce\n'
    assert validate_dsl(base, continue_from=None).is_runnable
    source = base + tail
    result = validate_dsl(source, continue_from=None)
    assert not result.is_runnable
    error = (result.parse_error if stage == 'parse' else
             result.semantic.errors if stage == 'semantic' else result.lowering_error)
    assert reason in str(error)
    with pytest.raises((DSLParseError, SurfaceLoweringError)):
        execute_dsl(source, executor=NoCalls(), continue_from=None)



def test_collection_arithmetic_requires_both_fields_on_the_lightcurve_route():
    from alertissimo.api import validate_dsl

    base = 'objects ZTF18abbuksn from ztf via alerce\nfetch lightcurve via alerce\n'
    supported = validate_dsl(
        base + 'filter count(lightcurve.points where photometry.g.psf.mag < 20mag - 1mag) >= 1',
        continue_from=None,
    )
    assert supported.is_runnable, supported.lowering_error

    missing_flux = validate_dsl(
        base + 'filter count(lightcurve.points where photometry.g.psf.flux > 5 * photometry.g.psf.flux.error) >= 1',
        continue_from=None,
    )
    assert missing_flux.parse_error is None
    assert not missing_flux.semantic.errors
    assert not missing_flux.is_runnable
    check, = missing_flux.capabilities.checks
    assert check.status == SurfaceCapabilityStatus.DEFERRED
    assert "'ztf: lightcurve@*:alerce.points.photometry.g.psf.flux'" in check.reason
    assert 'lightcurve@*:alerce.points.photometry.g.psf.flux.error' in check.reason
