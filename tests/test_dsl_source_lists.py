"""4a chunk 4: explicit source pairs through the public facade, offline."""

from copy import deepcopy
from dataclasses import replace
from itertools import count
import json

import pytest
from pydantic import TypeAdapter, ValidationError

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.dsl import (
    DSLParseError, SurfaceLoweringError, SurfaceScript, compile_surface_fragment,
    lower_surface, parse_surface_fragment, parse_surface_script,
)
from alertissimo.orchestration.ir import WorkflowIR, iter_semantic_references
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.runtime import WorkflowRun

# Deliberately identical bare IDs in both surveys: these must remain two objects.
SHARED, FINK_ONLY, ALERCE_ONLY = "1234567890123", "1234567890124", "1234567890125"
CONE = "inside (120, -6, 5arcsec)\n"


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


class Executor:
    def __init__(self):
        self.calls, self.ids = [], count()

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = deepcopy(dict(params or {}))
        self.calls.append((broker, origin, endpoint, params))
        assert origin in {"ztf", "lsst"}
        if broker == "fink":
            assert endpoint in {"objects", "conesearch"}
            key = "objectId" if origin == "ztf" else "diaObjectId"
            object_ids = params[key].split(",") if key in params else [SHARED, FINK_ONLY]
            if origin == "ztf":
                payload = [{"i:objectId": oid, "i:candid": index + 100,
                            "i:jd": 2459001.5, "i:fid": 1,
                            "i:ra": 120., "i:dec": -6., "i:magpsf": 19.,
                            "i:sigmapsf": 0.1, "i:ndethist": 3,
                            "i:jdstarthist": 2459001.5}
                           for index, oid in enumerate(object_ids)]
            else:
                payload = [{"r:diaObjectId": oid, "r:nDiaSources": 3,
                            "r:ra": 120., "r:dec": -6.,
                            "r:firstDiaSourceMjdTai": 59001.}
                           for oid in object_ids]
        else:
            assert broker == "alerce"
            assert endpoint in {"query_objects", "query_object"}
            object_ids = [params["oid"]] if "oid" in params else [SHARED, ALERCE_ONLY]
            rows = [{"oid": oid, "meanra": 120., "meandec": -6.,
                     "firstmjd": 59000., "lastmjd": 59002.,
                     "ndet": 9, "n_det": 9} for oid in object_ids]
            payload = (rows[0] if endpoint == "query_object" else
                       {"items": rows, "has_next": False} if origin == "ztf" else rows)
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            internal_execution_id=InternalExecutionId(f"source-list:{next(self.ids)}"),
            broker=broker, origin=origin, endpoint=endpoint, params=params,
        ))


def identities(portfolios):
    return {summary_object_identity(p) for p in portfolios}


def found_by(result, portfolio):
    origin, _ = summary_object_identity(portfolio)
    return {(origin, broker) for broker in result.found_by(portfolio)}


@pytest.mark.parametrize("origins", ["ztf", "lsst, ztf"])
@pytest.mark.parametrize("brokers", ["fink, alerce", "alerce, fink"])
def test_each_cone_pair_runs_and_merges_only_within_its_survey(graph, origins, brokers):
    source = f"objects from {origins} via {brokers}\n" + CONE
    executor = Executor()
    validated = validate_dsl(source, graph=graph, continue_from=None)
    assert validated.is_runnable, validated
    assert executor.calls == []
    expected = {(origin, broker) for origin in origins.split(", ")
                for broker in brokers.split(", ")}
    workflow = validated.compilation.workflow
    assert workflow.dsl_version == 50
    assert {(s.origin, s.broker) for s in workflow.steps[0].sources} == expected
    assert {(p.origin, p.broker) for p in validated.plan.steps[0].endpoint_plans} == expected
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert len(executor.calls) == len(expected)
    assert {(origin, broker) for broker, origin, _, _ in executor.calls} == expected
    assert identities(result.portfolios) == {
        (origin, oid) for origin in origins.split(", ")
        for oid in (SHARED, FINK_ONLY, ALERCE_ONLY)
    }
    for portfolio in result.portfolios:
        origin, oid = summary_object_identity(portfolio)
        brokers_found = {"fink", "alerce"} if oid == SHARED else (
            {"fink"} if oid == FINK_ONLY else {"alerce"})
        assert found_by(result, portfolio) == {(origin, broker) for broker in brokers_found}
        summaries = {record.semantic_type: record for record in portfolio.records
                     if record.semantic_type.startswith("summary@")}
        native_types = {f"summary@{origin}:{broker}" for broker in brokers_found}
        distance_types = {f"summary@alertissimo:{broker}" for broker in brokers_found}
        assert set(summaries) == native_types | distance_types
        for broker in brokers_found:
            native = summaries[f"summary@{origin}:{broker}"]
            distance = summaries[f"summary@alertissimo:{broker}"]
            assert distance.get("separation.total") == pytest.approx(0.0)
            [edge] = [edge for edge in portfolio.edges if edge.subject == distance.internal_record_id]
            assert edge.edge_type == "--derived_from-->"
            assert edge.target == native.internal_record_id
        # Conflicting values remain independent assertions, never one fused row.
        if oid == SHARED:
            assert {kind: summaries[kind].get("detection_count") for kind in native_types} == {
                f"summary@{origin}:fink": 3,
                # LSST search rows do not map n_det; only query_object does.
                f"summary@{origin}:alerce": 9 if origin == "ztf" else None,
            }
        for record in portfolio.records:
            if record.internal_source is not None:
                assert portfolio.execution(record.internal_source.internal_execution_id).origin == origin
    # Existing run and Portfolio serializers retain the source pairs and found-by.
    assert WorkflowRun.model_validate_json(result.run.model_dump_json()) == result.run
    wire = json.loads(result.to_json())
    assert wire["workflow"] == result.workflow.model_dump(mode="json")
    for original, serialized in zip(result.portfolios, wire["portfolios"]):
        assert {(item["origin"], item["broker"]) for item in serialized["executions"]} == found_by(result, original)
    replay = normalize_workflow_execution(result.staged.execution)
    assert identities(replay.steps[-1].portfolios) == identities(result.portfolios)
    assert {summary_object_identity(p): found_by(replay, p) for p in replay.steps[0].portfolios} == {
        summary_object_identity(p): found_by(result, p) for p in result.result.steps[0].portfolios}


