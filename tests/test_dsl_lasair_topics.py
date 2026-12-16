"""Saved Lasair filters through the normal monitor and lookup entry points."""

from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import json
import re
import sys
from types import SimpleNamespace

import pytest

from alertissimo import api
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.execution.policy import load_execution_policy
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.orchestration.normalization.models import summary_object_identity

TOPIC = "lasair_42ExactCase"
NOW = datetime(2026, 12, 16, 20, tzinfo=timezone.utc)
ZTF = ("ZTF20aaaaaaa", "ZTF20bbbbbbb", "ZTF20ccccccc")
RUBIN = ("313893021594681367", "313893021594681369", "313893021594681371")


@dataclass
class TopicPartition:
    topic: str
    partition: int
    offset: int = -1001
    error: object = None


class Message:
    def __init__(self, partition, offset, payload):
        self.part, self.index, self.payload = partition, offset, payload

    def offset(self):
        return self.index

    def partition(self):
        return self.part

    def value(self):
        return json.dumps(self.payload).encode()

    def error(self):
        return None


class Kafka:
    def __init__(self):
        self.data = {0: [], 1: []}
        self.timestamps = {0: [], 1: []}
        self.offsets = {}
        self.consumers = []
        self.commits = []
        self.after_watermark = None
        self.after_subscription = None

    def append(self, payload, *, partition=0, recorded_at=NOW - timedelta(minutes=5)):
        self.data[partition].append(payload)
        self.timestamps[partition].append(int(recorded_at.timestamp() * 1000))

    def consumer(self, options):
        instance = Consumer(self, options)
        self.consumers.append(instance)
        return instance


class Consumer:
    def __init__(self, kafka, options):
        self.kafka, self.options = kafka, options
        self.cursors = {}
        self.closed = False
        self.on_assign = None

    def subscribe(self, topics, *, on_assign):
        assert topics == [TOPIC]
        self.on_assign = on_assign

    def list_topics(self, topic, *, timeout):
        assert topic == TOPIC
        return SimpleNamespace(topics={TOPIC: SimpleNamespace(error=None, partitions=self.kafka.data)})

    def committed(self, partitions, timeout=None):
        return [TopicPartition(TOPIC, p.partition, self.kafka.offsets.get(p.partition, -1001)) for p in partitions]

    def get_watermark_offsets(self, partition, *, timeout):
        high = len(self.kafka.data[partition.partition])
        if self.kafka.after_watermark is not None:
            callback, self.kafka.after_watermark = self.kafka.after_watermark, None
            callback()
        return 0, high

    def offsets_for_times(self, partitions, *, timeout):
        return [TopicPartition(TOPIC, p.partition, next(
            (index for index, stamp in enumerate(self.kafka.timestamps[p.partition]) if stamp >= p.offset), -1,
        )) for p in partitions]

    def assign(self, partitions):
        self.cursors = {p.partition: max(0, p.offset) for p in partitions}

    def pause(self, partitions):
        for p in partitions:
            self.cursors.pop(p.partition)

    def poll(self, *, timeout):
        if self.on_assign is not None:
            callback, self.on_assign = self.on_assign, None
            callback(self, [TopicPartition(TOPIC, partition) for partition in self.kafka.data])
            if self.kafka.after_subscription is not None:
                events, self.kafka.after_subscription = self.kafka.after_subscription, None
                events()
        for partition, offset in self.cursors.items():
            rows = self.kafka.data[partition]
            if offset < len(rows):
                self.cursors[partition] += 1
                return Message(partition, offset, rows[offset])
        return None

    def commit(self, *, offsets, asynchronous):
        assert not asynchronous
        self.kafka.commits.append({p.partition: p.offset for p in offsets})
        self.kafka.offsets.update(self.kafka.commits[-1])
        return offsets

    def close(self):
        self.closed = True


