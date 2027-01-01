"""Fink class/time discovery through the public facade; recorded and synthetic replays.

latests.json is the immutable class-endpoint capture. The SN regression selects
unchanged alert rows from objects_core.json to simulate the same class response
shape; it is not claimed to be a new captured latests response. For multi-object
binding tests, the transport replays selected latests rows as object responses.
All transport routing is a fixture: no HTTP call or upstream package is used.
Additional native-label cases explicitly relabel copied templates and control
their IDs/times; they are not new captures for those labels.
"""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil

import pytest

from alertissimo.orchestration.ir.steps import endpoint_time_context, with_condition
from alertissimo.orchestration.ir import RecencyStep, WorkflowIR
import yaml

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import EndpointRegistry, RegistryEndpointExecutor, TransportResult
from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.runtime.capability_graph import CapabilityGraphError, build_capability_graph
from alertissimo.data_layer.runtime import classification_headline
from alertissimo.dsl import SurfaceLoweringError
from alertissimo.orchestration.binding import bind_endpoint
from alertissimo.orchestration.ir import ComparisonPredicate, PredicateLiteral, SemanticReference
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate
from alertissimo.orchestration.planner import PlanningDeferredError, plan_step, realize_predicate
from alertissimo.orchestration.runtime import EndpointPlan, WorkflowExecutionError


FIXTURES = Path(__file__).parent / "fixtures/fink/ztf"
NOW = datetime(2021, 11, 25, tzinfo=timezone.utc)
SN_NOW = datetime(2021, 7, 2, tzinfo=timezone.utc)
ADDITIONAL_NATIVE_LABELS = (
    "Kilonova candidate", "Microlensing candidate", "Tracklet",
    "Solar System MPC", "Solar System candidate", "Ambiguous",
)


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def program(label="SN candidate", reference="classification.best.class"):
    return f'objects from ztf via fink\nwithin 7d\nfetch classification where {reference} = "{label}"\n'


