"""Product calls require explicit identity and compatible normalization evidence."""

from io import BytesIO
import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import unquote
from urllib.request import Request

import numpy as np
import pytest
import yaml

from alertissimo.api import execute_dsl
from alertissimo.data_layer.execution import EndpointRegistry, ExecutionResult, RegistryEndpointExecutor, TransportResult
from alertissimo.data_layer.execution import antares, transports
from alertissimo.data_layer.execution.transports import RestTransport
from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import CapabilityGraphError, build_capability_graph
from alertissimo.data_layer.runtime.record_builder import build_portfolios_from_execution
from alertissimo.orchestration.binding import bind_endpoint_calls
from stored_ir_fixtures import identity_prune
from alertissimo.orchestration.ir import (
    RetrieveCutoutStep, RetrieveDataProductStep, RetrievePopulationStep, Source, TargetSelector, WorkflowIR,
)
from alertissimo.orchestration.planner import PlanningDeferredError, UnsupportedStepError, plan_step, plan_workflow
from alertissimo.orchestration.normalization import normalize_workflow_execution
from alertissimo.orchestration.runtime import CandidateInputRef, WorkflowExecutionError, WorkflowRun
from alertissimo.orchestration.validation import validate_step_capabilities


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def product(step_type=RetrieveCutoutStep, broker="fink", origin="ztf", kind="object", ids=("1", "2"), **inputs):
    return step_type(
        target=TargetSelector(ids=list(ids), kind=kind) if ids is not None else None,
        sources=[Source(broker=broker, origin=origin)], **inputs,
    )


def local_provider(tmp_path, broker="fink", origin="ztf"):
    root = tmp_path / "providers"
    destination = root / broker / origin
    shutil.copytree(PROVIDERS_ROOT / broker / origin, destination)
    return root, destination


def edit_yaml(path, update):
    doc = yaml.safe_load(path.read_text())
    update(doc)
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


@pytest.mark.parametrize("step_type", [RetrieveCutoutStep, RetrieveDataProductStep])
def test_fink_lsst_explicit_alert_product_still_requires_ownership_evidence(graph, step_type):
    step = product(step_type, "fink", "lsst", "alert")
    result = validate_step_capabilities(step, graph)
    assert result.status == "deferred"
    assert result.candidates == ()
    with pytest.raises(PlanningDeferredError, match="identity ownership lacks normalization evidence"):
        plan_step(step, graph)


@pytest.mark.parametrize("step_type", [RetrieveCutoutStep, RetrieveDataProductStep])
def test_lsst_object_and_implicit_candidate_ids_use_the_object_recipe(graph, step_type):
    for ids in (("1",), None):
        plan, = plan_step(product(step_type, origin="lsst", ids=ids), graph)
        assert plan.endpoint == "cutouts_array"
    with pytest.raises(PlanningDeferredError, match="namespace is unspecified"):
        plan_step(product(step_type, origin="lsst", kind=None), graph)


@pytest.mark.parametrize("step_type", [RetrieveCutoutStep, RetrieveDataProductStep])
def test_object_product_recipes_do_not_accept_alert_ids(graph, step_type):
    with pytest.raises(UnsupportedStepError, match="target kind 'alert'"):
        plan_step(product(step_type, kind="alert"), graph)


def test_output_format_controls_are_compiled_from_existing_physical_roles(graph):
    for origin in ("ztf", "lsst"):
        kind = "object" if origin == "ztf" else "alert"
        recipe, = (r for r in graph.query_recipes(broker="fink", origin=origin, op="get_cutout") if r.target_kind == kind)
        call, = recipe.calls
        endpoint, = (item for item in graph.endpoints_for("fink", origin)
                     if item.endpoint == call.endpoint)
        assert endpoint.output_format_params == (() if origin == "ztf" else ("output-format",))
        assert endpoint.binding_roles == ("target_id",)
        if origin == "ztf":
            assert endpoint.endpoint == "cutouts_array" and endpoint.output_type == "object"
            assert EndpointRegistry().resolve("fink", "ztf", endpoint.endpoint).fixed_params == {
                "kind": "All", "output-format": "array",
            }
    assert all(
        call.endpoint != "get_avro"
        for recipe in graph.query_recipes(broker="alerce", origin="lsst", op="get_data_product")
        for call in recipe.calls
    )  # The physically disabled LSST AVRO path is not authored.


