"""Reported TNS types use existing native interpretation and explicit voices.

Frozen provider payloads supply the response shapes. Labels and object IDs are
controlled substitutions, not a claim of nonempty live TNS acceptance.
"""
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
from alertissimo.data_layer.runtime.record_builder import build_portfolios_from_execution
from alertissimo.dsl.predicate_lowering import lower_expression_predicate
from alertissimo.orchestration.local_semantics import finalize_local_semantics
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth
from scripts import audit_classifiers as audit


ROOT = Path(__file__).parent / "fixtures"
PAIRS = [(broker, origin) for broker in ("fink", "lasair") for origin in ("ztf", "lsst")]
IDS = {"ztf": "ZTF20acpwljl", "lsst": "3069424811013379278"}
TNS_REVIEW = [
    ("SN IIb", (2224,), "IIb"), ("CV", (2234, 2231), None), ("Nova", (2231,), None),
    ("Varstar", (2231, 2233, 2234, 2320, 2331), None), ("M dwarf", (2233,), None),
    ("SN I", (2222, 2223), None),
]
TNS_UNREVIEWED = ("Afterglow", "FRB", "Galaxy", "Light-Echo", "Other", "ILRT", "LRN", "LBV",
                  "Impostor-SN", "SN Ib-Ca-rich")


def payload(broker, origin, endpoint, label="SN Ia", *, fink_class="SN candidate", sherlock_class="AGN"):
    filename = "objects_core" if (broker, origin) == ("fink", "ztf") else endpoint
    if broker == "lasair":
        filename = "object"
    value = json.loads((ROOT / broker / origin / f"{filename}.json").read_text())
    if broker == "fink":
        for row in value:
            row["i:objectId" if origin == "ztf" else "r:diaObjectId"] = (
                IDS[origin] if origin == "ztf" else int(IDS[origin]))
            if origin == "ztf":
                row.update({"d:tns": label, "v:classification": fink_class})
            elif endpoint == "sources":
                row["f:xm_tns_type"] = label
        return value
    if origin == "ztf":
        value["objectId"] = IDS[origin]
        context = value
    else:
        value["diaObjectId"] = int(IDS[origin])
        context = value["lasairData"]
    context["TNS"]["type"] = label
    context["sherlock"]["classification"] = sherlock_class
    return [value] if endpoint == "objects" else value