@pytest.mark.parametrize("origins", ["ztf", "lsst"])
def test_lookup_runs_each_named_pair_and_preserves_identifier_and_ast_round_trip(graph, origins):
    source = f"object {SHARED} from {origins} via fink, alerce"
    surface = parse_surface_script(source)
    assert surface.candidates.ids == (SHARED,)
    assert surface.candidates.effective_brokers == ("fink", "alerce")
    assert SurfaceScript.model_validate_json(surface.model_dump_json()) == surface
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == {(origin, SHARED) for origin in origins.split(", ")}
    assert len(executor.calls) == 2 * len(origins.split(", "))
    assert all(len(found_by(result, p)) == 2 for p in result.portfolios)
    assert result.workflow.steps[0].target.ids == [SHARED]
    assert WorkflowIR.model_validate_json(result.workflow.model_dump_json()) == result.workflow


@pytest.mark.parametrize("origins", ["ztf", "lsst, ztf"])
def test_default_confirm_is_the_explicit_broker_list_without_producers(graph, origins):
    source = f"objects from {origins} via fink, alerce\n" + CONE
    implicit = validate_dsl(source + "confirm by 2", graph=graph, continue_from=None)
    explicit = validate_dsl(source + "confirm by 2 via fink, alerce", graph=graph, continue_from=None)
    assert implicit.is_runnable and explicit.is_runnable, (implicit, explicit)
    assert implicit.compilation.workflow == explicit.compilation.workflow
    voices = implicit.compilation.workflow.steps[-1].voices
    assert [(s.origin, s.broker, s.producer) for s in voices] == [
        (origin, broker, None) for origin in origins.split(", ")
        for broker in ("fink", "alerce")]
    result = execute_dsl(source + "confirm by 2", graph=graph, executor=Executor(), continue_from=None)
    assert identities(result.portfolios) == {
        (origin, oid) for origin in origins.split(", ")
        for oid in (SHARED, FINK_ONLY, ALERCE_ONLY)}
    # The default attaches the same unqualified headline proposition as explicit via.
    question = f"object {SHARED} from ztf via fink, alerce\nfetch classification via fink, alerce\n"
    condition = ' where classification.best.taxon = "supernova"'
    implicit_ir = lower_surface(parse_surface_script(question + "confirm by 2" + condition)).workflow
    explicit_ir = lower_surface(parse_surface_script(question + "confirm by 2 via fink, alerce" + condition)).workflow
    assert implicit_ir == explicit_ir
    assert all(ref.producer is None and ref.channel is None
               for ref in iter_semantic_references(implicit_ir.steps[-1].condition))


@pytest.mark.parametrize("source", [
    "objects from ztf via fink\nconfirm by 2",
    "objects from lsst, ztf via fink\nconfirm by 1",
    "objects from ztf\nconfirm by 1",
    "object A from ztf via alerce\nconfirm by 1",
])
def test_default_confirm_requires_multiple_explicit_discovery_brokers(source):
    with pytest.raises(DSLParseError, match="requires via"):
        parse_surface_script(source)


@pytest.mark.parametrize("source", [
    "objects from ztf via fink, FINK",
    "object A from ztf, ztf via fink, alerce",
    "objects from ztf via fink,",
    "objects from ztf via ,fink",
    "objects from ztf via fink, alerce\nconfirm by 3",
    "objects from ztf via fink, alerce\nmatch from lsst via fink, alerce on position inside 1arcsec",
])
def test_duplicate_malformed_and_non_candidate_lists_are_rejected(source):
    with pytest.raises(DSLParseError):
        parse_surface_script(source)


@pytest.mark.parametrize("candidate", [
    "objects from lsst, ztf via fink, alerce\n" + CONE,
    f"object {SHARED} from lsst via fink, alerce",
])
def test_unplannable_pair_is_named_and_never_silently_dropped(graph, candidate):
    operation = "lookup" if candidate.startswith("object ") else "cone_search"
    missing = replace(graph, recipe_capabilities=tuple(
        replace(recipe, calls=tuple(replace(call, params=()) for call in recipe.calls))
        if (recipe.op, recipe.origin, recipe.broker) == (operation, "lsst", "alerce")
        else recipe for recipe in graph.recipe_capabilities))
    result = validate_dsl(candidate, graph=missing, continue_from=None)
    checks = [c for c in result.capabilities.checks if c.subject == "candidates"]
    assert len(checks) == (2 if operation == "lookup" else 4)
    pair, = (c for c in checks if (c.origin, c.broker) == ("lsst", "alerce"))
    executor = Executor()
    if operation == "lookup":
        assert not result.is_runnable and "alerce/lsst" in str(result.lowering_error)
        assert pair.status.value != "supported"
        with pytest.raises(SurfaceLoweringError, match="alerce/lsst"):
            execute_dsl(candidate, graph=missing, executor=executor, continue_from=None)
        assert executor.calls == []
    else:
        assert result.is_runnable and pair.status.value == "not_applicable"
        assert pair.reason.startswith("alerce/lsst: ") and pair.reason.endswith("objects found through fink")
        run = execute_dsl(candidate, graph=missing, executor=executor, continue_from=None)
        assert pair.reason in run.to_dict()["run"]["steps"][0]["warnings"]
        assert {(broker, origin) for broker, origin, _, _ in executor.calls} == {
            ("fink", "lsst"), ("fink", "ztf"), ("alerce", "ztf"),
        }


