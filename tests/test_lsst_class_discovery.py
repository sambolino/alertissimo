"""Audits of the class searches Alertissimo uses for headline taxon discovery (decision D17).

A headline taxon condition reaches a broker's search only where the provider's
classifier policy declares the route ``exact``: the search selects on the
classifier and label field the headline reads. These tests replay the stored
capture of 28-29 December 2026 (scripts/evidence/capture_lsst_class_search.py)
through Alertissimo's own planning, normalization and headline code.
"""
from __future__ import annotations

from dataclasses import replace
import json
from itertools import count
from pathlib import Path

import pytest
import yaml

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionPolicy, ExecutionResult
from alertissimo.data_layer.representations import (
    InternalExecutionId,
    InternalExecutionProvenance,
)
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.data_layer.runtime.classification_headline import (
    HeadlinePolicyError,
    headline_search_predicate,
    load_policy,
    validate_policy,
)
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.planner import plan_workflow
from alertissimo.orchestration.runtime import WorkflowExecutionError

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/lsst_class_discovery"
ALERCE = json.loads((FIXTURES / "alerce_lsst.json").read_text())
LASAIR = json.loads((FIXTURES / "lasair_lsst.json").read_text())
FINK = json.loads((FIXTURES / "fink_lsst_tags.json").read_text())
HEADLINE = ALERCE["headline_classifier"]
SUPERNOVA = 'where classification.best.taxon = "supernova"\n'


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


class CaptureReplay:
    """Serve the captured answers; any other request fails the test."""

    def __init__(self, *, page_size=100, lasair_rows=None, alerce_rows=None, bad_lasair_order=False):
        self.calls, self.sequence = [], count()
        self.policy = ExecutionPolicy(page_size, 100, Path("lsst-class-replay"), 1000, 300, 300)
        self.lasair_rows = LASAIR["rows"] if lasair_rows is None else lasair_rows
        self.alerce_rows = ALERCE["class_search"]["rows"] if alerce_rows is None else alerce_rows
        self.bad_lasair_order = bad_lasair_order

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = dict(params or {})
        self.calls.append((broker, endpoint, params))
        if (broker, endpoint) == ("alerce", "query_objects"):
            size = params.get("page_size", 100)
            start = (params.get("page", 1) - 1) * size
            payload = self.alerce_rows[start:start + size]
        elif (broker, endpoint) == ("alerce", "query_probabilities"):
            payload = ALERCE["probabilities"][str(params["oid"])]
        elif (broker, endpoint) == ("lasair", "query"):
            offset, limit = params["offset"], params["limit"]
            newest = "ORDER BY objects.lastDiaSourceMjdTai DESC" in params["conditions"]
            if newest and self.bad_lasair_order:
                rows = self.lasair_rows  # Recorded last-MJD order without the requested tie-break.
            else:
                rows = sorted(self.lasair_rows, key=lambda row: (
                    -row["lastDiaSourceMjdTai"] if newest else 0, row["diaObjectId"],
                ))
            payload = [dict(row, nDiaSources=row.get("nDiaSources", 5)) for row in rows[offset:offset + limit]]
        elif (broker, endpoint) == ("lasair", "object"):
            row = next(r for r in LASAIR["rows"] if str(r["diaObjectId"]) == str(params["objectId"]))
            payload = {"diaObjectId": row["diaObjectId"], "objectData": {},
                       "lasairData": {"sherlock": {"classification": row["classification"],
                                                   "classificationReliability": row["classificationReliability"]}}}
        else:
            raise AssertionError(f"unexpected request {broker}/{endpoint}")
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            InternalExecutionId(f"lsst-class-discovery:{next(self.sequence)}"), broker, "lsst", endpoint, params))


def _headline_top(rows):
    top = [r for r in rows if r["classifier_name"] == HEADLINE and r["ranking"] == 1]
    return top[0]["class_name"] if len(top) == 1 else None


