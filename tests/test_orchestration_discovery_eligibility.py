"""Discovery aliases and mandatory physical inputs cannot invent IR translations."""

from datetime import timedelta

import pytest
import yaml
from pydantic import ValidationError

from alertissimo.data_layer.execution import EndpointRegistry, RegistryEndpointExecutor, TransportResult
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.orchestration.binding import bind_endpoint
from alertissimo.orchestration.ir import ComparisonPredicate, PredicateLiteral, SemanticReference, Source
from stored_ir_fixtures import stored_search as SemanticSearchStep
from stored_ir_fixtures import stored_time_context as TimeContext
from alertissimo.orchestration.ir.steps import is_semantic_search, with_condition
from alertissimo.orchestration.planner import PlanningDeferredError, UnsupportedStepError, plan_step
from alertissimo.orchestration.validation import candidate_capabilities, validate_step_capabilities


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def search(broker="example", origin="survey", **kwargs):
    return SemanticSearchStep(semantic_type="summary", sources=[Source(broker=broker, origin=origin)], **kwargs)


def test_fink_rubin_discovery_requires_a_named_tag_before_binding(graph):
    step = search("fink", "lsst")
    evidence = validate_step_capabilities(step, graph)
    assert evidence.status == "deferred"
    assert "intrinsic discovery requires classification@most_likely_sn:fink.assessment.tag.flag = true" in (
        evidence.source_results[0].reason
    )
    assert not candidate_capabilities(step, graph)
    with pytest.raises(PlanningDeferredError, match="intrinsic discovery requires classification@"):
        plan_step(step, graph)


def test_antares_lsst_still_requires_an_authored_coordinate_condition(graph):
    step = search("antares", "lsst")
    assert validate_step_capabilities(step, graph).status == "deferred"
    with pytest.raises(PlanningDeferredError, match="eligible predicate assignment"):
        plan_step(step, graph)
    predicate = ComparisonPredicate(left=SemanticReference(semantic_type="summary",field_path="position.ra"),
                                    operator=">=",right=PredicateLiteral(value=50))
    assert plan_step(with_condition(step, predicate), graph)[0].endpoint == "search"


@pytest.mark.parametrize("windowed", [False, True], ids=["physical-defaults", "within"])
def test_owned_fink_discovery_requires_an_eligible_class_before_planning(graph, windowed):
    context = TimeContext(window=timedelta(days=7), relative_to="now") if windowed else None
    step = search("fink", "ztf", time_context=context)
    recipes = graph.query_recipes(broker="fink", origin="ztf", op="semantic_search")
    assert {recipe.calls[0].endpoint for recipe in recipes} == {"latests", "anomaly"}
    evidence = validate_step_capabilities(step, graph)
    assert evidence.status == "deferred"
    assert "required physical parameters ('class',)" in evidence.source_results[0].reason
    assert "eligible predicate assignment" in evidence.source_results[0].reason
    assert not candidate_capabilities(step, graph)
    with pytest.raises(PlanningDeferredError, match="required physical parameters.*class"):
        plan_step(step, graph)

    # The translation exists. Supplying its required scientific input must
    # activate the declared recipe rather than a legacy specialized population.
    predicate = ComparisonPredicate(
        left=SemanticReference(semantic_type="classification", field_path="best.class"),
        operator="=", right=PredicateLiteral(value="SN candidate"),
    )
    supplied = with_condition(step, predicate)
    admitted = validate_step_capabilities(supplied, graph)
    assert admitted.status == "supported"
    recipe, = admitted.source_results[0].recipes
    assert recipe in recipes
    assert (recipe.time_selection is not None) == windowed
    plan, = plan_step(supplied, graph)
    assert plan.endpoint == "latests"
    assert plan.predicate_realization.params == {"class": "SN candidate"}
    assert plan.predicate_realization.residual == predicate
    assert (plan.time_selection is not None) == windowed
    if windowed:
        assert plan.time_selection.mode == "detection"
        assert plan.time_selection.method == "native"
        assert plan.time_selection.complete


def test_lasair_rubin_does_not_invent_an_unbounded_sql_condition(graph):
    step = search("lasair", "lsst")
    assert validate_step_capabilities(step, graph).status == "deferred"
    with pytest.raises(PlanningDeferredError, match="eligible predicate assignment"):
        plan_step(step, graph)


def test_wildcard_discovery_cannot_reintroduce_ineligible_legacy_aliases(graph):
    step = SemanticSearchStep(semantic_type="summary", sources=[Source(origin="lsst")])
    evidence = validate_step_capabilities(step, graph)
    assert evidence.status == "supported"
    assert {(item.broker, item.endpoint) for item in evidence.candidates} == {("alerce", "query_objects")}
    plan, = plan_step(step, graph)
    assert (plan.broker, plan.origin, plan.endpoint) == ("alerce", "lsst", "query_objects")


