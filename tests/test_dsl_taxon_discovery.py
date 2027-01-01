"""4a chunk 3: reviewed native supersets and whole headline verification; offline."""
from copy import deepcopy
from itertools import count
import json
from pathlib import Path

import pytest

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime import classification_headline as policy
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.ir.models import CURRENT_DSL_VERSION
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.planner import plan_workflow

ROOT=Path(__file__).parents[1]
CONTRACT=json.loads((ROOT/"tests/fixtures/alerce/ztf/headlines/taxon_search_contract.json").read_text())
# A stamp-only fallback, a contradictory LC/stamp pair, and a duplicate across
# two discovery streams. A rank-2 SN and unreviewed label cannot enter the union.
OBJECTS={
    "ZTF20stampaa": {"lc_classifier":None,"stamp_classifier":"SN","last":59003},
    "ZTF20opposea": {"lc_classifier":"AGN","stamp_classifier":"SN","last":59005},
    "ZTF20shareda": {"lc_classifier":"SNIa","stamp_classifier":"SN","last":59002},
    "ZTF20ranktwo": {"lc_classifier":"AGN","stamp_classifier":"AGN","last":59004},
}
DSL='objects from ztf via alerce\nfetch classification where classification.best.taxon = "supernova"'


class Executor:
    def __init__(self):
        self.calls=[]
        self.ids=count()
    def execute(self,broker,origin,endpoint,params=None,headers=None):
        assert (broker,origin)==("alerce","ztf")
        params=dict(params or {})
        self.calls.append((endpoint,params))
        if endpoint=="query_objects":
            classifier=params["classifier"]
            if "class_name" in params:
                assert params["ranking"]==1
            rows=[]
            for oid,source in OBJECTS.items():
                if "oid" in params and oid!=params["oid"]:
                    continue
                label=source[classifier]
                if "class_name" in params and label!=params["class_name"]:
                    continue
                rows.append({"oid":oid,"meanra":10.,"meandec":20.,"ndet":3,
                             "firstmjd":59000.,"lastmjd":source["last"],
                             "classifier":classifier,"class":label,"probability":0.9})
            if "order_by" in params:
                rows.sort(key=lambda row: row[params["order_by"]], reverse=params["order_mode"] == "DESC")
            payload={"items":rows,"has_next":False}
        elif endpoint=="query_probabilities":
            source=OBJECTS[params["oid"]]
            payload=[{"classifier_name":name,"classifier_version":"fixture",
                      "class_name":label,"ranking":1,"probability":0.9}
                     for name,label in source.items() if name!="last" and label is not None]
            payload.append({"classifier_name":"lc_classifier","classifier_version":"fixture",
                            "class_name":"SNIa","ranking":2,"probability":0.1})
        else:
            raise AssertionError((endpoint,params))
        return ExecutionResult(payload,InternalExecutionProvenance(
            InternalExecutionId(f"taxon:{next(self.ids)}"),broker,origin,endpoint,params))


@pytest.fixture(scope="module")
def graph():return build_capability_graph()


def test_public_taxon_discovery_finds_stamp_fallback_rejects_contradiction_and_deduplicates(graph):
    validated=validate_dsl(DSL,graph=graph,continue_from=None)
    assert validated.is_runnable,validated
    assert [s.op for s in validated.compilation.workflow.steps]==["population","get_classification"]
    executor=Executor()
    result=execute_dsl(DSL,graph=graph,executor=executor,continue_from=None)
    assert {summary_object_identity(p) for p in result.portfolios}=={("ztf","ZTF20stampaa"),("ztf","ZTF20shareda")}
    discovered=[params for endpoint,params in executor.calls if endpoint=="query_objects" and "class_name" in params]
    assert {(p["classifier"],p["class_name"]) for p in discovered}=={
        ("lc_classifier","SNIa"),("lc_classifier","SNIbc"),("lc_classifier","SNII"),
        ("lc_classifier","SLSN"),("stamp_classifier","SN"),
    }
    assert len(discovered)==5
    # Rank one is explicit and no longer depends on the audited API default.
    assert all(params["ranking"] == 1 for params in discovered)
    # No taxonomy tuple or cross-model probability threshold reaches a request.
    assert all("probability" not in params for params in discovered)
    assert all(not isinstance(v,tuple) for _,params in executor.calls for v in params.values())
    retrieved=[p["oid"] for e,p in executor.calls if e=="query_probabilities"]
    # The shared object already has the preferred headline in a search row.
    # The stamp-only rows still need LC evidence before membership is settled.
    assert sorted(retrieved)==sorted(["ZTF20stampaa","ZTF20opposea"])
    for p in result.portfolios:
        native=[r for r in p.records if policy.is_headline_record(r)]
        assert len(native)==1 and policy.compare_taxa(native[0].get("best.taxon"),policy.resolve_taxon("supernova")) is True
    assert len(result.portfolios)==2
    snapshot=result.to_dict()
    assert WorkflowIR.model_validate_json(result.workflow.model_dump_json())==result.workflow
    calls=len(executor.calls)
    continued=execute_dsl('filter classification.best.taxon = "supernova"',graph=graph,executor=executor,continue_from=result)
    assert len(continued.portfolios)==2 and len(executor.calls)==calls
    assert result.to_dict()==snapshot