def test_every_policy_declares_its_discovery_route():
    for path in sorted((ROOT / "alertissimo/data_layer/providers").glob("*/*/classifiers.yaml")):
        broker, origin = path.parts[-3], path.parts[-2]
        route = load_policy(broker, origin)["discovery"]
        if route["status"] == "exact":
            test_file = route["audit"].split("::")[0]
            assert (ROOT / test_file).is_file(), (broker, origin, route)
        else:
            assert route["reason"].strip()
    bad = dict(load_policy("alerce", "lsst"))
    for route in ({"status": "maybe"}, {"status": "exact"}, {"status": "none"},
                  {"status": "none", "reason": "x", "extra": 1}):
        with pytest.raises(HeadlinePolicyError):
            validate_policy({**bad, "discovery": route})


def test_alerce_lsst_class_search_matches_the_headline(graph):
    """Exact: the search names the headline classifier and every object it returned is SN on recheck."""
    rows = ALERCE["class_search"]["rows"]
    assert ALERCE["class_search"]["params"]["classifier"] == HEADLINE
    assert {r["classifier_name"] for r in rows} == {HEADLINE}
    assert {str(r["classifier_version"]) for r in rows} <= {"2.0.2", "202"}
    assert all(_headline_top(ALERCE["probabilities"][oid]) == "SN" for oid in ALERCE["probabilities"])
    lastmjd = [r["lastmjd"] for r in rows]
    assert lastmjd == sorted(lastmjd, reverse=True)

    executor = CaptureReplay()
    result = execute_dsl("objects from lsst via alerce\n" + SUPERNOVA + "latest 10\n",
                         graph=graph, executor=executor, continue_from=None)
    searches = [p for b, e, p in executor.calls if e == "query_objects"]
    assert len(searches) == 1
    # Without a rank parameter the search may also return objects where SN is not
    # the top class; the check against each object's classifier answer drops them.
    assert {k: searches[0][k] for k in ("classifier", "class_name", "order_by", "order_mode")} == {
        "classifier": HEADLINE, "class_name": "SN", "order_by": "lastmjd", "order_mode": "DESC"}
    found = [identity for _, identity in map(summary_object_identity, result.portfolios)]
    # The walk orders by last detection, newest first, then by object identifier.
    newest = sorted(rows, key=lambda r: (-r["lastmjd"], int(r["oid"])))[:10]
    assert sorted(found) == sorted(str(r["oid"]) for r in newest)
    # Every captured listing row has a reviewed version and rank one.
    assert not any(endpoint == "query_probabilities" for _, endpoint, _ in executor.calls)


@pytest.mark.parametrize("rank", [None, 2])
def test_alerce_lsst_search_class_requires_proven_rank_one(graph, rank):
    rows = ALERCE["class_search"]["rows"]
    first = min(rows, key=lambda row: (-row["lastmjd"], row["oid"]))
    executor = CaptureReplay(alerce_rows=[
        dict(row, ranking=rank) if row is first else row for row in rows
    ])
    result = execute_dsl("objects from lsst via alerce\n" + SUPERNOVA + "latest 3\n",
                         graph=graph, executor=executor, continue_from=None)
    assert {str(params["oid"]) for _, endpoint, params in executor.calls
            if endpoint == "query_probabilities"} == {str(first["oid"])}
    assert str(first["oid"]) in {identity for _, identity in map(summary_object_identity, result.portfolios)}
    assert len(result.portfolios) == 3


def test_alerce_lsst_class_search_missed_no_headline_supernova_over_its_span():
    span = ALERCE["span"]
    start = span["compared_from"]
    returned = {str(r["oid"]) for r in span["class_search_rows"] if r["lastmjd"] >= start}
    headline_sn = {str(r["oid"]) for r in span["listing_sn_rows"]
                   if r["lastmjd"] >= start and r["classifier_name"] == HEADLINE
                   and r["ranking"] == 1 and r["class_name"] == "SN"}
    assert span["objects_listed"] == 8209 and len(headline_sn) == 67
    assert headline_sn <= returned
    # Some listing rows carry another classifier; they never count as the headline.
    assert any(r["classifier_name"] != HEADLINE for r in span["listing_sn_rows"])


