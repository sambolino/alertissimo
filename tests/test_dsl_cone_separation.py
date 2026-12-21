"""Cone distances are local, broker-specific, and available during selection."""

import pytest

from alertissimo import api
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.data_layer.transforms.astropy import angular_separation_arcsec
from alertissimo.orchestration.matching.match import _summary_positions
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity


FIRST, SECOND = "ZTF20aaaaaaa", "ZTF20bbbbbbb"
CENTRE = 10.0


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


class BrokerRows:
    def __init__(self, positions):
        self.positions = positions
        self.calls = []

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        self.calls.append((broker, origin, endpoint, dict(params)))
        rows = self.positions[broker, origin]
        payload = [self.row(broker, origin, endpoint, oid, ra, dec, epoch) for oid, ra, dec, epoch in rows]
        if broker == "alerce" and origin == "ztf":
            payload = {"items": payload}
        if broker == "lasair" and origin == "lsst" and endpoint == "cone":
            payload = {"objects": payload, "count": len(payload)}
        return ExecutionResult(payload, InternalExecutionProvenance(
            InternalExecutionId(f"cone-test:{len(self.calls)}"), broker, origin, endpoint,
            params=dict(params), status="success",
        ))

    @staticmethod
    def row(broker, origin, endpoint, oid, ra, dec, epoch):
        if broker == "alerce":
            assert endpoint == "query_objects"
            return {"oid": oid, "meanra": ra, "meandec": dec, "lastmjd": epoch}
        if broker == "antares":
            assert endpoint == "cone_search"
            identity = ({"ztf_object_id": oid} if origin == "ztf"
                        else {"survey": {"lsst": {"dia_object_id": [int(oid)]}}})
            return {"locus_id": f"ANT{oid}", "ra": ra, "dec": dec, "properties": identity}
        if broker == "fink":
            assert endpoint == "conesearch"
            if origin == "ztf":
                return {"i:objectId": oid, "i:ra": ra, "i:dec": dec, "i:jd": epoch + 2400000.5,
                        "v:separation_degree": 42.0}
            return {"r:diaObjectId": int(oid), "r:ra": ra, "r:dec": dec,
                    "r:lastDiaSourceMjdTai": epoch, "v:separation_degree": 42.0}
        assert broker == "lasair"
        if endpoint == "cone":
            return {"object": oid, "separation": 42.0}
        assert endpoint == "query"
        if origin == "ztf":
            return {"objectId": oid, "ramean": ra, "decmean": dec, "jdmax": epoch + 2400000.5}
        return {"diaObjectId": int(oid), "ra": ra, "decl": dec, "lastDiaSourceMjdTai": epoch}


def source(origin, brokers):
    return f"objects from {origin} via {brokers}\ninside ({CENTRE}, 0, 30arcsec)"


def separations(portfolio):
    return {record.semantic_type.partition(":")[2]: record for record in portfolio.records
            if record.semantic_type.startswith("summary@alertissimo:")}


@pytest.mark.parametrize("origin,oid", [("ztf", FIRST), ("lsst", "123")])
@pytest.mark.parametrize("broker", ["alerce", "antares", "fink", "lasair"])
def test_all_cone_routes_use_their_own_summary_position(graph, origin, oid, broker):
    rows = {(broker, origin): [(oid, CENTRE + 0.13 / 3600, 0.0, 61200.0)]}
    executor = BrokerRows(rows)
    result = api.execute_dsl(source(origin, broker), graph=graph, executor=executor, continue_from=None)

    [portfolio] = result.portfolios
    [record] = separations(portfolio).values()
    assert record.semantic_type == f"summary@alertissimo:{broker}"
    assert record.get("separation.total") == pytest.approx(0.13, abs=1e-10)
    assert record.get("separation.reference") == "ICRS (RA 10.0 deg, Dec 0.0 deg)"
    assert broker in record.get("separation.method")
    [edge] = [edge for edge in portfolio.edges if edge.subject == record.internal_record_id]
    [parent] = [item for item in portfolio.records if item.internal_record_id == edge.target]
    assert edge.edge_type == "--derived_from-->"
    assert parent.semantic_type == f"summary@{origin}:{broker}" and parent.internal_source is not None
    assert parent.get("position.ra") == rows[broker, origin][0][1]

    count = len(executor.calls)
    replay = normalize_workflow_execution(result.staged.execution)
    assert separations(replay.steps[0].portfolios[0])[broker].fields == record.fields
    assert len(executor.calls) == count
    if broker == "fink":
        assert parent.get("provenance.position_basis") == "representative_detection"
        assert _summary_positions(portfolio) == ()
        assert result.staged.execution.steps[0].executions[0].payload[0]["v:separation_degree"] == 42.0
    if broker == "lasair":
        raw = result.staged.execution.steps[0].executions[0].payload
        assert (raw["objects"] if origin == "lsst" else raw)[0]["separation"] == 42.0


