"""Contract coverage for inactive provider recipes; no transport invocation."""

import shutil

import pytest
import yaml

from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.execution import EndpointRegistry
from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraphError, build_capability_graph,
)
from alertissimo.data_layer.runtime.recipes import (
    CallValueSource, ConstantValueSource, EncoderValueSource, StepValueSource,
)
from alertissimo.orchestration.binding import ParameterBindingError, bind_endpoint
from stored_ir_fixtures import stored_cone as ConeSearchStep
from alertissimo.orchestration.ir.steps import is_cone
from alertissimo.orchestration.runtime import EndpointPlan


def provider(tmp_path, broker="lasair", origin="ztf"):
    root = tmp_path / "providers"
    destination = root / broker / origin
    shutil.copytree(PROVIDERS_ROOT / broker / origin, destination)
    # Each contract test authors its own recipe declaration, independent of
    # which operations have since migrated in the production provider.
    (destination / "capabilities.yaml").unlink(missing_ok=True)
    return root, destination


def write_recipes(destination, recipes):
    (destination / "capabilities.yaml").write_text(yaml.safe_dump({
        "broker": destination.parent.name,
        "origin": destination.name,
        "recipes": recipes,
    }, sort_keys=False), encoding="utf-8")


def cone_call():
    return {"endpoint": "cone", "params": {
        name: {"from": f"step.{name}"} for name in ("ra", "dec", "radius")
    }}


def summary_call():
    return {"endpoint": "query", "required": False, "params": {
        "conditions": {"from": {"call": 0, "path": "summary.identity.object_id"}},
        "selected": {"value": "objects.objectId,objects.ramean"},
        "tables": {"value": "objects"},
        "limit": {"value": 100},
    }}


def test_absent_recipes_preserve_existing_graph(tmp_path):
    root, _ = provider(tmp_path)
    graph = build_capability_graph(root)
    assert graph.recipe_capabilities == ()
    assert graph.query_recipes(op="cone_search") == ()
    cone = next(item for item in graph.endpoints_for("lasair", "ztf") if item.endpoint == "cone")
    assert cone.operation_types == ()
    assert graph.query_endpoints(broker="lasair", origin="ztf", operation_type="cone_search") == ()
    assert graph.query_endpoints(broker="lasair", origin="ztf", operation_type="sql_query")


def test_compiles_candidate_dependency_and_keeps_call_output_evidence(tmp_path):
    root, destination = provider(tmp_path)
    before = build_capability_graph(root)
    write_recipes(destination, {"cone_search": [{"calls": [cone_call(), summary_call()]}]})
    graph = build_capability_graph(root)
    recipe, = graph.query_recipes(broker="lasair", origin="ztf", op="cone_search")
    assert graph.endpoint_capabilities == before.endpoint_capabilities
    assert recipe.alternative_index == 0
    cone, summary = recipe.calls
    assert cone.required and not summary.required
    assert {item.relative_field_path for item in cone.outputs} == {"identity.object_id"}
    assert "position.ra" in {item.relative_field_path for item in summary.outputs}
    assert cone.params[0].source == StepValueSource(("ra",))
    params = {item.parameter: item.source for item in summary.params}
    assert params["conditions"] == CallValueSource(0, "summary.identity.object_id")
    assert params["limit"] == ConstantValueSource(100)
    assert graph.query_recipes(broker="fink") == ()
    assert graph.query_recipes(origin="lsst") == ()
    assert graph.query_recipes(op="lookup") == ()


def test_composite_astropy_encoder_is_inspected_without_execution(tmp_path):
    root, destination = provider(tmp_path, "antares")
    write_recipes(destination, {"cone_search": [{"calls": [{
        "endpoint": "cone_search", "params": {
            "center": {"from": {"ra": "step.ra", "dec": "step.dec"}},
            "radius": {"from": "step.radius"},
        },
    }]}]})
    recipe, = build_capability_graph(root).query_recipes(op="cone_search")
    center = recipe.calls[0].params[0].source
    assert isinstance(center, EncoderValueSource)
    assert dict(center.inputs) == {
        "ra": StepValueSource(("ra",)), "dec": StepValueSource(("dec",)),
    }


