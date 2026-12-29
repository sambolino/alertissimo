"""Latest selects a complete semantic population, never one provider page."""

from itertools import count
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import shutil

import pytest
import yaml
from pydantic import ValidationError

from alertissimo.data_layer.execution import (
    EndpointRegistry, ExecutionPolicy, ExecutionPolicyLimitError, ExecutionResult,
    RegistryEndpointExecutor, TransportResult,
)
from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.representations import (
    InternalExecutionId, InternalExecutionProvenance, InternalPortfolioId,
    InternalRecordId, Portfolio, SemanticRecord,
)
from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraphError, build_capability_graph,
)
from alertissimo.orchestration.binding import bind_endpoint
from alertissimo.orchestration.incremental import execute_incremental_workflow_run
from alertissimo.orchestration.ir import (
    ComparisonPredicate,
    ExistsPredicate,
    RetrieveLightcurveStep,
    RecencyStep,
    PredicateLiteral,
    SemanticReference,
    Source,
    WorkflowIR,
)
from stored_ir_fixtures import stored_cone as ConeSearchStep
from stored_ir_fixtures import stored_selection as SearchSelection
from stored_ir_fixtures import stored_search as SemanticSearchStep
from stored_ir_fixtures import stored_time_context as TimeContext
from alertissimo.orchestration.ir.steps import is_cone, is_semantic_search
from alertissimo.orchestration.normalization import (
    ExecutionPortfolioResult, SearchSelectionError, StepPortfolioResult,
    apply_search_selection, summary_object_identity,
)
from alertissimo.orchestration.pipeline import execute_staged_workflow_run
from alertissimo.orchestration.planner import PlanningDeferredError, plan_step, plan_workflow
from alertissimo.orchestration.runtime import WorkflowExecutionError
from alertissimo.orchestration.validation import validate_step_capabilities


def search(*, broker="alerce", origin="ztf", latest=1, **kwargs):
    return SemanticSearchStep(
        semantic_type="summary", sources=[Source(broker=broker, origin=origin)],
        selection=SearchSelection(latest=latest), **kwargs,
    )


def edit_yaml(path, update):
    document = yaml.safe_load(path.read_text())
    update(document)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def local_provider(tmp_path):
    root = tmp_path / "providers"
    destination = root / "alerce" / "ztf"
    shutil.copytree(PROVIDERS_ROOT / "alerce" / "ztf", destination)
    return root, destination


@pytest.mark.parametrize("cone", [False, True])
def test_latest_binds_verified_ordering_without_a_page_or_top_n_limit(cone):
    fields = {"semantic_type": "summary", "sources": [Source(broker="alerce", origin="ztf")]}
    if cone:
        step = ConeSearchStep(**fields, ra=120, dec=-6, radius=30, selection=SearchSelection(latest=7))
    else:
        step = SemanticSearchStep(**fields, selection=SearchSelection(latest=7))
    graph = build_capability_graph()
    plan, = plan_step(step, graph)
    bound = bind_endpoint(step, plan, EndpointRegistry())
    assert bound.params == {
        **({"ra": 120, "dec": -6, "radius": 30} if cone else {}),
        "order_by": "lastmjd", "order_mode": "DESC",
    }
    assert graph.latest_selection_for("alerce", "lsst", "query_objects").time_scale == "tai"
    assert plan_step(WorkflowIR(steps=[step]).steps[0], graph)[0].request_params == {}


@pytest.mark.parametrize("broker, origin", [("fink", "lsst"), ("fink", "ztf")])
def test_unproven_latest_contract_is_deferred(broker, origin):
    step = ConeSearchStep(
        semantic_type="summary", ra=120, dec=-6, radius=30,
        sources=[Source(broker=broker, origin=origin)], selection=SearchSelection(latest=1),
    )
    graph = build_capability_graph()
    assert validate_step_capabilities(step, graph).status == "deferred"
    with pytest.raises(PlanningDeferredError, match="latest requires"):
        plan_step(step, graph)