def test_multi_broker_continuation_uses_saved_pairs_and_leaves_the_prefix_immutable(graph):
    source = f"object {SHARED} from ztf via fink, alerce"
    executor = Executor()
    first = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    snapshot, calls = first.to_dict(), deepcopy(executor.calls)
    second = execute_dsl("filter summary.detection_count >= 1", graph=graph,
                         executor=executor, continue_from=first)
    assert executor.calls == calls
    assert identities(second.portfolios) == {("ztf", SHARED)}
    assert first.to_dict() == snapshot
    saved = WorkflowIR.model_validate_json(first.workflow.model_dump_json())
    extended = compile_surface_fragment(parse_surface_fragment("confirm by 2"), saved, graph=graph).workflow
    assert extended.steps[:len(saved.steps)] == saved.steps
    assert [(s.broker, s.producer) for s in extended.steps[-1].voices] == [
        ("fink", None), ("alerce", None)]
    assert extended.dsl_version == 50
    # Neither record supplies the other's value to a conjunctive scalar witness.
    rejected = execute_dsl("filter summary.detection_count >= 8 and summary.time.first_mjd > 59000",
                           graph=graph, executor=executor, continue_from=first)
    assert rejected.portfolios == () and executor.calls == calls
    assert first.to_dict() == snapshot


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5, 6, 7])
def test_compatible_older_explicit_pairs_migrate_and_keep_their_voices(graph, version):
    from stored_ir_fixtures import v45_snapshot

    first = validate_dsl(f"object {SHARED} from ztf via fink, alerce",
                         graph=graph, continue_from=None).compilation.workflow
    old = WorkflowIR.model_validate(v45_snapshot(first, version))
    assert WorkflowIR.model_validate_json(old.model_dump_json()) == old
    explicit = compile_surface_fragment(parse_surface_fragment("confirm by 2 via fink, alerce"),
                                        old, graph=graph).workflow
    assert explicit.dsl_version == 50 and explicit.steps[:1] == old.steps
    implicit = compile_surface_fragment(parse_surface_fragment("confirm by 2"), old, graph=graph).workflow
    assert implicit == explicit


def test_version_eight_runtime_refuses_version_nine_on_every_loading_path(graph, monkeypatch):
    from alertissimo.orchestration.ir import models

    workflow = validate_dsl("objects from lsst, ztf via fink, alerce\n" + CONE,
                            graph=graph, continue_from=None).compilation.workflow
    raw, encoded = workflow.model_dump(mode="json"), workflow.model_dump_json()
    monkeypatch.setattr(models, "CURRENT_DSL_VERSION", 8)
    adapter = TypeAdapter(list[WorkflowIR])
    for load in (
        lambda: WorkflowIR(**raw),
        lambda: WorkflowIR.model_validate(raw),
        lambda: WorkflowIR.model_validate_json(encoded),
        lambda: WorkflowRun.model_validate({"workflow": raw, "steps": []}),
        lambda: WorkflowRun.model_validate_json(json.dumps({"workflow": raw, "steps": []})),
        lambda: adapter.validate_python([raw]),
        lambda: adapter.validate_json(json.dumps([raw])),
    ):
        with pytest.raises(ValidationError, match="newer than supported"):
            load()


def test_single_origin_surface_constructor_remains_compatible():
    from alertissimo.dsl import LookupCandidateSet

    candidates = LookupCandidateSet(target_kind="object", ids=("A",), origin="ztf", broker="fink")
    assert candidates.origin == "ztf" and candidates.origins == ("ztf",)
    surface = SurfaceScript(candidates=candidates)
    assert surface.candidates.kind == "lookup"
    assert SurfaceScript.model_validate_json(surface.model_dump_json()) == surface
    assert surface.model_dump()["candidates"]["ids"] == ("A",)


@pytest.mark.parametrize("suffix,expected", [
    ("fetch lightcurve", {"fink", "alerce"}),
    ("fetch lightcurve via fink", {"fink"}),
])
def test_retrieval_defaults_do_not_pick_the_first_discovery_broker(graph, suffix, expected):
    result = validate_dsl(f"object {SHARED} from ztf via fink, alerce\n{suffix}",
                          graph=graph, continue_from=None)
    assert result.is_runnable, result
    assert {source.broker for source in result.compilation.workflow.steps[-1].sources} == expected


def test_ir_context_never_invents_cross_pairs_for_an_irregular_explicit_source_list(graph):
    full = validate_dsl("objects from lsst, ztf via fink, alerce\n" + CONE,
                        graph=graph, continue_from=None).compilation.workflow
    first = full.steps[0]
    irregular = WorkflowIR(steps=[first.model_copy(update={"sources": [
        source for source in first.sources
        if (source.origin, source.broker) in {("lsst", "fink"), ("ztf", "alerce")}
    ]})])
    before = irregular.model_dump_json()
    with pytest.raises(SurfaceLoweringError, match="not a complete origin/broker product"):
        compile_surface_fragment(parse_surface_fragment("confirm by 2"), irregular, graph=graph)
    assert irregular.model_dump_json() == before