def test_multi_broker_where_filter_order_and_continuation(graph):
    executor = BrokerRows({
        ("alerce", "ztf"): [(FIRST, CENTRE + 0.1 / 3600, 0.0, 61200.0),
                            (SECOND, CENTRE + 1.5 / 3600, 0.0, 61201.0)],
        ("lasair", "ztf"): [(FIRST, CENTRE + 0.8 / 3600, 0.0, 61200.0),
                            (SECOND, CENTRE + 0.2 / 3600, 0.0, 61201.0)],
    })
    program = source("ztf", "alerce,lasair")
    sorting = "\norder by summary@alertissimo:lasair.separation.total"
    result = api.execute_dsl(program + sorting, graph=graph, executor=executor, continue_from=None)
    ordered = api.apply_result_view(result.portfolios, result.view)
    assert [summary_object_identity(item) for item in ordered] == [("ztf", SECOND), ("ztf", FIRST)]
    near = separations(ordered[0])
    assert near["lasair"].get("separation.total") == pytest.approx(0.2)
    assert near["alerce"].get("separation.total") == pytest.approx(1.5)

    calls = tuple(executor.calls)
    filtered = api.execute_dsl("filter summary@alertissimo:alerce.separation.total < 500mas", graph=graph,
                               executor=executor, continue_from=result)
    assert [summary_object_identity(item) for item in filtered.portfolios] == [("ztf", FIRST)]
    assert tuple(executor.calls) == calls
    literal = filtered.to_dict()["workflow"]["steps"][-1]["predicate"]["right"]
    assert literal["value"] == pytest.approx(0.5)
    assert literal["authored_literal"] == "500mas"

    where = api.execute_dsl(program + "\nwhere summary@alertissimo:lasair.separation.total < 0.5",
                            graph=graph, executor=executor, continue_from=None)
    assert [step.op for step in where.workflow.steps] == ["cone_search", "filter"]
    assert [summary_object_identity(item) for item in where.portfolios] == [("ztf", SECOND)]
    assert len(executor.calls) == 2 * len(calls)


def test_missing_and_conflicting_positions_leave_the_distance_unknown(graph):
    executor = BrokerRows({
        ("alerce", "ztf"): [(FIRST, CENTRE, None, 61200.0), (SECOND, CENTRE, 0.0, 61200.0),
                            (SECOND, CENTRE + 0.1 / 3600, 0.0, 61201.0)],
    })
    result = api.execute_dsl(source("ztf", "alerce"), graph=graph, executor=executor, continue_from=None)
    assert len(result.portfolios) == 2
    assert all(not separations(portfolio) for portfolio in result.portfolios)


def test_great_circle_is_stable_for_tiny_wraparound_and_antipodal_separations():
    close_ra = 18.0 + 1e-10
    assert angular_separation_arcsec((18.0, 0), (close_ra, 0)) == pytest.approx((close_ra - 18.0) * 3600)
    assert angular_separation_arcsec((359.99999, 0), (0, 0)) == pytest.approx(0.036)
    assert angular_separation_arcsec((61, 90), (241, -90)) == pytest.approx(648000)


def test_continuation_with_a_cone_captured_before_the_summary_query(graph):
    executor = BrokerRows({("lasair", "lsst"): [("123", CENTRE, 0.0, 61200.0)]})
    program = source("lsst", "lasair")
    validation = api.validate_dsl(program, graph=graph, continue_from=None)
    run = validation.plan
    old_step = run.steps[0].model_copy(update={"endpoint_plans": run.steps[0].endpoint_plans[:1]})
    old_run = run.model_copy(update={"steps": (old_step,)})
    prior = api._execute_compilation(program, validation.surface, validation.compilation, graph,
                                      None, executor, run=old_run)
    assert len(prior.portfolios) == 1 and not separations(prior.portfolios[0])
    continued = api.execute_dsl("order by summary@alertissimo:lasair.separation.total", graph=graph,
                                executor=executor, continue_from=prior)
    assert continued.portfolios == prior.portfolios
    assert [call[2] for call in executor.calls] == ["cone"]


def test_cone_where_runs_before_latest(graph):
    executor = BrokerRows({("alerce", "ztf"): [
        (FIRST, CENTRE + 1.5 / 3600, 0.0, 61201.0),
        (SECOND, CENTRE + 0.1 / 3600, 0.0, 61200.0),
    ]})
    program = source("ztf", "alerce") + "\nwhere summary@alertissimo:alerce.separation.total < 0.5\nlatest 1"
    result = api.execute_dsl(program, graph=graph, executor=executor, continue_from=None)
    assert [summary_object_identity(item) for item in result.portfolios] == [("ztf", SECOND)]
    assert result.workflow.steps[0].selection.after_step == 1