def test_scalar_and_collection_targets_remain_separate_alternatives(tmp_path):
    root, destination = provider(tmp_path)
    write_recipes(destination, {"lookup": [
        {"target_kind": "object", "calls": [{"endpoint": "object", "params": {"objectId": {"from": "step.target.ids"}}}]},
        {"target_kind": "object", "calls": [{"endpoint": "objects", "params": {"objectIds": {"from": "step.target.ids"}}}]},
    ]})
    recipes = build_capability_graph(root).query_recipes(op="lookup")
    assert [recipe.alternative_index for recipe in recipes] == [0, 1]
    assert [recipe.target_kind for recipe in recipes] == ["object", "object"]
    assert all(recipe.calls[0].params[0].source == StepValueSource(("target", "ids")) for recipe in recipes)


@pytest.mark.parametrize("assignment, message", [
    ({"from": "step.missing"}, "unknown IR field"),
    ({"from": "position.ra"}, "direct step field path"),
    ({"from": "step.ra + 1"}, "direct step field path"),
    ({"from": "step.sources.broker"}, "cannot traverse"),
    ({"from": "step.ra", "value": 1}, "exactly one"),
    ({"value": True}, "physical type"),
    ({"from": {"call": 0, "path": "summary.identity.object_id"}}, "earlier call"),
])
def test_rejects_invalid_parameter_sources(tmp_path, assignment, message):
    root, destination = provider(tmp_path)
    call = cone_call()
    call["params"]["ra"] = assignment
    write_recipes(destination, {"cone_search": [{"calls": [call]}]})
    with pytest.raises(CapabilityGraphError, match=message):
        build_capability_graph(root)


@pytest.mark.parametrize("change, message", [
    ("operation", "unknown IR operation"),
    ("endpoint", "unknown endpoint"),
    ("parameter", "unknown parameter"),
    ("missing", "required parameter"),
    ("required", "required must be boolean"),
    ("optional", "required call"),
    ("extra", "unknown keys"),
])
def test_rejects_invalid_recipe_contracts(tmp_path, change, message):
    root, destination = provider(tmp_path)
    call = cone_call()
    recipes = {"cone_search": [{"calls": [call]}]}
    if change == "operation":
        recipes["ConeSearchStep"] = recipes.pop("cone_search")
    elif change == "endpoint":
        call["endpoint"] = "missing"
    elif change == "parameter":
        call["params"]["missing"] = {"value": 1}
    elif change == "missing":
        del call["params"]["radius"]
    elif change == "required":
        call["required"] = "false"
    elif change == "optional":
        call["required"] = False
    else:
        call["condition"] = "$history.missing"
    write_recipes(destination, recipes)
    with pytest.raises(CapabilityGraphError, match=message):
        build_capability_graph(root)


@pytest.mark.parametrize("change, message", [
    ("future", "earlier call"),
    ("field", "only summary.identity.object_id"),
    ("unmapped", "does not map"),
    ("optional", "depends on an optional call"),
])
def test_dependency_requires_owned_identity_and_required_ancestors(tmp_path, change, message):
    root, destination = provider(tmp_path)
    first, second = cone_call(), summary_call()
    if change == "future":
        second["params"]["conditions"]["from"]["call"] = 2
    elif change == "field":
        second["params"]["conditions"]["from"]["path"] = "summary.position.ra"
    elif change == "unmapped":
        first = {"endpoint": "lightcurves", "params": {"objectIds": {"value": "ZTF20acpwljl"}}}
    else:
        first["required"] = False
        second["required"] = True
    write_recipes(destination, {"cone_search": [{"calls": [first, second]}]})
    with pytest.raises(CapabilityGraphError, match=message):
        build_capability_graph(root)