@pytest.mark.parametrize("origin,recency", [("lsst", "objects.lastDiaSourceMjdTai"), ("ztf", "objects.jdmax")])
def test_lasair_class_search_reads_the_headline_column(graph, origin, recency):
    """Exact: the SQL condition is on Sherlock's label, the field Lasair's headline reads."""
    mappings = yaml.safe_load((ROOT / f"alertissimo/data_layer/providers/lasair/{origin}/mappings.yaml").read_text())
    assert "query#classification" in mappings["mappings"]["classification@sherlock:lasair.best.class"]
    window = "within 7d\n" if origin == "ztf" else ""
    validation = validate_dsl(f"objects from {origin} via lasair\n{window}{SUPERNOVA}latest 20\n",
                              graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    where = validation.compilation.workflow.steps[0].where
    taxon = next(item for item in getattr(where, "operands", (where,))
                 if getattr(getattr(item, "left", None), "field_path", None) == "best.taxon")
    translated, reason = headline_search_predicate(taxon, broker="lasair", origin=origin, graph=graph)
    assert reason is None and translated.right.value == "SN" and translated.left.producer is None


def test_lasair_lsst_capture_is_newest_first_and_sherlock_agrees(graph):
    rows = LASAIR["rows"]
    assert {r["classification"] for r in rows} == {"SN"}
    times = [r["lastDiaSourceMjdTai"] for r in rows]
    assert times == sorted(times, reverse=True)
    assert all(LASAIR["sherlock_lite"][oid]["classifications"][oid][0] == "SN" for oid in LASAIR["sherlock_lite"])
    assert LASAIR["maxTai_probe"]["status"] != 200 and "maxTai" in LASAIR["maxTai_probe"]["body"]
    assert LASAIR["ztf_without_window"]["status"] == 504

    executor = CaptureReplay()
    result = execute_dsl("objects from lsst via lasair\n" + SUPERNOVA + "latest 20\n",
                         graph=graph, executor=executor, continue_from=None)
    query = next(p for b, e, p in executor.calls if e == "query")
    assert 'sherlock_classifications.classification = "SN"' in query["conditions"]
    assert "ORDER BY objects.lastDiaSourceMjdTai DESC" in query["conditions"]
    assert len(result.portfolios) == 20
    assert [(e, p.get("limit")) for _, e, p in executor.calls] == [("query", 20)]
    assert result.run.steps[0].latest_walk.status == "completed"
    expected = sorted(rows, key=lambda row: (-row["lastDiaSourceMjdTai"], row["diaObjectId"]))[:20]
    assert [identity for _, identity in map(summary_object_identity, result.portfolios)] == [
        str(row["diaObjectId"]) for row in expected
    ]


def test_lasair_lsst_missing_search_label_is_acquired_only_for_that_candidate(graph):
    rows = sorted(LASAIR["rows"], key=lambda row: (-row["lastDiaSourceMjdTai"], row["diaObjectId"]))
    missing = {key: value for key, value in rows[0].items() if key != "classification"}
    executor = CaptureReplay(lasair_rows=[missing, *rows[1:]])
    result = execute_dsl("objects from lsst via lasair\n" + SUPERNOVA + "latest 20\n",
                         graph=graph, executor=executor, continue_from=None)
    assert len(result.portfolios) == 20
    assert [(endpoint, params.get("objectId")) for _, endpoint, params in executor.calls] == [
        ("query", None), ("object", str(missing["diaObjectId"])),
    ]
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert [summary_object_identity(p) for p in replay.steps[-1].portfolios] == [
        summary_object_identity(p) for p in result.portfolios
    ]


def test_lasair_lsst_order_violation_falls_back_to_bounded_identity_pages(graph):
    executor = CaptureReplay(page_size=20, bad_lasair_order=True)
    result = execute_dsl("objects from lsst via lasair\nwhere summary.detection_count > 3\nlatest 20",
                         graph=graph, executor=executor, continue_from=None)
    owner = result.run.steps[0]
    assert owner.latest_walk.status == "fell_back"
    assert any("recency_order_violation: lasair/lsst/query" in note for note in owner.warnings)
    identity_pages = [params for _, endpoint, params in executor.calls
                      if endpoint == "query" and params["conditions"].endswith("ORDER BY objects.diaObjectId")]
    assert [(params["offset"], params["limit"]) for params in identity_pages] == [
        (offset, 20) for offset in range(0, len(LASAIR["rows"]) + 1, 20)
    ]
    expected = sorted(LASAIR["rows"], key=lambda row: (-row["lastDiaSourceMjdTai"], row["diaObjectId"]))[:20]
    assert [identity for _, identity in map(summary_object_identity, result.portfolios)] == [
        str(row["diaObjectId"]) for row in expected
    ]


def test_lasair_fallback_pages_count_against_the_walk_budget(graph):
    executor = CaptureReplay(page_size=20, bad_lasair_order=True)
    executor.policy = replace(executor.policy, evidence_latest_walk_max_calls=3)
    source = "objects from lsst via lasair\nwhere summary.detection_count > 3\nlatest 20"
    with pytest.raises(WorkflowExecutionError, match="call budget during identity-order fallback"):
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [params["offset"] for _, _, params in executor.calls] == [0, 0, 20]


def test_alerce_lsst_notes_when_walk_pages_split_one_exposure(graph):
    rows = ALERCE["class_search"]["rows"]
    page_size = next(index for index in range(1, len(rows))
                     if rows[index]["lastmjd"] == rows[index - 1]["lastmjd"])
    executor = CaptureReplay(page_size=page_size)
    result = execute_dsl("objects from lsst via alerce\n" + SUPERNOVA + f"latest {page_size + 1}\n",
                         graph=graph, executor=executor, continue_from=None)
    assert len(result.portfolios) == page_size + 1
    notes = result.run.steps[0].warnings
    assert [note for note in notes if "objects may be missed" in note] == [
        "alerce/lsst: newest-first paging crossed a page boundary inside one exposure; objects may be missed"
    ]


def test_fink_tag_capture_documents_a_narrower_selection():
    summary = FINK["summary"]
    assert summary["tag_most_likely_sn"]["newest_first"] is True
    assert summary["tag_most_likely_sn"]["is_negative"] == 0 and summary["tag_most_likely_sn"]["negative_flux"] == 0
    assert summary["tag_most_likely_sn_before_fix"]["alerts"] == 0
    assert set(FINK["headline_labels_of_most_likely_sn"].values()) == {11}
    assert FINK["tags_list"]["most_likely_sn"]["API support"] is True


def test_lsst_target_program_finds_with_exact_routes_and_keeps_fink_as_a_voice(graph):
    source = ("objects from lsst via alerce, fink, lasair\n" + SUPERNOVA + "latest 100\n"
              'confirm by 2 where classification.best.taxon = "supernova"\n')
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    run = plan_workflow(validation.compilation.workflow, graph)
    assert {plan.broker for plan in run.steps[0].endpoint_plans} == {"alerce", "lasair"}
    assert any(note.startswith("fink/lsst: no search by Fink's classification") and
               "classification@most_likely_sn:fink" in note and
               note.endswith("objects found through alerce, lasair") for note in run.plan_warnings)
    assert {voice.broker for voice in validation.compilation.workflow.steps[-1].voices} == {"alerce", "fink", "lasair"}


TAGS = ("most_likely_sn", "early_snia_candidate", "extragalactic_new_candidate", "sn_near_galaxy_candidate")


@pytest.mark.parametrize("tag", TAGS)
def test_tag_discovery_records_membership_under_the_named_producer(tag, graph):
    from alertissimo.api import cite_run
    from alertissimo.data_layer.execution import RegistryEndpointExecutor, TransportResult

    assert FINK["tags_list"][tag]["API support"]
    assert FINK["summary"][f"tag_{tag}"]["alerts"] > 0
    mjd = FINK["summary"][f"tag_{tag}"]["mjd_range"][1]
    if tag == "most_likely_sn":
        # The capture retains a sample of tagged IDs with actual CATS labels,
        # plus the bounds of the returned rows. It has no per-alert timestamps.
        identifiers = tuple(FINK["headline_labels_of_most_likely_sn"])
    else:
        identifiers = ("123456789012345678",)  # Synthetic row identity for the captured tag contract.

    class Response:
        def execute(self, spec, params, headers=None):
            assert spec.endpoint == f"tag_{tag}"
            assert spec.url.endswith("/api/v1/tags")
            assert params["tag"] == tag
            assert params["n"] == 100
            assert params["output-format"] == "json"
            return TransportResult([
                {"r:diaObjectId": oid, "r:diaSourceId": str(index + 1), "r:midpointMjdTai": mjd,
                 "r:band": "r", "r:psfFlux": 1200.0}
                for index, oid in enumerate(identifiers)
            ])

    path = f"classification@{tag}:fink.assessment.tag.flag"
    program = f"objects from lsst via fink\nwhere {path} = true"
    result = execute_dsl(program, graph=graph, continue_from=None,
                         executor=RegistryEndpointExecutor(transports={"rest": Response()}))
    assert {summary_object_identity(p)[1] for p in result.portfolios} == set(identifiers)
    for portfolio in result.portfolios:
        evidence, = portfolio.records_of_type(f"classification@{tag}:fink")
        assert evidence.get("assessment.tag.flag") is True
        assert evidence.get("best.taxon") is None
        assert portfolio.records_of_type("classification@headline:fink") == ()
    assert any(f"selected by Fink's {tag} tag" in note for step in result.run.steps for note in step.warnings)
    citations = json.loads(cite_run(result, format="json"))
    key = f"fink_filters_754_{tag}"
    assert citations["groups"]["classifiers"][tag] == [key]
    assert citations["references"][key]["bibtex"]["version"] == "7.54"
    assert citations["references"][key]["verified_on"] == "2026-12-31"
    assert set(citations["groups"]["classifiers"]) == {tag}

    methods = load_policy("fink", "lsst")
    method, = [method for method in methods["classifiers"] if method["producer"] == tag]
    assert method["kind"] == "filter_tag"
    assert tag not in methods["headline"]
    assert not validate_dsl(program.replace("= true", "= false"), graph=graph, continue_from=None).is_runnable
    assert not validate_dsl(
        program.replace(f"{path} = true", f'classification@{tag}:fink.best.taxon = "supernova"'),
        graph=graph, continue_from=None,
    ).is_runnable


def test_fink_tag_window_before_the_quality_fix_is_empty(graph):
    from alertissimo.data_layer.execution import RegistryEndpointExecutor, TransportResult
    from alertissimo.data_layer.transforms.temporal import mjd_to_utc

    assert FINK["summary"]["tag_most_likely_sn_before_fix"]["alerts"] == 0
    queries = []

    class Response:
        def execute(self, spec, params, headers=None):
            assert spec.endpoint == "tag_most_likely_sn"
            assert params["tag"] == "most_likely_sn"
            assert mjd_to_utc(params["startdate"], "tai") == pytest.approx(61284.0, abs=1e-8)
            assert mjd_to_utc(params["stopdate"], "tai") == pytest.approx(61333.0, abs=1e-8)
            queries.append(params)
            return TransportResult([])

    result = execute_dsl(
        "objects from lsst via fink\n"
        "within 2026-09-01T00:00:00Z, 2026-10-20T00:00:00Z\n"
        "where classification@most_likely_sn:fink.assessment.tag.flag = true",
        graph=graph, continue_from=None, executor=RegistryEndpointExecutor(transports={"rest": Response()}),
    )
    assert len(queries) == 1
    assert result.portfolios == ()
    assert any("served from late October 2026" in note for step in result.run.steps for note in step.warnings)