def test_declared_source_is_not_dropped_when_another_source_is_feasible(graph):
    step = SemanticSearchStep(semantic_type="summary", sources=[
        Source(broker="alerce", origin="lsst"), Source(broker="antares", origin="lsst"),
    ])
    evidence = validate_step_capabilities(step, graph)
    assert evidence.status == "deferred"
    assert [result.status for result in evidence.source_results] == ["supported", "deferred"]
    with pytest.raises(PlanningDeferredError, match="broker=antares.*required physical parameters.*query"):
        plan_step(step, graph)


def local_contract(tmp_path, *, params=None, operations=("object_search",), fixed=None, transport=None, recipe=None):
    root = tmp_path / "providers"
    destination = root / "example" / "survey"
    destination.mkdir(parents=True)
    identity = {"broker": "example", "origin": "survey"}
    documents = {
        "endpoints.yaml": {
            **identity, "base_url": "https://example.invalid",
            "transport_defaults": {"fixed_params": fixed or {}},
            "endpoints": {"discover": {
                "path": "/discover", "method": "POST", "operation_types": list(operations),
                "params": params or {}, "transport": transport or {}, "output": {"type": "array"},
            }},
        },
        "mappings.yaml": {
            **identity, "payloads": {"discover": {"path": "[]"}},
            "mappings": {"summary@survey:example.identity.object_id": ["discover#oid"]},
        },
        "unmapped_fields.yaml": {},
    }
    if recipe is not None:
        documents["capabilities.yaml"] = {
            **identity, "recipes": {"semantic_search": [{"calls": [{"endpoint": "discover", "params": recipe}]}]},
        }
    for filename, doc in documents.items():
        (destination / filename).write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return root, build_capability_graph(root)


def test_parameter_free_specialized_population_needs_an_authored_recipe(tmp_path):
    _, graph = local_contract(tmp_path, operations=("anomaly_search", "alert_search"))
    assert validate_step_capabilities(search(), graph).status == "deferred"
    with pytest.raises(PlanningDeferredError, match="specialized search populations"):
        plan_step(search(), graph)


def test_mandatory_query_input_is_not_inferred_from_a_generic_operation_tag(tmp_path):
    _, graph = local_contract(tmp_path, params={"query": {"type": "dict", "required": True}})
    endpoint, = graph.endpoint_capabilities
    assert endpoint.required_params == ("query",)
    with pytest.raises(PlanningDeferredError, match="physical inputs.*query"):
        plan_step(search(), graph)


def test_authored_recipe_can_supply_the_mandatory_physical_input(tmp_path):
    query = {"query": {"match_all": {}}}
    root, graph = local_contract(
        tmp_path, params={"query": {"type": "dict", "required": True}},
        recipe={"query": {"value": query}},
    )
    assert graph.endpoint_capabilities[0].required_params == ("query",)
    assert validate_step_capabilities(search(), graph).status == "supported"
    plan, = plan_step(search(), graph)
    assert bind_endpoint(search(), plan, EndpointRegistry(root)).params == {"query": query}


def test_physical_defaults_are_not_missing_caller_inputs(tmp_path):
    root, graph = local_contract(
        tmp_path,
        params={
            "query": {"type": "dict", "required": True},
            "limit": {"type": "integer", "required": True, "default": 0},
            "count": {"type": "boolean", "required": True, "default": False},
            "format": {"type": "string", "required": True},
        },
        fixed={"query": {"scope": "declared"}, "format": "csv"},
        transport={"fixed_params": {"format": "json"}},
    )
    assert graph.endpoint_capabilities[0].required_params == ()
    plan, = plan_step(search(), graph)
    registry = EndpointRegistry(root)
    bound = bind_endpoint(search(), plan, registry)

    class CaptureTransport:
        def execute(self, spec, params):
            self.params = dict(params)
            return TransportResult(payload=[])

    transport = CaptureTransport()
    result = RegistryEndpointExecutor(registry, transports={"rest": transport}).execute(
        plan.broker, plan.origin, plan.endpoint, params=bound.params,
    )
    assert transport.params == {
        "query": {"scope": "declared"}, "limit": 0, "count": False, "format": "json",
    }
    assert result.execution_provenance.params == transport.params


@pytest.mark.parametrize("kwargs", [
    {"criteria": {"query": {"match_all": {}}}},
    {"time_context": TimeContext(window=timedelta(days=1))},
])
def test_legacy_discovery_does_not_discard_untranslated_ir_inputs(kwargs):
    with pytest.raises(ValidationError, match="cannot migrate|relative time requires"):
        search(**kwargs)
