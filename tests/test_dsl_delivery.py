"""DSL v41 native discovery, opaque selection and delivery contracts."""

from dataclasses import replace
from datetime import timedelta
from io import BytesIO
import json
import sys
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
from pydantic import ValidationError

from alertissimo.api import cite_run, execute_dsl, validate_dsl
from alertissimo.data_layer.execution import RegistryEndpointExecutor
from alertissimo.data_layer.execution.models import TransportResult
from alertissimo.data_layer.execution.policy import load_execution_policy
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.orchestration.planner import plan_workflow
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.planner import BatchRunnerRequiredError
from alertissimo.orchestration.runtime import WorkflowExecutionError
from scripts.smoke.executors import FixtureEndpointExecutor, fixture_key


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def _single_quoted(text):
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


@pytest.mark.parametrize("origin", ("ztf", "lsst"))
@pytest.mark.parametrize("broker,kind,text", [
    ("lasair", "native", " objects.ncand > 4 AND objects.objectId != '# keep (and)' "),
    ("antares", "native", '{"query":{"term":{"tags":"a#b"}}}\n'),
    ("lasair", "topic", "SavedFilter-ExactCase"),
])
@pytest.mark.parametrize("literal", (json.dumps, _single_quoted), ids=("double", "single"))
def test_opaque_candidate_source_and_local_remainder_round_trip(graph, origin, broker, kind, text, literal):
    source = (
        f"objects from {origin} via {broker}\n"
        f"where (summary.position.ra > 5 or summary.position.dec < -10) and {kind} {literal(text)} "
        "and summary.position.ra < 180"
    )
    if kind == "topic" or broker == "lasair":
        source += "\nlatest 2"
    result = validate_dsl(source, graph=graph, continue_from=None)
    assert result.is_valid
    assert result.is_runnable == (kind == "native")
    if kind == "topic":
        assert "where topic requires monitor batch or monitor live" in str(result.lowering_error)
    workflow = result.compilation.workflow
    discovery = workflow.steps[0]
    assert workflow.dsl_version == 49
    assert discovery.native_query.form == ("query" if kind == "native" else "topic")
    assert discovery.native_query.text == text
    assert (discovery.native_query.source.broker, discovery.native_query.source.origin) == (broker, origin)
    assert discovery.condition.operator == "and"
    assert any(getattr(child, "operator", None) == "or" for child in discovery.condition.operands)
    if kind == "topic" or broker == "lasair":
        assert workflow.steps[-1].op == "latest" and workflow.steps[-1].count == 2
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow

    raw = {"dsl_version": 40, "steps": [{
        "op": "semantic_search", "semantic_type": "summary", "sources": [{"broker": broker, "origin": origin}],
        "provider_selection": {"kind": kind, "text": text},
    }]}
    with pytest.raises(ValidationError, match="require dsl_version 41"):
        WorkflowIR.model_validate(raw)
    raw["dsl_version"] = 45
    raw["steps"][0]["predicate"] = discovery.condition.model_dump()
    with pytest.raises(ValidationError, match="must be in a local filter"):
        WorkflowIR.model_validate(raw)


def test_ordinary_version_40_search_loads_without_delivery_fields(graph):
    raw = {"dsl_version": 40, "steps": [{
        "op": "cone_search", "semantic_type": "summary",
        "sources": [{"broker": "alerce", "origin": "ztf"}], "ra": 1, "dec": 2, "radius": 3,
    }]}
    workflow = WorkflowIR.model_validate(raw)
    assert workflow.steps[0].native_query is None
    assert workflow.steps[0].cone.radius.value == 3
    assert plan_workflow(workflow, graph).steps[0].endpoint_plans


