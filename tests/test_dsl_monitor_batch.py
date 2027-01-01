"""Exercise the batch runner through real compilation, binding and normalization."""

from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json

import pytest

import alertissimo.api as api
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.execution.policy import load_execution_policy
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.data_layer.transforms.temporal import time_bound
from alertissimo.orchestration.normalization.models import summary_object_identity
from alertissimo.orchestration.planner import PlanningError
from alertissimo.orchestration.runtime import WorkflowExecutionError


NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
INTERVAL = timedelta(minutes=15)
FIRST, SECOND = "ZTF20aaaaaaa", "ZTF20bbbbbbb"


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        def __init__(self):
            self.now = NOW
            self.delays = []

        def wait(self, seconds):
            self.delays.append(seconds)
            self.now += timedelta(seconds=seconds)

    clock = Clock()
    monkeypatch.setattr(api, "_monitor_now", lambda: clock.now)
    monkeypatch.setattr(api, "sleep", clock.wait)
    return clock


def mjd(instant, *, scale="utc"):
    return time_bound(time_context={"start": instant}, bound="start", encoding="mjd", time_scale=scale)


def ids(batch):
    return [summary_object_identity(portfolio) for portfolio in batch.portfolios]


class Broker:
    def __init__(self, read, *, policy=None):
        self.read = read
        self.policy = policy or load_execution_policy()
        self.calls = []

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        self.calls.append((broker, origin, endpoint, params))
        payload = self.read(endpoint, params)
        return ExecutionResult(payload, InternalExecutionProvenance(
            InternalExecutionId(f"monitor:{len(self.calls)}"), broker, origin, endpoint,
            params=dict(params), status="success",
        ))


def test_structured_poll_checks_detections_and_resumes_from_the_committed_window(graph, clock, tmp_path):
    path = tmp_path / "batch.json"
    availability = tmp_path / "availability.json"
    lag = timedelta(minutes=40)
    delayed = NOW - timedelta(minutes=30)
    evidence = [
        {"status": "ok", "newest_detection_utc": "2026-12-12T00:00:00+00:00", "lag_seconds": 172800},
        {"status": "ok", "newest_detection_utc": "2026-12-12T00:00:00+00:00", "lag_seconds": 173700},
        {"status": "unavailable"},
        {"status": "ok", "newest_detection_utc": "2026-12-15T00:00:00+00:00", "lag_seconds": 1500},
        {"status": "ok", "newest_detection_utc": "2026-12-14T00:00:00+00:00", "lag_seconds": 90000},
    ]
    availability.write_text(json.dumps({"ztf": {"interval_seconds": 900, "routes": {
        "alerce/ztf/query_objects": {"samples": evidence},
        "alerce/ztf/cone": {"samples": evidence[:3]},
    }}}))
    assert api._measured_monitor_delays(availability) == {("alerce", "ztf"): lag.total_seconds()}

    def read(endpoint, params):
        if endpoint == "query_objects":
            rows = [{"oid": FIRST, "meanra": 10, "meandec": 2, "lastmjd": mjd(clock.now - timedelta(minutes=3))}]
            if clock.now > NOW:
                rows.append({"oid": SECOND, "meanra": 10, "meandec": 2, "lastmjd": mjd(delayed)})
            return {"items": rows}
        assert endpoint == "query_lightcurve"
        oid = params["oid"]
        observed = clock.now - timedelta(minutes=3) if oid == FIRST else delayed
        return {"detections": [{"oid": oid, "candid": 1, "mjd": mjd(observed), "fid": 1, "magpsf": 20,
                                "sigmapsf": 0.1}], "non_detections": []}

    executor = Broker(read)
    source = "objects from ztf via alerce\nmonitor batch 15min"
    with closing(api.monitor_dsl(source, state_path=path, graph=graph, executor=executor,
                                 availability_path=availability)) as runner:
        initial = next(runner)
        assert ids(initial) == [("ztf", FIRST)]
        assert (initial.start, initial.end) == (NOW - INTERVAL, NOW)
        assert len(initial.results[0].staged.execution.steps[0].executions) == 2
    with closing(api.monitor_dsl(source, state_path=path, graph=graph, executor=executor,
                                 availability_path=availability)) as runner:
        resumed = next(runner)
        assert ids(resumed) == [("ztf", SECOND)]
        assert (resumed.start, resumed.end) == (NOW, NOW + INTERVAL)
        assert ids(next(runner)) == []

    time_filters = [params["lastmjd"][0] for _, _, endpoint, params in executor.calls if endpoint == "query_objects"]
    assert time_filters == pytest.approx([mjd(NOW - INTERVAL - lag), mjd(NOW - lag), mjd(NOW + INTERVAL - lag)])
    assert clock.delays == [900, 900]
    state = json.loads(path.read_text())
    assert state["last_run_utc"] == (NOW + 2 * INTERVAL).isoformat()
    assert state["reported"] == [["ztf", FIRST], ["ztf", SECOND]]