@pytest.mark.parametrize("op", ["get_cutout", "get_data_product"])
@pytest.mark.parametrize("kind", [None, "unknown", 1])
def test_product_recipe_namespaces_are_validated_against_the_ir(tmp_path, op, kind):
    root, destination = local_provider(tmp_path)
    def invalid(doc):
        doc["recipes"][op][0]["target_kind"] = kind
    edit_yaml(destination / "capabilities.yaml", invalid)
    with pytest.raises(CapabilityGraphError, match="target_kind must be"):
        build_capability_graph(root)


@pytest.mark.parametrize("op", ["get_cutout", "get_data_product"])
@pytest.mark.parametrize("kind", ["source", "detection"])
def test_product_recipe_namespaces_preserve_the_existing_ir_kinds(tmp_path, op, kind):
    root, destination = local_provider(tmp_path)
    def valid(doc):
        doc["recipes"][op][0]["target_kind"] = kind
    edit_yaml(destination / "capabilities.yaml", valid)
    recipe, = build_capability_graph(root).query_recipes(broker="fink", origin="ztf", op=op)
    assert recipe.target_kind == kind


def json_product_provider(tmp_path):
    """Synthetic JSON contract, without image response-mode controls."""
    root, destination = local_provider(tmp_path)
    def json_endpoint(doc):
        endpoint = doc["endpoints"]["cutouts"]
        endpoint["output"] = {"type": "object", "item": "product"}
        endpoint["params"].pop("kind")
        endpoint["params"].pop("output-format")
        endpoint["operation_types"] = []
    edit_yaml(destination / "endpoints.yaml", json_endpoint)
    def json_calls(doc):
        for op in ("get_cutout", "get_data_product"):
            call = doc["recipes"][op][0]["calls"][0]
            call["endpoint"] = "cutouts"
            params = call["params"]
            params.pop("kind", None)
            params.pop("output-format", None)
    edit_yaml(destination / "capabilities.yaml", json_calls)
    def json_fields(doc):
        doc["transforms"].pop("data_product@ztf:fink.payload", None)
        doc["mappings"]["data_product@ztf:fink.payload"] = ["cutouts#content"]
        doc["mappings"]["data_product@ztf:fink.type"] = ["cutouts#type"]
    edit_yaml(destination / "mappings.yaml", json_fields)
    return root, destination


@pytest.mark.parametrize("step_type", [RetrieveCutoutStep, RetrieveDataProductStep])
def test_verified_json_product_uses_existing_fanout_and_normalization(tmp_path, step_type):
    root, _ = json_product_provider(tmp_path)
    step = product(step_type)
    plan, = plan_step(step, build_capability_graph(root))
    assert plan.parameter_sources == {"objectId": ("target", "ids")}
    calls = bind_endpoint_calls(step, plan, EndpointRegistry(root))
    assert [call.params for call in calls] == [{"objectId": "1"}, {"objectId": "2"}]
    for index, call in enumerate(calls):
        execution = ExecutionResult(
            payload={"content": f"content-{index}", "type": "cutout"},
            execution_provenance=InternalExecutionProvenance(
                InternalExecutionId(f"execution:product:{index}"), "fink", "ztf", "cutouts", params=call.params,
            ),
        )
        portfolio, = build_portfolios_from_execution(execution, providers_root=root, validate_semantic_model=True)
        record, = (record for record in portfolio.records if record.semantic_type.startswith("data_product@"))
        assert record.semantic_type == "data_product@ztf:fink"
        assert record.fields["payload"] == f"content-{index}"
        assert record.fields["type"] == "cutout"


def test_declared_json_type_does_not_override_unverified_response_modes(tmp_path):
    root, destination = local_provider(tmp_path)
    def json_type(doc):
        doc["endpoints"]["cutouts"]["output"]["type"] = "object"
    edit_yaml(destination / "endpoints.yaml", json_type)
    def legacy_mode(doc):
        call = doc["recipes"]["get_cutout"][0]["calls"][0]
        call["endpoint"] = "cutouts"
        call["params"].update({"kind": {"value": "All"}, "output-format": {"value": "array"}})
    edit_yaml(destination / "capabilities.yaml", legacy_mode)
    with pytest.raises(PlanningDeferredError, match="response shape/mode"):
        plan_step(product(), build_capability_graph(root))