@pytest.mark.parametrize("origin, endpoint, identity, parameter, scale", [
    ("ztf", "get_by_ztf_object_id", "properties.ztf_object_id", "ztf_object_id", "utc"),
    ("lsst", "get_by_lsst_dia_object_id", "properties.survey.lsst.dia_object_id.0", "lsst_object_id", "tai"),
])
def test_antares_cone_latest_requires_complete_survey_history(origin, endpoint, identity, parameter, scale):
    step = ConeSearchStep(
        semantic_type="summary", ra=120, dec=-6, radius=30,
        sources=[Source(broker="antares", origin=origin)], selection=SearchSelection(latest=1),
    )
    graph = build_capability_graph()
    assert validate_step_capabilities(step, graph).status == "supported"
    discovery, evidence = plan_step(step, graph)
    assert discovery.endpoint == "cone_search" and evidence.endpoint == endpoint
    assert evidence.required and evidence.candidate_input_from_plan.plan_index == 0
    selection = discovery.latest_selection
    assert selection.evidence_plan_index == 1
    assert selection.discovery_partition == selection.evidence_partition == "locus_id"
    history = selection.history
    assert history.complete and history.evidence_plan_index == 1
    assert (history.mode, history.reduction, history.time_scale) == ("last", "max", scale)
    assert history.payload == "locus_alerts"
    assert history.detection_identity == "measurement.identity.source_id"
    assert history.response_identity == identity and history.target_parameter == parameter
    assert discovery.predicate_realization.residual == ExistsPredicate(reference=SemanticReference(
        semantic_type="summary", producer=origin, channel="antares", field_path="identity.object_id",
    ))
    # Mixed-survey update order cannot stand in for this survey's source recency.
    assert graph.latest_selection_for("antares", origin, "cone_search") is None


@pytest.mark.parametrize("change, message", [
    ("path", "latest requires summary.time.last_mjd"),
    ("mapping", "no endpoint mapping"),
    ("direction", "mapped raw ordering field and DESC"),
    ("ordering_field", "mapped raw ordering field and DESC"),
    ("pagination", "exhaustive page/page_size"),
    ("page_as_limit", "ordering server filters"),
    ("mode", "mapped JSON response mode"),
    ("assignment", "selection conflicts"),
    ("scale", "time_scale must be utc or tai"),
])
def test_invalid_selection_claims_fail_at_loading(tmp_path, change, message):
    root, destination = local_provider(tmp_path)
    def capabilities(doc):
        selection = doc["selection_bindings"]["query_objects"]["latest"]
        if change == "scale":
            selection["time_scale"] = "tt"
        elif change == "path":
            selection["path"] = "summary.time.first_mjd"
        elif change == "mapping":
            # Isolate the selection proof. The removed output also backs a
            # predicate binding now; leave no unrelated invalid declaration
            # that could fail registry compilation before selection is checked.
            doc["predicate_bindings"]["query_objects"] = [
                binding for binding in doc["predicate_bindings"]["query_objects"]
                if binding["path"] != "summary.time.last_mjd"
            ]
        elif change == "direction":
            selection["params"]["order_mode"]["value"] = "ASC"
        elif change == "ordering_field":
            selection["params"]["order_by"]["value"] = "firstmjd"
        elif change == "page_as_limit":
            selection["params"]["page_size"] = {"from": "step.selection.latest"}
        elif change == "assignment":
            doc["recipes"]["cone_search"][0]["calls"][0]["params"]["order_by"] = {"value": "firstmjd"}
    edit_yaml(destination / "capabilities.yaml", capabilities)
    if change == "mapping":
        def mappings(doc):
            doc["mappings"]["summary@ztf:alerce.time.last_mjd"].remove("query_objects#lastmjd")
        edit_yaml(destination / "mappings.yaml", mappings)
    if change in {"pagination", "mode"}:
        def endpoints(doc):
            parameters = doc["endpoints"]["query_objects"]["params"]
            if change == "pagination":
                parameters["page"].pop("role")
            else:
                parameters["format"]["default"] = "pandas"
        edit_yaml(destination / "endpoints.yaml", endpoints)
    with pytest.raises(CapabilityGraphError, match=message):
        build_capability_graph(root)


def test_recipe_cannot_narrow_latest_to_one_explicit_page(tmp_path):
    root, destination = local_provider(tmp_path)
    def single_page(doc):
        doc["recipes"]["cone_search"][0]["calls"][0]["params"]["page"] = {"value": 1}
    edit_yaml(destination / "capabilities.yaml", single_page)
    step = ConeSearchStep(semantic_type="summary", sources=search().sources, ra=120, dec=-6, radius=30,
                          selection=SearchSelection(latest=1))
    assert validate_step_capabilities(step, build_capability_graph(root)).status == "deferred"