class Executor:
    def __init__(self, *, label="SN Ia", fink_class="SN candidate", sherlock_class="AGN"):
        self.calls, self.ids = [], count()
        self.options = dict(label=label, fink_class=fink_class, sherlock_class=sherlock_class)

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = deepcopy(dict(params or {}))
        self.calls.append((broker, origin, endpoint, params))
        return ExecutionResult(
            payload(broker, origin, endpoint, **self.options),
            InternalExecutionProvenance(InternalExecutionId(f"tns:{next(self.ids)}"),
                                        broker, origin, endpoint, params=params),
        )


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def test_captured_fink_tns_label_keeps_a_separate_catalogue_assessment(graph):
    capture = json.loads((ROOT / 'fink/lsst/classifier_audit_tns.json').read_text())
    row, = capture['payload']
    oid = str(row['r:diaObjectId'])
    raw, = build_portfolios_from_execution(ExecutionResult(
        capture['payload'], InternalExecutionProvenance(InternalExecutionId('tns:captured'),
                                                        'fink', 'lsst', 'sources')))
    candidate, = [record for record in raw.records if record.semantic_type == 'classification@tns:fink']
    matched, = [record for record in raw.records if record.semantic_type == 'crossmatch@tns:fink']
    assert candidate.get('best.class') == matched.get('classification.assessment.catalogue.class') == 'SN Ia'
    assert matched.get('identity.object_id') == 'SN 2025mbp' and matched.get('redshift') == 0.04616
    assert not matched.has('classification.best.class')
    program = f'object {oid} from lsst via fink\nfetch crossmatch from tns via fink\n'
    condition = 'filter crossmatch@tns:fink.classification.assessment.catalogue.class = "SN Ia"'
    validation = validate_dsl(program + condition, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    retired = validate_dsl(program + condition.replace('assessment.catalogue', 'best'), graph=graph,
                           continue_from=None)
    assert not retired.is_valid
    assert any('renamed to' in issue.message for issue in retired.semantic.errors)


@pytest.mark.parametrize("broker,origin", PAIRS)
@pytest.mark.parametrize("label,codes,subtype", [
    ("SN Ia", (2222,), None), ("TDE", (2243,), None), ("SN", (2220, 2242, 2246), None),
] + TNS_REVIEW)
def test_reported_classification_is_a_native_candidate_but_never_a_headline(broker, origin, label, codes, subtype):
    endpoint = "sources" if (broker, origin) == ("fink", "lsst") else "object" if broker == "lasair" else "objects"
    execution = Executor(label=label).execute(broker, origin, endpoint)
    raw, = build_portfolios_from_execution(execution, validate_semantic_model=True)
    result = policy.materialize_headlines(raw)
    records = [r for r in result.records if r.semantic_type == f"classification@tns:{broker}"]
    assert records and all(r.get("best.taxon") == tuple(sorted(codes)) for r in records)
    assert all(r.get("best.class") == label and r.get("best.subtype") == subtype for r in records)
    assert all(r.get("best.status") == "available" and r.get("best.scope") == "candidate" for r in records)
    assert all(r.internal_source.internal_execution_id == execution.execution_provenance.internal_execution_id for r in records)
    assert all(r.get("best.basis") is None and r.get("best.probability") is None for r in records)
    assert all(r.get("best.source_method") != "tns"
               for r in result.records if policy.is_headline_record(r))
    inventory = policy.load_policy(broker, origin)
    assert next(m for m in inventory["classifiers"] if m["producer"] == "tns")["kind"] == "reported"
    assert "tns" not in inventory["headline"]


@pytest.mark.parametrize("broker,origin", PAIRS)
@pytest.mark.parametrize("field,label", [("best.taxon", "tde"), ("best.class", "TDE")])
def test_native_tns_query_executes_and_continues_without_more_calls(graph, broker, origin, field, label):
    condition = f'classification@tns:{broker}.{field} = "{label}"'
    source = f'object {IDS[origin]} from {origin} via {broker}\nfetch classification from tns where {condition}'
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    executor = Executor(label="TDE")
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [summary_object_identity(p) for p in result.portfolios] == [(origin, IDS[origin])]
    before, calls = result.to_dict(), deepcopy(executor.calls)
    child = execute_dsl("filter " + condition, graph=graph, executor=executor, continue_from=result)
    assert len(child.portfolios) == 1 and executor.calls == calls and result.to_dict() == before
    replay = finalize_local_semantics(normalize_workflow_execution(result.staged.execution))
    assert [summary_object_identity(p) for p in replay.steps[-1].portfolios] == [(origin, IDS[origin])]
    assert executor.calls == calls


@pytest.mark.parametrize("broker,origin", PAIRS)
def test_missing_or_unreviewed_tns_is_unknown_under_not(broker, origin):
    endpoint = "sources" if (broker, origin) == ("fink", "lsst") else "object" if broker == "lasair" else "objects"
    for label in (None, "", "Unknown", *TNS_UNREVIEWED, "new TNS type"):
        raw, = build_portfolios_from_execution(Executor(label=label).execute(broker, origin, endpoint))
        result = policy.materialize_headlines(raw)
        for prefix in ("", "not "):
            predicate = lower_expression_predicate(
                prefix + f'(classification@tns:{broker}.best.taxon = "supernova")', frozenset({"classification"}))
            assert evaluate_portfolio_predicate_truth(result, predicate) is None


@pytest.mark.parametrize("voice,expected", [("tns:lasair", 1), ("lasair", 0)])
def test_explicit_tns_voice_votes_but_default_lasair_never_borrows_it(graph, voice, expected):
    source = (f'object {IDS["ztf"]} from ztf via fink\n'
              'fetch classification\n'
              f'confirm by 2 via fink, {voice} where classification.best.taxon = "supernova"')
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert len(result.portfolios) == expected
    assert [(s.broker, s.producer) for s in result.workflow.steps[-1].voices] == [
        ("fink", None), ("lasair", "tns" if expected else None)]


def test_fink_composite_tns_label_cannot_double_count_reported_evidence(graph):
    source = (f'object {IDS["ztf"]} from ztf via lasair\n'
              'fetch classification\n'
              'confirm by 2 via fink, tns:lasair where classification.best.taxon = "supernova"')
    result = execute_dsl(source, graph=graph, executor=Executor(
        fink_class="(TNS) SN Ia", sherlock_class="SN"), continue_from=None)
    assert result.portfolios == ()
    method = policy.load_policy("fink", "ztf")["classifiers"]
    row = next(r for m in method if m["producer"] == "fink" for r in m["vocabulary"]
               if r["label"] == "(TNS) SN Ia")
    assert row["status"] == "catalogue_association" and row["codes"] is None


def test_explicit_fink_tns_voice_uses_its_report_instead_of_its_composite(graph):
    source = (f'object {IDS["ztf"]} from ztf via lasair\n'
              'fetch classification\n'
              'confirm by 2 via lasair, tns:fink where classification.best.taxon = "supernova"')
    result = execute_dsl(source, graph=graph, executor=Executor(
        fink_class="(TNS) SN Ia", sherlock_class="SN"), continue_from=None)
    assert len(result.portfolios) == 1
    example = validate_dsl(
        f'object {IDS["ztf"]} from ztf via fink\n'
        'fetch classification\n'
        'confirm by 2 via alerce, tns:lasair where classification.best.taxon = "supernova"', graph=graph, continue_from=None)
    assert example.is_runnable, example.lowering_error


@pytest.mark.parametrize("label,codes", [("SN Ia", (2222,))] + [(label, codes) for label, codes, _ in TNS_REVIEW])
def test_existing_unreviewed_receipts_remain_pinned_after_inventory_review(monkeypatch, label, codes):
    inventory = policy.load_policy("lasair", "ztf")
    old = deepcopy(inventory)
    method = next(m for m in old["classifiers"] if m["producer"] == "tns")
    for row in method["vocabulary"]:
        row.update(codes=None, status="unreviewed")
        row.pop("subtype", None)
    raw, = build_portfolios_from_execution(Executor(label=label).execute("lasair", "ztf", "object"))
    with monkeypatch.context() as context:
        context.setattr(policy, "load_policy", lambda *args, **kwargs: deepcopy(old))
        stored = policy.materialize_headlines(raw)
    record, = [r for r in stored.records if r.semantic_type == "classification@tns:lasair"]
    assert record.get("best.status") == "unreviewed" and record.get("best.taxon") is None
    assert policy.materialize_headlines(stored) == stored
    fresh = policy.materialize_headlines(raw)
    assert next(r for r in fresh.records if r.semantic_type == "classification@tns:lasair").get("best.taxon") == tuple(sorted(codes))


@pytest.mark.parametrize("broker,origin", PAIRS)
def test_weekly_audit_reports_new_tns_labels_as_unreviewed_without_headline_suggestion(broker, origin):
    endpoint = "sources" if (broker, origin) == ("fink", "lsst") else "object" if broker == "lasair" else "objects"
    inventory = policy.load_policy(broker, origin)
    snapshot = deepcopy(inventory)
    observed = audit.observe_probe(broker, origin, payload(broker, origin, endpoint, "new TNS type"),
                                   audit.mapping_outputs(broker, origin))
    report = audit.compare(inventory, observed)
    assert any("new labels for tns" in finding for finding in report["findings"])
    assert "tns" not in report["suggestions"]
    amended, unresolved = audit.candidate_policy(inventory, report["additions"])
    assert not unresolved and amended["headline"] == inventory["headline"]
    tns = next(m for m in amended["classifiers"] if m["producer"] == "tns")
    assert tns["kind"] == "reported" and tns["vocabulary"][-1] == {
        "label": "new TNS type", "codes": None, "scope": "candidate", "status": "unreviewed"}
    assert inventory == snapshot


@pytest.mark.parametrize("broker,origin", PAIRS)
@pytest.mark.parametrize("label,codes,subtype", TNS_REVIEW)
def test_tns_meaning_review_leaves_headline_outcomes_and_digest_unchanged(broker, origin, label, codes, subtype):
    reviewed = policy.load_policy(broker, origin)
    previous = deepcopy(reviewed)
    tns = next(m for m in previous["classifiers"] if m["producer"] == "tns")
    for row in tns["vocabulary"]:
        if row["label"] in {name for name, _, _ in TNS_REVIEW}:
            row.update(codes=None, status="unreviewed")
            row.pop("subtype", None)
    endpoint = "sources" if (broker, origin) == ("fink", "lsst") else "object" if broker == "lasair" else "objects"
    raw, = build_portfolios_from_execution(Executor(label=label).execute(broker, origin, endpoint))
    before = policy.derive_headline_fields(raw, broker=broker, origin=origin, policy=previous)
    after = policy.derive_headline_fields(raw, broker=broker, origin=origin, policy=reviewed)
    assert after == before


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_qualified_tns_cv_taxon_is_true_for_a_cv_report(graph, origin):
    condition = 'classification@tns:lasair.best.taxon = "cataclysmic_variable"'
    executed = execute_dsl(f'object {IDS[origin]} from {origin} via lasair\nfetch classification from tns where {condition}',
                           graph=graph, executor=Executor(label="CV"), continue_from=None)
    assert [summary_object_identity(p) for p in executed.portfolios] == [(origin, IDS[origin])]
    predicate = lower_expression_predicate(condition, frozenset({"classification"}))
    assert evaluate_portfolio_predicate_truth(executed.portfolios[0], predicate) is True


@pytest.mark.parametrize("broker,origin", PAIRS)
def test_only_the_agreed_tns_rows_remain_unreviewed(broker, origin):
    inventory = policy.load_policy(broker, origin)
    method = next(m for m in inventory["classifiers"] if m["producer"] == "tns")
    assert {row["label"] for row in method["vocabulary"] if row["status"] == "unreviewed"} == set(TNS_UNREVIEWED)
    assert all(row["codes"] is None for row in method["vocabulary"] if row["status"] == "unreviewed")
