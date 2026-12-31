"""Answer-based citation coverage and public facade regressions, offline."""

from collections import Counter
from datetime import date
from hashlib import sha256
import json

import pytest

from alertissimo.api import cite_run, execute_dsl, validate_dsl
from alertissimo.data_layer.execution import EndpointRegistry, ExecutionResult
from alertissimo.data_layer.execution.models import SkyMapComputation
from alertissimo.data_layer.execution.registry import endpoint_citation_subjects
from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime import safe_load_yaml
from alertissimo.data_layer.runtime.classification_headline import _interpretation_digest, load_policy
from alertissimo.data_layer.runtime.serialization import CITATIONS_PATH, SKYMAP_SERVICES
from alertissimo.orchestration.runtime.models import WorkflowRun
from alertissimo.orchestration.runtime.runner import StepExecutionResult, WorkflowExecutionResult


def receipt(broker, survey, endpoint, *, status=None, response=None, payload=(), params=None):
    return ExecutionResult(payload, InternalExecutionProvenance(
        InternalExecutionId(f"call:{broker}:{endpoint}"), broker, survey, endpoint,
        params=params or {}, status=status, response_status_code=response,
    ))


def test_citation_registry_covers_every_shipped_endpoint_and_producer():
    document = safe_load_yaml(CITATIONS_PATH.read_bytes())
    used = {group: set() for group in ("software", "surveys", "brokers", "services", "producers")}
    used["software"].add("alertissimo")
    used["services"].update(SKYMAP_SERVICES)
    used["detectors"] = {"H1", "L1", "V1", "K1"}
    used["skymap_producers"] = {"bayestar", "bilby"}
    for path in sorted(PROVIDERS_ROOT.glob("*/*/endpoints.yaml")):
        broker, origin = path.parts[-3:-1]
        used["surveys"].add(origin)
        used["brokers"].add(broker)
        catalogue_or_classifier = set()
        for endpoint, subjects in endpoint_citation_subjects(broker, origin).items():
            spec = EndpointRegistry().resolve(broker, origin, endpoint)
            assert set(spec.citations) == subjects["services"] and spec.citations, (broker, origin, endpoint)
            used["services"].update(subjects["services"])
            catalogue_or_classifier.update(subjects["catalogues"], subjects["classifiers"])
        if (path.parent / "classifiers.yaml").is_file():
            assert {method["producer"] for method in load_policy(broker, origin)["classifiers"]} <= catalogue_or_classifier
        used["producers"].update(catalogue_or_classifier)

    used_references = set()
    for group, keys in used.items():
        assert keys == set(document[group])
        for subject in document[group].values():
            assert set(subject) in ({"references"}, {"none"})
            if "none" in subject:
                assert subject["none"].strip()
            else:
                assert subject["references"] and len(set(subject["references"])) == len(subject["references"])
                used_references.update(subject["references"])
    assert set(document["references"]) == used_references
    for reference in document["references"].values():
        assert reference["text"].strip() and reference["bibtex"]["title"].strip()
        assert type(reference["verified"]) is bool
        if reference["verified"]:
            assert date.fromisoformat(reference["verified_on"])
            assert reference["citation_page"].startswith("https://")


def test_sources_use_the_physical_route_not_the_payload_key_or_a_broker_wide_union():
    lasair = endpoint_citation_subjects("lasair", "lsst")
    assert {"sdss_2mass_ps1", "desi", "ned_d", "unknown"} <= lasair["sherlock_position"]["catalogues"]
    assert {"tns", "sherlock", "r0b_lvra", "lvra"} <= lasair["object"]["classifiers"]
    assert lasair["cone"]["catalogues"] == set()
    alerce = endpoint_citation_subjects("alerce", "ztf")
    assert {"lc_classifier", "stamp_classifier_2025_beta"} <= alerce["query_probabilities"]["classifiers"]
    assert {"xmm_dr7", "wise_allsky", "decals_dr5", "ukidss_dr10"} <= alerce["catshtm_crossmatch"]["catalogues"]
    assert not alerce["query_detections"]["classifiers"]
    fink = endpoint_citation_subjects("fink", "lsst")
    assert "crossmatch" in fink["objects"]["classifiers"]  # Inventory source on a broker-composite record.
    assert "cats" in fink["sources"]["classifiers"] and "cats" not in fink["objects"]["classifiers"]


