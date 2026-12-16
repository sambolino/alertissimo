"""DSL v41 provider selections and delivery are compile-only."""

from dataclasses import replace
from datetime import timedelta
import json

import pytest
from pydantic import ValidationError

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution.policy import load_execution_policy
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.planner import PendingExecutionError
from scripts.smoke.executors import FixtureEndpointExecutor, fixture_key


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


@pytest.mark.parametrize("origin", ("ztf", "lsst"))
@pytest.mark.parametrize("broker,kind,text", [
    ("lasair", "native", " objects.ncand > 4 AND objects.objectId != '# keep (and)' "),
    ("antares", "native", '{"query":{"term":{"tags":"a#b"}}}\n'),
    ("lasair", "topic", "SavedFilter-ExactCase"),
])
def test_opaque_candidate_source_and_local_remainder_round_trip(graph, origin, broker, kind, text):
    source = (
        f"objects from {origin} via {broker}\n"
        f"where (summary.position.ra > 5 or summary.position.dec < -10) and {kind} {json.dumps(text)} "
        "and summary.position.ra < 180\nlatest 2"
    )
    result = validate_dsl(source, graph=graph, continue_from=None)
    assert result.is_valid
    assert not result.is_runnable
    assert result.plan is None
    assert f"not runnable yet: {kind} discovery" in str(result.lowering_error)
    workflow = result.compilation.workflow
    discovery, local = workflow.steps
    assert workflow.dsl_version == 41
    assert discovery.provider_selection.model_dump() == {"kind": kind, "text": text}
    assert (discovery.sources[0].broker, discovery.sources[0].origin) == (broker, origin)
    assert discovery.predicate is None
    assert discovery.selection.after_step == 1
    assert local.op == "filter"
    assert local.predicate.operator == "and"
    assert local.predicate.operands[0].operator == "or"
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow

    with pytest.raises(ValidationError, match="require dsl_version 41"):
        WorkflowIR.model_validate({**workflow.model_dump(), "dsl_version": 40})
    raw = workflow.model_dump()
    raw["steps"][0]["predicate"] = raw["steps"][1]["predicate"]
    with pytest.raises(ValidationError, match="must be in a local filter"):
        WorkflowIR.model_validate(raw)


def test_ordinary_version_40_search_loads_without_delivery_fields(graph):
    result = validate_dsl("objects from ztf via alerce", graph=graph, continue_from=None)
    assert result.is_runnable
    raw = {**result.compilation.workflow.model_dump(), "dsl_version": 40}
    assert "provider_selection" not in raw["steps"][0]
    assert WorkflowIR.model_validate(raw).model_dump() == raw


@pytest.mark.parametrize("clauses,message", [
    ('where native "x" or summary.position.ra > 5', "top-level and"),
    ('where not (topic "x")', "top-level and"),
    ('where native "x" and topic "y"', "at most one"),
    ('where summary.position.ra > 1 and (native "x" and summary.position.ra < 5)', "top-level and"),
    ('where native "  "', "non-empty"),
    ('filter native "x"', "only allowed in the initial where"),
    ('with summary where topic "x"', "only allowed in the initial where"),
])
def test_provider_source_scope_is_formally_enforced(clauses, message):
    result = validate_dsl(f"objects from ztf via lasair\n{clauses}", continue_from=None)
    assert not result.is_valid
    assert message in str(result.parse_error)


@pytest.mark.parametrize("source,code", [
    ('objects ZTF20aaaaaaa from ztf via lasair\nwhere native "x"', "provider_selection_requires_discovery"),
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


def test_topic_delivery_targets_final_result_and_refuses_to_execute(graph, tmp_path):
    output = tmp_path / "my watchlist # 1.csv"
    source = (
        'objects from lsst via lasair\n'
        'notify email to me\n'
        f'export as watchlist-csv to {json.dumps(str(output))}\n'
        'monitor live\n'
        'where topic "My Topic"\n'
        'with lightcurve\n'
        'filter summary.position.dec < -10'
    )
    result = validate_dsl(source, graph=graph, continue_from=None)
    assert result.is_valid and not result.is_runnable
    assert result.lowering_error.code == "not_runnable_yet"
    for reason in ("topic discovery", "monitor live", "watchlist-csv export", "email notification"):
        assert reason in str(result.lowering_error)
    search, lightcurve, local, monitor, notification, export = result.compilation.workflow.steps
    assert search.provider_selection.text == "My Topic"
    assert [lightcurve.op, local.op] == ["get_lightcurve", "filter"]
    assert monitor.mode == "live" and monitor.interval is None
    assert notification.channel == "email" and notification.recipient is None
    assert export.destination == str(output) and export.format == "watchlist-csv"
    executor = FixtureEndpointExecutor({})
    with pytest.raises(PendingExecutionError, match="not runnable yet"):
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert not executor.calls and not output.exists()


@pytest.mark.parametrize("name", ("json", "jsonl", "csv", "ecsv", "watchlist-csv"))
def test_one_off_export_without_destination(graph, name):
    result = validate_dsl(f"objects from ztf via alerce\nexport as {name}", graph=graph, continue_from=None)
    assert result.is_valid and not result.is_runnable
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
    assert result.lowering_error.code == "not_runnable_yet"
    search, monitor, notify = result.compilation.workflow.steps
    assert search.time_context is None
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
    with pytest.raises(PendingExecutionError, match="monitor batch"):
        execute_dsl("monitor batch 1h", graph=graph, executor=executor, continue_from=prior)
    assert executor.calls == calls and prior.to_dict() == before