def recorded(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class ReplayTransport:
    name = "fixture"

    def __init__(self, discovery, objects=None):
        self.discovery = discovery
        self.objects = discovery if objects is None else objects
        self.calls = []

    def execute(self, spec, params, headers=None):
        assert (spec.broker, spec.origin, spec.method) == ("fink", "ztf", "GET")
        assert params["output-format"] == "json"
        self.calls.append((spec.endpoint, dict(params)))
        if spec.endpoint == "latests":
            assert "columns" not in params and "trend" not in params
            payload = self.discovery
        else:
            assert spec.endpoint == "objects"
            ids = set(params["objectId"].split(","))
            payload = [row for row in self.objects if row["i:objectId"] in ids]
        return TransportResult(deepcopy(payload), method="GET", status_code=200, content_type="application/json")


def executor(transport):
    return RegistryEndpointExecutor(transports={"rest": transport})


def identities(portfolios):
    return {summary_object_identity(portfolio) for portfolio in portfolios}


def test_exact_required_query_validates_and_binds_without_sampling_a_clock(graph, monkeypatch):
    class NoClock:
        @staticmethod
        def now(*args):
            raise AssertionError("validation must not resolve relative time")

    with monkeypatch.context() as patch:
        patch.setattr("alertissimo.orchestration.binding.binder.datetime", NoClock)
        patch.setattr("alertissimo.orchestration.pipeline.datetime", NoClock)
        validation = validate_dsl(program(), graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    step = validation.compilation.workflow.steps[0]
    assert endpoint_time_context(step)["window"] == timedelta(days=7)
    plan, = plan_step(step, graph)
    plan = EndpointPlan.model_validate_json(plan.model_dump_json())
    assert plan.endpoint == "latests"
    assert plan.predicate_realization.params == {"class": "SN candidate"}
    assert plan.predicate_realization.residual == step.condition
    bound = bind_endpoint(step, plan, EndpointRegistry(), reference_time=NOW)
    assert bound.params == {
        "class": "SN candidate", "startdate": "2021-11-17T21:00:00.000000Z",
        "stopdate": "2021-11-25T03:00:00.000000Z",
    }


@pytest.mark.parametrize("reference", ["classification.best.class", "classification@fink.best.class", "classification@fink:fink.best.class"])
def test_recorded_class_response_partitions_objects_and_rechecks_qualified_evidence(graph, reference):
    rows = recorded("latests.json")
    transport = ReplayTransport(rows)
    result = execute_dsl(program("Early SN Ia candidate", reference), graph=graph,
                         executor=executor(transport), continue_from=None, reference_time=NOW)
    assert identities(result.portfolios) == {("ztf", row["i:objectId"]) for row in rows}
    assert len(result.portfolios) == 7
    discovery = result.result.steps[0].portfolios
    assert sum(record.semantic_type == "measurement@ztf:fink" for p in discovery for record in p.records) == 10
    assert sum(endpoint == "latests" for endpoint, _ in transport.calls) == 1
    # The explicit classification clause can use a separate objects retrieval.
    expected_ids = {row["i:objectId"] for row in rows}
    assert all(set(params["objectId"].split(",")) == expected_ids
               for endpoint, params in transport.calls if endpoint == "objects")
    assert result.staged.bindings[0].reference_time == NOW
    offline = normalize_workflow_execution(result.staged.execution)
    assert identities(offline.steps[0].portfolios) == identities(result.portfolios)


@pytest.mark.parametrize("producer", [None, "fink", "tns"])
@pytest.mark.parametrize("label", ["Early SN Ia candidate", "SN Ia"])
def test_qualified_class_binding_obeys_producer_and_vocabulary_exclusivity(graph, producer, label):
    endpoint = next(e for e in graph.endpoints_for("fink", "ztf") if e.endpoint == "latests")
    binding, = graph.request_constraints_for("fink", "ztf", "latests")
    assert binding.semantic_path == "classification@fink:fink.best.class"
    # Admit both strings at the physical boundary to exercise the producer
    # proof independently of the production class-index values restriction.
    binding = replace(binding, values=("Early SN Ia candidate", "SN Ia"))
    predicate = ComparisonPredicate(
        left=SemanticReference(semantic_type="classification", field_path="best.class",
                               producer=producer, channel="fink"),
        operator="=", right=PredicateLiteral(value=label),
    )
    result = realize_predicate(predicate, endpoint=endpoint, graph=graph, constraints=(binding,))
    expected = producer == "fink" or producer is None and label == "Early SN Ia candidate"
    assert result.params == ({"class": label} if expected else {})
    assert result.pushdown == (predicate if expected else None)
    assert result.residual == predicate


def test_exclusivity_checks_other_endpoints_and_unreviewed_raw_labels(graph, monkeypatch):
    endpoint = next(e for e in graph.endpoints_for("fink", "ztf") if e.endpoint == "latests")
    binding, = graph.request_constraints_for("fink", "ztf", "latests")
    # TNS still produces best.class on objects; removing it from this endpoint
    # must not make an overlapping label exclusive to the Fink producer.
    graph = replace(graph, field_mapping_capabilities=tuple(
        field for field in graph.field_mapping_capabilities
        if not (field.endpoint == "latests" and field.semantic_record_type == "classification@tns:fink")))
    inventory = classification_headline.load_policy("fink", "ztf")
    method = next(m for m in inventory["classifiers"] if m["producer"] == "tns")
    method["vocabulary"].append({"label": "Early SN Ia candidate", "codes": None,
                                 "scope": "candidate", "status": "unreviewed"})
    monkeypatch.setattr(classification_headline, "load_policy", lambda *args, **kwargs: inventory)
    for producer, expected in ((None, {}), ("fink", {"class": "Early SN Ia candidate"})):
        predicate = ComparisonPredicate(
            left=SemanticReference(semantic_type="classification", field_path="best.class", producer=producer),
            operator="=", right=PredicateLiteral(value="Early SN Ia candidate"))
        assert realize_predicate(predicate, endpoint=endpoint, graph=graph, constraints=(binding,)).params == expected


def test_unqualified_tns_type_has_no_fink_class_index_plan(graph):
    validation = validate_dsl(program("SN Ia"), graph=graph, continue_from=None)
    assert not validation.is_runnable
    assert "no eligible predicate assignment" in str(validation.lowering_error)


@pytest.mark.parametrize("path", ["classification@missing:fink.best.class",
                                  "classification@fink:alerce.best.class",
                                  "classification@tns:fink.best.probability"])
def test_binding_qualifier_must_match_this_endpoints_mapped_leaf(tmp_path, path):
    root = tmp_path / "providers"
    destination = root / "fink/ztf"
    shutil.copytree(PROVIDERS_ROOT / "fink/ztf", destination)
    file = destination / "capabilities.yaml"
    document = yaml.safe_load(file.read_text())
    document["predicate_bindings"]["latests"][0]["path"] = path
    file.write_text(yaml.safe_dump(document, sort_keys=False))
    with pytest.raises(CapabilityGraphError, match="endpoint ontology mapping"):
        build_capability_graph(root)


def test_exact_sn_query_retrieves_all_measurements_after_candidate_selection(graph):
    rows = recorded("objects_core.json")
    # Synthetic class-response routing of unchanged authoritative alert rows.
    stop_jd = 2459397.5  # 2021-07-02T00:00:00 UTC
    discovery = [row for row in rows if stop_jd - 7 <= row["i:jd"] < stop_jd and row["v:classification"] == "SN candidate"]
    assert 0 < len(discovery) < len(rows)
    transport = ReplayTransport(discovery, objects=rows)
    source = program() + "fetch lightcurve via fink\nfetch classification via fink\n"
    result = execute_dsl(source, graph=graph, executor=executor(transport), continue_from=None, reference_time=SN_NOW)
    assert identities(result.portfolios) == {("ztf", "ZTF21abfmbix")}
    assert transport.calls[0][1]["startdate"] == "2021-06-24T21:00:00.000000Z"
    assert transport.calls[0][1]["stopdate"] == "2021-07-02T03:00:00.000000Z"
    objects_calls = [params for endpoint, params in transport.calls if endpoint == "objects"]
    assert objects_calls and all(params["objectId"] == "ZTF21abfmbix" for params in objects_calls)
    # within selects candidates. It must not trim the subsequently fetched LC.
    object_executions = [execution for step in result.staged.execution.steps for execution in step.executions
                         if execution.execution_provenance.endpoint == "objects"]
    assert object_executions and all(execution.payload == rows for execution in object_executions)
    points = [point for p in result.portfolios for record in p.records
              if record.semantic_type == "lightcurve@ztf:fink" for point in record.fields["points"]]
    assert {point["identity.source_id"] for point in points} == {row["i:candid"] for row in rows}


@pytest.mark.parametrize("filter_step", [False, True])
def test_residual_selection_feeds_only_survivor_ids_to_downstream_retrieval(graph, filter_step):
    rows = recorded("latests.json")
    transport = ReplayTransport(rows)
    source = program("Early SN Ia candidate")
    condition = "measurement@ztf:fink.position.ra > 30"
    measurement = f"fetch measurement\nfilter {condition}\n" if filter_step else f"fetch measurement where {condition}\n"
    result = execute_dsl(source + measurement + "fetch lightcurve via fink\n", graph=graph,
                         executor=executor(transport), continue_from=None, reference_time=NOW)
    expected = {row["i:objectId"] for row in rows if row["i:ra"] > 30}
    assert identities(result.portfolios) == {("ztf", oid) for oid in expected}
    lightcurve_step = next(i for i, step in enumerate(result.workflow.steps) if step.op == "get_lightcurve")
    calls = result.staged.bindings[lightcurve_step].bound_calls
    assert calls and all(set(call.params["objectId"].split(",")) == expected for call in calls)


@pytest.mark.parametrize("kind", ["empty", "different-class", "missing-class", "saturated"])
def test_empty_or_unproven_populations_do_not_trigger_downstream_calls(graph, kind):
    rows = recorded("latests.json")
    if kind == "empty":
        rows = []
    elif kind == "different-class":
        rows = [{**row, "v:classification": "Unknown"} for row in rows]
    elif kind == "missing-class":
        rows = [{key: value for key, value in row.items() if key != "v:classification"} for row in rows]
    else:
        rows = rows * 10  # synthetic saturation counts alerts, not unique objects
    transport = ReplayTransport(rows)
    source = program("Early SN Ia candidate") + "fetch lightcurve via fink\n"
    if kind == "saturated":
        with pytest.raises(WorkflowExecutionError, match=r"incomplete result.*n=100"):
            execute_dsl(source, graph=graph, executor=executor(transport), continue_from=None, reference_time=NOW)
    else:
        result = execute_dsl(source, graph=graph, executor=executor(transport), continue_from=None, reference_time=NOW)
        assert result.portfolios == ()
    assert [endpoint for endpoint, _ in transport.calls] == ["latests"]


@pytest.mark.parametrize("condition", [
    None,
    'classification.best.class != "SN candidate"',
    'classification.best.class = "SLSN candidate"',
    'classification.best.class = "(TNS) SN Ia"',
    'classification.best.class = "(SIMBAD) QSO"',
    'classification@lc_classifier.best.class = "SN candidate"',
    'classification@fink:lasair.best.class = "SN candidate"',
    'classification.best.class = "SN candidate" or classification.best.class = "Early SN Ia candidate"',
    'classification.best.class = "SN candidate" and classification.best.class = "Early SN Ia candidate"',
    'not (classification.best.class = "SN candidate")',
])
def test_missing_or_ineligible_class_is_rejected_before_transport(graph, condition):
    source = "objects from ztf via fink\nwithin 7d\n"
    if condition:
        source += f"fetch classification where {condition}\n"
    transport = ReplayTransport([])
    assert not validate_dsl(source, graph=graph, continue_from=None).is_runnable
    with pytest.raises(SurfaceLoweringError):
        execute_dsl(source, graph=graph, executor=executor(transport), continue_from=None)
    assert transport.calls == []


def test_absolute_windows_and_no_window_keep_physical_contract_defaults(graph):
    validation = validate_dsl(program(), graph=graph, continue_from=None)
    step = validation.compilation.workflow.steps[0]
    absolute = validate_dsl(program().replace('within 7d',
        'within "2021-11-18T02:00:00+02:00", "2021-11-25T02:00:00+02:00"'),
        graph=graph, continue_from=None).compilation.workflow.steps[0]
    call = bind_endpoint(absolute, plan_step(absolute, graph)[0], EndpointRegistry())
    assert call.params["startdate"] == "2021-11-17T21:00:00.000000Z"
    assert call.params["stopdate"] == "2021-11-25T03:00:00.000000Z"
    unbounded = step.model_copy(update={"where": step.condition})
    call = bind_endpoint(unbounded, plan_step(unbounded, graph)[0], EndpointRegistry())
    assert call.params == {"class": "SN candidate"}
    physical = RegistryEndpointExecutor._validated_params(call.endpoint_spec, call.params)
    assert physical["startdate"] == "2019-11-01 00:00:00" and "stopdate" not in physical
    with pytest.raises(PlanningDeferredError, match="latest requires"):
        plan_step(WorkflowIR(steps=[step, RecencyStep(count=1)]).steps[0], graph)
    wrong_literal = step.condition.model_copy(update={"right": PredicateLiteral(value=1)})
    with pytest.raises(PlanningDeferredError, match="admitted literal values"):
        plan_step(with_condition(step, wrong_literal), graph)


def test_fink_continuation_replays_the_original_window_and_fresh_search_resolves_again(graph):
    transport = ReplayTransport(recorded("latests.json"))
    endpoint_executor = executor(transport)
    first = execute_dsl(program("Early SN Ia candidate"), graph=graph, executor=endpoint_executor,
                        continue_from=None, reference_time=NOW)
    before = list(transport.calls)
    later = NOW + timedelta(days=1)
    second = execute_dsl("fetch lightcurve via fink", graph=graph, executor=endpoint_executor,
                         continue_from=first, reference_time=later)
    assert second.staged.bindings[0].reference_time == NOW
    assert transport.calls[:len(before)] == before
    assert [endpoint for endpoint, _ in transport.calls[len(before):]] == ["objects"]
    execute_dsl(program("Early SN Ia candidate"), graph=graph, executor=endpoint_executor,
                continue_from=None, reference_time=later)
    fresh_discovery = [params for endpoint, params in transport.calls if endpoint == "latests"]
    assert len(fresh_discovery) == 2
    assert fresh_discovery[-1]["stopdate"] == "2021-11-26T03:00:00.000000Z"


@pytest.mark.parametrize("producer", ["other", "{producer}"])
def test_fixed_producer_proof_cannot_be_inferred_from_mixed_or_dynamic_mappings(graph, producer):
    endpoint = next(item for item in graph.endpoints_for("fink", "ztf") if item.endpoint == "latests")
    original = next(field for field in graph.fields_for_endpoint("fink", "ztf", "latests")
                    if field.semantic_path == "classification@fink.best.class")
    extra = replace(original, semantic_record_type=f"classification@{producer}",
                    semantic_path=f"classification@{producer}.best.class")
    modified = replace(graph, field_mapping_capabilities=graph.field_mapping_capabilities + (extra,))
    predicate = ComparisonPredicate(operator="=", left=SemanticReference(
        semantic_type="classification", producer="fink", field_path="best.class"),
        right=PredicateLiteral(value="SN candidate"))
    binding, = graph.request_constraints_for("fink", "ztf", "latests")
    # Without an authored producer, mixed outputs still cannot prove which
    # classification the physical selector filters.
    legacy = replace(binding, semantic_path="classification.best.class")
    result = realize_predicate(predicate, endpoint=endpoint, graph=modified, constraints=(legacy,))
    assert result.params == {} and result.residual == predicate
    # The approved qualifier supplies precisely the previously missing proof.
    assert realize_predicate(predicate, endpoint=endpoint, graph=modified).params == {"class": "SN candidate"}
    unqualified = predicate.model_copy(update={"left": predicate.left.model_copy(update={"producer": None})})
    assert realize_predicate(unqualified, endpoint=endpoint, graph=modified).params == {}


def test_implicit_channel_recheck_uses_the_records_own_execution(graph):
    transport = ReplayTransport(recorded("latests.json"))
    result = execute_dsl(program("Early SN Ia candidate"), graph=graph, executor=executor(transport),
                         continue_from=None, reference_time=NOW)
    portfolio = result.portfolios[0]
    predicate = ComparisonPredicate(operator="=", left=SemanticReference(
        semantic_type="classification", producer="fink", channel="fink", field_path="best.class"),
        right=PredicateLiteral(value="Early SN Ia candidate"))
    assert evaluate_portfolio_predicate(portfolio, predicate)
    # Another broker in the Portfolio cannot supply a record's omitted channel.
    changed = replace(portfolio, executions=tuple(replace(execution, broker="other") for execution in portfolio.executions))
    assert not evaluate_portfolio_predicate(changed, predicate)
    anonymous = replace(portfolio, records=tuple(replace(record, internal_source=None) for record in portfolio.records))
    assert not evaluate_portfolio_predicate(anonymous, predicate)


@pytest.mark.parametrize("key,value,message", [
    ("values", [], "non-empty list"), ("values", None, "non-empty list"),
    ("values", [{"class": "SN"}], "scalar literals"),
    ("values", [1], "physical type"), ("exact", "false", "exact must be boolean"),
])
def test_invalid_binding_domains_fail_during_registry_compilation(tmp_path, key, value, message):
    root = tmp_path / "providers"
    destination = root / "fink/ztf"
    shutil.copytree(PROVIDERS_ROOT / "fink/ztf", destination)
    path = destination / "capabilities.yaml"
    document = yaml.safe_load(path.read_text())
    document["predicate_bindings"]["latests"][0][key] = value
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    with pytest.raises(CapabilityGraphError, match=message):
        build_capability_graph(root)


def test_rubin_tag_search_does_not_inherit_ztf_class_equality(graph):
    recipes = graph.query_recipes(broker="fink", origin="lsst", op="semantic_search")
    assert recipes and all(recipe.calls[0].endpoint.startswith("tag_") for recipe in recipes)
    source = program().replace("from ztf", "from lsst")
    assert not validate_dsl(source, graph=graph, continue_from=None).is_runnable


def synthetic_class_population(label):
    """Controlled alert rows, not newly captured responses for these classes."""
    template = recorded("latests.json")[0]
    stop = NOW.timestamp() / 86400 + 2440587.5
    specs = [
        ("ZTF21aaaaaaa", label, stop - 1),
        ("ZTF21aaaaaaa", label, stop - 2),  # repeated object in the class stream
        ("ZTF21bbbbbbb", "Unknown", stop - 1),
        ("ZTF21ccccccc", None, stop - 1),
        ("ZTF21ddddddd", label, stop - 10),  # outside the requested interval
    ]
    rows = []
    for index, (oid, value, jd) in enumerate(specs):
        row = {**deepcopy(template), "i:objectId": oid, "i:candid": 1000 + index, "i:jd": jd}
        row.pop("v:classification", None)
        if value is not None:
            row["v:classification"] = value
        rows.append(row)
    history = rows + [{**deepcopy(rows[0]), "i:candid": 2000, "i:jd": stop - 100,
                       "v:classification": "Unknown"}]
    return rows, history


@pytest.mark.parametrize("label", ADDITIONAL_NATIVE_LABELS)
@pytest.mark.parametrize("reference", [
    "classification.best.class", "classification@fink.best.class", "classification@fink:fink.best.class",
])
def test_additional_ordinary_class_labels_bind_their_exact_native_value_and_keep_recheck(graph, label, reference):
    validation = validate_dsl(program(label, reference), graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    step = validation.compilation.workflow.steps[0]
    plan, = plan_step(step, graph)
    assert plan.predicate_realization.params == {"class": label}
    assert plan.predicate_realization.residual == step.condition
    restored = EndpointPlan.model_validate_json(plan.model_dump_json())
    call = bind_endpoint(step, restored, EndpointRegistry(), reference_time=NOW)
    assert call.params == {"class": label, "startdate": "2021-11-17T21:00:00.000000Z",
                           "stopdate": "2021-11-25T03:00:00.000000Z"}
    with pytest.raises(PlanningDeferredError, match="latest requires"):
        plan_step(WorkflowIR(steps=[step, RecencyStep(count=1)]).steps[0], graph)


@pytest.mark.parametrize("label", ADDITIONAL_NATIVE_LABELS)
@pytest.mark.parametrize("scoped", [False, True])
def test_native_selection_and_complete_local_recheck_agree_with_duplicate_objects_and_full_history(graph, label, scoped):
    population, history = synthetic_class_population(label)
    native = [row for row in population if row.get("v:classification") == label]
    runs = []
    for discovery in (native, population):
        # The second replay deliberately returns the entire controlled
        # population. Local evaluation must select the same scientific objects.
        transport = ReplayTransport(discovery, objects=history)
        source = (f'objects from ztf via fink\nwithin 7d\nfetch classification via fink where best.class = "{label}"\n'
                  if scoped else program(label))
        result = execute_dsl(source + "fetch lightcurve via fink\nfetch classification via fink\n",
                             graph=graph, executor=executor(transport), continue_from=None, reference_time=NOW)
        assert identities(result.portfolios) == {("ztf", "ZTF21aaaaaaa")}
        assert identities(result.result.steps[0].portfolios) == identities(result.portfolios)
        assert identities(normalize_workflow_execution(result.staged.execution).steps[0].portfolios) == identities(result.portfolios)
        assert transport.calls[0][1]["class"] == label
        assert all(params["objectId"] == "ZTF21aaaaaaa" for name, params in transport.calls if name == "objects")
        # Both matching alerts remain attached to one candidate; subsequent
        # history retains the old differently classified point as well.
        initial = result.result.steps[0].portfolios[0]
        assert sum(r.semantic_type == "measurement@ztf:fink" for r in initial.records) == 2
        points = [point for p in result.portfolios for r in p.records
                  if r.semantic_type == "lightcurve@ztf:fink" for point in r.fields["points"]]
        assert {p["identity.source_id"] for p in points} == {1000, 1001, 2000}
        runs.append(identities(result.portfolios))
    assert runs[0] == runs[1]


@pytest.mark.parametrize("label", ADDITIONAL_NATIVE_LABELS)
@pytest.mark.parametrize("kind", ["empty", "different-class", "missing-class", "saturated"])
def test_additional_label_does_not_bypass_missing_evidence_or_alert_cap(graph, label, kind):
    population, _ = synthetic_class_population(label)
    row = population[0]
    if kind == "empty":
        rows = []
    elif kind == "different-class":
        rows = [{**row, "v:classification": "Unknown"}]
    elif kind == "missing-class":
        rows = [{key: value for key, value in row.items() if key != "v:classification"}]
    else:
        # The cap applies to raw alerts before local pruning, even if all
        # returned labels are wrong and would otherwise produce no survivors.
        rows = [{**row, "v:classification": "Unknown"}] * 100
    transport = ReplayTransport(rows)
    kwargs = dict(graph=graph, executor=executor(transport), continue_from=None, reference_time=NOW)
    source = program(label) + "fetch lightcurve via fink\n"
    if kind == "saturated":
        with pytest.raises(WorkflowExecutionError, match=r"incomplete result.*n=100"):
            execute_dsl(source, **kwargs)
    else:
        assert execute_dsl(source, **kwargs).portfolios == ()
    assert [name for name, _ in transport.calls] == ["latests"]


@pytest.mark.parametrize("label", ADDITIONAL_NATIVE_LABELS)
def test_additional_native_class_continuation_keeps_population_clock_and_execution_prefix(graph, label):
    population, history = synthetic_class_population(label)
    transport = ReplayTransport(population, objects=history)
    endpoint_executor = executor(transport)
    first = execute_dsl(program(label), graph=graph, executor=endpoint_executor,
                        continue_from=None, reference_time=NOW)
    before, snapshot = deepcopy(transport.calls), first.to_dict()
    second = execute_dsl("fetch lightcurve via fink\n", graph=graph, executor=endpoint_executor,
                         continue_from=first, reference_time=NOW + timedelta(days=20))
    assert identities(second.portfolios) == identities(first.portfolios) == {("ztf", "ZTF21aaaaaaa")}
    assert first.to_dict() == snapshot
    assert second.workflow.steps[:len(first.workflow.steps)] == first.workflow.steps
    assert second.staged.bindings[0].reference_time == NOW
    assert transport.calls[:len(before)] == before
    assert sum(name == "latests" for name, _ in transport.calls) == 1


@pytest.mark.parametrize("label", [
    "AGN", "SNII", "KN candidate", "(SIMBAD) AGN", "(TNS) SN II",
    "SLSN candidate", "(CTA) Blazar low state", "(CTA) Blazar high state",
])
def test_coarse_aliases_and_special_routes_are_not_inferred_from_native_label_support(graph, label):
    transport = ReplayTransport([])
    assert not validate_dsl(program(label), graph=graph, continue_from=None).is_runnable
    with pytest.raises(SurfaceLoweringError):
        execute_dsl(program(label), graph=graph, executor=executor(transport), continue_from=None)
    assert transport.calls == []
