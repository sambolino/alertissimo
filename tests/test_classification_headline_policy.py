"""Counterexamples for opt-in native headline selection; no network requests."""

from copy import deepcopy
from dataclasses import replace
import json
import math
import os
from pathlib import Path
from shutil import copy2

import pytest
import yaml

from alertissimo.data_layer.representations import (
    InternalExecutionId, InternalExecutionProvenance, InternalPortfolioId,
    InternalRecordId, InternalRecordSource, Portfolio, SemanticRecord,
)
from alertissimo.data_layer.runtime.classification_headline import (
    HeadlinePolicyError, derive_headline_fields, load_policy, validate_policy,
)
from alertissimo.data_layer.runtime.record_builder import _semantic_identifier, build_portfolios_from_execution
from alertissimo.data_layer.execution import ExecutionResult


ROOT = Path(__file__).parents[1]


@pytest.fixture
def policy_tree(tmp_path, monkeypatch):
    from alertissimo.data_layer.runtime import classification_headline as owner

    root = tmp_path / "providers"
    directory = root / "alerce" / "ztf"
    directory.mkdir(parents=True)
    copy2(owner.PROVIDERS_ROOT / "alerce" / "ztf" / "classifiers.yaml", directory)
    semantic = tmp_path / "semantic_model"
    semantic.mkdir()
    copy2(owner.PROVIDERS_ROOT.parent / "semantic_model" / "classification_taxonomy.yaml", semantic)
    monkeypatch.setattr(owner, "PROVIDERS_ROOT", root)
    return owner, root


def test_policy_and_taxonomy_cache_hits_do_not_parse_or_validate_again(policy_tree, monkeypatch):
    owner, root = policy_tree
    expected = owner.load_policy("alerce", "ztf", providers_root=root)
    taxonomy = owner.load_taxonomy()

    def forbidden(*args, **kwargs):
        raise AssertionError("unchanged policy/taxonomy must reuse parsed, validated content")

    monkeypatch.setattr(owner, "safe_load_yaml", forbidden)
    monkeypatch.setattr(owner, "validate_policy", forbidden)
    monkeypatch.setattr(owner, "validate_taxonomy", forbidden)
    assert owner.load_policy("alerce", "ztf", providers_root=root) == expected
    assert owner.load_taxonomy() == taxonomy


def test_policy_and_taxonomy_results_are_defensive_copies():
    from alertissimo.data_layer.runtime import classification_headline as owner

    expected = owner.load_policy("fink", "ztf")
    changed = owner.load_policy("fink", "ztf")
    changed["headline"].clear()
    changed["classifiers"][0]["vocabulary"][0]["label"] = "caller mutation"
    assert owner.load_policy("fink", "ztf") == expected
    taxonomy = owner.load_taxonomy()
    snapshot = deepcopy(taxonomy)
    taxonomy["nodes"][0]["name"] = "caller mutation"
    taxonomy["aliases"][0]["codes"].clear()
    assert owner.load_taxonomy() == snapshot


def test_edited_policy_reloads_with_preserved_size_and_timestamp(policy_tree):
    owner, root = policy_tree
    path = root / "alerce" / "ztf" / "classifiers.yaml"
    document = owner.load_policy("alerce", "ztf", providers_root=root)
    document["note"] = "cache revision one"
    path.write_text(yaml.safe_dump(document, sort_keys=False))
    first = owner.load_policy("alerce", "ztf", providers_root=root)
    stat = path.stat()
    path.write_bytes(path.read_bytes().replace(b"cache revision one", b"cache revision two"))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert path.stat().st_size == stat.st_size and path.stat().st_mtime_ns == stat.st_mtime_ns
    second = owner.load_policy("alerce", "ztf", providers_root=root)
    assert first["note"] == "cache revision one"
    assert second["note"] == "cache revision two"


def test_taxonomy_edits_reload_and_invalidate_policy_validation(policy_tree):
    owner, root = policy_tree
    owner.load_policy("alerce", "ztf", providers_root=root)
    taxonomy = owner.load_taxonomy()
    path = root.parent / "semantic_model" / "classification_taxonomy.yaml"
    taxonomy["nodes"][0]["name"] += " edited"
    path.write_text(yaml.safe_dump(taxonomy, sort_keys=False))
    assert owner.load_taxonomy()["nodes"][0]["name"] == taxonomy["nodes"][0]["name"]
    owner.load_policy("alerce", "ztf", providers_root=root)
    taxonomy["nodes"][0]["parent"] = 999999
    path.write_text(yaml.safe_dump(taxonomy, sort_keys=False))
    with pytest.raises(HeadlinePolicyError, match="parent does not exist"):
        owner.load_policy("alerce", "ztf", providers_root=root)


def classifier(policy, producer):
    return next(item for item in policy["classifiers"] if item["producer"] == producer)


def portfolio(broker="alerce", origin="ztf", rows=(), times=None):
    execution_id = InternalExecutionId("execution:test")
    records = [SemanticRecord(InternalRecordId("record:summary"), f"summary@{origin}:{broker}",
                              {"identity.object_id": "object-1"})]
    for index, (producer, fields) in enumerate(rows):
        source = InternalRecordSource(execution_id, "fixture", "[]", index)
        records.append(SemanticRecord(InternalRecordId(f"record:{index}"),
                                      f"classification@{producer}:{broker}", fields, source))
        if times is not None and times[index] is not None:
            records.append(SemanticRecord(InternalRecordId(f"measurement:{index}"),
                                          f"measurement@{origin}:{broker}",
                                          {"time.mjd": times[index]}, source))
    return Portfolio(InternalPortfolioId("portfolio:test"), tuple(records), executions=(
        InternalExecutionProvenance(execution_id, broker, origin, "fixture"),
    ))


def ranked(label, version="test-version", probability=0.5, rank=1):
    return {"assessment.result.class": label, "assessment.result.rank": rank,
            "assessment.result.probability": probability, "provenance.producer.version": version}


@pytest.mark.parametrize("broker", ["alerce", "fink", "lasair", "antares"])
@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_all_eight_packaged_policies_validate(broker, origin):
    policy = load_policy(broker, origin)
    validate_policy(policy)
    assert policy["schema_version"] == 2
    path = ROOT / "alertissimo/data_layer/providers" / broker / origin / "classifiers.yaml"
    # Shared reviewed rows use YAML anchors; other files may remain JSON subsets.
    assert yaml.safe_load(path.read_text()) == policy
    assert all(method["producer"] == _semantic_identifier(method["producer"]) for method in policy["classifiers"])
    assert not path.with_name("classification_headline.yaml").exists()


@pytest.mark.parametrize("kind", ["conditional_model", "filter_tag", "score_only", "reported"])
def test_forbidden_classifier_kinds_cannot_be_headlines(kind):
    policy = load_policy("alerce", "ztf")
    classifier(policy, "lc_classifier")["kind"] = kind
    with pytest.raises(HeadlinePolicyError, match="forbidden kind"):
        validate_policy(policy)


