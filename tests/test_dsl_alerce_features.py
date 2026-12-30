"""Declared ALeRCE feature versions through the public DSL and stored receipts."""

from collections import Counter
from copy import deepcopy
from email.message import Message
from itertools import count
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from stored_ir_fixtures import v45_snapshot
import yaml
from pydantic import ValidationError

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.execution.executor import RegistryEndpointExecutor
from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.mapping_schema import MappingSchemaError, validate_mapping_file
from alertissimo.data_layer.runtime.record_builder import build_portfolios_from_execution
from alertissimo.dsl import compile_surface_fragment, parse_surface_fragment
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.normalization import normalize_workflow_execution
from tools.audit_payload_mapping_coverage import audit_payload
from scripts.generate_feature_name_hints import generate_hints


ZTFOID = "ZTF18abbuksn"
RUBINOID = 313893021775560722
VERSIONS = {"ztf": "27.5.7a32.dev1", "lsst": "27.9.0"}
FIXTURES = Path(__file__).parent / "fixtures" / "alerce"


class CapturedExecutor:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.ids = count()

    def execute(self, *, broker, origin, endpoint, params):
        self.calls.append((origin, endpoint, dict(params)))
        assert endpoint in {"query_object", "query_features"}
        return ExecutionResult(
            payload=self.rows if endpoint == "query_features" else {"oid": params["oid"]},
            execution_provenance=InternalExecutionProvenance(
                InternalExecutionId(f"execution:feature-fixture:{next(self.ids)}"),
                broker, origin, endpoint, params=params,
            ),
        )


def feature_records(portfolios):
    return [record for portfolio in portfolios for record in portfolio.records
            if record.get("provenance.channel.method") == "feature-step"]


@pytest.mark.parametrize(("origin", "oid", "count_filtered", "count_finite"), [
    ("ztf", ZTFOID, 209, 196),
    ("lsst", RUBINOID, 549, 549),
])
def test_feature_retrieval_uses_exact_version_and_replays_original_receipts(
    origin, oid, count_filtered, count_finite,
):
    rows = json.loads((FIXTURES / origin / "query_features.json").read_text())
    original = deepcopy(rows)
    counts = Counter(row["version"] for row in rows)
    assert counts[VERSIONS[origin]] == count_filtered
    assert counts.total() == (3290 if origin == "ztf" else 550)
    executor = CapturedExecutor(rows)
    source = f"object {oid} from {origin} via alerce\n"
    plain = execute_dsl(source, executor=executor, continue_from=None)
    plain_receipt, = plain.staged.execution.steps[0].executions
    assert plain_receipt.payload == {"oid": oid}
    assert executor.calls == [(origin, "query_object", {"oid": oid})]

    executor.calls.clear()
    qualified_lookup = execute_dsl(source + "where summary.identity.object_id exists",
                                   executor=executor, continue_from=None)
    assert executor.calls == [(origin, "query_object", {"oid": oid})]
    assert [step.op for step in qualified_lookup.workflow.steps] == ["population"]

    executor.calls.clear()
    result = execute_dsl(
        source + "fetch summary.photometry.g.feature.MedianBRP via alerce\n"
        "fetch summary.color.g-r.feature via alerce",
        executor=executor, continue_from=None,
    )
    assert result.workflow.dsl_version == 50
    assert executor.calls == [
        (origin, "query_object", {"oid": oid}),
        (origin, "query_features", {"oid": oid, **({"version": "27.9.0"} if origin == "lsst" else {})}),
    ]
    summary, = feature_records(result.portfolios)
    assert summary.semantic_type == f"summary@{origin}:alerce"
    assert summary.get("identity.object_id") == oid
    assert summary.get("provenance.channel.science_version") == VERSIONS[origin]
    feature_fields = {p: v for p, v in summary.fields.items() if "feature." in p}
    assert count_finite == len(feature_fields)
    assert all(type(value) in (int, float) for value in feature_fields.values())
    assert "photometry.g.feature.MedianBRP" in feature_fields
    assert "photometry.g.feature.medianbrp" not in feature_fields
    power_scope = "color.g-r.feature" if origin == "ztf" else "feature"
    assert f"{power_scope}.Power_rate_1_2" in feature_fields
    assert summary.internal_source.payload_index is None
    feature_receipt, = result.staged.execution.steps[1].executions
    assert feature_receipt.payload == original == rows
    assert summary.internal_source.internal_execution_id == feature_receipt.internal_execution_id
    if origin == "lsst":
        pairs = {61: "u-g", 12: "g-r", 23: "r-i", 34: "i-z", 45: "z-y"}
        observed = {f"color.{pairs[row['band']]}.feature.color_variation": row["value"]
                    for row in original if row["name"] == "color_variation"
                    and row["version"] == VERSIONS[origin]}
        assert len(observed) == len(pairs)
        assert {p: feature_fields[p] for p in observed} == observed
        assert "feature.color_variation" not in feature_fields

    calls = list(executor.calls)
    replayed = normalize_workflow_execution(result.staged.execution)
    replayed_summary, = feature_records(replayed.steps[-1].portfolios)
    assert replayed_summary.fields == summary.fields and executor.calls == calls
    child = execute_dsl("filter summary.photometry.g.feature.MedianBRP >= 0",
                        executor=executor, continue_from=result)
    assert len(child.portfolios) == 1 and executor.calls == calls
    report = audit_payload(original, broker="alerce", origin=origin, endpoint="query_features",
                           request_params={"oid": oid})
    assert "Unaccounted leaves: 0" in report
    assert f"Rows excluded by payload selectors: {sum(counts.values()) - count_filtered}" in report


