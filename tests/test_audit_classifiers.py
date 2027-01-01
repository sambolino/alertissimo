"""Classifier audit contracts: frozen responses and fake transports/publication only."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from scripts import audit_classifiers as audit
from scripts.audit_classifiers import collect_limits as _collect_limits
from alertissimo.data_layer.execution import EndpointRegistry
from alertissimo.data_layer.runtime.classification_headline import (
    HeadlinePolicyError, load_policy, validate_policy, derive_headline_fields,
)
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph

ROOT = Path(__file__).parents[1]


@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    # GitHub Actions sets these even for ordinary offline PR test jobs.
    # Only tests explicitly exercising publication supply an audit context.
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    def forbidden(*args, **kwargs):
        raise AssertionError("offline audit test attempted external I/O")
    monkeypatch.setattr(audit, "urlopen", forbidden)
    monkeypatch.setattr(audit.subprocess, "run", forbidden)
    monkeypatch.setattr(audit, "collect_limits", lambda: {})
    # Tests must not depend on the committed audit state, which the weekly audit and probes update.
    state = tmp_path / "limits-audit.json"
    state.write_text("{}\n")
    monkeypatch.setattr(audit, "LIMIT_STATE", state)


def observed(producer, labels=(), *, versions=(), kind=None):
    result = {}
    audit.add(result, producer, kind=kind)
    for value in labels:
        audit.add(result, producer, value)
    for value in versions:
        audit.add(result, producer, version=value)
    return result


def frozen(name):
    return json.loads((ROOT / "tests/fixtures/classifiers" / (name + ".json")).read_text())["payload"]


def test_recorded_alerce_listing_normalizes_producers_and_versions():
    values, listed, complete = audit.parse_listing("alerce", frozen("alerce_ztf_listing"))
    assert complete and set(values) == listed
    assert '"TDE"' in values["lc_classifier_bhrf_forced_phot"]["labels"]
    assert '"2.1.0"' in values["lc_classifier_bhrf_forced_phot"]["versions"]
    assert "lc_classifier_bhrf_forced_phot_beta" in values
    baseline = audit.fixture_observations("alerce", "ztf", audit.mapping_outputs("alerce", "ztf"))
    result = audit.compare(load_policy("alerce", "ztf"), values, listed=values, complete_models=True, baseline=baseline)
    assert not result["additions"]
    assert not any("URGENT" in f for f in result["findings"])


def test_recorded_fink_listing_is_labels_not_a_complete_model_inventory():
    values, listed, complete = audit.parse_listing("fink", frozen("fink_ztf_listing"))
    assert not complete and listed == {"fink"}
    assert len(values["fink"]["labels"]) > 300
    result = audit.compare(load_policy("fink", "ztf"), values, listed=values)
    assert not any("classifier missing from" in f for f in result["findings"])


@pytest.mark.parametrize("payload", [{}, {"classifier_name": "model"}, [None], [{"classifier_name":"m", "classes":"SN", "classifier_version":"1"}]])
def test_malformed_listing_cannot_prove_removals(payload):
    with pytest.raises(ValueError):
        audit.parse_listing("alerce", payload)


def test_new_antares_model_with_three_labels_suggested_without_changing_headline():
    policy = load_policy("antares", "ztf")
    # Synthetic upstream future model advertises its kind explicitly; no name-based inference.
    payload = [{"classifier_name":"General-Model", "class_name":label, "kind":"model", "classifier_version":"1"}
               for label in ("SN", "AGN", "Star")]
    values = audit.observe_probe("antares", "ztf", payload, audit.mapping_outputs("antares", "ztf"))
    result = audit.compare(policy, values)
    assert result["suggestions"] == ["general_model"]
    assert any("possible headline for antares/ztf" in f for f in result["findings"])
    updated, unresolved = audit.candidate_policy(policy, result["additions"])
    assert not unresolved and updated["headline"] == []
    assert policy["classifiers"] == updated["classifiers"][:-1]
    assert all(row["status"] == "unreviewed" and row["codes"] is None for row in updated["classifiers"][-1]["vocabulary"])


def test_unknown_kind_is_reported_for_manual_review_safe_labels_still_drafted():
    policy = load_policy("antares", "ztf")
    snapshot = deepcopy(policy)
    values = observed("mystery", ("a", "b", "c"))
    audit.merge_observations(values, observed("superphot_plus", ("new label",)))
    result = audit.compare(policy, values)
    updated, unresolved = audit.candidate_policy(policy, result["additions"])
    assert unresolved == ["mystery"]
    assert "mystery" in result["suggestions"]
    assert any("mystery (kind unknown, needs review)" in f for f in result["findings"])
    # Repeat against the safely amended inventory: the unresolved classifier is
    # still absent and therefore remains visible on every audit.
    again = audit.compare(updated, values)
    assert "mystery" in again["suggestions"]
    assert audit.candidate_policy(updated, again["additions"])[1] == ["mystery"]
    report = audit.render({"antares/ztf": {**again, "coverage": "probe-only"}})
    assert "### Headline suggestions" in report and "kind unknown, needs review" in report
    assert updated["classifiers"][0]["vocabulary"][-1]["status"] == "unreviewed"
    assert policy == snapshot


def test_missing_headline_is_urgent_only_complete_listing_proves_model_removal():
    policy = load_policy("alerce", "ztf")
    values = observed("lc_classifier", ("SNIa",))
    result = audit.compare(policy, values, listed=values, complete_models=True)
    assert "URGENT: classifier missing from complete listing: stamp_classifier" in result["findings"]
    assert any("URGENT: headline method" in f for f in result["findings"])
    sampled = audit.compare(policy, values)
    assert not any("classifier missing from complete listing" in f for f in sampled["findings"])
    assert not any("labels absent" in f for f in sampled["findings"])


def test_listing_does_not_hide_headline_emitting_nothing_in_successful_probes():
    policy = load_policy("alerce", "ztf")
    listed = audit.parse_listing("alerce", frozen("alerce_ztf_listing"))[0]
    result = audit.compare(policy, listed, listed=listed, complete_models=True, probed={})
    assert sum(f.startswith("URGENT: headline method") for f in result["findings"]) == 2


def test_versions_are_compared_to_frozen_captures_and_reviewed_exact_rules():
    policy = load_policy("alerce", "lsst")
    name = policy["headline"][0]
    values = observed(name, ("SN",), versions=(202, "2.0.2", "new-version"))
    baseline = observed(name, versions=(201,))
    result = audit.compare(policy, values, baseline=baseline)
    assert [f for f in result["findings"] if "new version strings" in f] == [f'new version strings for {name}: "new-version"']


@pytest.mark.parametrize("kind", ["conditional_model", "filter_tag", "score_only", "reported"])
def test_forbidden_kinds_never_suggested_even_with_many_labels(kind):
    values = observed("new_model", ("a", "b", "c", "d"), kind=kind)
    assert not audit.compare(load_policy("antares", "ztf"), values)["suggestions"]


def test_reviewed_broad_classifier_suggested_by_taxonomy_branches():
    policy = load_policy("alerce", "ztf")
    policy["headline"] = []
    assert "lc_classifier" in audit.compare(policy, observed("lc_classifier", ("SNIa",)))["suggestions"]
    assert audit.broad_codes([2222, 2332], audit.load_taxonomy()) == {2200,2300}
    assert audit.broad_codes([2222, 9300], audit.load_taxonomy()) == {2200,9000}


def test_new_labels_never_change_reviewed_rows_sentinels_versions_or_selection():
    policy = load_policy("alerce", "lsst")
    snapshot = deepcopy(policy)
    name = policy["headline"][0]
    result = audit.compare(policy, observed(name, ("new label",)))
    updated, unresolved = audit.candidate_policy(policy, result["additions"])
    assert not unresolved and updated["headline"] == policy["headline"]
    for before, after in zip(policy["classifiers"], updated["classifiers"]):
        assert {k:v for k,v in before.items() if k != "vocabulary"} == {k:v for k,v in after.items() if k != "vocabulary"}
        assert after["vocabulary"][:len(before["vocabulary"])] == before["vocabulary"]
    assert policy == snapshot


@pytest.mark.parametrize("path", sorted(audit.PROVIDERS_ROOT.glob("*/*/classifiers.yaml")),
                         ids=lambda path: f"{path.parent.parent.name}/{path.parent.name}")
def test_classifier_inventory_noop_round_trip_is_byte_identical(path):
    policy = load_policy(path.parent.parent.name, path.parent.name)
    updated, unresolved = audit.candidate_policy(policy, {})
    assert not unresolved
    assert audit.render_inventory(path, policy, updated).encode("utf-8") == path.read_bytes()


@pytest.mark.parametrize("broker,producer,label", [
    ("antares", "tags", "future_tag_t9.9.9_c0.99"),  # a label not in the inventory; real drift labels get merged
    ("alerce", "stamp_classifier", "Future label: #1"),
])
def test_classifier_inventory_drift_inserts_only_new_lines(broker, producer, label):
    path = audit.PROVIDERS_ROOT / broker / "ztf" / "classifiers.yaml"
    policy = load_policy(broker, "ztf")
    updated, unresolved = audit.candidate_policy(policy, observed(producer, (label,)))
    assert not unresolved
    source, rendered = path.read_text(), audit.render_inventory(path, policy, updated)
    after = yaml.safe_load(rendered)
    classifiers = {method["producer"]: method for method in after["classifiers"]}
    new_row = next(method["vocabulary"][-1] for method in updated["classifiers"] if method["producer"] == producer)
    assert classifiers[producer]["vocabulary"][0] == new_row
    diffs = SequenceMatcher(None, source.splitlines(), rendered.splitlines(), autojunk=False).get_opcodes()
    assert [tag for tag, *_ in diffs if tag != "equal"] == ["insert"]
    assert label in rendered
    if broker == "alerce":
        assert classifiers["stamp_classifier"]["vocabulary"][1] is classifiers["lc_classifier"]["vocabulary"][0]
    else:
        assert json.loads(rendered.split("\n", 1)[1]) == after
    vocabulary = classifiers[producer]["vocabulary"]
    vocabulary.append(vocabulary.pop(0))
    assert after == updated


@pytest.mark.parametrize("broker,producer", [("antares", "desoto"), ("alerce", "stamp_classifier")])
def test_classifier_inventory_can_add_a_method_and_extend_an_existing_one(broker, producer):
    path = audit.PROVIDERS_ROOT / broker / "ztf" / "classifiers.yaml"
    policy = load_policy(broker, "ztf")
    additions = {**observed(producer, ("new label",)), **observed("new_method", (17,), kind="model")}
    updated, unresolved = audit.candidate_policy(policy, additions)
    assert not unresolved
    rendered = yaml.safe_load(audit.render_inventory(path, policy, updated))
    methods = rendered["classifiers"]
    assert methods[0]["producer"] == "new_method"
    methods.append(methods.pop(0))
    vocabulary = next(method["vocabulary"] for method in methods if method["producer"] == producer)
    assert vocabulary[0]["label"] == "new label"
    vocabulary.append(vocabulary.pop(0))
    assert rendered == updated


def test_classifier_inventory_rejects_nonadditive_edits():
    path = audit.PROVIDERS_ROOT / "antares/ztf/classifiers.yaml"
    policy = load_policy("antares", "ztf")
    with pytest.raises(ValueError, match="only insert"):
        audit.render_inventory(path, policy, {**policy, "mapping_version": "invalid"})


def test_probe_reader_preserves_numeric_label_types_and_detects_new_fink_sources():
    values = audit.observe_probe("fink", "lsst", [{"f:clf_cats_class":11,"f:clf_brandNew_score":0.8}], audit.mapping_outputs("fink", "lsst"))
    assert values["cats"]["labels"] == {"11":11}
    assert values["f_clf_brandnew_score"]["labels"] == {}
    assert audit.key(11) != audit.key("11")


def test_official_antares_object_attributes_without_lazy_access():
    class Locus:
        properties = {"superphot_plus_class":"SN Ia"}
        tags = ["tag"]
        @property
        def alerts(self):
            raise AssertionError("unexpected lazy network access")
    result = audit.observe_probe("antares", "ztf", Locus(), {})
    assert result["superphot_plus"]["labels"] == {'"SN Ia"':"SN Ia"}


class FakeExecutor:
    def __init__(self, broker, origin, *, fail=False):
        self.broker, self.origin, self.fail = broker, origin, fail
        self.calls = []
    def execute(self, broker, origin, endpoint, params):
        self.calls.append((broker,origin,endpoint,params))
        if self.fail:
            raise RuntimeError("LASAIR-SECRET-MUST-NOT-LEAK")
        if endpoint == "query_classifiers":
            payload = frozen("alerce_ztf_listing")
        elif broker == "alerce" and origin == "ztf" and endpoint == "query_objects" and params.get("oid") == "ZTF20aaelulu":
            selected = "lc" if params["classifier"] == "lc_classifier" else "stamp"
            payload = json.loads((ROOT/"tests/fixtures/alerce/ztf/headlines"/(selected+".json")).read_text())["payload"]
        elif ((broker, origin, endpoint) == ("antares", "ztf", "get_by_ztf_object_id")
              and params.get("ztf_object_id") == "ZTF25aadnurc"
              or (broker, origin, endpoint) == ("lasair", "lsst", "object")
              and params.get("objectId") == "170028512510476404"):
            path = ROOT / "tests/fixtures" / broker / origin / "classifier_audit_425.json"
            payload = json.loads(path.read_text())["payload"]
        else:
            filenames = {("fink","ztf","objects"):"objects_core.json", ("lasair","ztf","objects"):"capture_20260813T110413Z/objects_plural.json", ("lasair","lsst","object"):"capture_20260813T140948Z/object_default.json"}
            filenames.update({("lasair","ztf","sherlock_objects"):"capture_20260813T110413Z/sherlock_objects_full.json",
                              ("lasair","lsst","sherlock_object"):"capture_20260813T140948Z/sherlock_object_full.json"})
            filename = filenames.get((broker,origin,endpoint), endpoint + ".json")
            payload = json.loads((ROOT / "tests/fixtures" / broker / origin / filename).read_text())
        return SimpleNamespace(payload=payload)


@pytest.mark.parametrize("broker,origin", [(b,o) for b in ("alerce","fink","lasair","antares") for o in ("ztf","lsst")])
def test_probe_collection_uses_existing_bound_recipes_and_reports_coverage(broker,origin,monkeypatch):
    executor = FakeExecutor(broker,origin)
    if (broker,origin)==("fink","ztf"):
        class Response:
            def __enter__(self):
                from io import StringIO
                return StringIO(json.dumps(frozen("fink_ztf_listing")))
            def __exit__(self,*args):pass
        monkeypatch.setattr(audit,"urlopen",lambda *args,**kwargs:Response())
    result, updated = audit.collect(load_policy(broker,origin),executor=executor,registry=EndpointRegistry(),graph=build_capability_graph())
    assert executor.calls
    assert not any("failed probe" in f for f in result["findings"]), result["findings"]
    assert "not observed=" in result["coverage"]
    validate_policy(updated)


def test_failed_probes_report_without_exception_text_and_do_not_prove_removals():
    policy = load_policy("lasair","ztf")
    result, updated = audit.collect(policy,executor=FakeExecutor("lasair","ztf",fail=True))
    report = audit.render({"lasair/ztf":result})
    assert "failed probe" in report and "URGENT" in report
    assert "LASAIR-SECRET" not in report
    assert "labels absent" not in report
    assert updated == policy


@pytest.mark.parametrize("audit_block", [None,{}, {"listing":4,"probes":[]}, {"listing":None,"probes":[1]}, {"listing":None,"probes":["x","x"]}, {"listing":"","probes":[]}])
def test_invalid_audit_block_rejected(audit_block):
    policy = load_policy("alerce","ztf")
    policy["audit"] = audit_block
    with pytest.raises(HeadlinePolicyError,match="audit declaration"):
        validate_policy(policy)


def test_all_audit_probe_ids_have_existing_fixture_evidence():
    for path in audit.PROVIDERS_ROOT.glob("*/*/classifiers.yaml"):
        policy = load_policy(path.parent.parent.name,path.parent.name)
        contents = "\n".join(p.read_text() for p in (ROOT/"tests/fixtures"/policy["broker"]/policy["origin"]).rglob("*.json"))
        assert policy["audit"]["probes"]
        assert all(object_id in contents for object_id in policy["audit"]["probes"])
        assert policy["audit"]["listing"] is None or (policy["broker"],policy["origin"]) in {("alerce","ztf"),("fink","ztf")}


@pytest.mark.parametrize('broker,origin,fixture_name,object_id,producer,label', [
    ('antares', 'ztf', 'classifier_audit_superphot_plus', 'ZTF23aberpzw', 'superphot_plus', 'SN II'),
    ('fink', 'lsst', 'classifier_audit_tns', '170028510695916335', 'tns', 'SN Ia'),
])
def test_classified_audit_probes_emit_the_reviewed_producer(broker, origin, fixture_name, object_id, producer, label):
    fixture = json.loads((ROOT / 'tests/fixtures' / broker / origin / (fixture_name + '.json')).read_text())
    policy = load_policy(broker, origin)
    assert object_id in policy['audit']['probes']
    observed = audit.observe_probe(broker, origin, fixture['payload'], audit.mapping_outputs(broker, origin))
    assert observed[producer]['labels'] == {audit.key(label): label}
    assert not audit.compare(policy, observed)['additions']


def test_audit_metadata_does_not_change_interpretation_digests():
    # Audit settings are operational metadata outside native/headline digest scope.
    from tests.test_classification_headline_policy import portfolio, ranked
    policy = load_policy("alerce","ztf")
    data = portfolio(rows=[("lc_classifier",ranked("SNIa"))])
    before = derive_headline_fields(data,broker="alerce",origin="ztf",policy=policy)
    policy["audit"]["probes"].append("different probe")
    assert before == derive_headline_fields(data,broker="alerce",origin="ztf",policy=policy)


def test_workflow_is_manual_weekly_only_and_tests_are_offline_ci():
    workflow = yaml.load((ROOT/".github/workflows/classifier-audit.yml").read_text(),Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"schedule","workflow_dispatch"}
    assert workflow["permissions"] == {}
    job = workflow["jobs"]["audit"]
    assert set(job["permissions"]) == {"contents","issues","pull-requests"}
    assert job["if"] == "github.ref == 'refs/heads/main'"
    assert job["steps"][-1]["env"]["LASAIR_ZTF_TOKEN"] == "${{ secrets.LASAIR_ZTF_TOKEN }}"
    registry=(ROOT/".github/workflows/semantic-registry.yml").read_text()
    assert 'tests/test_audit_classifiers.py' in registry
    assert 'scripts/audit_classifiers.py --publish' not in registry


def test_no_drift_creates_nothing_and_dry_run_never_publishes(monkeypatch,capsys):
    def collect(policy):
        return {"findings":[],"coverage":"frozen offline snapshot"},policy
    monkeypatch.setattr(audit,"collect",collect)
    monkeypatch.setattr(audit,"leap_second_notice",lambda:None)
    monkeypatch.setattr(audit,"publish",lambda *a,**k:pytest.fail("unexpected write"))
    assert audit.main(["--publish"])==0
    assert audit.main(["--dry-run"])==0
    assert "No drift detected" in capsys.readouterr().out


@pytest.mark.parametrize("days_left,warn", [(61, False), (60, True), (1, True), (0, True), (-1, True)])
def test_bundled_leap_second_expiry_notice_has_an_inclusive_sixty_day_boundary(monkeypatch, days_left, warn):
    expiry = datetime(2027, 6, 28, tzinfo=timezone.utc)
    table = SimpleNamespace(expires=SimpleNamespace(to_datetime=lambda:expiry))
    monkeypatch.setattr(audit,"_bundled_leap_seconds",lambda:table)
    notice = audit.leap_second_notice(now=expiry - timedelta(days=days_left))
    expected = "Leap-second table valid until 2027-06-28; update astropy-iers-data before then."
    assert notice == (expected if warn else None)


def test_leap_second_notice_uses_the_bundle_without_downloads(monkeypatch):
    from astropy.utils import data, iers
    def forbidden(*args, **kwargs):
        pytest.fail("expiry notice attempted an automatic table refresh")
    monkeypatch.setattr(data,"download_file",forbidden)
    monkeypatch.setattr(iers.LeapSeconds,"auto_open",forbidden)
    expiry = audit._bundled_leap_seconds().expires.to_datetime().replace(tzinfo=timezone.utc)
    notice = audit.leap_second_notice(now=expiry - timedelta(days=60))
    assert notice == (f"Leap-second table valid until {expiry.date().isoformat()}; "
                      "update astropy-iers-data before then.")


@pytest.mark.parametrize("mode", ["--publish", "--dry-run"])
def test_leap_second_notice_is_visible_without_classifier_drift(monkeypatch, capsys, mode):
    notice = "Leap-second table valid until 2027-06-28; update astropy-iers-data before then."
    monkeypatch.setattr(audit,"leap_second_notice",lambda:notice)
    monkeypatch.setattr(audit,"collect",lambda policy:({"findings":[],"coverage":"offline"},policy))
    reports = []
    monkeypatch.setattr(audit,"publish",lambda report,changes,**kwargs:reports.append((report,changes)))
    assert audit.main([mode]) == 0
    output = capsys.readouterr().out
    assert output.splitlines().count(notice) == 1
    assert "No drift detected" in output
    assert reports == ([(output.rstrip() + "\n", {})] if mode == "--publish" else [])


def test_report_redacts_credentials_even_if_a_provider_echoes_them(monkeypatch):
    monkeypatch.setenv("LASAIR_ZTF_TOKEN","SENTINEL-SECRET")
    report=audit.render({"lasair/ztf":{"coverage":"probe-only", "findings":["new label SENTINEL-SECRET"]}})
    assert "SENTINEL-SECRET" not in report and "<redacted>" in report

def test_property_based_unknown_antares_classifier_is_reported_each_run():
    policy=load_policy("antares","ztf")
    payload=[{"properties":{"new_general_class":label,"new_general_version":"1"}} for label in ("SN","AGN","Star")]
    values=audit.observe_probe("antares","ztf",payload,audit.mapping_outputs("antares","ztf"))
    for _ in range(2):
        result=audit.compare(policy,values)
        assert result["suggestions"] == ["new_general"]
        assert any("kind unknown, needs review" in f for f in result["findings"])
        unchanged,unresolved=audit.candidate_policy(policy,result["additions"])
        assert unchanged==policy and unresolved==["new_general"]


def test_antares_audit_retires_only_the_old_anomaly_type_duplicate():
    policy = load_policy("antares", "ztf")
    pending = observed("anomaly", ("Inlier",))
    audit.merge_observations(pending, observed("new_general", ("SN",)))
    executor = FakeExecutor("antares", "ztf")
    result, updated = audit.collect(policy, executor=executor, pending=pending)
    assert ("antares", "ztf", "get_by_ztf_object_id", {"ztf_object_id": "ZTF25aadnurc"}) in executor.calls
    assert result["unresolved"] == {"new_general": pending["new_general"]}
    assert not {"anomaly", "anomaly_type", "anomaly_mask", "anomaly_score", "tags"} & result["additions"].keys()
    assert updated == policy

    result, _ = audit.collect(policy, executor=FakeExecutor("antares", "ztf", fail=True), pending=pending)
    assert result["unresolved"] == pending


def test_lasair_audit_admits_lvra_and_r0b_as_separate_score_sources():
    policy = load_policy("lasair", "lsst")
    executor = FakeExecutor("lasair", "lsst")
    result, updated = audit.collect(policy, executor=executor, pending=observed("lvra"))
    probe = ("lasair", "lsst", "object", {"objectId": "170028512510476404"})
    assert probe in executor.calls
    payload = executor.execute(*probe).payload
    mapped = audit.mapping_outputs("lasair", "lsst")
    assert audit.observe_probe("lasair", "lsst", payload, mapped) == {
        **observed("lvra"), **observed("r0b_lvra"),
    }
    assert not result["unresolved"] and updated == policy
    method = next(item for item in updated["classifiers"] if item["producer"] == "lvra")
    assert method["kind"] == "score_only" and method["vocabulary"] == []
    assert updated["headline"] == ["sherlock"]


def test_aliased_vocabulary_changes_only_its_own_classifier():
    policy=load_policy("alerce","ztf")
    original=deepcopy(policy)
    name="lc_classifier_bhrf_forced_phot"
    result=audit.compare(policy,observed(name,("new-native-label",)))
    updated,_=audit.candidate_policy(policy,result["additions"])
    for before,after in zip(original["classifiers"],updated["classifiers"]):
        if before["producer"] != name:
            assert before == after
    assert policy==original


class FakeGithub:
    def __init__(self, *, existing_issue=True, existing_pr=False, interrupted=False):
        self.existing_issue,self.existing_pr,self.interrupted=existing_issue,existing_pr,interrupted
        self.calls=[]
        self.payloads=[]
        self.report=None
    def __call__(self,*args,input_text=None):
        self.calls.append(args)
        if args[:2]==("issue","list"):
            return json.dumps([{"title":audit.TITLE,"number":42}] if self.existing_issue else [])
        if args[:2] == ("issue","reopen"):
            return ""
        if args[:2] in (("issue","edit"),("issue","create"),("pr","create")):
            self.report=Path(args[args.index("--body-file")+1]).read_text()
            return ""
        if args[:2]==("pr","list"):
            return json.dumps([{"number":12}] if self.existing_pr else [])
        if args[0]=="api" and "--input" in args:
            payload=json.loads(input_text)
            self.payloads.append((args,payload))
            return json.dumps({"sha":"written-sha"})
        if args[0]=="api" and "/git/commits/" in args[-1]:
            return json.dumps({"tree":{"sha":"base-tree"}})
        if args[0]=="api" and "/git/matching-refs/" in args[-1]:
            branch=args[-1].split("/git/matching-refs/heads/",1)[1]
            return json.dumps([{"ref":"refs/heads/"+branch}] if self.interrupted else [])
        pytest.fail("unexpected GitHub command: "+repr(args))


def test_publish_deduplicates_issue_and_creates_only_additive_draft(monkeypatch):
    fake=FakeGithub()
    monkeypatch.setattr(audit,"gh",fake)
    path="alertissimo/data_layer/providers/alerce/ztf/classifiers.yaml"
    audit.publish("report",{path:"safe contents"},repository="owner/repo",revision="base")
    assert sum(c[:2]==("issue","edit") for c in fake.calls)==1
    assert not any(c[:2]==("issue","create") for c in fake.calls)
    create=next(c for c in fake.calls if c[:2]==("pr","create"))
    assert "--draft" in create and create[create.index("--base")+1]=="main"
    trees=[p for c,p in fake.payloads if c[-3].endswith("git/trees")]
    assert trees==[{"base_tree":"base-tree","tree":[{"path":path,"mode":"100644","type":"blob","content":"safe contents"}]}]
    assert "Source revision: base" in fake.report
    assert audit.AUDIT_DOCS_CHECK in fake.report


@pytest.mark.parametrize("interrupted",[False,True])
def test_publication_retry_reuses_dated_branch_or_existing_pr(monkeypatch,interrupted):
    fake=FakeGithub(existing_pr=not interrupted,interrupted=interrupted)
    monkeypatch.setattr(audit,"gh",fake)
    audit.publish("report",{"inventory":"contents"},repository="owner/repo",revision="base")
    assert not any(c[-3].endswith("git/refs") for c,p in fake.payloads)
    assert sum(c[:2]==("pr","create") for c in fake.calls)==int(interrupted)


def test_unresolved_only_issue_is_created_without_branch_or_pr(monkeypatch):
    fake=FakeGithub(existing_issue=False)
    monkeypatch.setattr(audit,"gh",fake)
    audit.publish("kind unknown, needs review",{},repository="owner/repo",revision="base")
    assert any(c[:2]==("issue","create") for c in fake.calls)
    assert not any(c[0]=="api" or c[0]=="pr" for c in fake.calls)


def test_drift_dry_run_writes_report_without_publication(monkeypatch,capsys):
    def collect(policy):
        result={"coverage":"offline", "findings":["kind unknown, needs review"]}
        return result, audit.candidate_policy(policy, observed("synthetic", ("Other",), kind="model"))[0]
    monkeypatch.setattr(audit,"collect",collect)
    monkeypatch.setattr(audit,"publish",lambda *a,**k:pytest.fail("dry run wrote to GitHub"))
    assert audit.main(["--dry-run"])==0
    assert "kind unknown, needs review" in capsys.readouterr().out

def test_empty_probe_response_is_reported_even_when_headline_is_empty():
    class EmptyExecutor:
        def execute(self,*args,**kwargs):
            return SimpleNamespace(payload=None)
    result,updated=audit.collect(load_policy("antares","ztf"),executor=EmptyExecutor())
    assert any("no classifier output" in f for f in result["findings"])
    assert updated==load_policy("antares","ztf")

def test_unresolved_observations_survive_runs_without_new_emissions_until_inventory_review():
    policy=load_policy("antares","ztf")
    values=observed("new_general",("SN","AGN","Star"))
    initial=audit.compare(policy,values)
    report=audit.render({"antares/ztf":{**initial,"coverage":"probe-only","unresolved":values}})
    pending=audit.pending_observations([{"body":report}])["antares/ztf"]
    class EmptyExecutor:
        def execute(self,*args,**kwargs):return SimpleNamespace(payload={})
    result,updated=audit.collect(policy,executor=EmptyExecutor(),pending=pending)
    assert updated==policy
    assert result["suggestions"]==["new_general"]
    assert any("kind unknown, needs review" in f for f in result["findings"])
    assert any("previously observed" in f for f in result["findings"])
    next_pending=audit.pending_observations([{"body":audit.render({"antares/ztf":result})}])["antares/ztf"]
    assert next_pending==pending
    reviewed=deepcopy(policy)
    reviewed["classifiers"].append({"producer":"new_general","kind":"model","description":"Maintainer-reviewed kind.","vocabulary":[],"sentinels":[]})
    result,_=audit.collect(reviewed,executor=EmptyExecutor(),pending=next_pending)
    assert not result["unresolved"]
    assert not any("kind unresolved" in f or "previously observed" in f for f in result["findings"])


def test_pending_evidence_is_safe_json_and_never_supplies_a_guessed_kind():
    values=observed("unknown",("a --> <script>","b","c"),kind="model")
    report=audit.render({"antares/ztf":{"coverage":"offline", "findings":[],"unresolved":values}})
    evidence=report.split(audit.PENDING_START)[1].split(audit.PENDING_END)[0]
    assert "-->" not in evidence and "<script>" not in evidence
    pending=audit.pending_observations([{"body":report}])
    assert pending["antares/ztf"]["unknown"]["kind"] is None
    assert '"a --> <script>"' in pending["antares/ztf"]["unknown"]["labels"]


def test_publish_continues_prior_unresolved_issue_with_no_new_emissions(monkeypatch,capsys):
    fake=FakeGithub()
    monkeypatch.setenv("GITHUB_REPOSITORY","owner/repo")
    monkeypatch.setenv("GITHUB_SHA","base")
    values=observed("new_general",("a","b","c"))
    saved=audit.render({"antares/ztf":{"coverage":"offline","findings":[],"unresolved":values}})
    original=fake.__call__
    def gh(*args,**kwargs):
        if args[:2]==("issue","list"):
            return json.dumps([{"title":audit.TITLE,"number":42,"body":saved}])
        return original(*args,**kwargs)
    monkeypatch.setattr(audit,"gh",gh)
    received=[]
    def collect(policy,**kwargs):
        received.append(kwargs.get("pending",{}))
        return {"coverage":"offline","findings":["previously observed; kind unknown, needs review"],"unresolved":kwargs.get("pending",{})},policy
    monkeypatch.setattr(audit,"collect",collect)
    assert audit.main(["--publish"])==0
    assert values in received
    assert any(c[:2]==("issue","edit") for c in fake.calls)
    assert not any(c[0]=="pr" for c in fake.calls)
    assert "previously observed" in capsys.readouterr().out

def test_closed_audit_issue_retains_unknowns_and_is_reopened(monkeypatch):
    fake=FakeGithub()
    monkeypatch.setattr(audit,"gh",fake)
    audit.publish("unresolved",{},repository="owner/repo",revision="base",issues=[{"number":42,"state":"CLOSED"}])
    assert any(c[:2]==("issue","reopen") for c in fake.calls)
    assert any(c[:2]==("issue","edit") for c in fake.calls)

def test_removals_use_recorded_advertised_labels_without_flagging_known_fink_aliases():
    policy=load_policy("fink","ztf")
    reference=audit.parse_listing("fink",frozen("fink_ztf_listing"))[0]
    result=audit.compare(policy,reference,listed=reference,advertised=reference,baseline=reference)
    assert not any("labels absent" in f for f in result["findings"])
    current=deepcopy(reference)
    removed_key=next(iter(current["fink"]["labels"]))
    current["fink"]["labels"].pop(removed_key)
    result=audit.compare(policy,current,listed=current,advertised=reference)
    removals=[f for f in result["findings"] if "labels absent" in f]
    assert removals==["labels absent from complete listing for fink: "+removed_key]


def test_audit_broad_code_sets_use_the_ordinary_zero_union():
    from scripts.audit_classifiers import broad_codes
    from alertissimo.data_layer.runtime.classification_headline import load_taxonomy
    taxonomy = load_taxonomy()
    assert broad_codes([0], taxonomy) == {0, 1000, 2000, 2100, 2200, 2300, 9000}
    assert broad_codes([0], taxonomy) == broad_codes([n['code'] for n in taxonomy['nodes']], taxonomy)


def test_antares_anomaly_score_is_observed_once_under_its_mapped_producer():
    payload = {"properties": {"anomaly_score": 0.45, "anomaly_type": "Inlier", "anomaly_mask": "Fail"}}
    mapped = audit.mapping_outputs("antares", "ztf")
    outputs = list(audit.native_outputs("antares", "ztf", payload, mapped))
    assert outputs.count(("isolation_forest", None)) == 1
    assert ("anomaly_score", None) not in outputs
    assert ("anomaly_type", "Inlier") in outputs and ("anomaly_mask", "Fail") in outputs


def test_antares_ztf_packet_score_is_observed_as_sextractor():
    mapped = audit.mapping_outputs("antares", "ztf")
    packet = {"properties": {"ztf_classtar": 0.85, "ztf_sgscore1": 0.97}}
    assert list(audit.native_outputs("antares", "ztf", packet, mapped)) == [("sextractor", None)]


def test_every_active_n_route_declares_its_limit_kind(tmp_path):
    from scripts.provider_limits import PROVIDERS, declared_limits

    active = {limit.key: limit.kind for limit in declared_limits() if limit.checkable}
    assert {route: kind for route, kind in active.items() if route.startswith("fink/")} == {
        "fink/lsst/conesearch": "Scan cap",
        "fink/lsst/tag_early_snia_candidate": "Result ceiling",
        "fink/lsst/tag_extragalactic_new_candidate": "Result ceiling",
        "fink/lsst/tag_most_likely_sn": "Result ceiling",
        "fink/lsst/tag_sn_near_galaxy_candidate": "Result ceiling",
        "fink/ztf/conesearch": "Scan cap",
        "fink/ztf/latests": "Result ceiling",
        "fink/ztf/anomaly": "Result ceiling",
    }
    source = PROVIDERS / "fink/ztf"
    pair = tmp_path / "fink/ztf"
    pair.mkdir(parents=True)
    (pair / "capabilities.yaml").write_text((source / "capabilities.yaml").read_text())
    endpoints = yaml.safe_load((source / "endpoints.yaml").read_text())
    endpoints["endpoints"]["anomaly"]["params"]["n"].pop("role")
    (pair / "endpoints.yaml").write_text(yaml.safe_dump(endpoints))
    with pytest.raises(ValueError, match="fink/ztf/anomaly: n needs exactly one"):
        list(declared_limits(tmp_path))


@pytest.mark.parametrize("fault", [None, "overlap", "network"])
def test_weekly_limits_audit_distinguishes_drift_from_unavailable(monkeypatch, fault):
    from alertissimo.data_layer.execution import TransportResult

    class Probes:
        def __init__(self):
            self.calls = []

        def execute(self, spec, params, headers):
            key = (spec.broker, spec.origin, spec.endpoint)
            self.calls.append(key)
            if key[:2] == ("alerce", "lsst"):
                limit = params["page_size"]
                if limit > 200:
                    raise FixtureHTTPError()
                if fault == "network":
                    raise TimeoutError("secret provider text")
                start = 0 if fault == "overlap" else (params["page"] - 1) * limit
                return TransportResult({"items": [{"oid": oid} for oid in range(start, start + limit)]})
            if key[0] in {"alerce", "lasair"}:
                size = params.get("page_size") or params["limit"]
                start = params.get("offset", (params.get("page", 1) - 1) * size)
                return TransportResult([{"oid": oid} for oid in range(start, start + size)])
            if key[2] in ("latests", "anomaly"):
                return TransportResult([{"candid": value} for value in range(params["n"])])
            if key[:2] == ("fink", "lsst") and key[2].startswith("tag_"):
                tag = key[2].removeprefix("tag_")
                assert params["tag"] == tag and params["columns"] == "r:diaSourceId"
                size = {"early_snia_candidate": 4, "sn_near_galaxy_candidate": 1}.get(tag, params["n"])
                return TransportResult([{"r:diaSourceId": value} for value in range(size)])
            return TransportResult([])

    class FixtureHTTPError(RuntimeError):
        code = 422
        message = {"detail": [{"loc": ["query", "page_size"]}]}

    monkeypatch.setenv("LASAIR_ZTF_TOKEN", "fixture-token")
    monkeypatch.setenv("LASAIR_LSST_TOKEN", "fixture-token")
    transports = Probes()
    previous = {"alerce/lsst/query_objects": {
        "status": "verified", "date": "2026-12-13",
        "observed": "Pages returned 200 and 200 rows, with zero overlapping rows when ordered by oid."}}
    state = _collect_limits(transports={"rest": transports, "python_client": transports},
                            now=datetime(2026, 12, 13, tzinfo=timezone.utc), previous=previous)
    expected = {None: "verified", "overlap": "drift", "network": "unavailable"}[fault]
    assert state["alerce/lsst/query_objects"]["status"] == expected
    assert state["alerce/ztf/query_objects"]["observed"].endswith("1001 accepted (1001 rows).")
    assert state["fink/ztf/anomaly"]["status"] == "verified"
    for tag, status in (("most_likely_sn", "verified"), ("extragalactic_new_candidate", "verified"),
                        ("early_snia_candidate", "drift"), ("sn_near_galaxy_candidate", "not measurable")):
        assert state[f"fink/lsst/tag_{tag}"]["status"] == status
    assert state["antares/lsst/cone_search"]["status"] == "not measurable"
    if fault == "network":
        assert state["alerce/lsst/query_objects"]["failure"] == "Timeout"
        assert state["alerce/lsst/query_objects"]["last_verified"]["date"] == "2026-12-13"
    assert "secret provider text" not in audit.render_limit_audit(state)
    assert "lasair/lsst/query: declared rate limit, 100 calls per hour" in audit.render_limit_audit(state)
    assert len(transports.calls) == (22 if fault == "network" else 24)


def test_limits_keep_legacy_verification_through_repeated_failures_and_refresh_it(monkeypatch):
    from alertissimo.data_layer.execution import TransportResult

    route = "fink/ztf/latests"
    verified = {"date": "2026-12-13", "observed": "Requested 3, received 3 alert rows."}

    class OfflineTransport:
        def execute(self, spec, params, headers):
            if spec.endpoint == "latests":
                return TransportResult({"detail": "secret provider body"}, status_code=503)
            raise RuntimeError("secret provider text")

    transport = OfflineTransport()
    transports = {"rest": transport, "python_client": transport}
    prior = {route: {**verified, "status": "verified"}}
    for day in (14, 15):
        prior = _collect_limits(transports=transports, previous=prior,
                                now=datetime(2026, 12, day, tzinfo=timezone.utc))
        assert prior[route] == {
            "status": "unavailable", "date": f"2026-12-{day}", "observed": "Probe unavailable.",
            "failure": "HTTP 503", "last_verified": verified,
        }
        assert prior["fink/ztf/anomaly"]["failure"] == "RuntimeError"
        assert "secret provider" not in json.dumps(prior)

    monkeypatch.setattr(transport, "execute", lambda spec, params, headers:
                        TransportResult([{"candid": value} for value in range(3)]))
    recovered = _collect_limits(transports=transports, previous=prior,
                                now=datetime(2026, 12, 16, tzinfo=timezone.utc))
    assert recovered[route]["status"] == "verified"
    assert recovered[route]["last_verified"] == {**verified, "date": "2026-12-16"}
    assert "failure" not in recovered[route]


def test_limits_publish_retains_verification_from_an_unmerged_audit(monkeypatch):
    route = "lasair/ztf/query"
    attempt = {route: {"status": "unavailable", "date": "2026-12-16",
                       "observed": "Probe unavailable.", "failure": "HTTP 503"}}
    verified = {"date": "2026-12-15", "observed": "The previous draft verified both pages."}
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setattr(audit, "find_issues", lambda repository: [])
    monkeypatch.setattr(audit, "collect", lambda policy: ({"findings": [], "coverage": "offline"}, policy))
    monkeypatch.setattr(audit, "leap_second_notice", lambda: None)
    monkeypatch.setattr(audit, "collect_limits", lambda: attempt)
    monkeypatch.setattr(audit, "_limit_audit_head", lambda repository: "audit-commit")
    monkeypatch.setattr(audit, "gh", lambda *args: json.dumps({route: {**verified, "status": "verified"}}))
    monkeypatch.setattr(audit, "limit_files", lambda state: {})

    assert audit.main(["--publish"]) == 0
    assert attempt[route]["last_verified"] == verified


@pytest.mark.parametrize("previous,same_tree", [(None, False), ("old-head", False), ("old-head", True)])
def test_limits_publish_one_rolling_draft(monkeypatch, previous, same_tree):
    commands = []

    def gh(*args, input_text=None):
        payload = json.loads(input_text) if input_text else None
        commands.append((args, payload))
        if args[:2] == ("pr", "list"):
            return json.dumps([{"number": 42}] if previous else [])
        if args[:2] == ("pr", "create"):
            return ""
        if "/git/matching-refs/" in args[-1]:
            return json.dumps([{"ref": "refs/heads/audit/provider-limits", "object": {"sha": previous}}] if previous else [])
        if args[-1].endswith("/git/commits/main-sha"):
            return '{"tree":{"sha":"base-tree"}}'
        if args[-1].endswith("/git/commits/old-head"):
            return json.dumps({"tree": {"sha": "fresh-tree" if same_tree else "old-tree"}})
        if args[-3].endswith("/git/trees"):
            assert payload["base_tree"] == "base-tree"
            return '{"sha":"fresh-tree"}'
        return '{"sha":"new-head"}'

    monkeypatch.setattr(audit, "gh", gh)
    audit.publish_limits({"docs/limits-audit.json": "{}"}, repository="owner/repo", revision="main-sha")
    ref_updates = [(args, payload) for args, payload in commands if payload and "sha" in payload]
    if same_tree:
        assert not ref_updates
    elif previous:
        [(args, payload)] = ref_updates
        assert args[2] == "PATCH" and payload == {"sha": "new-head", "force": False}
        [commit] = [payload for _, payload in commands if payload and "parents" in payload]
        assert commit["parents"] == ["main-sha", "old-head"]
    else:
        [(args, payload)] = ref_updates
        assert args[2] == "POST" and payload["ref"] == "refs/heads/audit/provider-limits"
    assert sum(args[:2] == ("pr", "create") for args, _ in commands) == int(previous is None)
    if previous is None:
        [created] = [args for args, _ in commands if args[:2] == ("pr", "create")]
        assert audit.AUDIT_DOCS_CHECK in created[created.index("--body") + 1]


def test_limits_drift_uses_the_rolling_issue_and_regenerates_the_page(monkeypatch, capsys):
    state = {"alerce/lsst/query_objects": {"status": "drift", "date": "2026-12-13", "observed": "page overlap"}}
    changes = {"docs/limits-audit.json": json.dumps(state)}
    publications = []
    monkeypatch.setattr(audit, "collect", lambda policy: ({"findings": [], "coverage": "offline"}, policy))
    monkeypatch.setattr(audit, "leap_second_notice", lambda: None)
    monkeypatch.setattr(audit, "collect_limits", lambda: state)
    monkeypatch.setattr(audit, "limit_files", lambda value: changes if value == state else {})
    monkeypatch.setattr(audit, "publish", lambda report, _, **kwargs: publications.append(report))
    monkeypatch.setattr(audit, "publish_limits", lambda files, **kwargs: publications.append(files))
    assert audit.main(["--publish"]) == 0
    assert "alerce/lsst/query_objects: drift. page overlap" in publications[0]
    assert publications[1] == changes
    assert "Provider limits" in capsys.readouterr().out


@pytest.mark.parametrize("survey", ["ztf", "lsst"])
def test_availability_probe_covers_declared_discovery_routes_and_uses_fixed_cadence(survey):
    from scripts import probe_data_availability as probe
    from alertissimo.data_layer.paths import PROVIDERS_ROOT

    expected = {
        f"{broker}/{survey}/{recipe['calls'][0]['endpoint']}"
        for broker in ("alerce", "antares", "fink", "lasair")
        for op, recipes in yaml.safe_load(
            (PROVIDERS_ROOT / broker / survey / "capabilities.yaml").read_text()
        )["recipes"].items()
        if op in {"semantic_search", "cone_search"}
        for recipe in recipes
    }
    started = datetime(2026, 12, 15, 8, tzinfo=timezone.utc)
    elapsed = 0
    waits = []

    def wait(delay):
        nonlocal elapsed
        waits.append(delay)
        elapsed += delay

    def read(route, params):
        if route.key == f"lasair/{survey}/query":
            assert params["limit"] == 20  # An explicit centre needs no startup query.
        if route.broker == "fink":
            if route.survey == "lsst" and route.route.startswith("tag_"):
                assert params["n"] == 20 and params["columns"] == "r:midpointMjdTai"
                assert "tag" not in params  # The endpoint supplies its fixed tag.
                assert params["stopdate"] - params["startdate"] == pytest.approx(2)
            raise TimeoutError("secret fixture response")
        return []

    run = probe.collect(survey, date(2026, 12, 14), {"ra": 1, "dec": 2, "radius": 30}, read,
                        now=lambda: started + timedelta(seconds=elapsed),
                        timer=lambda: elapsed, wait=wait, sample_count=3)[survey]
    assert set(run["routes"]) == expected
    assert waits == [900, 900]
    assert (probe.PROBE_SAMPLES, run["interval_seconds"]) == (24, 900)
    for key, series in run["routes"].items():
        assert [p["requested_at_utc"] for p in series["samples"]] == [
            (started + timedelta(minutes=i * 15)).isoformat() for i in range(3)
        ]
        assert {p["status"] for p in series["samples"]} == ({"unavailable"} if key.startswith("fink/") else {"empty"})
        if key.startswith("fink/"):
            assert {p["failure"] for p in series["samples"]} == {"Timeout"}
    assert "secret fixture" not in json.dumps(run)


@pytest.mark.parametrize("survey,identity,epoch,ra,dec", [
    ("ztf", "objectId", "jdmax", "ramean", "decmean"),
    ("lsst", "diaObjectId", "lastDiaSourceMjdTai", "ra", "decl"),
])
def test_availability_probe_waits_until_the_newest_lasair_object_is_fresh(survey, identity, epoch, ra, dec):
    from scripts import probe_data_availability as probe
    from alertissimo.data_layer.transforms.temporal import time_bound

    started = datetime(2026, 12, 15, 8, tzinfo=timezone.utc)
    elapsed = 0
    calls = []
    centre = {"ra": 0.0, "dec": -37.2, "radius": 300}

    def now():
        return started + timedelta(seconds=elapsed)

    def wait(seconds):
        nonlocal elapsed
        elapsed += seconds

    def read(route, params):
        calls.append((route.key, params))
        if params.get("limit") == 1:
            age = timedelta(minutes=5 if elapsed else 60)
            value = time_bound(time_context={"start": now() - age}, bound="start",
                               encoding="mjd", time_scale="utc" if survey == "ztf" else "tai")
            return {"items": [{ra: centre["ra"], dec: centre["dec"],
                               epoch: value + (2400000.5 if survey == "ztf" else 0)}]}
        return []

    field = {"ra": None, "dec": None, "radius": 300}
    run = probe.collect(survey, date(2026, 12, 14), field, read,
                        now=now, timer=lambda: elapsed, wait=wait, sample_count=3)[survey]

    assert calls[0] == (f"lasair/{survey}/query", {
        "selected": f"{identity},{epoch},{ra},{dec}", "tables": "objects",
        "conditions": f"{epoch} IS NOT NULL ORDER BY {epoch} DESC, {identity} DESC", "offset": 0, "limit": 1,
    })
    assert sum(params.get("limit") == 1 for _, params in calls) == 2
    for key, extra in (
        (f"lasair/{survey}/cone", {"requestType": "all"}),
        (f"fink/{survey}/conesearch", {"n": 10000 if survey == "ztf" else 100,
                                     "columns": "i:jd" if survey == "ztf" else "r:midpointMjdTai"}),
    ):
        assert [params for route, params in calls if route == key] == [{**centre, **extra}] * 2
        assert run["routes"][key]["samples"][0]["status"] == "waiting_for_cone"
    assert run["cone"] == centre
    assert field == {"ra": None, "dec": None, "radius": 300}


def test_availability_probe_keeps_global_routes_when_no_centre_is_available():
    from scripts import probe_data_availability as probe

    def read(route, params):
        assert not route.uses_field
        if route.broker == "lasair":
            raise TimeoutError("secret upstream detail")
        return []

    run = probe.collect("ztf", date(2026, 12, 14), {"ra": None, "dec": None, "radius": 300}, read,
                        sample_count=1)["ztf"]
    assert run["cone"]["ra"] is None
    assert run["routes"]["lasair/ztf/query"]["samples"][0]["failure"] == "Timeout"
    assert run["routes"]["lasair/ztf/cone"]["samples"][0]["status"] == "waiting_for_cone"
    assert run["routes"]["alerce/ztf/query_objects"]["samples"][0]["status"] == "empty"
    assert "secret upstream detail" not in json.dumps(run)


@pytest.mark.parametrize("coordinate", ["--ra=0", "--dec=-30"])
def test_availability_probe_requires_explicit_coordinates_as_a_pair(coordinate, capsys):
    from scripts import probe_data_availability as probe

    with pytest.raises(SystemExit) as error:
        probe.main(["--survey", "ztf", "--night", "2026-12-14", "--radius=300", coordinate])
    assert error.value.code == 2
    assert "provide both --ra" in capsys.readouterr().err


def test_availability_probe_uses_survey_clock_and_refuses_to_attribute_mixed_loci():
    from scripts import probe_data_availability as probe
    from alertissimo.data_layer.transforms.temporal import time_bound

    now = datetime(2026, 12, 15, 8, tzinfo=timezone.utc)
    observed = now - timedelta(seconds=123)
    utc_mjd, tai_mjd = (
        time_bound(time_context={"start": observed}, bound="start", encoding="mjd", time_scale=scale)
        for scale in ("utc", "tai")
    )
    field = {"ra": 1, "dec": 2, "radius": 30}
    payloads = {
        "fink/ztf/conesearch": [{"i:jd": utc_mjd + 2400000.5}],
        "fink/lsst/conesearch": [{"r:midpointMjdTai": tai_mjd}],
        "antares/lsst/search": [SimpleNamespace(properties={
            "ztf_object_id": "ZTF20aaaaaaa", "survey": {"lsst": {"dia_object_id": [123]}},
            "newest_alert_observation_time": tai_mjd,
        })],
    }
    for survey in ("ztf", "lsst"):
        route = next(spec for spec in probe.discovery_routes(survey) if spec.key == f"fink/{survey}/conesearch")
        result = probe.observe(route, field, lambda spec, _: payloads[spec.key], lambda: now)
        assert result["lag_seconds"] == pytest.approx(123, abs=0.002)

    route = next(spec for spec in probe.discovery_routes("lsst") if spec.key == "antares/lsst/search")
    result = probe.observe(route, field, lambda spec, _: payloads[spec.key], lambda: now)
    assert result["status"] == "no_observation_time"
    assert "lag_seconds" not in result


def test_lasair_cone_probe_gets_times_for_only_the_objects_returned_by_the_cone():
    from scripts import probe_data_availability as probe

    now = datetime(2026, 12, 15, 8, tzinfo=timezone.utc)
    route = next(spec for spec in probe.discovery_routes("ztf") if spec.key == "lasair/ztf/cone")
    mjd = (now - probe.MJD_EPOCH).total_seconds() / 86400
    calls = []

    def read(spec, params):
        calls.append(spec.route)
        if spec.route == "cone":
            return [{"object": "ZTF20aaaaaaa"}, {"object": "ZTF20bbbbbbb"}]
        assert params["conditions"] == 'objects.objectId IN ("ZTF20aaaaaaa","ZTF20bbbbbbb")'
        return [{"objectId": "ZTF20aaaaaaa", "jdmax": mjd + 2400000.5 - 1},
                {"objectId": "ZTF20ccccccc", "jdmax": mjd + 2400000.5}]

    sample = probe.observe(route, {"ra": 1, "dec": 2, "radius": 30}, read, lambda: now)
    assert calls == ["cone", "query"]
    assert sample["lag_seconds"] == pytest.approx(86400)
    assert (sample["rows"], sample["rows_with_time"]) == (2, 1)


def test_rubin_lasair_cone_checks_the_last_batch_of_returned_objects():
    from scripts import probe_data_availability as probe
    from alertissimo.data_layer.transforms.temporal import time_bound

    now = datetime(2026, 12, 15, 8, tzinfo=timezone.utc)
    recent = time_bound(time_context={"start": now - timedelta(minutes=5)}, bound="start",
                        encoding="mjd", time_scale="tai")
    route = next(spec for spec in probe.discovery_routes("lsst") if spec.key == "lasair/lsst/cone")
    limits = []

    def read(spec, params):
        if spec.route == "cone":
            return {"objects": [{"object": index} for index in range(1, 126)]}
        limits.append(params["limit"])
        expected = range(1, 101) if len(limits) == 1 else range(101, 126)
        assert params["conditions"].split(" IN ")[1] == "(" + ",".join(f'"{i}"' for i in expected) + ")"
        return [{"diaObjectId": index, "lastDiaSourceMjdTai": recent if index == 125 else recent - 1}
                for index in expected]

    sample = probe.observe(route, {"ra": 1, "dec": 2, "radius": 300}, read, lambda: now)
    assert limits == [100, 25]
    assert sample["rows_with_time"] == 125
    assert sample["lag_seconds"] == pytest.approx(300, abs=0.002)


def test_availability_publication_keeps_the_other_survey_and_newer_draft_state(monkeypatch, tmp_path):
    from scripts import probe_data_availability as probe

    old = {"started_at_utc": "2026-12-13"}
    newer = {"started_at_utc": "2026-12-15"}
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"fink/ztf/latests": {"date": "2026-12-13"},
                                 "data_availability": {"ztf": old}}))
    probe_file = tmp_path / "probe.json"
    probe_file.write_text(json.dumps({"lsst": newer}))
    monkeypatch.setenv("GITHUB_REPOSITORY", "fixture/repo")
    monkeypatch.setenv("AVAILABILITY_BASE_REVISION", "fixture-revision")
    monkeypatch.setattr(probe, "STATE", state)
    monkeypatch.setattr(probe, "published_limit_state", lambda repository: {
        "fink/ztf/latests": {"date": "2026-12-15"},
        "data_availability": {"ztf": newer, "lsst": old},
    })
    monkeypatch.setattr(probe, "limit_files", lambda state: state)
    published = []
    monkeypatch.setattr(probe, "publish_limits", lambda files, **kwargs: published.append((files, kwargs)))
    probe.main(["--publish", str(probe_file)])
    assert published == [
        ({"fink/ztf/latests": {"date": "2026-12-15"}, "data_availability": {"ztf": newer, "lsst": newer}},
         {"repository": "fixture/repo", "revision": "fixture-revision"})
    ]