@pytest.mark.parametrize("defect,message", [
    ("schema", "schema"), ("old_keys", "keys"), ("duplicate_producer", "duplicate"),
    ("duplicate_headline", "duplicate"), ("missing_producer", "not in the inventory"),
    ("no_candidate", "no reviewed candidate"), ("status", "row status"),
    ("unreviewed_codes", "null"), ("scope", "candidate scope"),
    ("description", "description"), ("unknown_option", "declaration"),
    ("selection_rule", "selection rules"),
])
def test_inventory_loader_rejects_malformed_declarations(tmp_path, defect, message):
    policy = load_policy("alerce", "ztf")
    method = classifier(policy, "lc_classifier")
    if defect == "schema":
        policy["schema_version"] = 1
    elif defect == "old_keys":
        policy["methods"] = []
    elif defect == "duplicate_producer":
        policy["classifiers"].append(deepcopy(method))
    elif defect == "duplicate_headline":
        policy["headline"].append("lc_classifier")
    elif defect == "missing_producer":
        policy["headline"] = ["new_classifier"]
    elif defect == "no_candidate":
        for row in method["vocabulary"]:
            row.update(status="unreviewed", codes=None)
    elif defect == "status":
        method["vocabulary"][0]["status"] = "reported"
    elif defect == "unreviewed_codes":
        method["vocabulary"][0]["status"] = "unreviewed"
    elif defect == "scope":
        method["vocabulary"][0]["scope"] = "catalogue_association"
    elif defect == "description":
        method["description"] = " "
    elif defect == "unknown_option":
        method["values_by_producer"] = {}
    else:
        del method["version_rule"]
    directory = tmp_path / "alerce/ztf"
    directory.mkdir(parents=True)
    (directory / "classifiers.yaml").write_text(json.dumps(policy))
    with pytest.raises(HeadlinePolicyError, match=message):
        load_policy("alerce", "ztf", providers_root=tmp_path)


def test_classifier_order_has_no_selection_meaning_but_headline_order_does():
    policy = load_policy("alerce", "ztf")
    p = portfolio(rows=[("lc_classifier", ranked("SNIa")), ("stamp_classifier", ranked("SN"))])
    original = derive_headline_fields(p, broker="alerce", origin="ztf", policy=policy)
    reordered = deepcopy(policy)
    reordered["classifiers"].reverse()
    result = derive_headline_fields(p, broker="alerce", origin="ztf", policy=reordered)
    assert {k: v for k, v in original.items() if k != "best.policy_digest"} == {
        k: v for k, v in result.items() if k != "best.policy_digest"}
    reordered["headline"].reverse()
    result = derive_headline_fields(p, broker="alerce", origin="ztf", policy=reordered)
    assert result["best.source_method"] == "stamp_classifier"
    assert result["best.taxon"] == (2220, 2242, 2246)


def test_same_label_is_interpreted_in_its_own_classifier_vocabulary():
    policy = load_policy("alerce", "ztf")
    # Synthetic policy counterexample: a shared spelling is not a global meaning.
    vocabulary = classifier(policy, "stamp_classifier")["vocabulary"]
    index = next(i for i, row in enumerate(vocabulary) if row["label"] == "AGN")
    vocabulary[index] = deepcopy(vocabulary[index])  # Isolate this synthetic review from shared YAML rows.
    vocabulary[index]["codes"] = [1000]
    for producer, expected in [("lc_classifier", (2332,)), ("stamp_classifier", (1000,))]:
        result = derive_headline_fields(portfolio(rows=[(producer, ranked("AGN"))]),
                                        broker="alerce", origin="ztf", policy=policy)
        assert result["best.taxon"] == expected


def test_unreviewed_rows_are_known_abstentions_and_do_not_trigger_fallback():
    policy = load_policy("alerce", "ztf")
    classifier(policy, "lc_classifier")["vocabulary"].append({
        "label": "new_native_label", "codes": None, "scope": "candidate", "status": "unreviewed",
    })
    p = portfolio(rows=[("lc_classifier", ranked("new_native_label")), ("stamp_classifier", ranked("SN"))])
    result = derive_headline_fields(p, broker="alerce", origin="ztf", policy=policy)
    assert result["best.status"] == "unreviewed" and "best.taxon" not in result
    assert result["best.source_method"] == "lc_classifier"
    assert result["best.native_class"] == "new_native_label"
    assert result["best.candidate_status"] == "unknown"
    assert result["best.input_record_ids"] == ("record:0", "record:1")


def test_lc_precedence_is_not_probability_maximization_and_does_not_mutate_inputs():
    p = portfolio(rows=[("lc_classifier", ranked("SNIa", probability=0.01)),
                        ("stamp_classifier", ranked("AGN", probability=0.99))])
    original = tuple(dict(r.fields) for r in p.records)
    result = derive_headline_fields(p, broker="alerce", origin="ztf")
    assert result["best.taxon"] == (2222,)
    assert result["best.native_class"] == "SNIa"
    assert result["best.subtype"] == "Ia"
    assert result["best.native_probability"] == 0.01
    assert result["best.source_method"] == "lc_classifier"
    assert result["best.candidate_status"] == "candidate"
    assert result["best.selected_record_ids"] == ("record:0",)
    assert result["best.input_record_ids"] == ("record:0", "record:1")
    assert tuple(dict(r.fields) for r in p.records) == original


def test_stamp_fallback_only_when_lc_has_no_selected_output():
    p = portfolio(rows=[("lc_classifier", ranked("SNIa", rank=2)),
                        ("stamp_classifier", ranked("AGN"))])
    result = derive_headline_fields(p, broker="alerce", origin="ztf")
    assert result["best.source_method"] == "stamp_classifier"
    assert result["best.taxon"] == (2332,)


def test_broker_selected_summary_resolves_historical_probability_versions():
    p = portfolio(rows=[("lc_classifier", ranked("SNIa", version="old")),
                        ("lc_classifier", ranked("SNII", version="new")),
                        ("lc_classifier", {"best.class": "SNIbc", "best.probability": 0.525456})])
    result = derive_headline_fields(p, broker="alerce", origin="ztf")
    assert result["best.native_class"] == "SNIbc"
    assert result["best.source_version"] is None
    assert result["best.selected_record_ids"] == ("record:2",)


@pytest.mark.parametrize("second_label", ["SNIa", "SNII"])
def test_label_contract_versions_agree_only_on_identical_labels(second_label):
    p = portfolio(rows=[("lc_classifier", ranked("SNIa", version="1.0")),
                        ("lc_classifier", ranked(second_label, version="99.0")),
                        ("stamp_classifier", ranked("SN"))])
    result = derive_headline_fields(p, broker="alerce", origin="ztf")
    if second_label == "SNIa":
        assert result["best.status"] == "available"
        assert result["best.taxon"] == (2222,)
        assert result["best.source_version"] == ('"1.0"', '"99.0"')
    else:
        assert result["best.status"] == "conflict"
        assert "best.taxon" not in result
    assert result["best.source_method"] == "lc_classifier"


def test_same_version_rank_one_tie_is_not_broken_by_probability_or_order():
    rows = [("lc_classifier", ranked("SNIa", probability=0.9)),
            ("lc_classifier", ranked("AGN", probability=0.1))]
    for ordered in (rows, list(reversed(rows))):
        result = derive_headline_fields(portfolio(rows=ordered), broker="alerce", origin="ztf")
        assert result["best.status"] == "conflict"