class Broker:
    def __init__(self, survey, positions):
        self.survey, self.positions = survey, positions
        self.calls = []

    def execute(self, broker, origin, endpoint, params=None):
        self.calls.append((broker, origin, endpoint, params))
        assert broker == "lasair" and self.survey == origin
        assert endpoint == "query"
        ids = re.findall(r'"([^"]+)"', params["conditions"])
        payload = []
        for oid in ids:
            if oid not in self.positions:
                continue
            ra = self.positions[oid]
            if origin == "ztf":
                payload.append({"objectId": oid, "ramean": ra, "decmean": 2.0})
            else:
                payload.append({"diaObjectId": int(oid), "ra": ra, "decl": 2.0})
        return ExecutionResult(payload, InternalExecutionProvenance(
            InternalExecutionId(f"lookup:{len(self.calls)}"), broker, origin, endpoint, params=params, status="success",
        ))


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


@pytest.fixture
def kafka(monkeypatch):
    instance = Kafka()
    kafka_error = SimpleNamespace(_PARTITION_EOF=-191, _UNKNOWN_TOPIC=-188, UNKNOWN_TOPIC_OR_PART=3)
    monkeypatch.setitem(sys.modules, "confluent_kafka", SimpleNamespace(
        Consumer=instance.consumer, TopicPartition=TopicPartition, KafkaError=kafka_error, KafkaException=RuntimeError,
    ))
    return instance


@pytest.fixture
def clock(monkeypatch):
    instant = NOW

    def wait(seconds):
        nonlocal instant
        instant += timedelta(seconds=seconds)

    monkeypatch.setattr(api, "_monitor_now", lambda: instant)
    monkeypatch.setattr(api, "sleep", wait)


def message(origin, oid):
    return {"objectId": oid, "ra": 0, "raw_stream_field": "kept only in the receipt"} if origin == "ztf" else {
        "alert": {"diaObject": {"diaObjectId": int(oid), "ra": 0}}, "raw_stream_field": "kept only in the receipt",
    }


def program(origin, mode):
    return (f'objects from {origin} via lasair\nwhere topic "{TOPIC}" and summary.position.ra > 5\n'
            f'monitor {mode}')


@pytest.mark.parametrize("origin,ids,bootstrap", [
    ("ztf", ZTF, "kafka.lsst.ac.uk:9092"),
    ("lsst", RUBIN, "lasair-lsst-kafka_pub.lsst.ac.uk:9092"),
])
def test_topic_batch_freezes_offsets_and_uses_lookups_for_local_predicates(
    origin, ids, bootstrap, graph, kafka, clock, tmp_path, monkeypatch,
):
    monkeypatch.delenv(f"LASAIR_{origin.upper()}_KAFKA_BOOTSTRAP_SERVERS", raising=False)
    state, export = tmp_path / "state.json", tmp_path / "batch.json"
    kafka.append(message(origin, ids[2]), recorded_at=NOW - timedelta(days=1))
    kafka.append(message(origin, ids[0]))
    kafka.append(message(origin, ids[1]), partition=1)
    kafka.append(message(origin, ids[0]), partition=1)
    kafka.after_watermark = lambda: kafka.append(message(origin, ids[2]))
    executor = Broker(origin, {ids[0]: 20, ids[1]: 2, ids[2]: 30})
    source = program(origin, "batch 15min") + f'\nexport as json to "{export}"'

    with closing(api.monitor_dsl(source, state_path=state, graph=graph, executor=executor)) as batches:
        first = next(batches)
        assert [summary_object_identity(p) for p in first.portfolios] == [(origin, ids[0])]
        assert len(first.topic_receipt.payload) == 3
        assert first.topic_receipt.payload[0] == message(origin, ids[0])
        assert kafka.commits == [{0: 1, 1: 0}, {0: 2, 1: 2}]
        assert state.is_file() and kafka.consumers[0].closed
        cited = json.loads(api.cite_run(first, format="json"))
        assert {"broker": "lasair", "origin": origin, "endpoint": "topic"} in cited["answered_routes"]
        document = json.loads(export.read_text())
        assert document["batch"]["topic_receipt"]["params"]["topic"] == TOPIC
        assert "raw_stream_field" not in export.read_text()
        assert document["citations"] == cited
        continued = api.execute_dsl("filter summary.position.ra > 10", continue_from=first.results[0],
                                    graph=graph, executor=executor)
        assert [summary_object_identity(p) for p in continued.portfolios] == [(origin, ids[0])]
        assert len(executor.calls) == 1
        kafka.append(message(origin, ids[0]))
        second = next(batches)

    assert [summary_object_identity(p) for p in second.portfolios] == [(origin, ids[2])]
    assert [call[2] for call in executor.calls] == ["query", "query"]
    assert [session.options["bootstrap.servers"] for session in kafka.consumers] == [bootstrap, bootstrap]
    assert all(not session.options["enable.auto.commit"] for session in kafka.consumers)
    assert len({session.options["group.id"] for session in kafka.consumers}) == 1