@pytest.mark.parametrize("broker,origin", [("alerce", "ztf"), ("alerce", "lsst"), ("lasair", "lsst")])
def test_citation_only_sources_preserve_interpretation_digests(broker, origin):
    policy = load_policy(broker, origin)
    producers = [method["producer"] for method in policy["classifiers"]]
    expected = _interpretation_digest(policy, producers)
    assert any(method.get("citation_sources") for method in policy["classifiers"])
    for method in policy["classifiers"]:
        assert all(not source.startswith("citation:") for source in method.get("sources", ()))
        method.pop("citation_sources", None)
    assert _interpretation_digest(policy, producers) == expected


def test_empty_catshtm_call_is_credited_after_the_candidate_is_filtered_out():
    class Executor:
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            payload = ({"oid": params["oid"], "meanra": 30.0, "meandec": 20.0, "ndet": 1}
                       if endpoint == "query_object" else [])
            return receipt(broker, origin, endpoint, payload=payload, params=params)

    source = ('objects ZTF23aaklqou from ztf via alerce\nfetch crossmatch from xmm_dr7 via alerce\n'
              'filter summary.detection_count > 5')
    result = execute_dsl(source, executor=Executor(), continue_from=None)
    assert result.portfolios == ()
    credits = json.loads(cite_run(result, format="json"))
    assert credits["registry_digest"] == sha256(CITATIONS_PATH.read_bytes()).hexdigest()
    assert set(credits["groups"]["services"]) == {"catshtm_python", "catshtm_matlab"}
    # The call cites the whole endpoint capability, even with a targeted request.
    assert {"xmm_dr7", "twomass_psc", "twomass_xsc", "wise_allsky"} <= credits["groups"]["catalogues"].keys()
    assert {"forster2021alerce", "soumagnac2018catshtm", "ofek2014maat"} <= credits["references"].keys()
    bibtex = cite_run(result, format="bibtex")
    assert bibtex.count("{skrutskie2006twomass,") == 1
    assert "eprint = {1805.02666}" in bibtex
    assert "archivePrefix = {ascl}" in bibtex
    assert "Citation unverified" in bibtex
    assert "[unverified]" in cite_run(result)


def test_receipts_are_order_independent_and_distinguish_failure_from_http_response():
    plan = validate_dsl("objects ZTF23aaklqou from ztf via alerce", continue_from=None).plan
    received = (
        receipt("fink", "ztf", "objects", status="success"),
        receipt("lasair", "lsst", "sherlock_object", status="failed", response=503),
        receipt("antares", "ztf", "get_by_ztf_object_id", status="failed"),
    )

    def run(records):
        return WorkflowExecutionResult(plan, (StepExecutionResult(0, tuple(records)),))

    for format in ("text", "bibtex", "json"):
        assert cite_run(run(received), format=format) == cite_run(run((*reversed(received), received[0])), format=format)
    report = json.loads(cite_run(run(received), format="json"))
    assert set(report["groups"]["brokers"]) == {"fink", "lasair"}
    assert set(report["groups"]["surveys"]) == {"ztf", "lsst"}
    assert Counter(row["endpoint"] for row in report["answered_routes"]) == {"objects": 1, "sherlock_object": 1}
    assert json.loads(cite_run(run(()), format="json"))["answered_routes"] == []
    with pytest.raises(ValueError, match="citation format"):
        cite_run(run(received), format="csv")


def test_alertissimo_paper_is_credited_first_in_every_format():
    receipts = [receipt("fink", "ztf", "objects", response=200).execution_provenance]
    from alertissimo.data_layer.runtime.serialization import format_run_citations
    report = json.loads(format_run_citations(receipts, format="json"))
    assert list(report["groups"])[0] == "software"
    assert report["groups"]["software"] == {"alertissimo": ["vujcic2026alertissimo"]}
    assert report["references"]["vujcic2026alertissimo"]["identifiers"]["doi"] == "10.31577/caosp.2026.56.1.186"
    text = format_run_citations(receipts, format="text")
    assert text.index("Alertissimo\n- alertissimo: vujcic2026alertissimo") < text.index("Surveys")
    bibtex = format_run_citations(receipts, format="bibtex")
    assert bibtex.index("@article{vujcic2026alertissimo") < bibtex.index("% Surveys")
    assert format_run_citations([], format="json").count("vujcic2026alertissimo") >= 1