@pytest.mark.parametrize("with_filter", [False, True])
def test_conflicts_are_unknown_on_one_path_per_candidate_and_version(with_filter):
    good = {"fid": 1, "name": "MedianBRP", "value": 0, "version": VERSIONS["ztf"]}
    rows = [good, dict(good), dict(good, value=-1), good,
            dict(good, name="Amplitude", value=-2), dict(good, name="Skipped", value=None),
            dict(good, name="Skipped", value=float("inf")), dict(good, name="Skipped", value=True),
            dict(good, name="OtherVersion", version="27.5.7A32.dev1")]
    executor = CapturedExecutor(rows)
    source = f"objects {ZTFOID}, ZTF17aaabasp from ztf via alerce\nfetch summary.photometry.g.feature"
    if with_filter:
        source += "\nfilter summary.photometry.g.feature.Amplitude = -2"
    result = execute_dsl(source, executor=executor, continue_from=None)
    summaries = feature_records(result.portfolios)
    assert {record.get("identity.object_id") for record in summaries} == {ZTFOID, "ZTF17aaabasp"}
    assert len(summaries) == 2
    for record in summaries:
        assert "photometry.g.feature.MedianBRP" in record.fields
        assert record.get("photometry.g.feature.MedianBRP") is None
        assert record.get("photometry.g.feature.Amplitude") == -2
        assert "photometry.g.feature.Skipped" not in record.fields
        assert "photometry.g.feature.OtherVersion" not in record.fields
    warnings = result.staged.run.steps[1].warnings
    assert len(warnings) == 2
    for oid in (ZTFOID, "ZTF17aaabasp"):
        assert any(all(text in warning for text in (oid, VERSIONS["ztf"], "photometry.g.feature.MedianBRP"))
                   for warning in warnings)
    for condition in ("not summary.photometry.g.feature.MedianBRP = 0",
                      "not exists summary.photometry.g.feature.MedianBRP"):
        selected = execute_dsl("filter " + condition, executor=executor, continue_from=result)
        assert not selected.portfolios
    exact = execute_dsl(source.partition("\nfilter")[0], executor=CapturedExecutor([good, dict(good)]),
                        continue_from=None)
    assert all(record.get("photometry.g.feature.MedianBRP") == 0 for record in feature_records(exact.portfolios))
    assert not exact.staged.run.steps[1].warnings