def test_rejects_unknown_encoder_and_wrong_named_operands(tmp_path):
    root, destination = provider(tmp_path, "antares")
    call = {"endpoint": "cone_search", "params": {
        "center": {"from": {"ra": "step.ra"}}, "radius": {"from": "step.radius"},
    }}
    write_recipes(destination, {"cone_search": [{"calls": [call]}]})
    with pytest.raises(CapabilityGraphError, match="match declared operands"):
        build_capability_graph(root)
    call["params"]["center"]["from"]["dec"] = "step.dec"
    write_recipes(destination, {"cone_search": [{"calls": [call]}]})
    path = destination / "endpoints.yaml"
    document = yaml.safe_load(path.read_text())
    document["endpoints"]["cone_search"]["params"]["center"]["binding"]["adapter"] = "invented:adapter"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(CapabilityGraphError, match="registered request transform"):
        build_capability_graph(root)


@pytest.mark.parametrize("metadata, message", [
    ({"bind": False}, "bind must be a non-empty role name"),
    ({"binding": {"roles": ["ra", "ra"]}}, "unique role names"),
    ({"binding": {"roles": "ra"}}, "unique role names"),
    ({"binding": {"roles": []}}, "unique role names"),
    ({"bind": "ra", "binding": {"roles": ["ra"]}}, "both bind and binding.roles"),
    ({"binding": ["ra"]}, "binding.*must be a mapping"),
])
def test_compiler_and_binder_reject_the_same_invalid_encoder_roles(tmp_path, metadata, message):
    root, destination = provider(tmp_path)
    path = destination / "endpoints.yaml"
    document = yaml.safe_load(path.read_text())
    declaration = document["endpoints"]["cone"]["params"]["ra"]
    declaration.pop("bind", None)
    declaration.pop("binding", None)
    declaration.update(metadata)
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    write_recipes(destination, {"cone_search": [{"calls": [cone_call()]}]})
    with pytest.raises(CapabilityGraphError, match=message):
        build_capability_graph(root)

    step = ConeSearchStep(semantic_type="summary", ra=12.5, dec=-4, radius=3)
    # Both an unmigrated plan and a recipe plan consume the physical contract.
    for sources in (None, {name: (name,) for name in ("ra", "dec", "radius")}):
        plan = EndpointPlan(
            broker="lasair", origin="ztf", endpoint="cone", parameter_sources=sources,
        )
        with pytest.raises(ParameterBindingError, match=message):
            bind_endpoint(step, plan, EndpointRegistry(root))


def test_duplicate_keys_and_orphan_recipe_files_fail_visibly(tmp_path):
    root, destination = provider(tmp_path)
    path = destination / "capabilities.yaml"
    path.write_text("broker: lasair\nbroker: lasair\norigin: ztf\nrecipes: {}\n", encoding="utf-8")
    with pytest.raises(CapabilityGraphError, match="duplicate YAML key"):
        build_capability_graph(root)
    path.unlink()
    orphan = root / "missing" / "ztf"
    orphan.mkdir(parents=True)
    write_recipes(orphan, {})
    with pytest.raises(CapabilityGraphError, match="no normalized provider contracts"):
        build_capability_graph(root)


def test_transport_fixed_values_satisfy_required_params_but_cannot_be_overridden(tmp_path):
    root, destination = provider(tmp_path)
    path = destination / "endpoints.yaml"
    document = yaml.safe_load(path.read_text())
    document["transport_defaults"]["fixed_params"] = {"radius": 10}
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    call = cone_call()
    del call["params"]["radius"]
    write_recipes(destination, {"cone_search": [{"calls": [call]}]})
    assert build_capability_graph(root).query_recipes(op="cone_search")
    call["params"]["radius"] = {"value": 20}
    write_recipes(destination, {"cone_search": [{"calls": [call]}]})
    with pytest.raises(CapabilityGraphError, match="conflicts with fixed parameter"):
        build_capability_graph(root)