@pytest.mark.parametrize("step_type,inputs", [
    (RetrieveCutoutStep, {"format": "FITS"}), (RetrieveCutoutStep, {"size": 3.0}),
    (RetrieveDataProductStep, {"product_type": "cutout"}),
])
def test_unverified_product_selectors_are_not_silently_ignored(tmp_path, step_type, inputs):
    root, _ = json_product_provider(tmp_path)
    with pytest.raises(PlanningDeferredError, match="product inputs lack verified"):
        plan_step(product(step_type, **inputs), build_capability_graph(root))


def test_recipe_target_assignment_preserves_cutout_candidate_flow(tmp_path):
    root, _ = json_product_provider(tmp_path)
    get = product(ids=None)
    workflow = WorkflowIR(steps=[
        RetrievePopulationStep(target=TargetSelector(ids=["1", "2"], kind="object"), sources=get.sources),
        identity_prune(), get,
    ])
    run = plan_workflow(workflow, build_capability_graph(root))
    assert WorkflowRun.model_validate_json(run.model_dump_json()) == run
    plan, = run.steps[2].endpoint_plans
    assert plan.candidate_input_from == CandidateInputRef(step_index=1)
    assert plan.execution_reuse_from is None
    calls = bind_endpoint_calls(get, plan, EndpointRegistry(root), runtime_values={"target_id": ["2"]})
    assert calls[0].params == {"objectId": "2"}


def _image_product(result, origin, broker):
    record, = (r for p in result.portfolios for r in p.records if r.semantic_type == f"data_product@{origin}:{broker}")
    return record


@pytest.mark.parametrize("origin,oid,source_field", [
    ("ztf", "ZTF20aaaaaaa", "candid"), ("lsst", 170587117485817955, "measurement_id"),
])
@pytest.mark.parametrize("archive_missing", [False, True])
def test_alerce_object_product_explicitly_requests_the_newest_detection(graph, monkeypatch, origin, oid, source_field,
                                                                      archive_missing):
    calls = []
    rows = [
        {source_field: "303", "mjd": 61231.1, "oid": oid},
        {source_field: "304", "mjd": 61231.1, "oid": oid},
        {source_field: "309", "mjd": 61230.2, "oid": oid},
    ]

    class Client:
        session = SimpleNamespace(close=lambda: None)

        def query_object(self, oid, **kwargs):
            return {"oid": oid}

        def query_detections(self, oid, **kwargs):
            calls.append(("query_detections", str(oid), kwargs))
            return rows

        def get_stamps(self, oid, **kwargs):
            calls.append(("get_stamps", str(oid), kwargs))
            return None if archive_missing else [np.array([[9.0, np.nan]]), np.array([[2.0]]), np.array([[-3.0]])]

    monkeypatch.setitem(sys.modules, "alerce.core", SimpleNamespace(Alerce=Client))
    program = f"object {oid} from {origin} via alerce\nfetch data_product"
    if archive_missing:
        with pytest.raises(WorkflowExecutionError, match="source 304 has no complete archive stamp triplet"):
            execute_dsl(program, graph=graph, continue_from=None)
    else:
        result = execute_dsl(program, graph=graph, continue_from=None)
        record = _image_product(result, origin, "alerce")
        expected = {"science": [[9.0, None]], "template": [[2.0]], "difference": [[-3.0]]}
        assert record.get("payload") == expected
        assert str(record.get("identity.object_id")) == str(oid)
        assert str(record.get("identity.source_id")) == "304"
        assert record.get("time.mjd") == 61231.1
        receipt, = result.staged.execution.steps[1].executions
        assert receipt.payload["detections"] == rows
        replay = normalize_workflow_execution(result.staged.execution, graph=graph)
        assert _image_product(replay.steps[-1], origin, "alerce").get("payload") == expected
    assert calls == [
        ("query_detections", str(oid), {"format": "json", "survey": origin}),
        ("get_stamps", str(oid), {"measurement_id": 304, "format": "numpy", "survey": origin}),
    ]