@pytest.mark.parametrize("origin", ("ztf", "lsst"))
@pytest.mark.parametrize("literal", (json.dumps, _single_quoted), ids=("double", "single"))
def test_native_lasair_passes_conditions_and_keeps_the_residual_local(graph, monkeypatch, origin, literal):
    ztf = origin == "ztf"
    ids = ("ZTF20aaaaaaa", "ZTF20bbbbbbb", "ZTF20ccccccc") if ztf else (100, 200, 300)
    identity, ra, dec, epoch = (("objectId", "ramean", "decmean", "jdmax") if ztf
                               else ("diaObjectId", "ra", "decl", "lastDiaSourceMjdTai"))
    mjd = 61200.0 + (2400000.5 if ztf else 0)
    rows = [
        {identity: ids[0], ra: 10., dec: -10., epoch: mjd + 4},
        {identity: ids[1], ra: 15., dec: 10., epoch: mjd + 1},
        {identity: ids[2], ra: 20., dec: 5., epoch: mjd + 2},
    ]
    text = (f"  objects.{ra} > 5 AND sherlock_classifications.classification != 'other.table'\n"
            " AND sherlock_classifications.classification != 'SN'"
            " AND NewTable.score > 0 AND objects_ext.score > 0"
            " AND `OtherTable`.`quality` > 0 AND NewTable.rank >= 1 ")
    calls = []

    def request(spec, params, headers=None):
        calls.append(dict(params))
        assert spec.endpoint == "query" and spec.url.endswith("/api/query/")
        assert headers["Authorization"] == "Token fixture"
        return TransportResult(rows, status_code=200)

    monkeypatch.setenv(f"LASAIR_{origin.upper()}_TOKEN", "fixture")
    executor = RegistryEndpointExecutor(transports={"rest": SimpleNamespace(execute=request)})
    program = (f"objects from {origin} via lasair\nwhere native {literal(text)} "
               "and summary.position.dec > 0\nlatest 1")
    execution = execute_dsl(program, graph=graph, executor=executor, continue_from=None)
    assert len(calls) == 1
    assert calls[0]["conditions"] == text
    assert calls[0]["tables"] == "objects,sherlock_classifications,NewTable,objects_ext,`OtherTable`"
    assert calls[0]["selected"].split(",")[0] == f"objects.{identity}"
    assert (calls[0]["offset"], calls[0]["limit"]) == (0, 1000)
    receipt, = execution.staged.execution.steps[0].executions
    assert receipt.execution_provenance.params["native_text"] == text
    assert receipt.payload == rows
    [portfolio] = execution.portfolios
    assert str(portfolio.records[0].get("identity.object_id")) == str(ids[2])
    assert f"lasair/{origin}/query" in cite_run(execution)


@pytest.mark.parametrize("origin", ("ztf", "lsst"))
def test_native_lasair_reports_the_brokers_query_error(graph, monkeypatch, origin):
    monkeypatch.setenv(f"LASAIR_{origin.upper()}_TOKEN", "fixture")
    message = "Query with LIMIT 1000 returned: Unknown table in query: MissingTable"
    calls = []

    def reject(request):
        assert request.full_url.endswith("/api/query/")
        calls.append(request)
        body = BytesIO(json.dumps({"error": message}).encode())
        raise HTTPError(request.full_url, 400, "Bad Request", {}, body)

    monkeypatch.setattr("alertissimo.data_layer.execution.transports.urlopen", reject)
    source = f'objects from {origin} via lasair\nwhere native "MissingTable.score > 0"'
    with pytest.raises(WorkflowExecutionError, match="Unknown table in query: MissingTable") as failure:
        execute_dsl(source, graph=graph, continue_from=None)
    assert len(calls) == 1
    assert message in failure.value.workflow_run.steps[0].error


def test_native_lasair_fails_when_the_bounded_response_is_saturated(graph, monkeypatch):
    monkeypatch.setenv("LASAIR_ZTF_TOKEN", "fixture")
    calls = []

    def request(spec, params, headers=None):
        calls.append(params)
        return TransportResult([{}] * params["limit"], status_code=200)

    executor = RegistryEndpointExecutor(transports={"rest": SimpleNamespace(execute=request)})
    source = 'objects from ztf via lasair\nwhere native "objects.ncand >= 3"'
    with pytest.raises(WorkflowExecutionError, match="1000 rows; narrow your search"):
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert len(calls) == 1 and calls[0]["offset"] == 0