def test_new_label_fails_explicitly_without_fallback_or_native_data_loss():
    p = portfolio(rows=[("lc_classifier", ranked("UnreviewedClass")),
                        ("stamp_classifier", ranked("SN"))])
    result = derive_headline_fields(p, broker="alerce", origin="ztf")
    assert result["best.status"] == "error"
    assert result["best.error_code"] == "unmapped_label"
    assert result["best.native_class"] == "UnreviewedClass"
    assert "best.taxon" not in result


def test_duplicate_witnesses_do_not_choose_a_metric():
    p = portfolio(rows=[("stamp_classifier", ranked("SN", probability=0.2)),
                        ("stamp_classifier", ranked("SN", probability=0.8))])
    result = derive_headline_fields(p, broker="alerce", origin="ztf")
    assert result["best.taxon"] == (2220, 2242, 2246)
    assert "best.native_probability" not in result
    assert result["best.selected_record_ids"] == ("record:0", "record:1")


@pytest.mark.parametrize("version", [202, "2.0.2"])
def test_lsst_pinned_method_and_explicit_native_version_identifiers(version):
    p = portfolio(origin="lsst", rows=[
        ("stamp_classifier_rubin_beta", ranked("AGN", version=201, probability=0.99)),
        ("stamp_classifier_rubin_beta_20260421", ranked("SN", version=version, probability=0.1)),
    ])
    result = derive_headline_fields(p, broker="alerce", origin="lsst")
    assert result["best.taxon"] == (2220, 2242, 2246)
    assert result["best.source_version"] == version


@pytest.mark.parametrize("version", [None, "202", 203, "2.0.3"])
def test_unreviewed_lsst_versions_abstain(version):
    p = portfolio(origin="lsst", rows=[("stamp_classifier_rubin_beta_20260421", ranked("SN", version=version))])
    result = derive_headline_fields(p, broker="alerce", origin="lsst")
    assert result["best.status"] == "unsupported_version"
    assert "best.taxon" not in result


def test_new_classifier_never_displaces_pinned_method():
    p = portfolio(origin="lsst", rows=[("stamp_classifier_rubin_beta_20990101", ranked("SN", version="100"))])
    assert derive_headline_fields(p, broker="alerce", origin="lsst")["best.status"] == "missing"


def test_fink_latest_uses_exact_row_linked_observation_not_score_or_array_order():
    p = portfolio("fink", rows=[("fink", {"best.class": "SN candidate"}),
                                 ("fink", {"best.class": "Microlensing candidate"})], times=[60002, 60001])
    result = derive_headline_fields(p, broker="fink", origin="ztf")
    assert result["best.taxon"] == (2220, 2242, 2246)
    assert result["best.observation_mjd"] == 60002


def test_fink_missing_observation_order_and_ties_abstain():
    rows = [("fink", {"best.class": "SN candidate"}), ("fink", {"best.class": "Microlensing candidate"})]
    for times, status in [([60002, None], "observation_order_unresolved"), ([60002, 60002], "conflict")]:
        result = derive_headline_fields(portfolio("fink", rows=rows, times=times), broker="fink", origin="ztf")
        assert result["best.status"] == status
        assert "best.taxon" not in result


def test_fink_full_catalogue_and_unknown_sentinel_are_accounted_separately():
    policy = load_policy("fink", "ztf")
    method = classifier(policy, "fink")
    # 369 published labels, of which Ambiguous is a sentinel; Unknown is additional.
    assert len(method["vocabulary"]) == 721  # 368 original + 358 bare - 5 duplicates
    assert len(method["sentinels"]) == 2
    for label in ["Unknown", "Ambiguous"]:
        result = derive_headline_fields(portfolio("fink", rows=[("fink", {"best.class": label})]), broker="fink", origin="ztf")
        assert result["best.status"] == "sentinel"
    label = "(TNS) SN Ia"
    assert any(v["label"] == label for v in method["vocabulary"])
    result = derive_headline_fields(portfolio("fink", rows=[("fink", {"best.class": label})]), broker="fink", origin="ztf")
    assert result["best.scope"] == "catalogue_association"
    assert result["best.status"] == "recognized_no_proposition"
    assert result["best.candidate_status"] == "reported"
    assert "best.taxon" not in result


@pytest.mark.parametrize("code,expected", [(11,(2220,)), (12,(2230,)), (13,(2240,)), (21,(2320,)), (22,(2332,))])
def test_fink_lsst_codes_have_finite_explicit_meanings(code, expected):
    p = portfolio("fink", "lsst", [("fink", {"best.class": code, "assessment.crossmatch.class": "AGN"})])
    assert derive_headline_fields(p, broker="fink", origin="lsst")["best.taxon"] == expected


@pytest.mark.parametrize("label,status", [(-1,"sentinel"), ("11","error"), (True,"error"), (99,"error")])
def test_fink_codes_are_not_silently_coerced(label, status):
    p = portfolio("fink", "lsst", [("fink", {"best.class": label})])
    assert derive_headline_fields(p, broker="fink", origin="lsst")["best.status"] == status


@pytest.mark.parametrize("reliability", [1,2,3])
def test_sherlock_contextual_headline_is_not_physical_confirmation(reliability):
    p = portfolio("lasair", rows=[("sherlock", {"best.class": "SN", "best.score": reliability})])
    result = derive_headline_fields(p, broker="lasair", origin="ztf")
    assert result["best.taxon"] == (2220, 2242, 2246)
    assert result["best.basis"] == "contextual"
    assert result["best.candidate_status"] == "candidate"
    assert result["best.native_score"] == reliability
    assert "best.native_probability" not in result


def test_catalogue_class_and_unattributed_class_never_become_candidate_votes():
    p = portfolio("lasair", rows=[("sherlock", {"best.class": "SN"})])
    summary, record = p.records
    for invalid in [replace(record, semantic_type="crossmatch@sherlock:lasair"),
                    replace(record, internal_source=None)]:
        result = derive_headline_fields(replace(p, records=(summary, invalid)), broker="lasair", origin="ztf")
        assert result["best.status"] == "missing"


def test_conflicting_object_identity_cannot_supply_a_headline():
    p = portfolio("lasair", rows=[("sherlock", {"best.class": "SN"})])
    extra = SemanticRecord(InternalRecordId("record:other"), "summary@ztf:lasair",
                           {"identity.object_id": "different-object"})
    result = derive_headline_fields(replace(p, records=p.records + (extra,)), broker="lasair", origin="ztf")
    assert result["best.status"] == "identity_unresolved"
    assert "best.taxon" not in result


def test_channel_or_execution_from_another_broker_cannot_supply_a_headline():
    p = portfolio("lasair", rows=[("sherlock", {"best.class": "SN"})])
    summary, record = p.records
    mismatched = replace(record, semantic_type="classification@sherlock:fink")
    assert derive_headline_fields(replace(p, records=(summary, mismatched)), broker="lasair", origin="ztf")["best.status"] == "missing"
    assert derive_headline_fields(p, broker="alerce", origin="ztf")["best.status"] == "missing"