@pytest.mark.parametrize("change", [
    "incomplete_membership", "unwindowed_composite", "explicit_page",
    "history_top_n", "projection_recency", "projection_predicate",
])
def test_composite_latest_requires_complete_membership_and_discovery_material(tmp_path, change):
    root, destination = local_provider(tmp_path)
    context = TimeContext(window=timedelta(days=10), relative_to="now")
    predicate = None
    def capabilities(doc):
        recipe = doc["recipes"]["semantic_search"][1]
        if change == "incomplete_membership":
            recipe["time_selection"]["complete"] = False
        elif change == "unwindowed_composite":
            doc["recipes"]["semantic_search"][0]["calls"].append(recipe["calls"][1])
        elif change == "explicit_page":
            recipe["calls"][0]["params"]["page"] = {"value": 1}
        elif change == "history_top_n":
            recipe["calls"][1]["params"]["fixture_limit"] = {"from": "step.selection.latest"}
        else:
            recipe["calls"][0]["params"]["fixture_columns"] = {
                "value": "oid" if change == "projection_recency" else "oid,lastmjd",
            }
    edit_yaml(destination / "capabilities.yaml", capabilities)
    if change == "history_top_n":
        def endpoints(doc):
            doc["endpoints"]["query_lightcurve"]["params"]["fixture_limit"] = {"type": "integer"}
        edit_yaml(destination / "endpoints.yaml", endpoints)
    if change.startswith("projection_"):
        def endpoints(doc):
            endpoint = doc["endpoints"]["query_objects"]
            endpoint["params"]["fixture_columns"] = {"type": "string", "role": "projection"}
            endpoint["projection"] = {"supports_columns": True, "param": "fixture_columns"}
        edit_yaml(destination / "endpoints.yaml", endpoints)
    if change == "projection_predicate":
        predicate = ComparisonPredicate(left=SemanticReference(semantic_type="summary", field_path="time.first_mjd"),
                                        operator=">=", right=PredicateLiteral(value=58000))
    if change == "unwindowed_composite":
        context = None
    step = search(time_context=context, predicate=predicate)
    graph = build_capability_graph(root)
    assert validate_step_capabilities(step, graph).status == "deferred"
    with pytest.raises(PlanningDeferredError, match="latest requires"):
        plan_step(step, graph)


def test_selection_uses_authored_physical_parameter_names(tmp_path):
    root, destination = local_provider(tmp_path)
    renames = {"order_by": "sort_field", "order_mode": "sort_direction"}
    def endpoints(doc):
        endpoint = doc["endpoints"]["query_objects"]
        for old, new in renames.items():
            endpoint["params"][new] = endpoint["params"].pop(old)
        endpoint["server_filters"] = [renames.get(name, name) for name in endpoint["server_filters"]]
    def capabilities(doc):
        params = doc["selection_bindings"]["query_objects"]["latest"]["params"]
        for old, new in renames.items():
            params[new] = params.pop(old)
    edit_yaml(destination / "endpoints.yaml", endpoints)
    edit_yaml(destination / "capabilities.yaml", capabilities)
    step = search()
    plan, = plan_step(step, build_capability_graph(root))
    assert bind_endpoint(step, plan, EndpointRegistry(root)).params == {"sort_field": "lastmjd", "sort_direction": "DESC"}


@pytest.mark.parametrize("kind", ["field", "criteria"])
def test_latest_defers_unmaterialized_predicates_and_untranslated_criteria(kind):
    kwargs = {"criteria": {"limit": 1}} if kind == "criteria" else {"predicate": ComparisonPredicate(
        left=SemanticReference(
            semantic_type="summary", field_path="missing",
        ),
        operator="=", right=PredicateLiteral(value="SN"),
    )}
    if kind == "criteria":
        with pytest.raises(ValidationError, match=r"cannot migrate SemanticSearchStep\.criteria"):
            search(**kwargs)
    else:
        assert validate_step_capabilities(search(**kwargs), build_capability_graph()).status == "deferred"