@pytest.mark.parametrize("broker,origin,reason",[
    # D17: each route's declared reason; ALeRCE/LSST became exact on 29 December.
    ("fink","ztf","class index covers past alerts"),
    ("fink","lsst","Fink's own selections can be requested by name, e.g. classification@most_likely_sn:fink"),
])
def test_unaudited_routes_rejected_with_their_audit_reason(graph,broker,origin,reason):
    result=validate_dsl(f'objects from {origin} via {broker}\nfetch classification where classification.best.taxon = "supernova"',graph=graph,continue_from=None)
    assert result.is_valid and not result.is_runnable
    assert reason in str(result.lowering_error)


def test_labels_are_derived_from_current_policy_candidate_rows_only(graph,monkeypatch):
    original=policy.load_policy("alerce","ztf")
    revised=deepcopy(original)
    lc=next(m for m in revised["classifiers"] if m["producer"]=="lc_classifier")
    lc["vocabulary"]=deepcopy(lc["vocabulary"])
    lc["vocabulary"].append({"label":"new-reviewed-sn","codes":[2224],"scope":"candidate","status":"candidate"})
    lc["vocabulary"].append({"label":"new-unreviewed-sn","codes":None,"scope":"candidate","status":"unreviewed"})
    monkeypatch.setattr(policy,"load_policy",lambda *args,**kwargs:deepcopy(revised))
    validation=validate_dsl(DSL,graph=graph,continue_from=None)
    assert validation.is_runnable,validation
    calls=[p.predicate_realization.params for p in validation.plan.steps[0].endpoint_plans]
    assert {"classifier":"lc_classifier","class_name":"new-reviewed-sn","ranking":1} in calls
    assert all(p["class_name"]!="new-unreviewed-sn" for p in calls)
    assert original["classifiers"]!=revised["classifiers"]


def test_latest_is_global_after_verification_not_per_label_stream(graph):
    executor=Executor()
    result=execute_dsl(DSL+'\nlatest 1',graph=graph,executor=executor,continue_from=None)
    assert [summary_object_identity(p) for p in result.portfolios]==[("ztf","ZTF20stampaa")]
    assert result.workflow.steps[-1].op == "latest"
    assert [p["oid"] for e,p in executor.calls if e=="query_probabilities"]==[
        "ZTF20opposea","ZTF20stampaa"]
    assert result.run.steps[0].latest_walk.cutoff.object_id=="ZTF20stampaa"
    replay=normalize_workflow_execution(result.staged.execution,graph=graph)
    assert [summary_object_identity(p) for p in replay.steps[-1].portfolios]==[("ztf","ZTF20stampaa")]


def test_raw_class_search_keeps_one_request_and_explicitly_pins_best_rank(graph):
    validation=validate_dsl('objects from ztf via alerce\nfetch classification from lc_classifier where classification@lc_classifier:alerce.best.class = "SNIa"',graph=graph,continue_from=None)
    assert validation.is_runnable,validation
    assert len(validation.plan.steps[0].endpoint_plans)==1
    assert validation.plan.steps[0].endpoint_plans[0].predicate_realization.params=={
        "classifier":"lc_classifier","class_name":"SNIa","ranking":1}


def test_whole_probability_condition_is_verified_locally_without_native_threshold(graph):
    executor=Executor()
    result=execute_dsl(DSL+' and classification.best.native_probability >= 0.95',graph=graph,executor=executor,continue_from=None)
    assert result.portfolios==()
    searches=[p for e,p in executor.calls if e=="query_objects" and "class_name" in p]
    assert len(searches)==5 and all("probability" not in p for p in searches)