def test_summary_recipe_scope_and_spelling_hints():
    source = f"object {RUBINOID} from lsst via alerce\n"
    expected = {
        "fetch summary": ["query_object"],
        "fetch summary.feature": ["query_features"],
        "fetch summary.photometry.r.feature": ["query_features"],
        "fetch summary.color.u-g.feature": ["query_features"],
        "fetch summary.position\nfetch summary.color.g-r.feature": ["query_object", "query_features"],
    }
    for request, endpoints in expected.items():
        validation = validate_dsl(source + request, continue_from=None)
        assert [p.endpoint for p in validation.plan.steps[1].endpoint_plans] == endpoints
    for path, hint in (
        ("feature.coordinate_x", "Coordinate_x"),
        ("photometry.g.feature.medianbrp", "MedianBRP"),
        ("color.g-r.feature.Color_variation", "color_variation"),
        ("feature.W1-W2", "W1_W2"),
    ):
        validation = validate_dsl(source + f"fetch summary\nfilter summary@lsst:alerce.{path} > 0",
                                  continue_from=None)
        warning, = validation.semantic.warnings
        assert f"did you mean {hint!r}?" in warning.message
        assert validation.compilation.workflow.steps[-1].condition.left.field_path == path
    syntax = validate_dsl(source + "filter summary.feature.Power_rate_1/2 > 0", continue_from=None)
    assert "feature name 'Power_rate_1/2' has native punctuation; did you mean 'Power_rate_1_2'?" in syntax.parse_error.message
    assert syntax.parse_error.line == 2
    other = validate_dsl(source + "filter summary@lsst:fink.feature.Power_rate_1/2 > 0", continue_from=None)
    assert "did you mean" not in other.parse_error.message
    arithmetic = validate_dsl(source + "filter summary.feature.Power_rate_1_2/2 > 0", continue_from=None)
    assert arithmetic.is_runnable, arithmetic.lowering_error or arithmetic.semantic
    assert arithmetic.compilation.workflow.steps[-1].where.left.operator == "divide"
    bad_pair = validate_dsl(f"object {ZTFOID} from ztf via alerce\nfetch summary.color.u-g.feature",
                            continue_from=None)
    assert not bad_pair.is_runnable
    broad = validate_dsl(source + "fetch summary.photometry", continue_from=None)
    assert [p.endpoint for p in broad.plan.steps[1].endpoint_plans] == ["query_magstats"]
    where = validate_dsl(source + "fetch summary.feature\nwhere summary.feature.Coordinate_x > 0",
                         continue_from=None)
    assert [p.endpoint for p in where.plan.steps[1].endpoint_plans] == ["query_features"]
    assert [step.op for step in where.compilation.workflow.steps] == ["population", "get_summary"]
    raw = v45_snapshot(where.compilation.workflow, 36)
    with pytest.raises(ValidationError, match="requires version 37; recompile"):
        WorkflowIR.model_validate(raw)


@pytest.mark.parametrize("origin,oid,band", [("ztf", ZTFOID, "fid"), ("lsst", RUBINOID, "band")])
@pytest.mark.parametrize("value", [999, 3, None])
def test_where_fetches_features_for_the_declared_version(origin, oid, band, value):
    rows = [{band: 0, "name": "Timespan", "value": 1300, "version": "foreign-version"}]
    if value is not None:
        rows.append({**rows[0], "version": VERSIONS[origin], "value": value})
    executor = CapturedExecutor(rows)
    result = execute_dsl(
        f"object {oid} from {origin} via alerce\nwhere summary@{origin}:alerce.feature.Timespan > 900",
        executor=executor, continue_from=None,
    )
    assert [step.op for step in result.workflow.steps] == ["population", "get_summary"]
    assert result.workflow.steps[1].evidence_for == 1
    assert [endpoint for _, endpoint, _ in executor.calls] == ["query_object", "query_features"]
    expected = 1 if value == 999 else 0
    assert len(result.portfolios) == expected
    assert len(normalize_workflow_execution(result.staged.execution).steps[-1].portfolios) == expected