def test_conditional_superphot_is_inventoried_without_becoming_a_headline():
    p = portfolio("antares", rows=[("superphot_plus", {"best.class": "SN Ibc"})])
    assert derive_headline_fields(p, broker="antares", origin="ztf")["best.status"] == "headline_unresolved"
    explicit = portfolio("antares", rows=[("superphot_plus", {"best.class": "SN Ibc", "provenance.input_survey": "ztf"})])
    result = derive_headline_fields(explicit, broker="antares", origin="ztf")
    assert result["best.status"] == "headline_unresolved" and "best.taxon" not in result
    inventory = load_policy("antares", "ztf")
    method = classifier(inventory, "superphot_plus")
    assert inventory["headline"] == [] and method["kind"] == "conditional_model"
    assert method["input_survey_field"] == "provenance.input_survey"
    assert "assum" in method["description"].lower()
    assert next(row for row in method["vocabulary"] if row["label"] == "SN Ibc")["codes"] == [2223]
    assert derive_headline_fields(p, broker="antares", origin="lsst")["best.status"] == "headline_unresolved"


def test_frozen_alerce_lsst_probability_capture_uses_pinned_model():
    payload = json.loads((ROOT / "tests/fixtures/alerce/lsst/query_probabilities.json").read_text())
    execution = ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
        InternalExecutionId("capture:alerce"), "alerce", "lsst", "query_probabilities",
        params={"oid": "170587117485817955"},
    ))
    p, = build_portfolios_from_execution(execution)
    result = derive_headline_fields(p, broker="alerce", origin="lsst")
    assert result["best.native_class"] == "SN"
    assert result["best.native_probability"] == 0.76939845
    assert result["best.source_version"] == 202


def test_inventory_version_metadata_does_not_change_the_scoped_digest_or_mutate_prior_results():
    p = portfolio(rows=[("stamp_classifier", ranked("SN"))])
    policy = load_policy("alerce", "ztf")
    first = derive_headline_fields(p, broker="alerce", origin="ztf", policy=policy)
    snapshot = deepcopy(first)
    changed = deepcopy(policy)
    changed["mapping_version"] = "elasticc-v2"
    second = derive_headline_fields(p, broker="alerce", origin="ztf", policy=changed)
    assert first == snapshot
    assert first["best.policy_digest"] == second["best.policy_digest"]
    assert second["best.mapping_version"] == "elasticc-v2"


def test_malformed_policy_is_not_treated_as_absent_evidence():
    policy = load_policy("alerce", "ztf")
    method = classifier(policy, "lc_classifier")
    method["vocabulary"].append(dict(method["vocabulary"][0]))
    with pytest.raises(HeadlinePolicyError, match="duplicate"):
        validate_policy(policy)


def test_policy_location_cannot_escape_provider_directory():
    with pytest.raises(HeadlinePolicyError):
        load_policy("../alerce", "ztf")


def test_elasticc_dictionary_is_exact_and_local_extension_is_marked():
    from alertissimo.data_layer.runtime.classification_headline import load_taxonomy, validate_taxonomy
    taxonomy = load_taxonomy()
    validate_taxonomy(taxonomy)
    groups = {
        None: {0: "Meta", 1000: "Static", 2000: "Variable"},
        0: {100: "Meta/Other", 200: "Residual", 300: "NotClassified"},
        1000: {1100: "Static/Other"},
        2000: {2100: "Variable/Other", 2200: "Non-Recurring", 2300: "Recurring"},
        2200: {2210: "Non-Recurring/Other", 2220: "SN-like", 2230: "Fast", 2240: "Long"},
        2220: {2221: "SN-like/Other", 2222: "Ia", 2223: "Ib/c", 2224: "II", 2225: "Iax", 2226: "91bg"},
        2230: {2231: "Fast/Other", 2232: "KN", 2233: "M-dwarf Flare", 2234: "Dwarf Novae", 2235: "uLens"},
        2240: {2241: "Long/Other", 2242: "SLSN", 2243: "TDE", 2244: "ILOT", 2245: "CART", 2246: "PISN"},
        2300: {2310: "Recurring/Other", 2320: "Periodic", 2330: "Non-Periodic"},
        2320: {2321: "Periodic/Other", 2322: "Cepheid", 2323: "RR Lyrae", 2324: "Delta Scuti", 2325: "EB", 2326: "LPV/Mira"},
        2330: {2331: "Non-Periodic/Other", 2332: "AGN"},
    }
    expected = {(code, name, parent) for parent, children in groups.items() for code, name in children.items()}
    assert {(n["code"], n["name"], n["parent"]) for n in taxonomy["nodes"] if n["origin"] == "elasticc"} == expected
    extension = [n for n in taxonomy["nodes"] if n["code"] not in {row[0] for row in expected}]
    assert {(n["code"], n["parent"]) for n in extension} == {
        (1200, 1000), (1300, 1000),
        (9000, None), (9100, 9000), (9200, 9000), (9210, 9200), (9220, 9200), (9300, 9000),
    }
    assert all(n["origin"] == "alertissimo" and (n["code"] in {1200, 1300} or 9000 <= n["code"] <= 9399) for n in extension)
    used = {n["code"]: n["used_for"] for n in taxonomy["nodes"] if n.get("used_for", "unused") != "unused"}
    assert used == {1200: "non-variable stellar source", 2321: "other periodic variable stars, including ALeRCE Periodic-Other and RS CVn", 2331: "young stellar objects", 2231: "classical novae"}
    aliases = {a["alias"] for a in taxonomy["aliases"]}
    assert "nova" not in aliases
    assert {str(n["code"]) for n in taxonomy["nodes"]} <= aliases


@pytest.mark.parametrize("defect", ["duplicate_code", "missing_parent", "cycle", "duplicate_alias", "unknown_alias_code", "other_meaning"])
def test_malformed_taxonomy_is_a_maintainer_error(defect):
    from alertissimo.data_layer.runtime.classification_headline import load_taxonomy, validate_taxonomy
    taxonomy = deepcopy(load_taxonomy())
    if defect == "duplicate_code":
        taxonomy["nodes"].append(deepcopy(taxonomy["nodes"][0]))
    elif defect == "missing_parent":
        taxonomy["nodes"][0]["parent"] = -123
    elif defect == "cycle":
        taxonomy["nodes"][0]["parent"] = 100
    elif defect == "duplicate_alias":
        taxonomy["aliases"].append({"alias": "  SNIA  ", "codes": [2222]})
    elif defect == "unknown_alias_code":
        taxonomy["aliases"][0]["codes"] = [-123]
    else:
        next(n for n in taxonomy["nodes"] if n["code"] == 2231).pop("used_for")
    with pytest.raises(HeadlinePolicyError):
        validate_taxonomy(taxonomy)


def test_policy_cannot_use_unused_other_or_catalogue_codes():
    policy = load_policy("alerce", "ztf")
    classifier(policy, "lc_classifier")["vocabulary"][0]["codes"] = [2221]
    with pytest.raises(HeadlinePolicyError, match="used_for"):
        validate_policy(policy)
    policy = load_policy("fink", "ztf")
    classifier(policy, "fink")["vocabulary"][0]["codes"] = [2222]
    with pytest.raises(HeadlinePolicyError, match="catalogue"):
        validate_policy(policy)