@pytest.mark.parametrize("mapped_producer, expected", [
    ("{producer}", "supported"),
    ("lc_classifier", "supported"),
    ("stamp_classifier", "deferred"),
    ("lc_classifier_bhrf_forced_phot", "deferred"),
])
def test_latest_predicate_producer_matches_endpoint_material(tmp_path, mapped_producer, expected):
    root, destination = local_provider(tmp_path)
    def mappings(doc):
        # Keep the discovery endpoint's field, but vary its producer evidence.
        fields = doc["mappings"]
        dynamic_path = "classification@{producer}:alerce.best.class"
        fields[f"classification@{mapped_producer}:alerce.best.class"] = fields.pop(dynamic_path)
    edit_yaml(destination / "mappings.yaml", mappings)
    if mapped_producer not in ("{producer}", "lc_classifier_bhrf_forced_phot"):
        def capabilities(doc):
            # The fixed-producer fixture no longer maps BHRF best.class. Keep
            # its declarations valid so the test reaches the latest proof.
            doc["predicate_bindings"]["query_objects"] = [
                binding for binding in doc["predicate_bindings"]["query_objects"]
                if binding["path"] != "classification@lc_classifier_bhrf_forced_phot:alerce.best.class"
            ]
        edit_yaml(destination / "capabilities.yaml", capabilities)
    step = search(predicate=ComparisonPredicate(
        left=SemanticReference(
            semantic_type="classification", field_path="best.class", producer="lc_classifier",
        ),
        operator="=", right=PredicateLiteral(value="SN"),
    ))
    graph = build_capability_graph(root)
    assert validate_step_capabilities(step, graph).status == expected
    if expected == "deferred":
        with pytest.raises(PlanningDeferredError, match="latest requires"):
            plan_step(step, graph)
    else:
        plan, = plan_step(step, graph)
        assert plan.endpoint == "query_objects"


def portfolio(name, object_id, mjd, *, broker="a"):
    return Portfolio(
        internal_portfolio_id=InternalPortfolioId(name),
        records=(SemanticRecord(
            internal_record_id=InternalRecordId(f"record:{name}"),
            semantic_type=f"summary@ztf:{broker}",
            fields={"identity.object_id": object_id, "time.last_mjd": mjd},
        ),),
    )


def test_latest_is_global_after_cross_source_consolidation_with_stable_ties():
    executions = (
        ExecutionPortfolioResult("a", (portfolio("a1", "A", 80), portfolio("a2", "B", 100))),
        ExecutionPortfolioResult("b", (portfolio("b1", "A", 110, broker="b"), portfolio("b2", "C", 100, broker="b"))),
    )
    selected = apply_search_selection(search(latest=2), StepPortfolioResult(0, executions))
    assert [summary_object_identity(item)[1] for item in selected.portfolios] == ["A", "B"]
    assert len(selected.portfolios[0].records) == 2
    assert selected.executions == executions
    assert apply_search_selection(search(), StepPortfolioResult(0, ())).portfolios == ()


@pytest.mark.parametrize("value", [None, float("nan"), float("inf"), "60000", True])
def test_latest_rejects_missing_or_invalid_recency_values(value):
    view = StepPortfolioResult(0, (ExecutionPortfolioResult("bad", (portfolio("bad", "A", value),)),))
    with pytest.raises(SearchSelectionError):
        apply_search_selection(search(), view)


class FixtureExecutor:
    def __init__(self):
        self.calls = []
        self.ids = count(1)

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        self.calls.append((broker, origin, endpoint, dict(params or {})))
        payload = {"items": [
            {"oid": "A", "lastmjd": 120, "ndet": 1},
            {"oid": "B", "lastmjd": 110, "ndet": 5},
            {"oid": "B", "lastmjd": 110, "ndet": 5},
            {"oid": "C", "lastmjd": 100, "ndet": 5},
        ]} if broker == "alerce" else []
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            internal_execution_id=InternalExecutionId(f"selection:{next(self.ids)}"),
            broker=broker, origin=origin, endpoint=endpoint, params=dict(params or {}),
        ))


def test_residual_then_latest_feeds_selected_ids_and_survives_continuation():
    graph, registry, executor = build_capability_graph(), EndpointRegistry(), FixtureExecutor()
    step = search(predicate=ComparisonPredicate(
        left=SemanticReference(semantic_type="summary", field_path="detection_count"),
        operator=">=", right=PredicateLiteral(value=3),
    ))
    first_workflow = WorkflowIR(steps=[step, RecencyStep(count=1)])
    first = execute_staged_workflow_run(plan_workflow(first_workflow, graph), registry, executor)
    assert [summary_object_identity(item)[1] for item in first.normalized.steps[-1].portfolios] == ["B"]
    assert {summary_object_identity(item)[1] for item in first.normalized.steps[0].executions[0].portfolios} == {"B", "C"}
    extended = WorkflowIR(steps=[*first_workflow.steps,
                                 RetrieveLightcurveStep(sources=[Source(broker="fink", origin="ztf")])])
    continued = execute_incremental_workflow_run(plan_workflow(extended, graph), first, registry, executor)
    assert [call[0] for call in executor.calls] == ["alerce", "fink"]
    assert executor.calls[-1][3]["objectId"] == "B"
    assert [summary_object_identity(item)[1] for item in continued.normalized.steps[1].portfolios] == ["B"]
    assert [summary_object_identity(item)[1] for item in continued.normalized.steps[2].portfolios] == ["B"]