def test_native_discovery_feeds_the_same_object_bindings_as_an_explicit_lookup(graph):
    oid = "ZTF20acpwljl"
    text = f" objects.objectId = '{oid}' "
    executor = FixtureEndpointExecutor({
        fixture_key("lasair", "ztf", "query", conditions=text, tables="objects", offset=0, limit=1000,
                    selected="objects.objectId,objects.ramean,objects.decmean,objects.jdmax,objects.jdmin,objects.ncand"):
            "../../../tests/fixtures/lasair/ztf/capture_20260813T110413Z/query_core.json",
        fixture_key("fink", "ztf", "objects", objectId=oid): "fink_objects_ztf20acpwljl_quality.json",
    })
    source = f"objects from ztf via lasair\nwhere native {json.dumps(text)}"
    prior = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    enriched = execute_dsl("fetch lightcurve via fink", graph=graph, executor=executor, continue_from=prior)
    receipt, = enriched.staged.execution.steps[0].executions
    assert receipt.execution_provenance.params["native_text"] == text
    assert [(broker, endpoint) for broker, _, endpoint, _ in executor.calls] == [
        ("lasair", "query"), ("fink", "objects"),
    ]
    assert any(record.semantic_type.startswith("measurement@ztf:fink")
               for portfolio in enriched.portfolios for record in portfolio.records)


@pytest.mark.parametrize("origin", ("ztf", "lsst"))
@pytest.mark.parametrize("style", ("strict", "strict-single-delimiter", "single-json", "single-both"))
def test_native_antares_keeps_raw_loci_and_materializes_only_requested_survey(graph, monkeypatch, origin, style):
    if style.startswith("strict"):
        text = " " + r'{"query": {"term": {"tags": "Barnard\"" }} }'
        expected = {"query": {"term": {"tags": 'Barnard"'}}}
    else:
        text = r""" {'query': {"terms": {'tags': ['O\'Brien', "Barnard's # (and)", 'a"b', 'a\u0027b',
                         "a\\'b", true, false, null, 3]}}} """
        expected = {"query": {"terms": {"tags": [
            "O'Brien", "Barnard's # (and)", 'a"b', "a'b", r"a\'b", True, False, None, 3,
        ]}}}
    if style == "strict-single-delimiter":
        # Standard JSON escapes can be written directly between single DSL delimiters.
        quoted = f"'{text}'"
    else:
        quoted = _single_quoted(text) if style == "single-both" else json.dumps(text)
    loci = [
        {"locus_id": "ANTztf", "ra": 4., "dec": 2., "properties": {"ztf_object_id": "ZTF20aaaaaaa"}},
        {"locus_id": "ANTrubin", "ra": 5., "dec": 3.,
         "properties": {"survey": {"lsst": {"dia_object_id": [150]}}}},
    ]
    calls = []

    def search(query):
        calls.append(query)
        return iter(loci)

    monkeypatch.setitem(sys.modules, "antares_client.search", SimpleNamespace(search=search))
    program = f"objects from {origin} via antares\nwhere native {quoted}"
    execution = execute_dsl(program, graph=graph, continue_from=None)
    assert calls == [expected]
    receipt, = execution.staged.execution.steps[0].executions
    assert receipt.execution_provenance.params["native_text"] == text
    assert receipt.execution_provenance.params["query"] == expected
    assert receipt.payload == tuple(loci)
    [portfolio] = execution.portfolios
    [record] = [record for record in portfolio.records if record.semantic_type.startswith("summary@")]
    assert str(record.get("identity.object_id")) == ("ZTF20aaaaaaa" if origin == "ztf" else "150")
    assert f"antares/{origin}/search" in cite_run(execution)
    assert json.loads(cite_run(execution, format="json"))["answered_routes"] == [
        {"broker": "antares", "origin": origin, "endpoint": "search"},
    ]


@pytest.mark.parametrize("origin", ("ztf", "lsst"))
def test_native_antares_rejects_at_3000_before_survey_filtering(graph, monkeypatch, origin):
    consumed = []

    def search(query):
        for index in range(3100):
            consumed.append(index)
            yield {"locus_id": f"ANT{index}", "properties": {}}

    monkeypatch.setitem(sys.modules, "antares_client.search", SimpleNamespace(search=search))
    policy = replace(load_execution_policy(), default_auto_page_size=1000, max_auto_pages=6)
    executor = RegistryEndpointExecutor(policy=policy)
    source = f'objects from {origin} via antares\nwhere native "{{\\"query\\": {{\\"match_all\\": {{}}}}}}"'
    with pytest.raises(WorkflowExecutionError, match=r"3000.*narrow your search") as failure:
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert len(consumed) == 3000
    assert not failure.value.completed_steps[0].executions