@pytest.mark.parametrize("condition",[
    'classification@headline:alerce.best.taxon = "supernova"',
    '"supernova" = classification.best.taxon',
])
def test_qualified_headline_and_reversed_equality_keep_same_population(graph,condition):
    result=execute_dsl('objects from ztf via alerce\nfetch classification where '+condition,graph=graph,executor=Executor(),continue_from=None)
    assert {summary_object_identity(p) for p in result.portfolios}=={("ztf","ZTF20stampaa"),("ztf","ZTF20shareda")}


def test_binding_domain_cannot_drop_a_supporting_headline_label(graph):
    from dataclasses import replace
    def restrict(binding):
        if (binding.broker,binding.origin,binding.semantic_path)==("alerce","ztf","classification.best.class"):
            return replace(binding,values=("SNIa",))
        return binding
    restricted=replace(graph,request_constraint_capabilities=tuple(restrict(b) for b in graph.request_constraint_capabilities),
                       recipe_capabilities=tuple(replace(r,calls=tuple(replace(c,predicate_bindings=tuple(restrict(b) for b in c.predicate_bindings))
                                                                     for c in r.calls)) for r in graph.recipe_capabilities))
    validation=validate_dsl(DSL,graph=restricted,continue_from=None)
    assert not validation.is_runnable
    assert "every reviewed headline label" in str(validation.lowering_error)


def test_native_union_snapshot_replans_and_replays_through_canonical_ir(graph):
    validation=validate_dsl(DSL,graph=graph,continue_from=None)
    saved=WorkflowIR.model_validate_json(validation.compilation.workflow.model_dump_json())
    replanned=plan_workflow(saved,graph)
    assert replanned.steps[0].endpoint_plans==validation.plan.steps[0].endpoint_plans
    assert saved.dsl_version==CURRENT_DSL_VERSION


def test_a_failed_native_label_stream_never_returns_a_partial_success(graph):
    from alertissimo.data_layer.execution import EndpointPaginationError
    from alertissimo.orchestration.runtime import WorkflowExecutionError
    class CappedExecutor(Executor):
        def execute(self,broker,origin,endpoint,params=None,headers=None):
            if endpoint=="query_objects" and (params or {}).get("class_name")=="SNII":
                raise EndpointPaginationError("native search page cap reached; narrow your search")
            return super().execute(broker,origin,endpoint,params,headers)
    executor=CappedExecutor()
    with pytest.raises(WorkflowExecutionError,match="narrow your search"):
        execute_dsl(DSL,graph=graph,executor=executor,continue_from=None)
    assert not any(e=="query_probabilities" for e,p in executor.calls)


def test_confirmation_and_latest_consume_the_verified_union(graph):
    executor=Executor()
    result=execute_dsl(DSL+'\nconfirm by 1 via alerce where classification.best.taxon = "supernova"\nlatest 1',graph=graph,executor=executor,continue_from=None)
    assert [summary_object_identity(p) for p in result.portfolios]==[("ztf","ZTF20stampaa")]
    assert [s.op for s in result.workflow.steps]==["population","get_classification","confirm","latest"]
    assert result.workflow.steps[-1].op == "latest"


def test_an_explicit_narrowed_classification_view_cannot_remove_fallback_material(graph):
    validation=validate_dsl(DSL+'\nfetch classification from lc_classifier',graph=graph,continue_from=None)
    assert validation.is_runnable
    assert [step.classifier for step in validation.compilation.workflow.steps if step.op == "get_classification"] == [
        None, "lc_classifier",
    ]


BHRF = "lc_classifier_bhrf_forced_phot"
NATIVE_BHRF = "lc_classifier_BHRF_forced_phot"
NATIVE_DSL = ("objects from ztf via alerce\nfetch classification where "
              f'classification@{BHRF}:alerce.best.taxon = "tde"')
NATIVE_OBJECTS = {
    "ZTF20nativetde": ("TDE", 59004.),
    "ZTF20nativeagn": ("AGN", 59003.),
    "ZTF20nativesn": ("SESN", 59002.),
    "ZTF20nativeunk": ("unreviewed-fixture-label", 59001.),
}