@pytest.mark.parametrize("params,message", [
    ({"not_declared": {"value": 1}}, "unknown parameter"),
    ({"class_name": {"value": "SNIa"}}, "binding parameter"),
    ({"ranking": {"value": True}}, "physical type"),
    ({"ranking": {"value": "1"}}, "physical type"),
    ({"ranking": {"from": "step.radius"}}, "value"),
])
def test_predicate_constants_use_existing_declared_constant_validation(tmp_path, params, message):
    root, destination = provider(tmp_path, "alerce", "ztf")
    document = yaml.safe_load((PROVIDERS_ROOT / "alerce/ztf/capabilities.yaml").read_text())
    binding = next(item for item in document["predicate_bindings"]["query_objects"]
                   if item["parameter"] == "class_name")
    binding["params"] = params
    (destination / "capabilities.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(CapabilityGraphError, match=message):
        build_capability_graph(root)


@pytest.mark.parametrize("source", ["another_binding", "recipe", "selection"])
def test_conflicting_binding_constants_fail_planning(tmp_path, source):
    from alertissimo.api import validate_dsl
    from alertissimo.orchestration.ir import ComparisonPredicate, PredicateLiteral, SemanticReference, Source
    from stored_ir_fixtures import stored_search as SemanticSearchStep
    from stored_ir_fixtures import stored_selection as SearchSelection
    from alertissimo.orchestration.ir.steps import is_semantic_search
    from alertissimo.orchestration.planner import PlanningError, plan_step

    root, destination = provider(tmp_path, "alerce", "ztf")
    document = yaml.safe_load((PROVIDERS_ROOT / "alerce/ztf/capabilities.yaml").read_text())
    bindings = document["predicate_bindings"]["query_objects"]
    class_binding = next(item for item in bindings if item["parameter"] == "class_name")
    class_binding["params"] = {"ranking": {"value": 1}}
    if source == "another_binding":
        next(item for item in bindings if item["parameter"] == "classifier")["params"] = {
            "ranking": {"value": 2},
        }
    elif source == "recipe":
        document["recipes"]["semantic_search"][0]["calls"][0]["params"] = {"ranking": {"value": 2}}
    else:
        class_binding["params"]["order_mode"] = {"value": "ASC"}
    (destination / "capabilities.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
    graph = build_capability_graph(root)
    condition = ComparisonPredicate(operator="=", left=SemanticReference(
        semantic_type="classification", producer="lc_classifier", channel="alerce", field_path="best.class",
    ), right=PredicateLiteral(value="SNIa"))
    step = SemanticSearchStep(sources=[Source(broker="alerce", origin="ztf")],
                              semantic_type="summary", predicate=condition,
                              selection=SearchSelection(latest=1) if source == "selection" else None)
    with pytest.raises(PlanningError, match="conflicting planned parameter"):
        plan_step(step, graph)
    text = 'objects from ztf via alerce\nfetch classification from lc_classifier where classification@lc_classifier:alerce.best.class = "SNIa"'
    if source == "selection":
        text += "\nlatest 1"
    validation = validate_dsl(text, graph=graph, continue_from=None)
    assert not validation.is_runnable
    assert validation.lowering_error.code == "planning_error"
    assert "conflicting planned parameter" in str(validation.lowering_error)


def test_equal_constants_agree_and_unrealized_bindings_send_nothing(tmp_path):
    from alertissimo.api import validate_dsl

    root, destination = provider(tmp_path, "alerce", "ztf")
    document = yaml.safe_load((PROVIDERS_ROOT / "alerce/ztf/capabilities.yaml").read_text())
    document["recipes"]["semantic_search"][0]["calls"][0]["params"] = {"ranking": {"value": 1}}
    (destination / "capabilities.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
    graph = build_capability_graph(root)
    validation = validate_dsl('objects from ztf via alerce\n'
                              'fetch classification from lc_classifier where classification@lc_classifier:alerce.best.class = "SNIa"',
                              graph=graph, continue_from=None)
    assert validation.is_runnable, validation
    plan, = validation.plan.steps[0].endpoint_plans
    assert plan.request_params["ranking"] == plan.predicate_realization.params["ranking"] == 1
    plain = validate_dsl("objects from ztf via alerce\ninside (10, 20, 5arcsec)",
                         graph=graph, continue_from=None)
    assert plain.is_runnable, plain
    plan, = plain.plan.steps[0].endpoint_plans
    assert not plan.predicate_realization or "ranking" not in plan.predicate_realization.params
    assert "ranking" not in plan.request_params


@pytest.mark.parametrize("mutation, message", [
    ("channel", "existing endpoint ontology mapping"),
    ("leaf", "existing endpoint ontology mapping"),
    ("duplicate", "duplicate parameter or path/operator binding"),
    ("unrelated", "duplicate parameter or path/operator binding"),
])
def test_qualified_override_still_validates_mapping_and_parameter_ownership(tmp_path, mutation, message):
    root, destination = provider(tmp_path, "alerce", "ztf")
    document = yaml.safe_load((PROVIDERS_ROOT / "alerce/ztf/capabilities.yaml").read_text())
    bindings = document["predicate_bindings"]["query_objects"]
    binding = next(item for item in bindings if "@" in item["path"])
    if mutation == "channel":
        binding["path"] = binding["path"].replace(":alerce", ":fink")
    elif mutation == "leaf":
        binding["path"] = binding["path"].replace("best.class", "not_mapped")
    elif mutation == "duplicate":
        bindings.append(dict(binding))
    else:
        bindings.append({"path": "summary.time.last_mjd", "operator": "<=", "parameter": "class_name"})
    (destination / "capabilities.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(CapabilityGraphError, match=message):
        build_capability_graph(root)


def test_qualified_constants_cannot_override_a_conflicting_recipe_rank(tmp_path):
    from alertissimo.api import validate_dsl

    root, destination = provider(tmp_path, "alerce", "ztf")
    document = yaml.safe_load((PROVIDERS_ROOT / "alerce/ztf/capabilities.yaml").read_text())
    document["recipes"]["semantic_search"][0]["calls"][0]["params"] = {
        "ranking": {"value": 2}}
    (destination / "capabilities.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
    validation = validate_dsl('objects from ztf via alerce\n'
                              'fetch classification from lc_classifier_bhrf_forced_phot where classification@lc_classifier_bhrf_forced_phot:alerce.best.class = "TDE"',
                              graph=build_capability_graph(root), continue_from=None)
    assert not validation.is_runnable
    assert "conflicting planned parameter" in str(validation.lowering_error)


def test_temporal_event_evidence_depends_on_the_search_target_kind(tmp_path):
    root, destination = provider(tmp_path, "gcn", "lvk")
    declarations = yaml.safe_load((PROVIDERS_ROOT / "gcn/lvk/capabilities.yaml").read_text())
    temporal, = [recipe for recipe in declarations["recipes"]["semantic_search"]
                 if "time_selection" in recipe]
    temporal.pop("target_kind")
    write_recipes(destination, declarations["recipes"])
    with pytest.raises(CapabilityGraphError, match="detection evidence must map ordinary photometry"):
        build_capability_graph(root)

    temporal["target_kind"] = "event"
    write_recipes(destination, declarations["recipes"])
    path = destination / "mappings.yaml"
    mappings = yaml.safe_load(path.read_text())
    del mappings["mappings"]["measurement@lvk:gcn.gravitational_wave.superevent_id"]
    path.write_text(yaml.safe_dump(mappings, sort_keys=False))
    graph = build_capability_graph(root)
    declared, = [recipe for recipe in graph.query_recipes(op="semantic_search")
                 if recipe.time_selection is not None]
    assert declared.target_kind == "event"