@pytest.mark.parametrize("broker,text,message", [
    ("antares", '{"query":{"match_all":{}},"size":10}', "Alertissimo owns paging"),
    ("antares", '{"query":{},"query":{"match_all":{}}}', "duplicate fields"),
    ("antares", "{'query': {'match_all': {}}, 'size': 10}", "Alertissimo owns paging"),
    ("antares", r""" {'query': {'term': {'tag': 1, "t\u0061g": 2}}} """, "duplicate fields"),
    ("antares", "{'query': {'term': {'tag': 1e999}}}", "finite JSON"),
    ("antares", "{'query': {'term': {'tag': NaN}}}", "finite JSON"),
    ("antares", "{'query': {'term': {'tag': True}}}", "finite JSON"),
    ("antares", "{'query': {'term': {'tag': None}}}", "finite JSON"),
    ("antares", "{'query': {'term': {'tag': 'x',}}}", "finite JSON"),
    ("antares", r"{'query': {'term': {'tag': '\x41'}}}", "finite JSON"),
    ("antares", "{'query': {'term': {'tag': 'unfinished}}}", "finite JSON"),
    ("lasair", "objects.ncand > 3 LIMIT 10", "Alertissimo sets"),
    ("lasair", "objects.ncand > 3 -- comment", "without comments"),
    ("lasair", "SELECT objects.objectId FROM objects", "Alertissimo sets"),
    ("lasair", "objects.ncand > 3;", "without comments"),
])
def test_native_candidate_requests_reject_unowned_request_parts(graph, broker, text, message):
    source = f"objects from ztf via {broker}\nwhere native {json.dumps(text)}"
    result = validate_dsl(source, graph=graph, continue_from=None)
    assert result.is_valid and not result.is_runnable
    assert message in str(result.lowering_error)


@pytest.mark.parametrize("clauses,message", [
    ('where native "x" or summary.position.ra > 5', "top-level and"),
    ('where not (topic "x")', "top-level and"),
    ('where native "x" and topic "y"', "at most one"),
    ('where summary.position.ra > 1 and (native "x" and summary.position.ra < 5)', "top-level and"),
    ('where native "  "', "non-empty"),
    ("where topic '  '", "non-empty"),
    ("where native 'x' or summary.position.ra > 5", "top-level and"),
    ("filter native 'x' or summary.position.ra > 5", "top-level and"),
    ('filter not (native "x")', "top-level and"),
    ('fetch summary where topic "x"', "only allowed in a search"),
])
def test_provider_source_scope_is_formally_enforced(clauses, message):
    result = validate_dsl(f"objects from ztf via lasair\n{clauses}", continue_from=None)
    assert not result.is_valid
    assert message in str(result.parse_error)


@pytest.mark.parametrize("source,code", [
    ('objects ZTF20aaaaaaa from ztf via lasair\nwhere native via antares "x"', "unsupported_provider_selection"),
    ('objects from ztf\nwhere native "x"', "unsupported_provider_selection"),
    ('objects from ztf via lasair,antares\nwhere native "x"', "unsupported_provider_selection"),
    ('objects from ztf via fink\nwhere native "x"', "unsupported_provider_selection"),
    ('objects from ztf via antares\nwhere topic "x"\nmonitor live', "unsupported_provider_selection"),
    ('objects from ztf via lasair\nmonitor live', "live_requires_topic"),
    ('alerts 123 from ztf via lasair\nmonitor batch 15min', "monitor_requires_objects"),
    ('objects from ztf via alerce\nlatest 2\nmonitor batch 15min', "monitor_incompatible_latest"),
    ('objects from ztf via alerce\nfirst within 58000, 59000\nmonitor batch 15min', "monitor_incompatible_window"),
    ('objects from ztf via alerce\nmonitor batch 15min\nmonitor batch 1h', "duplicate_monitor"),
    ('objects from ztf via alerce\nexport as fits', "unknown_export_format"),
    ('objects from ztf via alerce\nexport as csv to " "', "invalid_export_path"),
    ('objects from ztf via alerce\nnotify email to "not-an-address"', "invalid_notification_recipient"),
])
def test_delivery_validation_rejects_incompatible_intent(graph, source, code):
    result = validate_dsl(source, graph=graph, continue_from=None)
    assert not result.is_valid
    assert result.semantic.errors[0].code == code