@pytest.mark.parametrize("origin,ids", [("ztf", ZTF), ("lsst", RUBIN)])
def test_live_topic_groups_waiting_events_and_replays_failed_delivery(origin, ids, graph, kafka, clock, tmp_path):
    state = tmp_path / "state.json"
    source = program(origin, "live")
    executor = Broker(origin, {ids[0]: 25, ids[1]: 30, ids[2]: 35})
    kafka.append(message(origin, ids[2]))

    def publish_waiting():
        kafka.append(message(origin, ids[0]))
        kafka.append(message(origin, ids[0]))
        kafka.append(message(origin, ids[1]))

    kafka.after_subscription = publish_waiting

    def fail(batch):
        assert len(batch.topic_receipt.payload) == 3
        assert not state.exists() and kafka.commits == [{0: 1, 1: 0}]
        raise RuntimeError("interrupted delivery")

    with pytest.raises(RuntimeError, match="interrupted delivery"):
        next(api.monitor_dsl(source, state_path=state, graph=graph, executor=executor, deliver=fail))
    assert not state.exists() and kafka.consumers[0].closed

    deliveries = []
    with closing(api.monitor_dsl(source, state_path=state, graph=graph, executor=executor,
                                 deliver=deliveries.append)) as batches:
        first = next(batches)
        kafka.append(message(origin, ids[1]))
        duplicate = next(batches)
    assert [summary_object_identity(p) for p in first.portfolios] == [(origin, oid) for oid in ids[:2]]
    assert not duplicate.portfolios and len(duplicate.topic_receipt.payload) == 1
    assert len(deliveries) == 1
    assert kafka.commits == [{0: 1, 1: 0}, {0: 4}, {0: 5}]
    assert len({session.options["group.id"] for session in kafka.consumers}) == 1
    assert len(executor.calls) == 2 and all(session.closed for session in kafka.consumers)
    assert all(ids[2] not in call[3]["conditions"] for call in executor.calls)


def test_topic_missing_id_does_not_advance_offsets(graph, kafka, clock, tmp_path):
    state = tmp_path / "state.json"
    kafka.append({"ra": 10})
    executor = Broker("ztf", {})
    with pytest.raises(ValueError, match=r"include objects\.objectId"):
        next(api.monitor_dsl(program("ztf", "batch 15min"), state_path=state, graph=graph, executor=executor))
    assert kafka.commits == [{0: 0, 1: 0}] and not executor.calls and not state.exists()