class EvidenceExecutor(Executor):
    """Independent labels over a union with different discovery finders."""

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = deepcopy(dict(params or {}))
        if broker == "alerce" and endpoint == "query_probabilities":
            label = "AGN" if params["oid"] == FINK_ONLY else "SNIa"
            payload = [{"classifier_name": "lc_classifier", "classifier_version": "fixture",
                        "class_name": label, "ranking": 1, "probability": 0.9}]
        elif broker == "alerce" and endpoint == "query_objects" and "oid" in params:
            positive = params["oid"] != FINK_ONLY
            label = ("SNIa" if positive else "AGN") if params["classifier"] == "lc_classifier" else (
                "SN" if positive else "AGN")
            payload = {"items": [{"oid": params["oid"], "classifier": params["classifier"],
                                  "class": label, "probability": 0.9}], "has_next": False}
        elif broker == "alerce" and endpoint == "query_lightcurve":
            payload = {"detections": [{"oid": params["oid"], "candid": 456,
                                       "mjd": 59001., "fid": 1, "ra": 120., "dec": -6.,
                                       "magpsf": 19., "sigmapsf": 0.1}],
                       "non_detections": []}
        elif broker == "alerce" and endpoint == "query_forced_photometry":
            payload = []
        elif broker == "lasair":
            ids = params["objectIds"].split(",")
            if endpoint == "lightcurves":
                payload = [{"objectId": oid, "candidates": [
                    {"candid": 789, "jd": 2459001.5, "fid": 1, "ra": 120., "dec": -6.,
                     "magpsf": 19., "sigmapsf": 0.1}]} for oid in ids]
            else:
                assert endpoint == "objects"
                payload = [{"objectId": oid, "objectData": {
                    "ramean": 120., "decmean": -6., "ncand": 3}} for oid in ids]
        else:
            result = super().execute(broker, origin, endpoint, params, headers)
            if broker == "alerce" and endpoint == "query_objects" and "classifier" in params:
                assert params["ranking"] == 1
                label = "SNIa" if params["classifier"] == "lc_classifier" else "SN"
                payload = {"items": [{**row, "classifier": params["classifier"],
                                      "class": label, "probability": 0.9}
                                     for row in result.payload["items"]
                                     if params.get("class_name", label) == label], "has_next": False}
                return replace(result, payload=payload)
            if broker == "fink" and origin == "ztf" and endpoint == "objects":
                payload = [{**row, "v:classification": "AGN" if row["i:objectId"] == ALERCE_ONLY
                            else "SN candidate"} for row in result.payload]
                return replace(result, payload=payload)
            return result
        self.calls.append((broker, origin, endpoint, params))
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            internal_execution_id=InternalExecutionId(f"source-list:{next(self.ids)}"),
            broker=broker, origin=origin, endpoint=endpoint, params=params,
        ))


@pytest.mark.parametrize("confirm,expected", [
    ("", {SHARED, FINK_ONLY, ALERCE_ONLY}), ("confirm by 2", {SHARED}),
])
def test_bounded_explicit_taxon_evidence_is_scheduled_per_discovery_pair(graph, confirm, expected):
    condition = 'classification.best.taxon = "supernova"'
    source = ('objects from ztf via fink, alerce\n' + CONE
              + 'fetch classification via fink, alerce\nfilter ' + condition + '\n')
    for broker in ("fink", "alerce"):
        alone = validate_dsl(source.replace("fink, alerce", broker),
                             graph=graph, continue_from=None)
        assert alone.is_runnable, alone
    if confirm:
        source += confirm + " where " + condition
    executor = EvidenceExecutor()
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == {("ztf", oid) for oid in expected}
    assert {(p.broker, p.origin) for p in result.run.steps[0].endpoint_plans} == {
        ("fink", "ztf"), ("alerce", "ztf")}
    classification = [step for step in result.workflow.steps if step.op == "get_classification"]
    assert {source.broker for step in classification for source in step.sources} == {"fink", "alerce"}
    assert all(step.evidence_for is None for step in classification)
    # A source-specific discovery response cannot cover the union population.
    fink = [params for broker, _, endpoint, params in executor.calls
            if broker == "fink" and endpoint == "objects"]
    assert any(set(p["objectId"].split(",")) == {SHARED, FINK_ONLY, ALERCE_ONLY} for p in fink)
    assert {p["oid"] for broker, _, endpoint, p in executor.calls
            if broker == "alerce" and endpoint == "query_probabilities"} == {SHARED, FINK_ONLY, ALERCE_ONLY}
    assert WorkflowIR.model_validate_json(result.workflow.model_dump_json()) == result.workflow
    before, calls = result.to_dict(), deepcopy(executor.calls)
    child = execute_dsl('filter classification.best.taxon = "supernova"', graph=graph,
                        executor=executor, continue_from=result)
    assert identities(child.portfolios) == identities(result.portfolios)
    assert executor.calls == calls and result.to_dict() == before
    for portfolio in result.portfolios:
        oid = summary_object_identity(portfolio)[1]
        assert result.found_by(portfolio) == (
            ("alerce", "fink") if oid == SHARED else ("fink",) if oid == FINK_ONLY else ("alerce",))


def test_initial_collection_across_two_pairs_uses_qualified_products(graph):
    source = ('objects from ztf via fink, alerce\n' + CONE
              + 'fetch lightcurve via fink\nfetch lightcurve via alerce\nfilter count(lightcurve@ztf:fink.points) >= 1 '
                'and count(lightcurve@ztf:alerce.points) >= 1')
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation
    result = execute_dsl(source, graph=graph, executor=EvidenceExecutor(), continue_from=None)
    assert identities(result.portfolios) == {("ztf", oid) for oid in (SHARED, FINK_ONLY, ALERCE_ONLY)}
    assert result.workflow.steps[-1].where is not None
    assert {source.broker for step in result.workflow.steps
            if step.op == "get_lightcurve" for source in step.sources} == {"fink", "alerce"}