class NativeExecutor(Executor):
    """Case-sensitive rank-one index over a complete controlled population."""
    def execute(self, broker, origin, endpoint, params=None, headers=None):
        assert (broker, origin) == ("alerce", "ztf")
        params = dict(params or {})
        self.calls.append((endpoint, params))
        if endpoint == "query_object":
            _, last = NATIVE_OBJECTS[params["oid"]]
            payload = {"oid": params["oid"], "meanra": 10., "meandec": 20., "ndet": 3,
                       "firstmjd": 59000., "lastmjd": last}
        elif endpoint == "query_objects":
            classifier = params["classifier"]
            assert classifier in (NATIVE_BHRF, "lc_classifier", "stamp_classifier")
            if "class_name" in params:
                assert classifier == NATIVE_BHRF and params["ranking"] == 1
            rows = []
            for oid, (native_label, last) in NATIVE_OBJECTS.items():
                if params.get("oid", oid) != oid:
                    continue
                label = native_label if classifier == NATIVE_BHRF else "AGN"
                if params.get("class_name", label) != label:
                    continue
                row = {"oid": oid, "meanra": 10., "meandec": 20., "ndet": 3,
                       "firstmjd": 59000., "lastmjd": last,
                       "classifier": classifier, "class": label, "probability": 0.9}
                rows.append(row)
                if oid == "ZTF20nativetde":
                    rows.append(dict(row))  # Two matching versions/rows, one candidate.
            if "order_by" in params:
                rows.sort(key=lambda row: (-row["lastmjd"], row["oid"]))
            payload = {"items": rows, "has_next": False}
        elif endpoint == "query_probabilities":
            label, _ = NATIVE_OBJECTS[params["oid"]]
            payload = [{"classifier_name": NATIVE_BHRF, "classifier_version": version,
                        "class_name": label, "ranking": 1, "probability": 0.9}
                       for version in ("2.0.0", "2.1.0")]
            # Rank-two TDEs do not make all objects supporters of the condition.
            payload.append({"classifier_name": NATIVE_BHRF, "classifier_version": "2.1.0",
                            "class_name": "TDE", "ranking": 2, "probability": 0.1})
        else:
            raise AssertionError((endpoint, params))
        return ExecutionResult(payload, InternalExecutionProvenance(
            InternalExecutionId(f"native-taxon:{next(self.ids)}"), broker, origin, endpoint, params))


@pytest.mark.parametrize("condition", [
    f'classification@{BHRF}:alerce.best.taxon = "tde"',
    f'"tde" = classification@{BHRF}:alerce.best.taxon',
])
def test_named_taxon_discovers_the_same_population_as_complete_local_evidence(graph, condition):
    source = "objects from ztf via alerce\nfetch classification where " + condition
    validated = validate_dsl(source, graph=graph, continue_from=None)
    assert validated.is_runnable, validated
    executor = NativeExecutor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert {summary_object_identity(p) for p in result.portfolios} == {("ztf", "ZTF20nativetde")}
    bounded = ("objects " + ", ".join(NATIVE_OBJECTS) + " from ztf via alerce\n"
               "fetch classification\nfilter " + condition)
    local = execute_dsl(bounded, graph=graph, executor=NativeExecutor(), continue_from=None)
    assert {summary_object_identity(p) for p in result.portfolios} == {summary_object_identity(p) for p in local.portfolios}
    searches = [p for e, p in executor.calls if e == "query_objects" and "class_name" in p]
    assert len(searches) == 1
    assert searches[0]["classifier"] == NATIVE_BHRF
    assert searches[0]["class_name"] == "TDE" and searches[0]["ranking"] == 1
    assert all(not isinstance(value, tuple) for _, params in executor.calls for value in params.values())
    assert [p["oid"] for e, p in executor.calls if e == "query_probabilities"] == ["ZTF20nativetde"]
    # Explicit native discovery does not put this classifier into the headline.
    headlines = [r for p in result.portfolios for r in p.records if policy.is_headline_record(r)]
    assert headlines and all(r.get("best.taxon") == (2332,) for r in headlines)
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert {summary_object_identity(p) for p in replay.steps[-1].portfolios} == {("ztf", "ZTF20nativetde")}
    before = deepcopy(executor.calls)
    child = execute_dsl("filter " + condition, graph=graph, executor=executor, continue_from=result)
    assert {summary_object_identity(p) for p in child.portfolios} == {("ztf", "ZTF20nativetde")}
    assert executor.calls == before
    assert plan_workflow(WorkflowIR.model_validate_json(result.workflow.model_dump_json()), graph).steps[0].endpoint_plans == validated.plan.steps[0].endpoint_plans