class PageTransport:
    name = "fixture"

    def __init__(self):
        self.calls = []

    def execute(self, spec, params, headers=None):
        self.calls.append(dict(params))
        pages = {
            1: [{"oid": "A", "lastmjd": 80}, {"oid": "A", "lastmjd": 80}],
            2: [{"oid": "B", "lastmjd": 90}, {"oid": "C", "lastmjd": 100}],
            3: [{"oid": "D", "lastmjd": 110}],
        }
        page = params.get("page", 1)
        return TransportResult({
            "items": pages[page], "page": page,
            "has_next": page < 3, "next": page + 1 if page < 3 else None,
        })


@pytest.mark.parametrize("max_pages", [1, 3])
def test_pagination_is_exhaustive_and_policy_exhaustion_cannot_return_false_latest(max_pages):
    graph, registry, transport = build_capability_graph(), EndpointRegistry(), PageTransport()
    # This test owns the exhaustive non-walk contract; ordered prefixes have
    # separate early-stop and fallback regressions in test_dsl_latest_walk.
    graph = replace(graph, latest_selection_capabilities=tuple(replace(binding, order=None)
                                                              for binding in graph.latest_selection_capabilities))
    executor = RegistryEndpointExecutor(
        registry, transports={"python_client": transport},
        policy=ExecutionPolicy(2, max_pages, Path("selection-fixture")),
        execution_id_factory=lambda: InternalExecutionId("selection:paged"),
    )
    run = plan_workflow(WorkflowIR(steps=[search(), RecencyStep(count=1)]), graph)
    if max_pages == 1:
        with pytest.raises(WorkflowExecutionError) as error:
            execute_staged_workflow_run(run, registry, executor, graph=graph)
        assert isinstance(error.value.__cause__, ExecutionPolicyLimitError)
    else:
        result = execute_staged_workflow_run(run, registry, executor, graph=graph)
        assert [summary_object_identity(item)[1] for item in result.normalized.steps[0].portfolios] == ["D"]
        assert len(transport.calls) == 3
        assert all(item["page_size"] == 2 and item["order_by"] == "lastmjd" for item in transport.calls)


@pytest.mark.parametrize("value", ["oldest_first", "", True, 1, None, {}])
def test_latest_order_rejects_every_value_except_newest_first(tmp_path, value):
    root, destination = local_provider(tmp_path)
    edit_yaml(destination / "capabilities.yaml", lambda doc:
              doc["selection_bindings"]["query_objects"]["latest"].update(order=value))
    with pytest.raises(CapabilityGraphError, match="latest order must be newest_first"):
        build_capability_graph(root)


def test_latest_order_is_explicit_and_missing_claim_keeps_existing_params(tmp_path):
    root, destination = local_provider(tmp_path)
    declared = build_capability_graph(root)
    assert declared.latest_selection_for("alerce", "ztf", "query_objects").order == "newest_first"
    edit_yaml(destination / "capabilities.yaml", lambda doc:
              doc["selection_bindings"]["query_objects"]["latest"].pop("order"))
    unclaimed = build_capability_graph(root)
    assert unclaimed.latest_selection_for("alerce", "ztf", "query_objects").order is None
    assert plan_step(search(latest=7), declared)[0].request_params == plan_step(search(latest=7), unclaimed)[0].request_params


@pytest.mark.parametrize("placement", ["predicate", "outer"])
def test_order_is_only_a_latest_selection_option(tmp_path, placement):
    root, destination = local_provider(tmp_path)
    def change(doc):
        if placement == "predicate":
            doc["predicate_bindings"]["query_objects"][0]["order"] = "newest_first"
        else:
            doc["selection_bindings"]["query_objects"]["order"] = "newest_first"
    edit_yaml(destination / "capabilities.yaml", change)
    with pytest.raises(CapabilityGraphError, match="order"):
        build_capability_graph(root)