def test_topic_lookup_retries_only_missing_ids_and_records_a_warning(graph, kafka, clock, tmp_path, monkeypatch):
    from email import policy
    from email.parser import BytesParser

    state = tmp_path / "state.json"
    kafka.append(message("ztf", ZTF[0]))
    kafka.append(message("ztf", ZTF[1]))
    executor = Broker("ztf", {ZTF[0]: 20})
    source = program("ztf", "batch 15min") + "\nnotify email to me"
    monkeypatch.setenv("ALERTISSIMO_SMTP_SENDER", "alerts@example.org")
    monkeypatch.setenv("ALERTISSIMO_EMAIL_TO", "me@example.org")
    with closing(api.monitor_dsl(source, state_path=state, graph=graph, executor=executor,
                                 dry_run=True, email_directory=tmp_path)) as batches:
        batch = next(batches)
        executor.positions[ZTF[1]] = 25
        kafka.append(message("ztf", ZTF[1]), recorded_at=NOW)
        recovered = next(batches)
    assert [summary_object_identity(p) for p in batch.portfolios] == [("ztf", ZTF[0])]
    assert [summary_object_identity(p) for p in recovered.portfolios] == [("ztf", ZTF[1])]
    assert len(executor.calls) == 4
    assert all(ZTF[0] not in call[3]["conditions"] for call in executor.calls[1:])
    warning, = batch.topic_receipt.execution_provenance.params["warnings"]
    assert warning in batch.warnings and warning in batch.results[0].run.steps[0].warnings
    assert "skipped 1 objects after 3 lookup attempts" in warning
    digests = [BytesParser(policy=policy.default).parsebytes(path.read_bytes()).get_body().get_content()
               for path in tmp_path.glob("*.eml")]
    assert len(digests) == 2 and any(ZTF[1] in body and "lookup attempts" in body for body in digests)
    assert kafka.commits[-2:] == [{0: 2}, {0: 3}] and state.exists()



def test_topic_skip_digest_is_written_even_when_every_lookup_is_missing(graph, kafka, clock, tmp_path, monkeypatch):
    from email import policy
    from email.parser import BytesParser

    state = tmp_path / "state.json"
    kafka.append(message("lsst", RUBIN[0]))
    executor = Broker("lsst", {})
    monkeypatch.setenv("ALERTISSIMO_SMTP_SENDER", "alerts@example.org")
    monkeypatch.setenv("ALERTISSIMO_EMAIL_TO", "me@example.org")
    source = program("lsst", "batch 15min") + "\nnotify email to me"
    with closing(api.monitor_dsl(source, state_path=state, graph=graph, executor=executor,
                                 dry_run=True, email_directory=tmp_path)) as batches:
        batch = next(batches)
        assert not batch.portfolios and len(executor.calls) == 3
    [path] = tmp_path.glob("*.eml")
    body = BytesParser(policy=policy.default).parsebytes(path.read_bytes()).get_body().get_content()
    assert "Objects: 0" in body and RUBIN[0] in body and "lookup attempts" in body
    assert kafka.offsets[0] == 1



def test_topic_batch_commits_its_bounded_prefix_and_drains_next_batch(graph, kafka, clock, tmp_path):
    state = tmp_path / "state.json"
    kafka.append(message("ztf", ZTF[0]))
    kafka.append(message("ztf", ZTF[1]))
    executor = Broker("ztf", {ZTF[0]: 20, ZTF[1]: 25})
    executor.policy = replace(load_execution_policy(), default_auto_page_size=1, max_auto_pages=1)
    with closing(api.monitor_dsl(program("ztf", "batch 15min"), state_path=state,
                                 graph=graph, executor=executor)) as batches:
        first = next(batches)
        assert kafka.offsets[0] == 1
        second = next(batches)
    assert [summary_object_identity(p) for p in first.portfolios + second.portfolios] == [
        ("ztf", ZTF[0]), ("ztf", ZTF[1]),
    ]
    assert "remaining offsets will be read next batch" in first.warnings[0]
    assert first.warnings == first.topic_receipt.execution_provenance.params["warnings"]
    assert not second.warnings and kafka.offsets[0] == 2


def test_topic_requires_one_survey_and_a_valid_kafka_name(graph):
    for source, reason in (
        (program("ztf,lsst", "batch 15min"), "single survey"),
        (program("lsst", "live").replace(TOPIC, "A filter title"), "exact Kafka topic name"),
        (program("ztf", "batch 15min") + "\nwithin 2h", "conditions in the saved Lasair filter"),
    ):
        validation = api.validate_dsl(source, graph=graph, continue_from=None)
        assert not validation.is_runnable
        assert reason in str(validation.lowering_error or validation.semantic.errors)