def test_unplannable_initial_evidence_pair_keeps_its_own_error(graph):
    missing = replace(graph, recipe_capabilities=tuple(
        replace(recipe, calls=tuple(replace(call, params=()) for call in recipe.calls))
        if (recipe.op, recipe.broker, recipe.origin) == ("cone_search", "fink", "ztf")
        else recipe for recipe in graph.recipe_capabilities))
    question = CONE + 'fetch classification where classification.best.taxon = "supernova"'
    good = validate_dsl("objects from ztf via alerce\n" + question, graph=missing, continue_from=None)
    assert good.is_runnable, good
    failed = validate_dsl("objects from ztf via fink\n" + question, graph=missing, continue_from=None)
    assert not failed.is_runnable and "fink/ztf" in str(failed.lowering_error)
    source = "objects from ztf via fink, alerce\n" + question
    result = execute_dsl(source, graph=missing, executor=EvidenceExecutor(), continue_from=None)
    assert {plan.broker for plan in result.run.steps[0].endpoint_plans} == {"alerce"}
    assert any(warning.startswith("fink/ztf: cone recipe") and warning.endswith("objects found through alerce")
               for warning in result.to_dict()["run"]["steps"][0]["warnings"])
    assert any(plan.broker == "fink" for step in result.run.steps[1:] for plan in step.endpoint_plans)
    assert identities(result.portfolios) == {("ztf", SHARED), ("ztf", ALERCE_ONLY)}


def test_lookup_names_one_survey_but_keeps_all_brokers(graph):
    text = "objects ZTF23aamxeqf from ztf, lsst via fink, alerce"
    with pytest.raises(DSLParseError, match="lookup statements name exactly one survey"):
        parse_surface_script(text)
    assert validate_dsl(text, graph=graph, continue_from=None).parse_error is not None
    valid = validate_dsl(text.replace("ztf, lsst", "ztf"), graph=graph, continue_from=None)
    assert valid.is_runnable, valid
    assert [(plan.origin, plan.broker) for plan in valid.plan.steps[0].endpoint_plans] == [
        ("ztf", "fink"), ("ztf", "alerce")]


def test_found_by_ignores_later_lightcurve_and_confirmation_calls(graph):
    source = ("objects from ztf via fink, alerce\n" + CONE
              + "fetch lightcurve via lasair\nconfirm by 2 via alerce, fink, lasair")
    result = execute_dsl(source, graph=graph, executor=EvidenceExecutor(), continue_from=None)
    assert identities(result.portfolios) == {("ztf", oid) for oid in (SHARED, FINK_ONLY, ALERCE_ONLY)}
    for portfolio in result.portfolios:
        oid = summary_object_identity(portfolio)[1]
        assert {execution.broker for execution in portfolio.executions} == {"alerce", "fink", "lasair"}
        assert result.found_by(portfolio) == (
            ("alerce", "fink") if oid == SHARED else ("fink",) if oid == FINK_ONLY else ("alerce",))
    replay = normalize_workflow_execution(result.staged.execution)
    assert {summary_object_identity(p): replay.found_by(p) for p in replay.steps[-1].portfolios} == {
        summary_object_identity(p): result.found_by(p) for p in result.portfolios}


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_empty_headline_taxon_is_plannable_with_an_unknown_warning(graph, origin):
    validation = validate_dsl(f'object {SHARED} from {origin} via antares\n'
                              'fetch classification where classification.best.taxon = "supernova"',
                              graph=graph, continue_from=None)
    assert validation.is_runnable, validation
    assert any(f"antares/{origin}" in warning and "always unknown" in warning
               for warning in validation.plan.plan_warnings)


def test_continuation_preserves_headline_warning_without_reloading_policy(graph, monkeypatch):
    from alertissimo.data_layer.runtime import classification_headline as policy
    from alertissimo.orchestration.ir import PruneStep
    from alertissimo.orchestration.planner import plan_workflow

    validation = validate_dsl(f'object {SHARED} from ztf via antares\n'
                              'fetch classification where classification.best.taxon = "supernova"',
                              graph=graph, continue_from=None)
    assert validation.is_runnable, validation
    workflow = validation.compilation.workflow
    condition = workflow.steps[-1].condition
    continued = workflow.model_copy(update={"steps": [*workflow.steps, PruneStep(where=condition)]})
    snapshot = validation.plan.model_dump_json()

    def forbidden(*args, **kwargs):
        raise AssertionError("local continuation must not inspect current classifier policy")

    monkeypatch.setattr(policy, "load_policy", forbidden)
    plan = plan_workflow(continued, graph, previous_run=validation.plan)
    assert plan.plan_warnings == validation.plan.plan_warnings
    assert validation.plan.model_dump_json() == snapshot


def test_continuation_warns_for_new_classification_acquisition(graph):
    from alertissimo.orchestration.ir import PruneStep, RetrieveClassificationStep, Source
    from alertissimo.orchestration.planner import plan_workflow

    prior = validate_dsl(f"object {SHARED} from ztf via fink", graph=graph, continue_from=None)
    question = validate_dsl(f'object {SHARED} from ztf via antares\n'
                            'fetch classification where classification.best.taxon = "supernova"',
                            graph=graph, continue_from=None)
    assert prior.is_runnable and question.is_runnable
    continued = prior.compilation.workflow.model_copy(update={"steps": [
        *prior.compilation.workflow.steps,
        RetrieveClassificationStep(sources=[Source(broker="antares", origin="ztf")]),
        PruneStep(where=question.compilation.workflow.steps[-1].condition),
    ]})
    plan = plan_workflow(continued, graph, previous_run=prior.plan)
    assert not prior.plan.plan_warnings
    assert any("headline_unknown: antares/ztf" in warning for warning in plan.plan_warnings)


def test_independently_supported_native_narrowing_survives_multi_pair_round_trip(graph):
    from alertissimo.orchestration.planner import plan_workflow, PlanningError
    from alertissimo.orchestration.ir import PruneStep

    condition = ('classification@lc_classifier:alerce.best.class = "SNIa" '
                 'and classification@fink:fink.best.class = "SN candidate"')
    _, _, saved_compilation = legacy_classification_program(graph, "fink, alerce", condition, cone="")
    original = plan_workflow(saved_compilation.workflow, graph)
    saved = WorkflowIR.model_validate_json(saved_compilation.workflow.model_dump_json())
    replay = plan_workflow(saved, graph)
    assert replay.steps[0].endpoint_plans == original.steps[0].endpoint_plans
    assert {plan.broker for plan in replay.steps[0].endpoint_plans} == {"fink", "alerce"}
    assert all(plan.predicate_realization.params for plan in replay.steps[0].endpoint_plans)
    # An unrelated later Filter must never waive the stored Search condition.
    unrelated = lower_surface(parse_surface_script(
        f"object {SHARED} from ztf via fink\nfilter summary.detection_count >= 1"
    )).workflow.steps[-1].condition
    steps = [PruneStep(where=unrelated) if isinstance(step, PruneStep) else step for step in saved.steps]
    with pytest.raises(PlanningError):
        plan_workflow(WorkflowIR(steps=steps), graph)