def test_topic_delivery_targets_final_result_and_requires_monitor_runner(graph, tmp_path):
    output = tmp_path / "my watchlist # 1.csv"
    source = (
        'objects from lsst via lasair\n'
        'where topic "lasair_2MyTopic"\n'
        'notify email to me\n'
        f'export as watchlist-csv to {json.dumps(str(output))}\n'
        'monitor live\n'
        'fetch lightcurve\n'
        'filter summary.position.dec < -10'
    )
    result = validate_dsl(source, graph=graph, continue_from=None)
    assert result.is_valid and not result.is_runnable
    assert "monitor live requires monitor_dsl" in str(result.lowering_error)
    search, lightcurve, monitor, notification, export = result.compilation.workflow.steps
    assert search.native_query.text == "lasair_2MyTopic"
    assert lightcurve.op == "get_lightcurve" and lightcurve.where is not None
    assert monitor.mode == "live" and monitor.interval is None
    assert notification.channel == "email" and notification.recipient is None
    assert export.destination == str(output) and export.format == "watchlist-csv"
    executor = FixtureEndpointExecutor({})
    with pytest.raises(BatchRunnerRequiredError, match="monitor live requires monitor_dsl"):
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert not executor.calls and not output.exists()


@pytest.mark.parametrize("name", ("json", "jsonl", "csv", "ecsv", "watchlist-csv"))
def test_one_off_export_without_destination(graph, name):
    result = validate_dsl(f"object ZTF20aaaaaaa from ztf via alerce\nexport as {name}", graph=graph, continue_from=None)
    assert result.is_valid and result.is_runnable
    export = result.compilation.workflow.steps[-1]
    assert (export.format, export.destination) == (name, None)


def test_monitor_batch_uses_configured_limits_and_defers_window_materialization(graph):
    policy = replace(load_execution_policy(), monitor_min_batch_seconds=1800, monitor_max_watched_objects=1)
    cases = [
        ("objects from ztf via lasair\nmonitor batch 15min", "at least 1800 seconds"),
        ("objects A,B from ztf via lasair\nmonitor batch 30min", "at most 1 watched objects"),
    ]
    for source, message in cases:
        result = validate_dsl(source, graph=graph, policy=policy, continue_from=None)
        assert result.is_valid and not result.is_runnable
        assert result.lowering_error.code == "planning_error"
        assert message in str(result.lowering_error)
    source = 'objects from ztf via lasair\nmonitor batch 30min\nnotify email to "a@example.org"'
    result = validate_dsl(source, graph=graph, policy=policy, continue_from=None)
    assert result.lowering_error.code == "monitor_batch_runner"
    search, monitor, notify = result.compilation.workflow.steps
    assert search.interval is None
    assert monitor.mode == "batch" and monitor.interval == timedelta(minutes=30)
    assert notify.recipient == "a@example.org"


def test_batch_fragment_preserves_executed_prefix(graph):
    object_id = "ZTF20acpwljl"
    executor = FixtureEndpointExecutor({
        fixture_key("fink", "ztf", "objects", objectId=object_id): "fink_objects_ztf20acpwljl_quality.json",
    })
    prior = execute_dsl(f"object {object_id} from ztf via fink", graph=graph,
                        continue_from=None, executor=executor)
    before = prior.to_dict()
    calls = executor.calls[:]
    result = validate_dsl("monitor batch 1h", graph=graph, continue_from=prior)
    assert result.is_valid and not result.is_runnable
    assert result.compilation.workflow.steps[:-1] == prior.workflow.steps
    assert result.compilation.workflow.steps[-1].interval == timedelta(hours=1)
    assert result.lowering_error.code == "monitor_batch_runner"
    with pytest.raises(BatchRunnerRequiredError, match="monitor batch"):
        execute_dsl("monitor batch 1h", graph=graph, executor=executor, continue_from=prior)
    assert executor.calls == calls and prior.to_dict() == before