@pytest.mark.parametrize("label", ["RRLyr", "EB*", "EB*_Candidate", "CataclyV*", "WD*_Candidate"])
def test_bare_fink_catalogue_labels_are_recognized_without_votes(label):
    result = derive_headline_fields(portfolio("fink", rows=[("fink", {"best.class": label})]), broker="fink", origin="ztf")
    assert result["best.status"] == "recognized_no_proposition"
    assert result["best.scope"] == "catalogue_association"
    assert "best.taxon" not in result


@pytest.mark.parametrize("record,query,expected", [
    ((2222,), "snia", True), ((2222,), "snii", False), ((2222,), "supernova", True),
    ((2220,), "snia", None), ((2220,), "supernova", True),
    ((2220, 2242, 2246), "supernova", True), ((2220, 2243, 2332), "tde", None),
    ((2220, 2243, 2332), "solar_system", False), ((9000,), "satellite", None),
    ((9000,), "solar_system", None), ((100,), "meta", True),
    ((2231,), "classical_nova", True), ((2331,), "yso", True),
])
def test_taxonomy_support_opposition_and_unknown(record, query, expected):
    from alertissimo.data_layer.runtime.classification_headline import compare_taxa, resolve_taxon
    codes = resolve_taxon(query)
    assert compare_taxa(record, codes) is expected
    assert compare_taxa(record, codes, "!=") is (None if expected is None else not expected)


from scripts.audit_classifiers import mapping_outputs as _mapping_outputs, native_outputs as _native_outputs


def _fixture_outputs(broker, origin):
    mapped = _mapping_outputs(broker, origin)
    for path in (ROOT / "tests/fixtures" / broker / origin).rglob("*.json"):
        if path.name.endswith(".request.json"):
            continue
        try:
            payload = json.loads(path.read_text())
        except (ValueError, UnicodeError):
            continue  # Captured HTTP-error bodies are not classification outputs.
        for producer, label in _native_outputs(broker, origin, payload, mapped):
            yield path, _semantic_identifier(producer), label


def _fixture_labels(broker, origin, methods):
    for path, producer, label in _fixture_outputs(broker, origin):
        if producer in methods and label is not None:
            yield path, label


@pytest.mark.parametrize("broker,origin", [(b, o) for b in ("alerce", "fink", "lasair", "antares") for o in ("ztf", "lsst")])
def test_full_inventory_covers_mappings_fixtures_and_each_classifiers_labels(broker, origin):
    policy = load_policy(broker, origin)
    inventory = {method["producer"]: method for method in policy["classifiers"]}
    observed = tuple(_fixture_outputs(broker, origin))
    mapped = {producer for assignments in _mapping_outputs(broker, origin).values()
              for producer, _ in assignments}
    seen = {producer for _, producer, _ in observed}
    # Source-scoped vocabulary is owned by embedded mappings, outside the
    # native alert-classifier audit. Each reviewed target needs its own field.
    mappings = yaml.safe_load((ROOT / 'alertissimo/data_layer/providers' / broker / origin / 'mappings.yaml').read_text())['mappings']
    embedded = {path.split('@', 1)[1].split('.', 1)[0].split(':', 1)[0]
                for path in mappings if path.startswith('crossmatch@') and '.classification.' in path}
    source_contests = {producer for producer, method in inventory.items() if method['vocabulary']
                       and all('positive' in row and row['scope'] == 'catalogue_association'
                               for row in method['vocabulary'])}
    source_targets = {producer for producer in embedded if producer not in mapped | seen and
                      inventory.get(producer, {}).get('kind') == 'score_only' and
                      inventory[producer]['vocabulary'] and all(
                          (row.get('codes') or row['scope'] == 'catalogue_association') and any(
                              f'crossmatch@{producer}:{broker}.classification.assessment.{row["label"]}.{measure}' in mappings
                              for measure in ('score', 'probability'))
                          for row in inventory[producer]['vocabulary'])}
    source_labels = set()
    transforms = yaml.safe_load((ROOT / 'alertissimo/data_layer/providers' / broker /
                                 origin / 'mappings.yaml').read_text())['transforms']
    for producer in embedded & inventory.keys() - mapped - seen:
        method = inventory[producer]
        path = f'crossmatch@{producer}:{broker}.classification.assessment.catalogue.class'
        if (method['kind'] != 'reported' or path not in transforms or not method['vocabulary']
            or any(row['scope'] != 'catalogue_association' for row in method['vocabulary'])):
            continue
        mapped_labels = {label for spec in transforms[path].values() for label in spec.get('map', {}).values()}
        assert mapped_labels == {row['label'] for row in method['vocabulary']}
        source_labels.add(producer)
    assert source_contests <= embedded
    assert not (source_contests | source_targets | source_labels).intersection(policy['headline'])
    assert mapped | seen <= inventory.keys(), (broker, origin, (mapped | seen) - inventory.keys())
    covered = mapped | seen | source_contests | source_targets | source_labels
    assert inventory.keys() <= covered, (broker, origin, inventory.keys() - covered)
    for path, producer, label in observed:
        if label is None:
            continue
        method = inventory[producer]
        declared = {json.dumps(row["label"]) for row in method["vocabulary"]}
        declared.update(json.dumps(value) for value in method["sentinels"])
        assert json.dumps(label) in declared, (path, producer, label)
    if broker == "alerce":
        for producer, method in inventory.items():
            if producer in source_targets | source_labels:
                continue
            seen_labels = {json.dumps(label) for _, source, label in observed if source == producer and label is not None}
            declared = {json.dumps(row["label"]) for row in method["vocabulary"]}
            assert seen_labels and declared <= seen_labels, producer


@pytest.mark.parametrize("broker,origin", [(b, o) for b in ("alerce", "fink", "lasair", "antares") for o in ("ztf", "lsst")])
def test_current_headline_entries_have_mapped_or_captured_producers(broker, origin):
    policy = load_policy(broker, origin)
    mapping_path = ROOT / "alertissimo/data_layer/providers" / broker / origin / "mappings.yaml"
    mappings = yaml.safe_load(mapping_path.read_text())["mappings"]
    produced = {path.split(".", 1)[0].partition("@")[2].partition(":")[0]
                for path in mappings if path.startswith("classification@")}
    for producer in policy["headline"]:
        method = classifier(policy, producer)
        assert method["kind"] in {"model", "contextual", "broker_composite"}
        assert any(row["status"] == "candidate" for row in method["vocabulary"])
        observed = tuple(_fixture_labels(broker, origin, {producer}))
        assert producer in produced or observed, (broker, origin, producer)