def test_explicit_taxon_retrieval_is_proved_for_each_origin_and_broker(graph):
    for origins in ("ztf", "lsst", "lsst, ztf"):
        validation = validate_dsl(
            f"objects from {origins} via fink, alerce\n" + CONE
            + 'fetch classification via fink, alerce\nfilter classification.best.taxon = "supernova"',
            graph=graph, continue_from=None,
        )
        assert validation.is_runnable, validation
        classification = [step for step in validation.compilation.workflow.steps if step.op == "get_classification"]
        assert {(source.origin, source.broker) for step in classification for source in step.sources} == {
            (origin, broker) for origin in origins.split(", ") for broker in ("fink", "alerce")
        }


def legacy_classification_program(graph, brokers, condition, *, confirm=False, cone=CONE, version=44):
    """Build a saved pre-v45 workflow to exercise its receipt contract."""
    from alertissimo.dsl.lowering import _initial_evidence_candidate
    from alertissimo.orchestration.ir import ConfirmStep, PruneStep, RetrieveClassificationStep
    from stored_ir_fixtures import v45_snapshot

    source = (f"objects from ztf via {brokers}\n" + cone
              + f"fetch classification via {brokers}\nfilter {condition}")
    if confirm:
        source += f"\nconfirm by 2 where {condition}"
    surface = parse_surface_script(source)
    compiled = lower_surface(surface, graph=graph)
    steps = list(compiled.workflow.steps)
    owner = next(i for i, step in enumerate(steps) if isinstance(step, RetrieveClassificationStep)
                 and step.where is not None)
    predicate = steps[owner].condition
    steps[owner] = steps[owner].model_copy(update={"where": None})
    index = owner + 1
    steps.insert(index, PruneStep(where=predicate))
    steps[0] = _initial_evidence_candidate(steps[0], predicate, graph)
    for i, step in enumerate(steps[1:index], 1):
        if isinstance(step, RetrieveClassificationStep):
            steps[i] = step.model_copy(update={"evidence_for": index})
    if confirm:
        assert isinstance(steps[-1], ConfirmStep)
        steps[-1] = steps[-1].model_copy(update={"where": predicate})
    workflow = WorkflowIR.model_validate(v45_snapshot(WorkflowIR(steps=steps), version))
    return source, surface, compiled.model_copy(update={"workflow": workflow})


def execute_saved_workflow(source, surface, compiled, graph, executor):
    from alertissimo.api import DSLExecutionResult
    from alertissimo.data_layer.execution import EndpointRegistry
    from alertissimo.orchestration.local_semantics import finalize_local_semantics
    from alertissimo.orchestration.pipeline import execute_staged_workflow_run
    from alertissimo.orchestration.planner import plan_workflow

    registry = EndpointRegistry()
    plan = plan_workflow(compiled.workflow, graph, policy=getattr(executor, "policy", None))
    staged = execute_staged_workflow_run(plan, registry, executor, graph=graph)
    return DSLExecutionResult(source=source, surface=surface, compilation=compiled,
                              staged=staged, result=finalize_local_semantics(staged.normalized))


def _exact_alerce_classes(graph):
    def exact(binding):
        return replace(binding, exact=True) if (binding.broker, binding.origin) == ("alerce", "ztf") else binding
    return replace(graph,
        request_constraint_capabilities=tuple(exact(item) for item in graph.request_constraint_capabilities),
        recipe_capabilities=tuple(replace(recipe, calls=tuple(
            replace(call, predicate_bindings=tuple(exact(item) for item in call.predicate_bindings))
            for call in recipe.calls)) for recipe in graph.recipe_capabilities))