def test_named_taxon_search_verifies_the_whole_original_condition(graph):
    executor = NativeExecutor()
    result = execute_dsl(NATIVE_DSL + f" and classification@{BHRF}:alerce.best.native_probability > 0.95",
                         graph=graph, executor=executor, continue_from=None)
    assert result.portfolios == ()
    assert any(e == "query_probabilities" for e, _ in executor.calls)
    assert all("probability" not in p for _, p in executor.calls)


def test_named_taxon_latest_uses_only_its_own_reviewed_label_union(graph):
    executor = NativeExecutor()
    source = NATIVE_DSL.replace('"tde"', '"supernova"') + "\nlatest 1"
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [summary_object_identity(p) for p in result.portfolios] == [("ztf", "ZTF20nativesn")]
    searches = [p for e, p in executor.calls if e == "query_objects" and "class_name" in p]
    assert {(p["classifier"], p["class_name"]) for p in searches} == {
        (NATIVE_BHRF, "SNIa"), (NATIVE_BHRF, "SNII"), (NATIVE_BHRF, "SNIIn"),
        (NATIVE_BHRF, "SLSN"), (NATIVE_BHRF, "SESN")}
    assert all(p["ranking"] == 1 for p in searches)
    assert result.run.steps[0].latest_walk.status == "completed"


@pytest.mark.parametrize("producer, reason", [
    ("lc_classifier_bhrf_forced_phot_transient", "non-conditional"),
    ("lc_classifier_atat_forced_phot_beta", "rank-one label-contract search audit"),
])
def test_other_named_models_do_not_borrow_the_bhrf_discovery_audit(graph, producer, reason):
    validation = validate_dsl(NATIVE_DSL.replace(BHRF, producer), graph=graph, continue_from=None)
    assert validation.is_valid and not validation.is_runnable
    assert reason in str(validation.lowering_error)


def test_native_binding_sends_case_sensitive_name_for_raw_class_too(graph):
    source = NATIVE_DSL.replace('best.taxon = "tde"', 'best.class = "TDE"')
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation
    assert validation.plan.steps[0].endpoint_plans[0].predicate_realization.params == {
        "classifier": NATIVE_BHRF, "class_name": "TDE", "ranking": 1}


def test_native_audit_retains_captured_rank_one_and_case_sensitive_contract():
    audit = CONTRACT["native_producer_audit"]
    assert audit["producer"] == BHRF and audit["native_classifier"] == NATIVE_BHRF
    rows = json.loads((ROOT / "tests/fixtures/alerce/ztf/query_probabilities.json").read_text())
    assert any(row["classifier_name"] == NATIVE_BHRF and row["ranking"] == 1 for row in rows)
    assert "ProbabilityORM.classifier_name ==" in audit["source_excerpt"]


@pytest.mark.parametrize("producer, expected", [
    ("lc_classifier", {"ZTF20shareda"}),
    ("stamp_classifier", {"ZTF20stampaa", "ZTF20opposea", "ZTF20shareda"}),
])
def test_explicit_voice_discovery_does_not_apply_headline_precedence(graph, producer, expected):
    source = ('objects from ztf via alerce\n'
              f'fetch classification from {producer} where classification@{producer}:alerce.best.taxon = "supernova"')
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert {summary_object_identity(p)[1] for p in result.portfolios} == expected
    assert all(p["classifier"] == producer for e, p in executor.calls
               if e == "query_objects" and "class_name" in p)


def test_named_model_union_uses_its_current_candidate_rows_only(graph, monkeypatch):
    revised = policy.load_policy("alerce", "ztf")
    method = next(m for m in revised["classifiers"] if m["producer"] == BHRF)
    method["vocabulary"].extend([
        {"label": "reviewed-native-tde", "codes": [2243], "scope": "candidate", "status": "candidate"},
        {"label": "unreviewed-native-tde", "codes": None, "scope": "candidate", "status": "unreviewed"},
    ])
    monkeypatch.setattr(policy, "load_policy", lambda *args, **kwargs: deepcopy(revised))
    validation = validate_dsl(NATIVE_DSL, graph=graph, continue_from=None)
    assert validation.is_runnable, validation
    assert {p.predicate_realization.params["class_name"] for p in validation.plan.steps[0].endpoint_plans} == {
        "TDE", "reviewed-native-tde"}