def test_reviewed_alternatives_do_not_displace_the_current_headline():
    policy = load_policy("alerce", "ztf")
    producer = "lc_classifier_bhrf_forced_phot"
    method = classifier(policy, producer)
    assert any(row["label"] == "TDE" for row in method["vocabulary"])
    assert all(row["status"] == "candidate" and row["codes"]
               for item in policy["classifiers"] if item["kind"] not in {"reported", "score_only"}
               for row in item["vocabulary"])
    result = derive_headline_fields(portfolio(rows=[
        (producer, ranked("TDE", probability=0.99)), ("lc_classifier", ranked("SNIa", probability=0.01)),
    ]), broker="alerce", origin="ztf")
    assert result["best.source_method"] == "lc_classifier" and result["best.taxon"] == (2222,)


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_superphot_inventory_does_not_fabricate_input_survey(origin):
    policy = load_policy("antares", origin)
    method = classifier(policy, "superphot_plus")
    assert policy["headline"] == [] and method["kind"] == "conditional_model"
    assert method["input_survey_field"] == "provenance.input_survey"
    assert {row["label"] for row in method["vocabulary"]} == {"SN Ia", "SN II", "SN IIn", "SN Ibc", "SLSN-I"}
    mapping_path = ROOT / "alertissimo/data_layer/providers/antares" / origin / "mappings.yaml"
    mappings = yaml.safe_load(mapping_path.read_text())["mappings"]
    assert not any(path.startswith("classification@superphot_plus:") and path.endswith(".provenance.input_survey")
                   for path in mappings)
    # The confirmed-SN probe observes the classifier in ZTF delivery. Only
    # classifier-specific input-survey evidence could establish its scope.
    captured_labels = {label for _, label in _fixture_labels("antares", origin, {"superphot_plus"})}
    assert captured_labels == ({"SN II"} if origin == "ztf" else set())
    def input_fields(value):
        if isinstance(value, list):
            return [key for item in value for key in input_fields(item)]
        if isinstance(value, dict):
            found = [key for key in value if "survey" in key.lower()
                     and ("superphot" in key.lower() or key in {"input_survey", "classifier_input_survey"})]
            return found + [key for item in value.values() for key in input_fields(item)]
        return []
    for path in (ROOT / "tests/fixtures/antares" / origin).rglob("*.json"):
        try:
            payload = json.loads(path.read_text())
        except (ValueError, UnicodeError):
            continue
        assert not input_fields(payload), path


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_desoto_inventory_records_only_the_unverified_existing_mapping_contract(origin):
    method = classifier(load_policy("antares", origin), "desoto")
    assert method["vocabulary"] == [] and method["sentinels"] == []
    assert "unverified" in method["description"].lower()
    assert not tuple(_fixture_labels("antares", origin, {"desoto"}))


def test_score_annotations_and_filter_tags_do_not_become_astronomical_labels():
    annotation = {"annotations": [{"topic": "r0b_lvra", "classification": "0.1694707853916056"}]}
    assert list(_native_outputs("lasair", "lsst", annotation, {})) == [("r0b_lvra", None)]
    method = classifier(load_policy("lasair", "lsst"), "r0b_lvra")
    assert method["kind"] == "score_only"
    assert method["vocabulary"] == [{"label": "real.bogus", "positive": None, "within": None,
                                      "scope": "candidate", "status": "unreviewed"}]
    for origin in ("ztf", "lsst"):
        policy = load_policy("antares", origin)
        tags = classifier(policy, "tags")
        assert tags["kind"] == "filter_tag" and "tags" not in policy["headline"]
        assert all(row["status"] == "unreviewed" and row["codes"] is None for row in tags["vocabulary"])
    assert list(_native_outputs("lasair", "ztf", {"crossmatches": [{"classification": "catalogue-only"}]}, {})) == []


def test_fixture_drift_reader_discovers_new_sources_instead_of_filtering_them_out():
    assert list(_native_outputs("alerce", "ztf", {
        "classifier_name": "new_model", "class_name": "new_label",
    }, {})) == [("new_model", "new_label")]
    assert list(_native_outputs("lasair", "lsst", {
        "annotations": [{"topic": "new_annotator", "classification": "new_label"}],
    }, {})) == [("new_annotator", "new_label")]
    with pytest.raises(AssertionError, match="new unmapped Fink classifier output"):
        list(_native_outputs("fink", "lsst", {"f:clf_new_score": 0.5}, {}))


@pytest.mark.parametrize("broker,origin", [(b, o) for b in ("alerce", "fink", "lasair", "antares") for o in ("ztf", "lsst")])
def test_every_reviewed_candidate_mapping_is_exact(broker, origin):
    sn, vs, cv = {2220, 2242, 2246}, {2231, 2233, 2234, 2320, 2331}, {2234, 2231}  # VS: D12
    mappings = {
        "alerce": {
            "SNIa": {2222}, "SNIbc": {2223}, "SNII": {2224}, "SLSN": {2242}, "SN": sn,
            "QSO": {2332}, "AGN": {2332}, "Blazar": {2332}, "CV/Nova": cv, "YSO": {2331},
            "LPV": {2326}, "E": {2325}, "DSCT": {2324}, "RRL": {2323}, "CEP": {2322},
            "Periodic-Other": {2321}, "VS": vs, "asteroid": {9220}, "bogus": {1000},
        },
        "fink": {
            "SN candidate": sn, "Early SN Ia candidate": {2222}, "SLSN candidate": {2242},
            "Kilonova candidate": {2232}, "Microlensing candidate": {2235},
            "Solar System candidate": {9200}, "Solar System MPC": {9200},
            "(CTA) Blazar high state": {2332}, "(CTA) Blazar low state": {2332}, "Tracklet": {9300},  # D11
        },
        "lasair": {"SN": sn, "AGN": {2332}, "VS": vs, "CV": cv, "BS": {1000, 2320, 2233}, "NT": {2332, 2243, 2220}},
        "antares": {"SN Ia": {2222}, "SN II": {2224}, "SN IIn": {2224}, "SN Ibc": {2223}, "SLSN-I": {2242}},
    }
    expected = mappings[broker]
    if origin == "lsst":
        if broker == "alerce":
            expected = {k: expected[k] for k in ("AGN", "SN", "VS", "asteroid", "bogus")}
        elif broker == "fink":
            expected = {11: {2220}, 12: {2230}, 13: {2240}, 21: {2320}, 22: {2332}}
        elif broker == "antares":
            expected = mappings["antares"]  # Same reviewed subtype meanings; input scope remains required.
    policy = load_policy(broker, origin)
    rows = [row for method in policy["classifiers"]
            if method["producer"] in policy["headline"]
            or broker == "antares" and method["kind"] != "score_only"
            for row in method["vocabulary"]]
    assert {r["label"]: set(r["codes"]) for r in rows if r["status"] == "candidate"} == expected
    assert all(r["codes"] is None for r in rows if r["status"] == "catalogue_association")
    if (broker, origin) == ("alerce", "ztf"):
        stamp = {"AGN", "SN", "VS", "asteroid", "bogus"}
        assert {r["label"] for r in classifier(policy, "stamp_classifier")["vocabulary"]} == stamp
        assert {r["label"] for r in classifier(policy, "lc_classifier")["vocabulary"]} == set(expected) - stamp | {"AGN"}
    assert policy["mapping_version"] == "elasticc-v1"
    assert policy["policy_id"].endswith("-v2")
    if (broker, origin) == ("fink", "ztf"):
        rows = {r["label"]: r for r in classifier(policy, "fink")["vocabulary"]}
        for label, row in rows.items():
            if label.startswith(("(SIMBAD) ", "(TNS) ")):
                bare = rows[label.split(" ", 1)[1]]
                assert bare["scope"] == "catalogue_association" and bare["codes"] is None