@pytest.mark.parametrize("case", ["exact", "superset", "budget"])
def test_discovery_evidence_topups_and_receipt_only_replay(graph, case, monkeypatch):
    from pathlib import Path
    from alertissimo.data_layer.execution.policy import ExecutionPolicy
    from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth
    from alertissimo.orchestration.ir import ComparisonPredicate, PredicateLiteral, SemanticReference
    from alertissimo.orchestration.confirmation.confirm import discovery_evidence
    from alertissimo.data_layer.execution import EndpointRegistry

    effective = _exact_alerce_classes(graph) if case == "exact" else graph
    brokers = "alerce, fink" if case == "budget" else "fink, alerce"
    program = legacy_classification_program(effective, brokers, 'classification.best.taxon = "supernova"', confirm=True)
    executor = EvidenceExecutor()
    if case == "budget":
        executor.policy = ExecutionPolicy(2, 3, Path("topup-budget"), 1, 9, 9)
    result = execute_saved_workflow(*program, effective, executor)
    assert result.workflow.dsl_version == 50
    refs = [plan for step in result.run.steps for plan in step.endpoint_plans if plan.discovery_evidence_from]
    assert refs
    assert all(plan.candidate_input_from is not None and plan.execution_reuse_from is None for plan in refs)
    # ALeRCE returns SHARED and ALERCE_ONLY. Only FINK_ONLY is its top-up target;
    # hit verification is retained because stamp-only discovery is a superset.
    alerce_targets = [params["oid"] for broker, _, endpoint, params in executor.calls
                      if broker == "alerce" and endpoint == "query_probabilities"]
    assert set(alerce_targets) == ({SHARED, ALERCE_ONLY} if case == "exact" else {SHARED, FINK_ONLY, ALERCE_ONLY})
    assert len(alerce_targets) == len(set(alerce_targets))
    confirm_index = len(result.run.steps) - 1
    assert result.staged.execution.steps[confirm_index].executions == ()
    assert identities(result.portfolios) == (set() if case == "budget" else {("ztf", SHARED)})
    views = {step.step_index: step for step in result.staged.normalized.steps}
    registry = EndpointRegistry()
    plan = next(plan for plan in result.run.steps[1].endpoint_plans if plan.broker == brokers.split(", ")[0])
    # Exact absence is a settled decision; the same miss is not settled by a superset.
    if case != "budget":
        index = next(index for index, step in enumerate(result.workflow.steps)
                     if step.op == "get_classification" and step.sources[0].broker == "alerce")
        plan = result.run.steps[index].endpoint_plans[0]
        settled, _ = discovery_evidence(result.run, index, plan, views, result.staged.execution.steps, registry)
        assert (("ztf", FINK_ONLY) in settled) == (case == "exact")
    else:
        assert len(executor.calls) - len(result.staged.execution.steps[0].executions) <= 9
        assert any(warning.startswith("evidence_topup_budget:") for step in result.run.steps for warning in step.warnings)
        before_confirm = views[confirm_index - 1]
        portfolio = next(p for p in before_confirm.portfolios if summary_object_identity(p) == ("ztf", SHARED))
        condition = ComparisonPredicate(operator="=", left=SemanticReference(
            semantic_type="classification", producer="headline", channel="fink", field_path="best.taxon"),
            right=result.workflow.steps[confirm_index].condition.right)
        assert evaluate_portfolio_predicate_truth(portfolio, condition) is None
    saved, calls = result.to_dict(), deepcopy(executor.calls)
    def forbidden(*args, **kwargs):
        raise AssertionError("replay must never call a provider")
    monkeypatch.setattr(executor, "execute", forbidden)
    replay = normalize_workflow_execution(result.staged.execution, graph=effective)
    assert identities(replay.steps[-1].portfolios) == identities(result.portfolios)
    child = execute_dsl("filter exists summary.identity.object_id", graph=effective,
                        executor=executor, continue_from=result)
    assert identities(child.portfolios) == identities(result.portfolios)
    assert executor.calls == calls and result.to_dict() == saved
    assert WorkflowRun.model_validate_json(result.run.model_dump_json()) == result.run


def test_version_eight_run_loads_and_continues_without_new_plan_fields(graph, monkeypatch):
    from alertissimo.orchestration.planner import planner
    from stored_ir_fixtures import v45_snapshot

    program = legacy_classification_program(graph, "fink, alerce", 'classification.best.taxon = "supernova"',
                                            confirm=True, version=8)
    executor = EvidenceExecutor()
    with monkeypatch.context() as historical:
        historical.setattr(planner, "_mark_discovery_evidence", lambda workflow, steps, *a, **kw: steps)
        parent = execute_saved_workflow(*program, graph, executor)
    plan = parent.run
    assert all(not item.discovery_evidence_from for step in plan.steps for item in step.endpoint_plans)
    assert "discovery_evidence_from" not in plan.model_dump_json()
    raw = plan.model_dump(mode="json")
    raw["workflow"] = v45_snapshot(parent.workflow, 8)
    assert WorkflowRun.model_validate(raw) == plan
    snapshot, calls = parent.to_dict(), deepcopy(executor.calls)
    child = execute_dsl("filter exists summary.identity.object_id", graph=graph, executor=executor, continue_from=parent)
    assert child.workflow.dsl_version == 50
    assert identities(child.portfolios) == identities(parent.portfolios) == {("ztf", SHARED)}
    assert executor.calls == calls and parent.to_dict() == snapshot


def test_discovery_evidence_reference_model_validation(graph, monkeypatch):
    from alertissimo.orchestration.runtime import EndpointPlanRef
    from alertissimo.orchestration.planner import plan_workflow
    _, _, compilation = legacy_classification_program(graph, "fink, alerce", 'classification.best.taxon = "supernova"',
                                                       confirm=True)
    raw = plan_workflow(compilation.workflow, graph).model_dump()
    owner_index, plan_index = next((index, position) for index, step in enumerate(raw["steps"])
                                 for position, plan in enumerate(step["endpoint_plans"]) if plan.get("discovery_evidence_from"))
    assert WorkflowRun.model_validate(raw)
    for reference in ({"step_index": owner_index, "plan_index": 0},
                      {"step_index": 0, "plan_index": 1000}):
        changed = deepcopy(raw)
        changed["steps"][owner_index]["endpoint_plans"][plan_index]["discovery_evidence_from"] = [reference]
        with pytest.raises(ValidationError, match="discovery evidence"):
            WorkflowRun.model_validate(changed)
    changed = deepcopy(raw)
    item = changed["steps"][owner_index]["endpoint_plans"][plan_index]
    item["execution_reuse_from"] = item["discovery_evidence_from"][0]
    item["candidate_input_from"] = None
    with pytest.raises(ValidationError, match="discovery evidence cannot combine"):
        WorkflowRun.model_validate(changed)
    # Discovery references are same-pair even when the bare object ID is shared.
    changed = deepcopy(raw)
    changed["steps"][0]["endpoint_plans"][0]["origin"] = "lsst"
    with pytest.raises(ValidationError, match="same survey"):
        WorkflowRun.model_validate(changed)
    changed = deepcopy(raw)
    changed["steps"][-1]["endpoint_plans"][0]["discovery_evidence_from"] = [
        {"step_index": owner_index, "plan_index": plan_index}]
    with pytest.raises(ValidationError, match="discovery Search"):
        WorkflowRun.model_validate(changed)
    from alertissimo.orchestration.ir import models
    monkeypatch.setattr(models, "CURRENT_DSL_VERSION", 8)
    with pytest.raises(ValidationError, match="newer than supported version 8"):
        WorkflowRun.model_validate(raw)


