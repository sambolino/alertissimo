"""ANTARES/LSST: complete identified TAI histories, offline native iterators."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionPolicy, RegistryEndpointExecutor
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.orchestration.normalization import (
    SearchSelectionError, TimeSelectionError, normalize_workflow_execution, summary_object_identity,
)
from alertissimo.orchestration.runtime import WorkflowExecutionError, WorkflowRun

FIXTURES = Path(__file__).parent / "fixtures/antares/lsst"
NATIVE = json.loads((FIXTURES / "get_by_lsst_dia_object_id.json").read_text())
ALERTS = json.loads((FIXTURES / "alerts.json").read_text())
NOW = datetime(2020, 6, 20, tzinfo=timezone.utc)
SECOND = 1 / 86400
HISTORY = {"A": [59018., 59019.5, 59021.], "B": [59018., 59022.],
           "C": [59019.2, 59020.], "D": [59018., 59019.8],
           "inside": [59020. - 20 * SECOND], "outside": [59020. + 20 * SECOND]}
IDS = {name:str(170587117485817955 + i) for i,name in enumerate(HISTORY)}


class Locus(SimpleNamespace):
    @property
    def lightcurve(self):
        raise AssertionError("the selected lightcurve is not complete history evidence")


def locus(oid, dates=(), *, locus_id=None):
    properties = deepcopy(NATIVE["properties"])
    properties["survey"] = {"lsst":{"dia_object_id":[int(oid)]}}
    alerts = []
    for i,date in enumerate(dates):
        props = deepcopy(ALERTS[0]["properties"])
        props.update(lsst_diaSource_diaSourceId=int(oid)+i, lsst_diaSource_diaObjectId=int(oid),
                     lsst_diaObject_diaObjectId=int(oid), lsst_diaSource_midpointMjdTai=date+37*SECOND,
                     ant_mag=20., ant_magerr=.1)
        alerts.append(SimpleNamespace(alert_id=f"lsst:{int(oid)+i}", mjd=date+37*SECOND, properties=props))
    return Locus(locus_id=locus_id or "ANT-"+oid, properties=properties,
                 ra=50., dec=37., alerts=alerts, catalog_objects={})


class Client:
    def __init__(self, population=None, *, failure=None, foreign=False):
        self.population = deepcopy(HISTORY if population is None else population)
        self.failure, self.foreign, self.calls = failure, foreign, []

    def roots(self):
        # Deliberately not in LSST detection-recency order.
        for name in self.population:
            yield locus(IDS[name])
        if self.foreign:
            yield Locus(locus_id="ANT-ztf-only", ra=50., dec=37.,
                        properties={"ztf_object_id":"ZTF20aaaaaaa"}, alerts=[], catalog_objects={})

    def search(self, query):
        self.calls.append(("search", deepcopy(query)))
        assert "properties.survey.lsst.dia_object_id" in json.dumps(query)
        assert "dia_object_id.0" not in json.dumps(query)
        yield from self.roots()

    def cone_search(self, center, radius):
        self.calls.append(("cone_search", (center.ra.deg, center.dec.deg, radius.arcsec)))
        yield from self.roots()

    def get_by_lsst_dia_object_id(self, lsst_object_id):
        self.calls.append(("get_by_lsst_dia_object_id", lsst_object_id))
        if self.failure == "request":
            raise RuntimeError("controlled history failure")
        if self.failure == "null":
            return None
        name = next(n for n in self.population if IDS[n] == lsst_object_id)
        result = locus(lsst_object_id, self.population[name])
        if self.failure == "missing":
            del result.alerts
        elif self.failure == "identity":
            result.alerts[0].properties.pop("lsst_diaSource_diaSourceId")
        elif self.failure == "time":
            result.alerts[0].properties["lsst_diaSource_midpointMjdTai"] = None
        elif self.failure == "response_identity":
            result.properties["survey"]["lsst"]["dia_object_id"] = [999]
        elif self.failure == "partition":
            result.locus_id = "ANT-unrelated"
        return result


def engine(monkeypatch, client, *, budget=1000):
    monkeypatch.setitem(sys.modules,"antares_client.search",SimpleNamespace(
        search=client.search, cone_search=client.cone_search,
        get_by_lsst_dia_object_id=client.get_by_lsst_dia_object_id))
    return RegistryEndpointExecutor(policy=ExecutionPolicy(1000,3,Path("controlled-antares-policy"),200,budget,1000))


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    from astropy.utils import data, iers
    monkeypatch.setattr("alertissimo.data_layer.execution.antares._with_catalogue_matches", lambda locus: locus)
    def forbidden(*args,**kwargs):
        pytest.fail("offline temporal test attempted network access")
    monkeypatch.setattr("urllib.request.urlopen",forbidden)
    monkeypatch.setattr(data,"download_file",forbidden)
    monkeypatch.setattr(iers.iers,"download_file",forbidden)


def program(mode="", *, cone=False, latest=None):
    return ("objects from lsst via antares\n" + ("inside (50,37,5arcsec)\n" if cone else
            "where summary.position.ra >= 50 and summary.position.ra <= 51\n") +
            (mode+" " if mode else "") + "within 1d\n" +
            (f"latest {latest}\n" if latest else ""))


def ids(portfolios):
    return {summary_object_identity(p)[1] for p in portfolios}


@pytest.mark.parametrize("cone",[False,True])
@pytest.mark.parametrize("mode,names",[("",("A","C","D","inside")),("first",("C","inside")),("last",("C","D","inside"))])
def test_tai_windows_reduce_only_this_surveys_identified_full_history(graph,monkeypatch,cone,mode,names):
    client = Client(foreign=True)
    runner = engine(monkeypatch,client)
    source = program(mode,cone=cone)
    assert validate_dsl(source,graph=graph,continue_from=None).is_runnable
    result = execute_dsl(source,graph=graph,executor=runner,reference_time=NOW,continue_from=None)
    assert ids(result.portfolios) == {IDS[n] for n in names}
    proof = result.run.steps[0].endpoint_plans[0].time_selection
    assert proof.time_scale == "tai" and proof.complete
    assert proof.response_identity == "properties.survey.lsst.dia_object_id.0"
    assert proof.reduction == ({"first":"min","last":"max"}.get(mode))
    for p in result.portfolios:
        name = next(n for n in HISTORY if IDS[n] == summary_object_identity(p)[1])
        dates = {r.get("time.mjd") for r in p.records if r.semantic_type=="measurement@lsst:antares"}
        assert dates == {d+37*SECOND for d in HISTORY[name]}
    assert all(v in IDS.values() for name,v in client.calls if name=="get_by_lsst_dia_object_id")
    calls = deepcopy(client.calls)
    replay = normalize_workflow_execution(result.staged.execution,graph=graph)
    assert ids(replay.steps[0].portfolios) == ids(result.portfolios) and client.calls == calls
    assert WorkflowRun.model_validate_json(result.run.model_dump_json()) == result.run


@pytest.mark.parametrize("cone",[False,True])
@pytest.mark.parametrize("mode,winner",[("","A"),("first","C"),("last","C")])
def test_latest_ranks_temporal_survivors_then_continuation_never_refills(graph,monkeypatch,cone,mode,winner):
    client = Client()
    runner = engine(monkeypatch,client)
    result = execute_dsl(program(mode,cone=cone,latest=1),graph=graph,executor=runner,
                         reference_time=NOW,continue_from=None)
    assert ids(result.portfolios) == {IDS[winner]}
    assert result.run.steps[0].latest_walk is None
    assert result.run.steps[0].endpoint_plans[0].latest_selection.history.time_scale == "tai"
    calls = deepcopy(client.calls)
    child = execute_dsl("with lightcurve via antares\n",graph=graph,executor=runner,
                        reference_time=NOW+timedelta(days=2),continue_from=result)
    assert ids(child.portfolios) == {IDS[winner]}
    # Latest is a candidate barrier: an explicit later Get may make a fresh
    # request, but it must target only the selected object and never rediscover.
    assert client.calls[len(calls):] == [("get_by_lsst_dia_object_id", IDS[winner])]
    calls = deepcopy(client.calls)
    empty = execute_dsl("filter summary.position.ra > 99\n",graph=graph,executor=runner,continue_from=child)
    assert empty.portfolios == () and client.calls == calls
    assert ids(normalize_workflow_execution(result.staged.execution,graph=graph).steps[0].portfolios) == {IDS[winner]}


@pytest.mark.parametrize("cone",[False,True])
def test_unwindowed_latest_uses_full_history_not_mixed_index_order(graph,monkeypatch,cone):
    client = Client(foreign=True)
    source = program(cone=cone,latest=2).replace("within 1d\n", "")
    result = execute_dsl(source,graph=graph,executor=engine(monkeypatch,client),continue_from=None)
    assert [summary_object_identity(p)[1] for p in result.portfolios] == [IDS["B"],IDS["A"]]
    assert len([v for n,v in client.calls if n=="get_by_lsst_dia_object_id"]) == len(HISTORY)


@pytest.mark.parametrize("cone",[False,True])
@pytest.mark.parametrize("failure",["missing","identity","time","response_identity","partition","null"])
def test_latest_never_hides_unknown_or_wrong_locus_history(graph,monkeypatch,cone,failure):
    client = Client(population={"A":HISTORY["A"]},failure=failure)
    with pytest.raises((TimeSelectionError,SearchSelectionError)):
        execute_dsl(program(cone=cone,latest=1),graph=graph,executor=engine(monkeypatch,client),
                    reference_time=NOW,continue_from=None)


def test_history_budget_fails_before_an_extra_call(graph,monkeypatch):
    client = Client()
    with pytest.raises(WorkflowExecutionError,match="narrow your search"):
        execute_dsl(program(latest=1),graph=graph,executor=engine(monkeypatch,client,budget=1),
                    reference_time=NOW,continue_from=None)


def test_original_capture_is_usable_as_identified_tai_history(graph,monkeypatch):
    class Captured(Client):
        def get_by_lsst_dia_object_id(self,lsst_object_id):
            self.calls.append(("get_by_lsst_dia_object_id",lsst_object_id))
            return Locus(**{**deepcopy(NATIVE), "alerts":[SimpleNamespace(**deepcopy(a)) for a in ALERTS],
                            "catalog_objects":{}})
        def roots(self):
            yield Locus(**{**deepcopy(NATIVE),"alerts":[],"catalog_objects":{}})
    client = Captured()
    lo=min(a['properties']['lsst_diaSource_midpointMjdTai'] for a in ALERTS)-1
    hi=max(a['properties']['lsst_diaSource_midpointMjdTai'] for a in ALERTS)+1
    from alertissimo.data_layer.transforms.temporal import mjd_to_utc
    start=datetime(1858,11,17,tzinfo=timezone.utc)+timedelta(days=mjd_to_utc(lo,"tai"))
    end=datetime(1858,11,17,tzinfo=timezone.utc)+timedelta(days=mjd_to_utc(hi,"tai"))
    source=program(cone=True).replace("1d",f'["{start.isoformat()}","{end.isoformat()}"]')
    result=execute_dsl(source,graph=graph,executor=engine(monkeypatch,client),continue_from=None)
    assert len(result.portfolios)==1
    assert len([r for r in result.portfolios[0].records if r.semantic_type=="measurement@lsst:antares"])==16


def test_equal_recency_uses_survey_object_identity_not_iterator_order(graph,monkeypatch):
    client=Client(population={"C":[59020.],"A":[59020.]})
    result=execute_dsl(program(latest=1).replace("within 1d\n",""),graph=graph,
                       executor=engine(monkeypatch,client),continue_from=None)
    assert ids(result.portfolios)=={IDS["A"]}


def test_global_latest_compares_ztf_utc_and_lsst_tai_from_stored_histories(graph,monkeypatch):
    from test_orchestration_antares_time import NativeClient, IDS as ZTF_IDS
    ztf=NativeClient(ids=ZTF_IDS[:1],histories={ZTF_IDS[0]:[59020.-10*SECOND]},limits=False)
    lsst=Client(population={"inside":HISTORY["inside"]})
    def search(query):
        yield from (lsst.search(query) if "properties.survey.lsst.dia_object_id" in json.dumps(query)
                    else ztf.search(query))
    monkeypatch.setitem(sys.modules,"antares_client.search",SimpleNamespace(
        search=search,get_by_lsst_dia_object_id=lsst.get_by_lsst_dia_object_id,
        get_by_ztf_object_id=ztf.get_by_ztf_object_id))
    source="objects from ztf, lsst via antares\nwhere summary.position.ra >= 50\nlatest 1"
    result=execute_dsl(source,graph=graph,executor=RegistryEndpointExecutor(),continue_from=None)
    assert {summary_object_identity(p) for p in result.portfolios}=={("ztf",ZTF_IDS[0])}
    calls=deepcopy((ztf.calls,lsst.calls))
    assert {summary_object_identity(p) for p in normalize_workflow_execution(
        result.staged.execution,graph=graph).steps[0].portfolios}=={("ztf",ZTF_IDS[0])}
    assert (ztf.calls,lsst.calls)==calls


def test_another_objects_history_cannot_supply_candidate_recency(graph,monkeypatch):
    class SharedHistory(Client):
        def get_by_lsst_dia_object_id(self,lsst_object_id):
            result=super().get_by_lsst_dia_object_id(lsst_object_id)
            result.alerts.extend(locus("999",[59999.]).alerts)
            return result
    client=SharedHistory(population={"A":[59019.5],"C":[59020.]})
    # Preserve the existing ambiguity boundary: never manufacture a winner
    # from a locus history that asserts conflicting object identities.
    with pytest.raises(TimeSelectionError,match="unambiguous identity"):
        execute_dsl(program(latest=1),graph=graph,executor=engine(monkeypatch,client),
                    reference_time=NOW,continue_from=None)