def test_structured_authored_window_intersects_the_batch_window(graph, clock, tmp_path):
    executor = Broker(lambda endpoint, params: {"items": []})
    source = "objects from ztf via alerce\nlast within 5min\nmonitor batch 15min"
    unmeasured = tmp_path / "limits-audit.json"  # the default overlap, independent of the committed measurements
    unmeasured.write_text("{}\n")
    with closing(api.monitor_dsl(source, state_path=tmp_path / "windows.json", graph=graph, executor=executor,
                                 availability_path=unmeasured)) as runner:
        batch = next(runner)
    actual = batch.results[0].workflow.steps[0].interval
    assert actual.subject.element == "last"
    overlap = timedelta(seconds=executor.policy.monitor_default_delay_seconds)
    assert actual.start.anchor.at == NOW - timedelta(minutes=5) - overlap and actual.end.anchor.at == NOW
    assert executor.calls[0][-1]["lastmjd"] == pytest.approx([mjd(actual.start.anchor.at), mjd(actual.end.anchor.at)])


@pytest.mark.parametrize("from_fragment", [False, True])
def test_watch_polls_fixed_ids_and_requires_a_fresh_detection(graph, clock, tmp_path, from_fragment):
    cut = NOW - INTERVAL - timedelta(minutes=5)
    payload = {"oid": FIRST, "meanra": 10, "meandec": 2, "lastmjd": mjd(cut)}
    executor = Broker(lambda *_: dict(payload))
    lookup = f"object {FIRST} from ztf via alerce"
    prior = api.execute_dsl(lookup, continue_from=None, graph=graph, executor=executor) if from_fragment else None
    before = prior.to_dict() if prior else None
    source = "monitor batch 15min" if from_fragment else lookup + "\nmonitor batch 15min"
    path = tmp_path / "watch.json"

    with closing(api.monitor_dsl(source, state_path=path, graph=graph, executor=executor, continue_from=prior)) as runner:
        assert not next(runner).portfolios
    # A C6 checkpoint stored watch identities in the discovery deduplication set.
    legacy = json.loads(path.read_text())
    legacy.pop("watch_reported_epochs")
    legacy["reported"] = [["ztf", FIRST]]
    path.write_text(json.dumps(legacy))
    # The broker delivered a newer detection from before the last polling window.
    payload["lastmjd"] = mjd(cut + timedelta(minutes=1))
    with closing(api.monitor_dsl(source, state_path=path, graph=graph, executor=executor, continue_from=prior)) as runner:
        assert ids(next(runner)) == [("ztf", FIRST)]
        payload["lastmjd"] = mjd(NOW + timedelta(minutes=20))
        assert ids(next(runner)) == [("ztf", FIRST)]
        assert not next(runner).portfolios

    assert [params["oid"] for _, _, _, params in executor.calls] == [FIRST] * (5 if from_fragment else 4)
    if prior:
        assert prior.to_dict() == before


def test_rubin_watches_compare_native_tai_to_the_utc_batch_window(graph, clock, tmp_path):
    # Five seconds before the UTC start is inside if the TAI offset is ignored.
    payload = {"oid": 123, "lastmjd": mjd(NOW - INTERVAL - timedelta(seconds=5), scale="tai")}
    executor = Broker(lambda *_: dict(payload))
    source = "object 123 from lsst via alerce\nmonitor batch 15min"
    with closing(api.monitor_dsl(source, state_path=tmp_path / "rubin.json", graph=graph, executor=executor)) as runner:
        assert ids(next(runner)) == []
        payload["lastmjd"] = mjd(NOW + timedelta(seconds=5), scale="tai")
        assert ids(next(runner)) == [("lsst", "123")]


def test_native_batches_keep_query_receipts_and_warn_near_the_cap(graph, clock, tmp_path):
    policy = replace(load_execution_policy(), default_auto_page_size=10, max_auto_pages=1)
    rows = [{"locus_id": "ANTone", "ra": 21.5, "dec": -4.0, "properties": {"ztf_object_id": FIRST}}] * 9
    executor = Broker(lambda *_: rows, policy=policy)
    text = ' { "query": {"match_all": {}} }\n'
    source = f"objects from ztf via antares\nwhere native {json.dumps(text)}\nmonitor batch 15min"
    with closing(api.monitor_dsl(source, state_path=tmp_path / "native.json", graph=graph, executor=executor)) as runner:
        first = next(runner)
        second = next(runner)
    assert ids(first) == [("ztf", FIRST)] and not second.portfolios
    assert all(params["query"] == json.loads(text) for _, _, _, params in executor.calls)
    assert all(batch.results[0].staged.execution.steps[0].executions[0].execution_provenance.params["native_text"] == text
               for batch in (first, second))
    assert "9 of 10 rows" in first.warnings[0] and "narrow your search" in first.warnings[0]