def test_v36_workflow_migrates_before_adding_a_summary_get():
    lookup = validate_dsl(f"object {ZTFOID} from ztf via alerce", continue_from=None)
    previous = WorkflowIR.model_validate(v45_snapshot(lookup.compilation.workflow, 36))
    filtered = compile_surface_fragment(parse_surface_fragment("filter summary.detection_count > 0"), previous)
    assert filtered.workflow.dsl_version == 50
    with_features = compile_surface_fragment(parse_surface_fragment("fetch summary.feature via alerce"), previous)
    assert with_features.workflow.dsl_version == 50
    assert with_features.workflow.steps[:-1] == previous.steps
    assert with_features.workflow.steps[-1].op == "get_summary"
    assert previous.dsl_version == 50


def test_rubin_feature_route_sends_the_real_rest_query_parameters(monkeypatch):
    requests = []

    class Response:
        status = 200
        headers = Message()

        def __enter__(self):
            self.headers["Content-Type"] = "application/json"
            return self

        def read(self):
            return b"[]"

        def __exit__(self, *exc):
            pass

    def capture(request):
        requests.append(request)
        return Response()

    monkeypatch.setattr("alertissimo.data_layer.execution.transports.urlopen", capture)
    result = RegistryEndpointExecutor().execute(
        broker="alerce", origin="lsst", endpoint="query_features",
        params={"oid": RUBINOID, "version": VERSIONS["lsst"]},
    )
    request, = requests
    url = urlsplit(request.full_url)
    assert request.method == "GET"
    assert (url.netloc, url.path) == ("api-lsst.alerce.online", "/features_api/features")
    assert parse_qs(url.query) == {"survey_id": ["lsst"], "oid": [str(RUBINOID)], "version": ["27.9.0"]}
    assert result.payload == []


@pytest.mark.parametrize(("case", "message"), [
    ("binder", "exactly matching bindings"),
    ("keys", "duplicate YAML key"),
    ("identity", "assembly request_identity"),
    ("unknown_identity", "required singular target_id"),
])
def test_feature_mapping_schema_rejects_invalid_assembly(tmp_path, case, message):
    provider = PROVIDERS_ROOT / "alerce" / "lsst"
    source = (provider / "mappings.yaml").read_text()
    if case == "binder":
        source = source.replace(
            "        bindings:\n          name: {field: name, identifier: preserve_case}\n",
            "        bindings: {}\n", 1,
        )
    elif case == "keys":
        source = source.replace("      request_identity: oid", "      request_identity: oid\n      request_identity: version", 1)
    elif case == "identity":
        source = source.replace("      request_identity: oid\n", "", 1)
    else:
        source = source.replace("      request_identity: oid", "      request_identity: version", 1)
    path = tmp_path / "mappings.yaml"
    path.write_text(source)
    (tmp_path / "endpoints.yaml").write_bytes((provider / "endpoints.yaml").read_bytes())
    with pytest.raises(MappingSchemaError, match=message):
        validate_mapping_file(path)


def test_row_filter_applies_to_ordinary_mappings_and_distinguishes_null_and_missing(tmp_path):
    path = tmp_path / "mappings.yaml"
    path.write_text(yaml.safe_dump({
        "broker": "test", "origin": "lsst",
        "payloads": {"test": {"path": "[]", "object_partition": {"mode": "single"},
                              "row_filter": {"band": 1, "selected": None}}},
        "mappings": {"summary@lsst:test.identity.object_id": ["test#oid"]},
    }))
    rows = [{"oid": 1, "band": 1, "selected": None},
            {"oid": 2, "band": True, "selected": None},
            {"oid": 3, "band": 1.0, "selected": None},
            {"oid": 4, "band": 1},
            {"oid": 5, "band": 1, "selected": "null"}]
    execution = ExecutionResult(rows, InternalExecutionProvenance(
        InternalExecutionId("execution:typed-row-filter"), "test", "lsst", "test",
    ))
    portfolio, = build_portfolios_from_execution(execution, mappings_path=path)
    record, = portfolio.records
    assert record.get("identity.object_id") == 1 and record.internal_source.payload_index == 0
    assert execution.payload == rows


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_feature_names_can_be_regenerated_from_captures(origin):
    provider = PROVIDERS_ROOT / "alerce" / origin
    captures = sorted((FIXTURES / origin).glob("query_features*.json"))
    assert generate_hints(provider / "mappings.yaml", captures) == (provider / "feature_names.yaml").read_text()