@pytest.mark.parametrize("producer,branch", [
    ("lc_classifier_periodic", "Periodic"), ("lc_classifier_stochastic", "Stochastic"),
    ("lc_classifier_transient", "Transient"), ("lc_classifier_bhrf_forced_phot_periodic", "Periodic"),
    ("lc_classifier_bhrf_forced_phot_stochastic", "Stochastic"),
    ("lc_classifier_bhrf_forced_phot_transient", "Transient"),
])
def test_branch_models_are_conditional_and_cannot_be_headlines(producer, branch):
    policy = load_policy("alerce", "ztf")
    method = classifier(policy, producer)
    assert method["kind"] == "conditional_model" and branch in method["description"]
    policy["headline"] = [producer]
    with pytest.raises(HeadlinePolicyError, match="forbidden kind"):
        validate_policy(policy)


def test_reviewed_rows_share_anchors_without_merging_model_specific_parent_meanings():
    policy = load_policy("alerce", "ztf")
    def row(producer, label):
        return next(item for item in classifier(policy, producer)["vocabulary"] if item["label"] == label)
    assert row("lc_classifier", "SNIa") is row("lc_classifier_bhrf_forced_phot", "SNIa")
    expected = {
        "lc_classifier_top": {"Periodic": [2320], "Transient": [2220, 2242], "Stochastic": [2330, 2234, 2231]},
        "lc_classifier_bhrf_forced_phot_top": {"Periodic": [2320], "Transient": [2220, 2242, 2243], "Stochastic": [2330, 2234, 2231, 2235]},
    }
    for producer, meanings in expected.items():
        assert classifier(policy, producer)["kind"] == "model"
        assert {item["label"]: item["codes"] for item in classifier(policy, producer)["vocabulary"]} == meanings
    assert row("lc_classifier_top", "Transient") is not row("lc_classifier_bhrf_forced_phot_top", "Transient")
    reviewed = {
        "TDE": ([2243], None), "Microlensing": ([2235], None), "SNIIn": ([2224], "IIn"),
        "SNIIb": ([2224], "IIb"), "SESN": ([2223, 2224], "SESN"), "EA": ([2325], "EA"),
        "EB/EW": ([2325], "EB/EW"), "RRLab": ([2323], "RRab"), "RRLc": ([2323], "RRc"),
        "RSCVn": ([2321], "RS CVn"), "satellite": ([9300], None),
    }
    for method in policy["classifiers"]:
        if method["kind"] in {"reported", "score_only"}:
            continue
        for item in method["vocabulary"]:
            assert item["status"] == "candidate"
            if item["label"] in reviewed:
                codes, subtype = reviewed[item["label"]]
                assert item["codes"] == codes and item.get("subtype") == subtype


def test_reviewed_cats_codes_and_failure_sentinels():
    policy = load_policy("fink", "lsst")
    cats = classifier(policy, "cats")
    assert cats["sentinels"] == [-1]
    assert {row["label"]: row["codes"] for row in cats["vocabulary"]} == {
        11: [2220], 12: [2230], 13: [2240], 21: [2320], 22: [2332],
    }
    assert classifier(policy, "crossmatch")["sentinels"] == ["Fail", "nan"]
    anomaly = load_policy("antares", "ztf")
    assert classifier(anomaly, "anomaly_mask")["sentinels"] == ["Fail"]
    assert classifier(anomaly, "anomaly_type")["kind"] == "filter_tag"
    assert all(row["status"] == "unreviewed" for row in classifier(anomaly, "anomaly_type")["vocabulary"])


@pytest.mark.parametrize("broker,origin,endpoint,filename,params", [
    ("alerce", "ztf", "query_probabilities", "query_probabilities.json", {"oid": "ZTF20aaelulu"}),
    ("alerce", "lsst", "query_probabilities", "query_probabilities.json", {"oid": "170587117485817955"}),
    ("fink", "ztf", "objects", "objects_core.json", {}), ("fink", "lsst", "objects", "objects.json", {}),
    ("lasair", "ztf", "object", "object.json", {}), ("lasair", "lsst", "object", "object.json", {}),
    ("antares", "ztf", "get_by_ztf_object_id", "get_by_ztf_object_id.json", {}),
    ("antares", "lsst", "get_by_lsst_dia_object_id", "get_by_lsst_dia_object_id.json", {}),
])
def test_fixture_built_producer_qualifiers_are_inventory_slugs_and_headlines_are_unchanged(broker, origin, endpoint, filename, params):
    path = ROOT / "tests/fixtures" / broker / origin / filename
    execution = ExecutionResult(payload=json.loads(path.read_text()), execution_provenance=InternalExecutionProvenance(
        InternalExecutionId("meaning-review-fixture"), broker, origin, endpoint, params=params,
    ))
    portfolios = build_portfolios_from_execution(execution)
    assert portfolios, (broker, origin, endpoint, filename)
    inventory = load_policy(broker, origin)
    declared = {method["producer"] for method in inventory["classifiers"]}
    actual = {record.semantic_type.partition("@")[2].partition(":")[0]
              for p in portfolios for record in p.records if record.semantic_type.startswith("classification@")}
    assert actual <= declared, (broker, origin, actual - declared)
    assert all(producer == _semantic_identifier(producer) for producer in declared)
    # Source-only inventory entries are covered by the bidirectional source test,
    # not fabricated as classification records just to make these sets equal.
    baseline = json.loads((ROOT / "tests/fixtures/classifiers/headline_policies_before_meaning_review_1.json").read_text())
    before = next(item for item in baseline if (item["broker"], item["origin"]) == (broker, origin))
    for p in portfolios:
        old = derive_headline_fields(p, broker=broker, origin=origin, policy=before)
        new = derive_headline_fields(p, broker=broker, origin=origin, policy=inventory)
        assert {k: v for k, v in old.items() if k != "best.policy_digest"} == {
            k: v for k, v in new.items() if k != "best.policy_digest"}


def test_every_reviewed_code_exists_and_normalized_names_are_unique():
    from alertissimo.data_layer.runtime.classification_headline import load_taxonomy
    codes = {node["code"] for node in load_taxonomy()["nodes"]}
    for broker in ("alerce", "fink", "lasair", "antares"):
        for origin in ("ztf", "lsst"):
            policy = load_policy(broker, origin)
            producers = [method["producer"] for method in policy["classifiers"]]
            assert len(producers) == len(set(producers))
            assert all(name == _semantic_identifier(name) for name in producers)
            for method in policy["classifiers"]:
                assert all(set(row[name]) <= codes for row in method["vocabulary"]
                           for name in ('codes', 'positive', 'within') if row.get(name) is not None)


def test_headline_rows_and_reviewed_selection_rules():
    baseline = json.loads((ROOT / "tests/fixtures/classifiers/headline_policies_before_meaning_review_1.json").read_text())
    for before in baseline:
        current = load_policy(before["broker"], before["origin"])
        assert current["headline"] == before["headline"]
        for producer in before["headline"]:
            previous = dict(classifier(before, producer))
            if (before["broker"], before["origin"], producer) == (
                "alerce", "lsst", "stamp_classifier_rubin_beta_20260421",
            ):
                # P11b: a search may list a class other than the top-ranked one.
                previous["require_best_rank_one"] = True
            # Reviewed amendments after this baseline (28 December 2026): D12 adds
            # classical novae (2231) to the variable-star union, D11 maps Fink's
            # Tracklet to artificial satellite (9300).
            amended = {"VS": [2231, 2233, 2234, 2320, 2331], "Tracklet": [9300]}
            previous["vocabulary"] = [
                {**row, "codes": amended[row["label"]]} if row["label"] in amended else row
                for row in previous["vocabulary"]]
            reviewed = dict(classifier(current, producer))
            reviewed.pop("citation_sources", None)
            assert {key: value for key, value in previous.items() if key != "description"} == {
                key: value for key, value in reviewed.items() if key != "description"}


