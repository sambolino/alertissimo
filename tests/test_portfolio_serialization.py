import json

from alertissimo.data_layer.representations import (
    InternalEdgeId,
    InternalExecutionId,
    InternalExecutionProvenance,
    InternalPortfolioId,
    InternalRecordId,
    InternalRecordSource,
    Portfolio,
    SemanticEdge,
    SemanticRecord,
)
from alertissimo.data_layer.runtime.serialization import portfolio_to_dict, portfolio_to_json


def test_portfolio_serialization_is_plain_and_excludes_raw_payload():
    execution_id = InternalExecutionId("exec:1")
    execution = InternalExecutionProvenance(execution_id, "lasair", "ztf", "object", {"objectId": "ZTF1"}, status="success")
    record = SemanticRecord(InternalRecordId("record:1"), "summary@ztf:lasair", {"identity.object_id": "ZTF1"}, InternalRecordSource(execution_id, "object", "."))
    portfolio = Portfolio(InternalPortfolioId("portfolio:1"), (record,), executions=(execution,))
    result = portfolio_to_dict(portfolio)
    assert result["internal_portfolio_id"] == "portfolio:1"
    assert isinstance(result["records"][0]["fields"], dict)
    assert result["executions"][0]["internal_execution_id"] == "exec:1"
    assert "raw_provider_payload" not in result
    assert json.loads(portfolio_to_json(portfolio)) == result


def test_historical_record_receipts_are_not_renamed_when_serialized():
    for semantic_type, fields in (
        ("crossmatch@ned:alerce", {"redshift.value": 0.002058, "position.ra_error": 0.0001,
                                  "distance.estimate.geometric.value": 12.0}),
        ("crossmatch@gaia_dr3:antares", {"classification.assessment.gaia_dsc_star.probability": 0.99}),
        ("crossmatch@gaia_dr3_variability:antares", {"classification.assessment.gaia_variability.class": "RS",
                                                  "classification.assessment.gaia_variability.method": "nTransits:5+"}),
        ("crossmatch@allwise:antares", {"photometry.W4.mag": 9.076, "photometry.W4.mag.error": 0.0}),
        ("crossmatch@twomass_psc:antares", {"photometry.J.mag.error": 0.019999999552965164}),
        ("crossmatch@gsc:antares", {"identity.object_id": 20, "position.ra": 51.8481426196701}),
    ):
        record = SemanticRecord(InternalRecordId("record:historical"), semantic_type, fields)
        portfolio = Portfolio(InternalPortfolioId("portfolio:historical"), (record,))
        assert portfolio_to_dict(portfolio)["records"][0]["fields"] == fields
        assert json.loads(portfolio_to_json(portfolio))["records"][0]["fields"] == fields
        assert dict(record.fields) == fields


def test_native_python_client_parameters_serialize_as_stable_text():
    class NativeCoordinate:
        def __str__(self):
            return "ICRS(124.88deg,-6.02deg)"

    execution = InternalExecutionProvenance(
        InternalExecutionId("exec:native"),
        "antares",
        "ztf",
        "cone_search",
        {"center": NativeCoordinate(), "radius": 1.0},
        status="success",
    )
    portfolio = Portfolio(
        InternalPortfolioId("portfolio:native"),
        executions=(execution,),
    )

    result = portfolio_to_dict(portfolio)
    assert result["executions"][0]["params"] == {
        "center": "ICRS(124.88deg,-6.02deg)",
        "radius": 1.0,
    }
    assert json.loads(portfolio_to_json(portfolio)) == result


def test_record_edge_serialization_keeps_existing_endpoint_keys():
    first = SemanticRecord(InternalRecordId("record:1"), "summary@ztf:lasair", {})
    second = SemanticRecord(InternalRecordId("record:2"), "measurement@ztf:lasair", {})
    edge = SemanticEdge(
        InternalEdgeId("edge:record"),
        "--association--",
        first.internal_record_id,
        second.internal_record_id,
    )

    result = portfolio_to_dict(
        Portfolio(InternalPortfolioId("portfolio:1"), (first, second), (edge,))
    )["edges"][0]

    assert result["subject_record_id"] == "record:1"
    assert result["target_record_id"] == "record:2"
    assert "subject_portfolio_id" not in result
    assert "target_portfolio_id" not in result


def test_portfolio_edge_serialization_uses_portfolio_endpoint_keys():
    local = InternalPortfolioId("portfolio:galaxy")
    edge = SemanticEdge(
        InternalEdgeId("edge:portfolio"),
        "--spatially_near--",
        local,
        InternalPortfolioId("portfolio:star"),
        {"angular_separation": 0.7},
    )

    result = portfolio_to_dict(Portfolio(local, edges=(edge,)))["edges"][0]

    assert result["subject_portfolio_id"] == "portfolio:galaxy"
    assert result["target_portfolio_id"] == "portfolio:star"
    assert result["fields"] == {"angular_separation": 0.7}
    assert "subject_record_id" not in result
    assert "target_record_id" not in result


def test_pre_case_fix_alerce_receipts_keep_their_folded_output_paths():
    fields = {'assessment.snia.class': 'SNIa', 'assessment.snia.probability': 0.0082}
    record = SemanticRecord(InternalRecordId('historical:folded'), 'classification@lc_classifier:alerce', fields)
    portfolio = Portfolio(InternalPortfolioId('historical:folded'), (record,))
    assert portfolio_to_dict(portfolio)['records'][0]['fields'] == fields
    assert json.loads(portfolio_to_json(portfolio))['records'][0]['fields'] == fields


def test_pre_ned_completed_fields_are_never_rewritten_into_new_containers():
    fields = {'distance.estimate.cosmological': 120.0, 'photometry.unbanded.mag': 19.27,
              'kinematics': 'raw legacy scalar', 'morphology': 'legacy code'}
    record = SemanticRecord(InternalRecordId('historical:ned'), 'crossmatch@ned:antares', fields)
    portfolio = Portfolio(InternalPortfolioId('historical:ned'), (record,))
    assert portfolio_to_dict(portfolio)['records'][0]['fields'] == fields
    assert json.loads(portfolio_to_json(portfolio))['records'][0]['fields'] == fields


def test_completed_query_context_offsets_remain_in_historical_receipts():
    fields = {'identity.object_id': 'old', 'separation.from_search_center': 0.0}
    record = SemanticRecord(InternalRecordId('historical:query-offset'), 'crossmatch@ned:antares', fields)
    portfolio = Portfolio(InternalPortfolioId('historical:query-offset'), (record,))
    assert portfolio_to_dict(portfolio)['records'][0]['fields'] == fields
    assert json.loads(portfolio_to_json(portfolio))['records'][0]['fields'] == fields


def test_loading_v46_intent_leaves_native_execution_parameters_in_portfolio_receipts():
    from alertissimo.orchestration.ir import WorkflowIRV46

    text = "  SELECT objects.objectId\nFROM objects "
    portfolio = Portfolio(InternalPortfolioId("native"), executions=(InternalExecutionProvenance(
        InternalExecutionId("exec:native"), "lasair", "ztf", "query",
        {"query": text}, status="success",
    ),))
    before = portfolio_to_json(portfolio)
    upgraded = WorkflowIRV46.model_validate({"dsl_version": 45, "steps": [{
        "op": "sql_query", "semantic_type": "summary", "query": text,
        "sources": [{"broker": "lasair", "origin": "ztf"}],
    }]})

    assert upgraded.steps[0].where.text == text
    assert portfolio_to_json(portfolio) == before
    assert json.loads(before)["executions"][0]["params"]["query"] == text