def test_cross_survey_latest_is_global_on_declared_routes_and_names_missing_pair(graph):
    from alertissimo.data_layer.runtime.recipes import LatestSelectionCapability
    binding = graph.latest_selection_for("alerce", "ztf", "query_objects")
    # This isolated fixture uses UTC numbers for both surveys and claims
    # complete ranking only. Replace the production TAI/newest-first claim;
    # one unclaimed stream disables walking for these synthetic rows.
    lsst = replace(binding, origin="lsst", order=None)
    declared = replace(graph,
        latest_selection_capabilities=tuple(item for item in graph.latest_selection_capabilities
            if (item.broker, item.origin, item.endpoint) != ("alerce", "lsst", "query_objects")) + (lsst,),
        recipe_capabilities=tuple(replace(recipe, calls=(replace(recipe.calls[0], latest_selection=lsst),))
            if (recipe.broker, recipe.origin, recipe.op) == ("alerce", "lsst", "cone_search") and recipe.time_selection is None
            else recipe for recipe in graph.recipe_capabilities))
    class RankedExecutor(Executor):
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            execution = super().execute(broker, origin, endpoint, params, headers)
            if broker != "alerce":
                return execution
            rows = execution.payload["items"] if origin == "ztf" else execution.payload
            rows[:] = [dict(rows[0], oid=str(index), lastmjd=59000. + index * 2 + (origin == "lsst"))
                       for index in range(8)]
            return execution
    source = 'objects from ztf, lsst via alerce\n' + CONE + 'latest 10\nconfirm by 1 via fink'
    validation = validate_dsl(source, graph=declared, continue_from=None)
    assert validation.is_runnable, validation
    result = execute_dsl(source, graph=declared, executor=RankedExecutor(), continue_from=None)
    assert [summary_object_identity(p) for p in result.portfolios] == [
        (origin, str(index)) for index in range(7, 2, -1) for origin in ("lsst", "ztf")]
    assert len(result.portfolios) == 10
    assert result.run.steps[0].latest_walk is None
    missing = replace(graph, latest_selection_capabilities=tuple(item for item in graph.latest_selection_capabilities
        if (item.broker, item.origin) != ("alerce", "lsst")),
        recipe_capabilities=tuple(replace(recipe, calls=tuple(replace(call, latest_selection=None) for call in recipe.calls))
            if (recipe.broker, recipe.origin) == ("alerce", "lsst") else recipe for recipe in graph.recipe_capabilities))
    rejected = validate_dsl(source, graph=missing, continue_from=None)
    assert not rejected.is_runnable and "alerce/lsst" in str(rejected.lowering_error)


def test_exact_absence_needs_exhaustion_and_native_time_proof(graph):
    from datetime import timedelta
    from alertissimo.data_layer.execution import EndpointRegistry
    from alertissimo.orchestration.confirmation.confirm import discovery_evidence
    from alertissimo.orchestration.ir import Bound, Instant, Subject, TemporalRelation
    from alertissimo.orchestration.ir.predicates import and_predicates, measurement_interval
    from alertissimo.orchestration.runtime import StepRunState
    effective = _exact_alerce_classes(graph)
    program = legacy_classification_program(effective, "fink, alerce", 'classification.best.taxon = "supernova"')
    result = execute_saved_workflow(*program, effective, EvidenceExecutor())
    index = next(index for index, step in enumerate(result.workflow.steps)
                 if step.op == "get_classification" and step.sources[0].broker == "alerce")
    plan = result.run.steps[index].endpoint_plans[0]
    views = {step.step_index: step for step in result.staged.normalized.steps}
    registry = EndpointRegistry()
    for failure in ("unfinished", "explicit_page", "unproven_time"):
        steps = list(result.run.steps)
        workflow = result.workflow
        if failure == "unfinished":
            steps[0] = steps[0].model_copy(update={"state": StepRunState.FAILED})
        elif failure == "explicit_page":
            steps[0] = steps[0].model_copy(update={"endpoint_plans": tuple(
                item.model_copy(update={"request_params": {**item.request_params, "page": 1}})
                for item in steps[0].endpoint_plans)})
        else:
            now = Instant(kind="now")
            interval = measurement_interval(TemporalRelation(
                subject=Subject(grain="measurement"), start=Bound(anchor=now, offset=-timedelta(days=7)),
                end=Bound(anchor=now),
            ))
            workflow = workflow.model_copy(update={"steps": [
                workflow.steps[0].model_copy(update={"where": and_predicates((workflow.steps[0].where, interval))}),
                *workflow.steps[1:]]})
        changed = result.run.model_copy(update={"steps": tuple(steps), "workflow": workflow})
        settled, _ = discovery_evidence(changed, index, plan, views, result.staged.execution.steps, registry)
        assert ("ztf", FINK_ONLY) not in settled


@pytest.mark.parametrize("brokers,question,shortcut", [
    ("fink, alerce", 'classification.best.taxon = "supernova"', True),
    ("alerce", 'classification.best.taxon = "supernova"', False),
    ("fink, alerce", 'classification.best.class = "SNIa"', False),
    ("fink, alerce", 'classification.best.taxon != "supernova"', False),
    ("fink, alerce", 'classification.best.taxon = "supernova" and summary.detection_count >= 0', False),
])
def test_discovery_absence_shortcut_is_scoped_to_multi_broker_headline_equality(graph, brokers, question, shortcut):
    from alertissimo.orchestration.planner import plan_workflow
    _, _, compilation = legacy_classification_program(graph, brokers, question)
    run = plan_workflow(compilation.workflow, graph)
    references = [plan.discovery_evidence_from for owner in run.steps for plan in owner.endpoint_plans
                  if plan.discovery_evidence_from]
    assert bool(references) is shortcut