def test_failed_delivery_and_failed_poll_leave_the_previous_checkpoint(graph, clock, tmp_path, monkeypatch):
    path = tmp_path / "delivery.json"
    source = f"object {FIRST} from ztf via alerce\nmonitor batch 15min\nexport as jsonl"
    payload = {"oid": FIRST, "lastmjd": mjd(NOW - timedelta(minutes=1))}
    executor = Broker(lambda *_: payload)
    monkeypatch.delenv("ALERTISSIMO_SMTP_SENDER", raising=False)
    with pytest.raises(ValueError, match="ALERTISSIMO_SMTP_SENDER"):
        next(api.monitor_dsl(source + "\nnotify email to me", state_path=path, graph=graph, executor=executor))
    assert not executor.calls and not path.exists()

    def failing(batch):
        assert ids(batch) == [("ztf", FIRST)]
        assert batch.actions[0].format == "jsonl"
        raise RuntimeError("delivery interrupted")

    with pytest.raises(RuntimeError, match="delivery interrupted"):
        next(api.monitor_dsl(source, state_path=path, graph=graph, executor=executor, deliver=failing))
    assert not path.exists()

    reports = []
    with closing(api.monitor_dsl(source, state_path=path, graph=graph, executor=executor, deliver=reports.append)) as runner:
        next(runner)
        previous = path.read_bytes()
        assert len(reports) == 1 and ids(reports[0]) == [("ztf", FIRST)]

    def unavailable(*_):
        raise TimeoutError("fixture unavailable")

    with pytest.raises(WorkflowExecutionError, match="TimeoutError"):
        next(api.monitor_dsl(source, state_path=path, graph=graph, executor=Broker(unavailable), deliver=reports.append))
    assert path.read_bytes() == previous and len(reports) == 1


def test_watch_cap_and_checkpoint_lock_are_enforced_before_provider_calls(graph, clock, tmp_path):
    path = tmp_path / "locked.json"
    policy = replace(load_execution_policy(), monitor_max_watched_objects=1)
    executor = Broker(lambda endpoint, params: {"oid": params["oid"]}, policy=policy)
    with pytest.raises(PlanningError, match="narrow your search"):
        next(api.monitor_dsl(f"objects {FIRST},{SECOND} from ztf via alerce\nmonitor batch 15min",
                             state_path=path, graph=graph, executor=executor))
    assert not executor.calls

    source = f"object {FIRST} from ztf via alerce\nmonitor batch 15min"
    with closing(api.monitor_dsl(source, state_path=path, graph=graph, executor=executor)) as runner:
        first = next(runner)
        assert "without sufficient object identity or detection time" in first.warnings[0]
        with pytest.raises(ValueError, match="state lock"):
            next(api.monitor_dsl(source, state_path=path, graph=graph, executor=executor))
        assert len(executor.calls) == 1
    with pytest.raises(ValueError, match="different monitor program"):
        next(api.monitor_dsl(source.replace(FIRST, SECOND), state_path=path, graph=graph, executor=executor))
    assert len(executor.calls) == 1


def test_builtin_exports_append_json_lines_and_replace_snapshots(graph, clock, tmp_path):
    checkpoint, stream, snapshot = (tmp_path / name for name in ("state.json", "results.jsonl", "latest.json"))
    payload = {"oid": FIRST, "lastmjd": mjd(NOW - timedelta(minutes=1))}
    executor = Broker(lambda *_: dict(payload))
    source = (f"object {FIRST} from ztf via alerce\nmonitor batch 15min\n"
              f'export as jsonl to "{stream}"\nexport as json to "{snapshot}"')
    with closing(api.monitor_dsl(source, state_path=checkpoint, graph=graph, executor=executor)) as runner:
        first = next(runner)
        assert ids(first) == [("ztf", FIRST)]
        first_line = stream.read_bytes()
        payload["lastmjd"] = mjd(NOW + timedelta(minutes=14))
        second = next(runner)
        assert ids(second) == [("ztf", FIRST)]
        assert stream.read_bytes().startswith(first_line)
        documents = [json.loads(line) for line in stream.read_text().splitlines()]
        assert documents == [result.to_dict()["portfolios"][0] for result in (first.results[0], second.results[0])]
        latest = json.loads(snapshot.read_text())
        assert latest["batch"]["end_utc"] == second.end.isoformat()
        assert latest["portfolios"] == [documents[1]]
        assert latest["citations"] == json.loads(api.cite_run(second.results[0], format="json"))
        before = stream.read_bytes(), snapshot.read_bytes()
        assert not next(runner).portfolios
        assert (stream.read_bytes(), snapshot.read_bytes()) == before


def test_monitor_json_lines_lock_cannot_share_output_or_checkpoint_paths(graph, clock, tmp_path):
    stream = tmp_path / "results.jsonl"
    checkpoint = tmp_path / "results.jsonl.lock"
    executor = Broker(lambda *_: pytest.fail("Unexpected provider request"))
    source = f'object {FIRST} from ztf via alerce\nmonitor batch 15min\nexport as jsonl to "{stream}"'
    with pytest.raises(ValueError, match="export destination conflicts"):
        next(api.monitor_dsl(source, state_path=checkpoint, graph=graph, executor=executor))
    assert not executor.calls and not checkpoint.exists()