@pytest.mark.parametrize("foreign", [False, True])
def test_fink_rubin_object_product_binds_latest_diasource_and_keeps_native_receipts(graph, monkeypatch, foreign):
    oid = 170587117485817955
    latest = oid + 500000
    rows = [{"r:diaObjectId": oid, "r:diaSourceId": latest, "r:midpointMjdTai": 61223.1},
            {"r:diaObjectId": oid + int(foreign), "r:diaSourceId": oid, "r:midpointMjdTai": 61217.4}]
    stamps = {"b:cutoutScience": [[10.]], "b:cutoutTemplate": [[12.]], "b:cutoutDifference": [[-2.]]}
    calls = []

    def execute(_, spec, params, headers=None):
        calls.append((spec.endpoint, dict(params)))
        payload = {"objects": [{"r:diaObjectId": oid}], "sources": rows, "cutouts": stamps}[spec.endpoint]
        return TransportResult(payload)

    monkeypatch.setattr(RestTransport, "execute", execute)
    source = f"object {oid} from lsst via fink\nfetch data_product"
    if foreign:
        with pytest.raises(WorkflowExecutionError, match="cutout source history contains a different object"):
            execute_dsl(source, graph=graph, continue_from=None)
        assert [name for name, _ in calls] == ["objects", "sources"]
        return
    result = execute_dsl(source, graph=graph, executor=RegistryEndpointExecutor(), continue_from=None)
    assert [name for name, _ in calls] == ["objects", "sources", "cutouts"]
    assert calls[-1][1] == {"diaSourceId": str(latest), "kind": "All", "output-format": "array"}
    receipt, = result.staged.execution.steps[1].executions
    assert receipt.payload["sources"] == rows
    assert {key: receipt.payload[key] for key in stamps} == stamps
    product_record = _image_product(result, "lsst", "fink")
    assert product_record.get("identity.source_id") == latest
    assert product_record.get("payload") == {"science": [[10.]], "template": [[12.]], "difference": [[-2.]]}


def _image_products(portfolios, origin, broker):
    return {record.get("role"): record for portfolio in portfolios for record in portfolio.records
            if record.semantic_type == f"data_product@{origin}:{broker}"}


@pytest.mark.parametrize("origin,capture,source_id", [
    ("ztf", "capture_20260813T110413Z", 1440461051415015012),
    ("lsst", "capture_20260813T140948Z", 170666304482574503),
])
@pytest.mark.parametrize("all_dead", [False, True])
def test_lasair_verifies_only_the_latest_sources_links_and_keeps_role_failures(
    graph, monkeypatch, origin, capture, source_id, all_dead,
):
    file = Path(__file__).parent / "fixtures/lasair" / origin / capture / "object_default.json"
    raw = json.loads(file.read_text())
    oid = raw["objectId" if origin == "ztf" else "diaObjectId"]
    if origin == "lsst":
        # The link rows and measurement rows can arrive in different orders.
        raw["lasairData"]["imageUrls"].reverse()
    history = raw["candidates" if origin == "ztf" else "diaSourcesList"]
    history.reverse()
    monkeypatch.setenv(f"LASAIR_{origin.upper()}_TOKEN", "fixture_token")

    def api(_, spec, params, headers=None):
        assert spec.endpoint in {"object", "objects"}
        assert headers == {"Authorization": "Token fixture_token"}
        return TransportResult(raw if spec.endpoint == "object" else [raw])

    seen = []

    def image(request, timeout):
        seen.append(request.full_url)
        assert str(source_id) in request.full_url
        assert request.get_header("Authorization") is None
        assert request.get_header("Range") == "bytes=0-511"
        if "Template" in request.full_url:
            raise HTTPError(request.full_url, 410, "Expired", None, BytesIO())
        header = b"SIMPLE  =                    T".ljust(80)
        content = b"" if all_dead or "Difference" in request.full_url else header
        response = BytesIO(content)
        response.status = 206 if content else 200
        response.geturl = lambda: request.full_url
        return response

    monkeypatch.setattr(RestTransport, "execute", api)
    monkeypatch.setattr(transports, "build_opener", lambda *_: SimpleNamespace(open=image))
    program = f"object {oid} from {origin} via lasair\nfetch data_product"
    if all_dead:
        with pytest.raises(WorkflowExecutionError, match="science=empty_response, template=HTTP 410"):
            execute_dsl(program, graph=graph, continue_from=None)
    else:
        result = execute_dsl(program, graph=graph, continue_from=None)
        products = _image_products(result.portfolios, origin, "lasair")
        assert set(products) == {"science"}
        record = products["science"]
        assert record.get("identity.source_id") == source_id
        assert str(record.get("identity.object_id")) == str(oid)
        assert record.get("mime_type") == "application/fits"
        assert record.get("uri") == seen[0]
        receipt, = result.staged.execution.steps[-1].executions
        assert receipt.payload["object_response"] is raw
        assert receipt.payload["link_checks"]["template"]["http_status"] == 410
        assert receipt.payload["link_checks"]["difference"]["status"] == "empty_response"
        replay = normalize_workflow_execution(result.staged.execution, graph=graph)
        assert _image_products(replay.steps[-1].portfolios, origin, "lasair")["science"].get("uri") == seen[0]
    assert len(seen) == 3


