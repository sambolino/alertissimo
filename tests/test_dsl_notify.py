"""Delivery through the DSL facade with captured mail and offline providers."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser

import pytest

from alertissimo import api
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.data_layer.transforms.temporal import time_bound


NOW = datetime(2026, 12, 16, 8, tzinfo=timezone.utc)
IDS = tuple(f"ZTF20aaaaa{chr(97 + index // 26)}{chr(97 + index % 26)}" for index in range(27))


def mjd(instant):
    return time_bound(time_context={"start": instant}, bound="start", encoding="mjd")


class Broker:
    def __init__(self):
        self.calls = []
        self.epoch = mjd(NOW - timedelta(minutes=1))

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        assert endpoint == "query_object"
        oid = params["oid"]
        self.calls.append(oid)
        payload = {"oid": oid, "meanra": 10.0 + IDS.index(oid), "meandec": 2.0, "lastmjd": self.epoch}
        return ExecutionResult(payload, InternalExecutionProvenance(
            InternalExecutionId(f"email:{len(self.calls)}"), broker, origin, endpoint,
            params=dict(params), status="success",
        ))


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


@pytest.fixture
def mail_environment(monkeypatch):
    for key in ("HOST", "PORT", "USER", "PASSWORD"):
        monkeypatch.delenv(f"ALERTISSIMO_SMTP_{key}", raising=False)
    monkeypatch.setenv("ALERTISSIMO_SMTP_SENDER", "alerts@example.org")
    monkeypatch.setenv("ALERTISSIMO_EMAIL_TO", "me@example.org")


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = NOW

        def wait(self, seconds):
            self.now += timedelta(seconds=seconds)

    value = Clock()
    monkeypatch.setattr(api, "_monitor_now", lambda: value.now)
    monkeypatch.setattr(api, "sleep", value.wait)
    return value


def test_dry_run_one_off_writes_one_capped_digest_and_preserves_result(
    graph, mail_environment, monkeypatch, tmp_path,
):
    def forbidden(*args, **kwargs):
        pytest.fail("Dry run opened an SMTP connection")

    monkeypatch.setattr(api.smtplib, "SMTP", forbidden)
    monkeypatch.setattr(api.smtplib, "SMTP_SSL", forbidden)
    source = (f"objects {','.join(IDS)} from ztf via alerce\n"
              'notify email to me\nnotify email to "other@example.org"\n'
              "filter summary.position.ra > 0\norder by summary.position.ra desc")
    provider = Broker()
    result = api.execute_dsl(source, name="Transient search", executor=provider, graph=graph,
                             continue_from=None, dry_run=True, email_directory=tmp_path)
    [path] = tmp_path.glob("*.eml")
    message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    assert message["From"].addresses[0].addr_spec == "alerts@example.org"
    assert {addr.addr_spec for addr in message["To"].addresses} == {"me@example.org", "other@example.org"}
    assert message["Subject"] == "Alertissimo: Transient search"
    text = message.get_body().get_content().replace("\r\n", "\n")
    assert f"ZTF {IDS[-1]}" in text and f"ZTF {IDS[1]}" not in text and f"ZTF {IDS[0]}" not in text
    assert "RA, Dec (deg): 36.0, 2.0" in text
    assert "summary@ztf:alerce.position.ra: 36.0" in text
    assert f"https://alerce.online/object/{IDS[-1]}" in text
    assert "2 additional objects omitted." in text
    assert text.endswith(api.cite_run(result))
    assert len(result.portfolios) == len(IDS)

    api.execute_dsl("filter summary.position.ra > 30", executor=provider, graph=graph,
                    continue_from=result, dry_run=True, email_directory=tmp_path)
    assert list(tmp_path.glob("*.eml")) == [path]
    assert len(provider.calls) == len(IDS)


def test_monitor_sends_one_digest_after_poll_and_ignores_an_empty_batch(
    graph, mail_environment, clock, monkeypatch, tmp_path,
):
    monkeypatch.setenv("ALERTISSIMO_SMTP_HOST", "relay.example.org")
    monkeypatch.setenv("ALERTISSIMO_SMTP_USER", "fixture")
    monkeypatch.setenv("ALERTISSIMO_SMTP_PASSWORD", "fixture-password")
    sent = []
    events = []
    checkpoint = tmp_path / "last.json"

    class Relay:
        def __init__(self, host, port, *, timeout):
            assert (host, port) == ("relay.example.org", 587)
            events.append("connect")

        def __enter__(self):
            return self

        def __exit__(self, *_):
            events.append("close")

        def starttls(self, *, context):
            assert context.check_hostname
            events.append("tls")

        def login(self, user, password):
            assert (user, password) == ("fixture", "fixture-password")
            events.append("login")

        def send_message(self, message):
            assert not checkpoint.exists()
            sent.append(message)
            events.append("send")

    monkeypatch.setattr(api.smtplib, "SMTP", Relay)
    source = f'object {IDS[0]} from ztf via alerce\nmonitor batch 15min\nnotify email to "recipient@example.org"'
    with closing(api.monitor_dsl(source, name="Nightly watch", state_path=checkpoint,
                                 executor=Broker(), graph=graph)) as monitor:
        first = next(monitor)
        assert first.portfolios and checkpoint.is_file()
        assert not next(monitor).portfolios
    assert events == ["connect", "tls", "login", "send", "close"]
    [message] = sent
    assert message["To"].addresses[0].addr_spec == "recipient@example.org"
    assert first.start.isoformat() in message.get_content()
    assert first.end.isoformat() in message.get_content()


def test_monitor_smtp_failure_leaves_checkpoint_uncommitted(graph, mail_environment, clock, monkeypatch, tmp_path):
    monkeypatch.setenv("ALERTISSIMO_SMTP_HOST", "relay.example.org")
    checkpoint = tmp_path / "state.json"
    source = f"object {IDS[0]} from ztf via alerce\nmonitor batch 15min\nnotify email to me"

    def offline(*args, **kwargs):
        raise OSError("SMTP relay unavailable")

    monkeypatch.setattr(api.smtplib, "SMTP", offline)
    with pytest.raises(OSError, match="SMTP relay unavailable"):
        next(api.monitor_dsl(source, executor=Broker(), graph=graph, state_path=checkpoint))
    assert not checkpoint.exists()


def test_cli_routes_dry_run_and_output_directory(tmp_path, monkeypatch, capsys):
    program = tmp_path / "example.dsl"
    program.write_text("objects from ztf via alerce\nnotify email to me")
    directory = tmp_path / "previews"
    calls = []

    class Result:
        def to_json(self):
            return "{}"

    def execute(source, **kwargs):
        calls.append((source, kwargs))
        return Result()

    monkeypatch.setattr(api, "execute_dsl", execute)
    api._main([str(program), "--dry-run", "--email-directory", str(directory)])
    assert calls == [(program.read_text(), {"name": "example", "continue_from": None,
                                            "dry_run": True, "email_directory": directory})]
    assert capsys.readouterr().out == "{}\n"