@pytest.mark.parametrize("empty", [False, True])
def test_gw230529_credits_receipted_detectors_and_the_map_used(monkeypatch, empty):
    from test_gcn_lvk_events import c14_capture

    capture, executor = c14_capture(monkeypatch, "S230529ay")
    program = capture["programs"]["pin"]
    # A smaller contour still uses the same map when every candidate is rejected.
    source = program["dsl"].replace("at 95%", "at 1%") if empty else program["dsl"]
    result = execute_dsl(source, executor=executor, continue_from=None)
    assert [pair.receipt()[1][2] for pair in result.pairs] == ([] if empty else program["pairs"])
    match = result.run.steps[-1]
    assert match.execution_ids == ()
    calculation, = match.skymap_computations
    assert calculation.operation == "credible_level"
    assert calculation.map_name == capture["maps"]["pin"]
    assert calculation.map_checksum
    restored = WorkflowRun.model_validate_json(result.run.model_dump_json())
    assert restored.steps[-1].skymap_computations == (calculation,)

    report = json.loads(cite_run(result, format="json"))
    assert report["groups"]["surveys"]["lvk"] == ["lvk_alerts"]
    assert report["groups"]["detectors"] == {"L1": ["aasi2015advancedligo"]}
    assert report["groups"]["skymap_producers"] == {"bilby": ["ashton2019bilby"]}
    assert report["groups"]["services"]["astropy_healpix"] == ["astropy2013", "astropy2018", "astropy2022"]
    assert report["groups"]["services"]["healpix"] == ["gorski2005healpix"]
    assert report["references"]["gorski2005healpix"]["citation_page"] == "https://healpix.sourceforge.io/"
    assert {row["operation"] for row in report["skymap_computations"]} == {"credible_area", "credible_level"}
    assert all("credible_level" != row["endpoint"] for row in report["answered_routes"])
    bibtex = cite_run(result, format="bibtex")
    assert "author = {{LIGO-Virgo-KAGRA Collaboration}}" in bibtex
    assert "url = {https://healpix.sourceforge.io/}" in bibtex
    assert "doi = {10.3847/1538-4365/ab06fc}" in bibtex

    # The computation credit lives on the stored step, without any portfolios
    # or physical receipts supplied to the citation formatter.
    local = json.loads(cite_run(WorkflowExecutionResult(restored, ()), format="json"))
    assert local["answered_routes"] == []
    assert local["groups"]["skymap_producers"] == {"bilby": ["ashton2019bilby"]}
    assert set(local["groups"]["services"]) == SKYMAP_SERVICES


def test_cover_credits_bayestar_and_detector_credits_follow_notice_codes():
    plan = validate_dsl("event S230529ay from lvk via gcn", continue_from=None).plan
    records = (
        receipt("gcn", "lvk", "superevent", params={
            "lvk_instruments": ["H1", "L1", "V1", "K1"],
            "sky_maps": [{"name": "Bilby.multiorder.fits,0"}],
        }),
    )
    computation = SkyMapComputation("cone_cover", "bayestar.multiorder.fits,2", None)
    workflow = plan.model_copy(update={"steps": (plan.steps[0].model_copy(update={
        "skymap_computations": (computation,),
    }),)})
    run = WorkflowExecutionResult(workflow, (StepExecutionResult(0, records),))
    report = json.loads(cite_run(run, format="json"))
    assert report["groups"]["detectors"] == {
        "H1": ["aasi2015advancedligo"], "L1": ["aasi2015advancedligo"],
        "V1": ["acernese2015advancedvirgo"], "K1": ["akutsu2021kagra"],
    }
    assert report["groups"]["skymap_producers"] == {"bayestar": ["singer2016bayestar"]}
    bibtex = cite_run(run, format="bibtex")
    assert bibtex.count("@article{aasi2015advancedligo,") == 1
    assert "eprint = {1508.03634}" in bibtex


def test_gw230529_continuation_preserves_computation_receipts(monkeypatch):
    from test_gcn_lvk_events import c14_capture

    capture, executor = c14_capture(monkeypatch, "S230529ay")
    result = execute_dsl(capture["programs"]["latest"]["dsl"], executor=executor, continue_from=None)
    calls = executor.calls
    continued = execute_dsl(
        "order by optical.summary.identity.object_id", executor=executor, continue_from=result,
    )
    assert executor.calls == calls
    assert cite_run(continued, format="json") == cite_run(result, format="json")