@pytest.mark.parametrize("origin,oid", [("ztf", "ZTF20aaaaaaa"), ("lsst", "170587117485817955")])
def test_antares_thumbnails_have_latest_local_alert_ownership(graph, monkeypatch, origin, oid):
    ztf = origin == "ztf"
    prefix = "ztf_candidate:" if ztf else "lsst:"

    def alert(survey, owner, source_id, mjd):
        if survey == "ztf":
            return SimpleNamespace(alert_id=f"ztf_candidate:{source_id}", mjd=mjd,
                                   properties={"ztf_object_id": owner, "ztf_candid": source_id})
        return SimpleNamespace(alert_id=f"lsst:{source_id}", mjd=mjd, properties={
            "lsst_diaSource_diaObjectId": owner, "lsst_diaSource_diaSourceId": source_id,
            "lsst_diaSource_midpointMjdTai": mjd,
        })

    locus = SimpleNamespace(
        locus_id="ANTfixture", ra=10., dec=2., catalog_objects={}, tags=[], catalogs=[],
        properties={"ztf_object_id": oid if ztf else "ZTF20foreign",
                    "survey": {"lsst": {"dia_object_id": [123 if ztf else int(oid)]}}},
        alerts=[alert(origin, oid, 17, 61200.), alert(origin, oid, 18, 61201.),
                alert("lsst" if ztf else "ztf", 123 if ztf else "ZTF20foreign", 19, 61203.),
                alert(origin, "ZTF20foreign" if ztf else 123, 20, 61202.)],
    )
    monkeypatch.setattr(antares, "_with_catalogue_matches", lambda value: value)
    monkeypatch.setitem(sys.modules, "antares_client.search", SimpleNamespace(
        get_by_ztf_object_id=lambda value: locus, get_by_lsst_dia_object_id=lambda value: locus,
    ))
    monkeypatch.setitem(sys.modules, "antares_client.config", SimpleNamespace(config={"API_TIMEOUT": 10}))
    root = f"https://storage.googleapis.com/antares-production-{origin}-stamps/"
    roles = ("science", "template", "difference")
    thumb_payload = {"data": [{"thumbnail_type": role, "src": root + role + ".png"} for role in roles]}

    def thumbnails(url, timeout):
        assert unquote(url) == f"https://api.antares.noirlab.edu/v2/alerts/{prefix}18/thumbnails"
        return BytesIO(json.dumps(thumb_payload).encode())

    def image(request, timeout):
        response = BytesIO(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + bytes(8))
        response.status = 206
        response.geturl = lambda: request.full_url
        return response

    monkeypatch.setattr(antares, "urlopen", thumbnails)
    monkeypatch.setattr(transports, "build_opener", lambda *_: SimpleNamespace(open=image))
    result = execute_dsl(f"object {oid} from {origin} via antares\nfetch data_product",
                         graph=graph, continue_from=None)
    records = _image_products(result.portfolios, origin, "antares")
    assert set(records) == set(roles)
    for role, record in records.items():
        assert record.get("identity.source_id") == 18
        assert record.get("time.mjd") == 61201.
        assert record.get("uri") == root + role + ".png"
    receipt, = result.staged.execution.steps[-1].executions
    assert receipt.payload["thumbnail_response"] == thumb_payload


def test_cutout_archive_verification_bounds_origins_before_following_redirects(monkeypatch):
    prefixes = ("https://lasair.lsst.ac.uk/fits/",)
    monkeypatch.setattr(transports, "build_opener", lambda *_: pytest.fail("unverified archive was fetched"))
    failed = transports._image_link_evidence("https://lasair.lsst.ac.uk.other.example/fits/x",
                                             prefixes=prefixes, image_format="fits")
    assert failed["status"] == "unrecognized_archive"
    redirect = transports._ArchiveRedirects(prefixes)
    with pytest.raises(ValueError, match="redirect outside"):
        redirect.redirect_request(Request(prefixes[0] + "test"), None, 302, "", {}, "https://elsewhere.example/")