# Phase-2 item 7 audits the contract, not just the existence of a class filter.
# These pairs retain their bounded questions; none has another reviewed native
# rank-one model search contract. See the policy guide's dated route table.
@pytest.mark.parametrize("broker, origin, producer, reason", [
    ("alerce", "lsst", "stamp_classifier_rubin_beta_20260421", "rank-one label-contract search audit"),
    ("alerce", "lsst", "stamp_classifier_rubin_beta", "rank-one label-contract search audit"),
    ("fink", "ztf", "fink", "non-conditional model"),
    ("fink", "lsst", "fink", "non-conditional model"),
    ("fink", "lsst", "cats", "rank-one label-contract search audit"),
    ("lasair", "ztf", "sherlock", "non-conditional model"),
    ("lasair", "lsst", "sherlock", "non-conditional model"),
    ("antares", "ztf", "superphot_plus", "non-conditional model"),
    ("antares", "lsst", "superphot_plus", "non-conditional model"),
    ("antares", "ztf", "desoto", "rank-one label-contract search audit"),
    ("antares", "lsst", "desoto", "rank-one label-contract search audit"),
])
def test_remaining_pair_native_search_audits_do_not_borrow_alerce_ztf_contract(
    graph, broker, origin, producer, reason,
):
    source = (f"objects from {origin} via {broker}\n"
              f'fetch classification from {producer} where classification@{producer}:{broker}.best.taxon = "supernova"')
    result = validate_dsl(source, graph=graph, continue_from=None)
    assert result.is_valid and not result.is_runnable, result
    assert reason in str(result.lowering_error)


@pytest.mark.parametrize("broker, origin, producer", [
    ("alerce", "lsst", "stamp_classifier_rubin_beta_20260421"),
    ("fink", "lsst", "cats"),
    ("fink", "ztf", "fink"), ("fink", "lsst", "fink"),
    ("lasair", "ztf", "sherlock"), ("lasair", "lsst", "sherlock"),
    ("antares", "ztf", "superphot_plus"), ("antares", "lsst", "superphot_plus"),
])
def test_remaining_pair_audits_preserve_bounded_native_questions(graph, broker, origin, producer):
    oid = "ZTF20auditxx" if origin == "ztf" else "170587117485817955"
    result = validate_dsl(
        f"object {oid} from {origin} via {broker}\n"
        f'fetch classification from {producer} where classification@{producer}:{broker}.best.taxon = "supernova"',
        graph=graph, continue_from=None,
    )
    assert result.is_runnable, result


@pytest.mark.parametrize("broker, origin, reason", [
    ("fink", "ztf", "non-conditional model"),
    ("fink", "lsst", "non-conditional model"),
    ("lasair", "ztf", "non-conditional model"),
    ("lasair", "lsst", "non-conditional model"),
])
def test_reviewed_tns_rows_do_not_establish_a_rank_one_model_discovery_contract(graph, broker, origin, reason):
    method = next(m for m in policy.load_policy(broker, origin)["classifiers"] if m["producer"] == "tns")
    assert method["kind"] == "reported"
    assert any(row["label"] == "SN Ia" and row["status"] == "candidate" for row in method["vocabulary"])
    result = validate_dsl(
        f"objects from {origin} via {broker}\n"
        f'fetch classification from tns where classification@tns:{broker}.best.taxon = "snia"',
        graph=graph, continue_from=None,
    )
    assert result.is_valid and not result.is_runnable, result
    assert reason in str(result.lowering_error)


def test_route_audit_retains_exact_versions_conditional_scope_and_unreviewed_meanings():
    alerce = policy.load_policy("alerce", "lsst")
    method = next(m for m in alerce["classifiers"] if m["producer"] == "stamp_classifier_rubin_beta_20260421")
    assert method["version_rule"] == "exact" and method["versions"] == ["2.0.2", 202]
    for origin in ("ztf", "lsst"):
        inventory = policy.load_policy("antares", origin)
        superphot = next(m for m in inventory["classifiers"] if m["producer"] == "superphot_plus")
        desoto = next(m for m in inventory["classifiers"] if m["producer"] == "desoto")
        assert superphot["kind"] == "conditional_model" and superphot.get("input_survey_field")
        assert not any(row["status"] == "candidate" for row in desoto["vocabulary"])
        assert inventory["headline"] == []