def test_code_zero_resolves_every_root_and_descendant_in_ordinary_taxon_sets(monkeypatch):
    from alertissimo.data_layer.runtime import classification_headline as owner

    taxonomy = owner.load_taxonomy()
    # A future independent root must participate without changes to the resolver.
    taxonomy['nodes'].extend([
        {'code': 9398, 'name': 'Future root', 'parent': None, 'origin': 'alertissimo'},
        {'code': 9399, 'name': 'Future child', 'parent': 9398, 'origin': 'alertissimo'},
    ])
    owner.validate_taxonomy(taxonomy)
    monkeypatch.setattr(owner, 'load_taxonomy', lambda: deepcopy(taxonomy))
    expected = tuple(sorted(node['code'] for node in taxonomy['nodes']))
    assert owner.resolve_taxon_set([0]) == expected
    assert owner.resolve_taxon_set([2222, 0]) == expected
    assert owner.resolve_taxon(0) == owner.resolve_taxon('meta') == expected
    assert {node['code'] for node in taxonomy['nodes'] if node['parent'] is None} == {0, 1000, 2000, 9000, 9398}
    assert {node['code'] for node in taxonomy['nodes'] if node['parent'] == 0} == {100, 200, 300}
    for code in expected:
        assert owner.compare_taxa((code,), (0,)) is True
        assert owner.compare_taxa((code,), expected) is True
        assert owner.compare_taxa((code,), (0,), '!=') is False
    assert owner.compare_taxa((0,), (2222,)) is None
    assert owner.compare_taxa(None, (0,)) is None
    assert owner.compare_taxa((1200,), owner.resolve_taxon('static')) is True
    assert owner.resolve_taxon('star') == (1200,)
    assert owner.resolve_taxon('galaxy') == (1300,)


def test_contest_domains_are_conditioned_and_never_native_categorical_votes():
    from alertissimo.data_layer.runtime import classification_headline as owner
    from alertissimo.orchestration.confirmation.capability import reviewed_classifier_voice

    policy = load_policy('fink', 'ztf')
    row = next(r for r in classifier(policy, 'snn')['vocabulary'] if r['label']=='SNIa.nonIa')
    assert row['positive'] == [2222] and row['within'] == [2220]
    positive = set(owner.resolve_taxon_set(row['positive']))
    within = set(owner.resolve_taxon_set(row['within']))
    reference = within - positive
    assert 2223 in reference and 2224 in reference
    assert positive.isdisjoint(reference) and positive | reference == within
    assert not (1200 in within or 1300 in within or 2332 in within)
    assert not ({'codes', 'reference'} & row.keys())
    assert next(r for r in classifier(policy, 'snn')['vocabulary'] if r['label']=='supernova.all')['within'] == [0]
    assert classifier(policy, 'sextractor')['vocabulary'][0]['positive'] == [1200]
    assert classifier(policy, 'panstarrs_dr1')['vocabulary'][0]['scope'] == 'catalogue_association'
    assert not reviewed_classifier_voice('fink', 'ztf', 'sextractor')
    result = derive_headline_fields(portfolio('fink', rows=[('fink', {'best.class': 'SN candidate'})]),
                                    broker='fink', origin='ztf')
    assert result['best.taxon'] == (2220, 2242, 2246)
    for pair, producer in [('fink/ztf', 'random_forest_snia'), ('fink/ztf', 'kilonova'),
                           ('fink/lsst', 'random_forest_snia'), ('fink/lsst', 'snn'),
                           ('lasair/lsst', 'r0b_lvra')]:
        broker, origin = pair.split('/')
        unresolved = classifier(load_policy(broker, origin), producer)['vocabulary'][0]
        assert unresolved['status'] == 'unreviewed'
        assert unresolved['positive'] is None or unresolved['within'] is None


@pytest.mark.parametrize('defect', [
    'missing_positive', 'missing_within', 'copied_codes', 'reference_codes',
    'outside_domain', 'empty_reference', 'duplicate_codes', 'unknown_code',
    'bool_code', 'empty_positive', 'null_reviewed', 'unused_other', 'bad_label', 'reserved_reference',
])
def test_malformed_contest_vocabulary_is_rejected(defect):
    policy = load_policy('fink', 'ztf')
    row = classifier(policy, 'sextractor')['vocabulary'][0]
    if defect.startswith('missing_'):
        row.pop(defect.removeprefix('missing_'))
    elif defect == 'copied_codes':
        row['codes'] = [1200]
    elif defect == 'reference_codes':
        row['reference'] = [1300]
    elif defect == 'outside_domain':
        row['within'] = [1300]
    elif defect == 'empty_reference':
        row['within'] = [1200]
    elif defect == 'duplicate_codes':
        row['positive'] = [1200, 1200]
    elif defect == 'unknown_code':
        row['positive'] = [123456]
    elif defect == 'bool_code':
        row['within'] = [False]
    elif defect == 'empty_positive':
        row['positive'] = []
    elif defect == 'null_reviewed':
        row['positive'] = None
    elif defect == 'unused_other':
        row['positive'] = [1100]
    elif defect == 'reserved_reference':
        row['label'] = 'star.taxon'
    else:
        row['label'] = 'star'
    with pytest.raises(HeadlinePolicyError):
        validate_policy(policy)


def test_contest_within_uses_ordinary_code_zero_resolution():
    policy = load_policy('fink', 'ztf')
    row = classifier(policy, 'sextractor')['vocabulary'][0]
    row['within'] = [0]
    validate_policy(policy)
    # New Static codes are allowed only as explicitly local Static children.
    from alertissimo.data_layer.runtime.classification_headline import load_taxonomy, validate_taxonomy
    taxonomy = load_taxonomy()
    next(node for node in taxonomy['nodes'] if node['code'] == 1200)['parent'] = 2000
    with pytest.raises(HeadlinePolicyError, match='extension range'):
        validate_taxonomy(taxonomy)


def test_reported_code_zero_uses_the_same_union_without_rewriting_source_values():
    from alertissimo.data_layer.runtime import classification_headline as owner
    policy = load_policy('alerce', 'ztf')
    next(row for row in classifier(policy, 'lc_classifier')['vocabulary'] if row['label'] == 'SNIa')['codes'] = [0]
    source = portfolio(rows=[('lc_classifier', {'best.class': 'SNIa'})])
    snapshot = dict(source.records[1].fields)
    result = derive_headline_fields(source, broker='alerce', origin='ztf', policy=policy)
    assert result['best.taxon'] == owner.resolve_taxon(0)
    assert source.records[1].get('best.class') == 'SNIa'
    assert dict(source.records[1].fields) == snapshot
