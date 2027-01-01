"""Request and replay ALeRCE magstats without changing existing object lookups."""

from copy import deepcopy
from email.message import Message
from itertools import count
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.execution.executor import RegistryEndpointExecutor
from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.orchestration.normalization import normalize_workflow_execution


FIXTURES = Path(__file__).parent / "fixtures" / "alerce"


def _fixture(survey, name):
    return json.loads((FIXTURES / survey / f"{name}.json").read_text(encoding="utf-8"))


class RecordedExecutor:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.ids = count()

    def execute(self, *, broker, origin, endpoint, params, headers=None):
        self.calls.append((endpoint, dict(params)))
        assert endpoint in {"query_object", "query_magstats"}
        return ExecutionResult(
            payload=self.rows if endpoint == "query_magstats" else {"oid": params["oid"]},
            execution_provenance=InternalExecutionProvenance(
                InternalExecutionId(f"execution:magstats:{next(self.ids)}"),
                broker, origin, endpoint, params=params,
            ),
        )


@pytest.mark.parametrize(("survey", "oid", "path", "expected"), [
    ("ztf", "ZTF18abbuksn", "photometry.g.psf.mag.mean", 16.074663),
    ("lsst", 170587117485817955, "photometry.g.psf.flux.mean", 2549.438),
])
def test_magstats_recipe_preserves_lookup_receipts_and_supports_replay(survey, oid, path, expected):
    rows = _fixture(survey, "query_magstats")
    original = deepcopy(rows)
    executor = RecordedExecutor(rows)
    source = f"object {oid} from {survey} via alerce\n"
    plain = execute_dsl(source, executor=executor, continue_from=None)
    receipt, = plain.staged.execution.steps[0].executions
    assert receipt.payload == {"oid": oid}
    assert executor.calls == [("query_object", {"oid": oid})]

    child = execute_dsl(f"fetch summary.{path}", executor=executor, continue_from=plain)
    assert executor.calls == [("query_object", {"oid": oid}), ("query_magstats", {"oid": oid})]
    magstats_receipt, = child.staged.execution.steps[1].executions
    assert magstats_receipt.payload == rows == original
    expected_fields = {
        tuple(record.fields.items()) for record in child.portfolios[0].records
        if record.internal_source and record.internal_source.payload_key == "query_magstats"
    }
    assert any(dict(fields).get(path) == expected for fields in expected_fields)
    calls = list(executor.calls)
    replayed = normalize_workflow_execution(child.staged.execution)
    assert {
        tuple(record.fields.items()) for record in replayed.steps[-1].portfolios[0].records
        if record.internal_source and record.internal_source.payload_key == "query_magstats"
    } == expected_fields
    filtered = execute_dsl(f"filter summary.{path} = {expected}", executor=executor, continue_from=child)
    assert len(filtered.portfolios) == 1
    assert executor.calls == calls

    mixed = validate_dsl(
        source + f"fetch summary.{path}\nfetch summary.feature\nfetch summary.position",
        continue_from=None,
    )
    assert [item.endpoint for item in mixed.plan.steps[1].endpoint_plans] == [
        "query_object", "query_features", "query_magstats",
    ]


def test_rubin_magstats_transport_sends_survey_and_integer_identity(monkeypatch):
    rows = _fixture("lsst", "query_magstats")
    requests = []

    class Response:
        status = 200
        headers = Message()

        def __enter__(self):
            self.headers["Content-Type"] = "application/json"
            return self

        def __exit__(self, *exc):
            pass

        def read(self):
            return json.dumps(rows).encode()

    def capture(request):
        requests.append(request)
        return Response()

    monkeypatch.setattr("alertissimo.data_layer.execution.transports.urlopen", capture)
    execution = RegistryEndpointExecutor().execute(
        broker="alerce", origin="lsst", endpoint="query_magstats", params={"oid": rows[0]["oid"]},
    )
    request, = requests
    assert request.method == "GET"
    url = urlsplit(request.full_url)
    assert (url.netloc, url.path) == ("api-lsst.alerce.online", "/magstat_api/magstats")
    assert parse_qs(url.query) == {"survey_id": ["lsst"], "oid": ["170587117485817955"]}
    assert execution.payload == rows


@pytest.mark.parametrize("survey", ["ztf", "lsst"])
def test_alerce_field_ledgers_use_only_reviewed_dispositions(survey):
    ledger = PROVIDERS_ROOT / "alerce" / survey / "unmapped_fields.yaml"
    entries = yaml.safe_load(ledger.read_text())["unmapped"]
    assert {value["reason"] for entry in entries for value in entry.values()} <= {
        "bookkeeping", "redundancy", "unestablished meaning",
        "specialist detail: kept raw, mapped on request",
    }
