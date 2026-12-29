"""Exercise file formats through the public DSL execution entry point."""

import csv
import json

from astropy.table import Table
import pytest

from alertissimo import api
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph


FIRST, SECOND = "ZTF20aaaaaaa", "ZTF20bbbbbbb"
LOOKUP = f"objects {FIRST},{SECOND} from ztf via alerce"
POSITION = "summary@ztf:alerce.position.ra"
EPOCH = "summary@ztf:alerce.time.last_mjd"


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


class Broker:
    def __init__(self):
        self.calls = []

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        if endpoint == "query_objects":
            self.calls.append(endpoint)
            payload = {"items": [{"oid": FIRST, "meanra": 10.0, "meandec": 2.0, "lastmjd": 61200.1}]}
        else:
            oid = params["oid"]
            self.calls.append(oid)
            if endpoint == "query_lightcurve":
                payload = {"detections": [{"oid": oid, "candid": 1, "fid": 1,
                                           "mjd": 61200.1, "magpsf": 18.0, "sigmapsf": 0.1}],
                           "non_detections": []}
            elif endpoint == "query_forced_photometry":
                payload = []
            else:
                assert endpoint == "query_object"
                payload = {"oid": oid, "meanra": 10.0 if oid == FIRST else 21.0, "meandec": 2.0,
                           "lastmjd": 61200.1, "unmapped_payload": "provider-only"}
        return ExecutionResult(payload, InternalExecutionProvenance(
            InternalExecutionId(f"export:{len(self.calls)}"), broker, origin, endpoint,
            params=dict(params), status="success",
        ))


def test_export_formats_share_ordered_final_portfolios(tmp_path, graph):
    paths = {name: tmp_path / name for name in ("json", "jsonl", "csv", "ecsv", "watchlist-csv")}
    clauses = "\n".join(f"export as {name} to {json.dumps(str(path))}" for name, path in paths.items())
    source = (f"{LOOKUP}\nwhere summary.position.ra > 0\nfilter summary.time.last_mjd > 60000\n"
              f"order by summary.position.ra desc\n{clauses}")
    executor = Broker()
    result = api.execute_dsl(source, continue_from=None, graph=graph, executor=executor)

    assert sorted(executor.calls) == [FIRST, SECOND]
    document = json.loads(paths["json"].read_text())
    citations = document.pop("citations")
    assert citations == json.loads(api.cite_run(result, format="json"))
    assert document == result.to_dict()
    assert len(document["portfolios"]) == 2
    assert "provider-only" not in paths["json"].read_text()
    assert [json.loads(line) for line in paths["jsonl"].read_text().splitlines()] == document["portfolios"]
    with paths["csv"].open(newline="") as stream:
        records = list(csv.DictReader(stream))
    assert records == [
        {"survey": "ztf", "object_id": oid, "ra": ra, "dec": "2.0", POSITION: ra, EPOCH: "61200.1"}
        for oid, ra in ((SECOND, "21.0"), (FIRST, "10.0"))
    ]
    table = Table.read(paths["ecsv"], format="ascii.ecsv")
    assert list(table["object_id"]) == [SECOND, FIRST]
    assert list(table[POSITION]) == [21.0, 10.0]
    assert str(table[POSITION].unit) == "deg"
    assert table.meta["ontology_units"][EPOCH] == "mjd"
    assert paths["watchlist-csv"].read_text().splitlines() == [f"21.0,2.0,{SECOND},2", f"10.0,2.0,{FIRST},2"]


@pytest.mark.parametrize("continuation", [False, True])
def test_empty_export_retains_columns_and_default_filename(tmp_path, monkeypatch, graph, continuation):
    monkeypatch.chdir(tmp_path)
    source = f"{LOOKUP}\nfilter summary.position.ra > 100"
    exports = "export as csv\nexport as ecsv"
    executor = Broker()
    if continuation:
        parent = api.execute_dsl(source, continue_from=None, graph=graph, executor=executor)
        result = api.execute_dsl(exports, continue_from=parent, graph=graph, executor=executor)
    else:
        result = api.execute_dsl(f"{source}\n{exports}", continue_from=None, graph=graph, executor=executor)

    assert sorted(executor.calls) == [FIRST, SECOND]
    assert not result.portfolios
    assert (tmp_path / "alertissimo.csv").read_text() == f"survey,object_id,ra,dec,{POSITION}\n"
    table = Table.read(tmp_path / "alertissimo.ecsv", format="ascii.ecsv")
    assert not len(table) and str(table[POSITION].unit) == "deg"


@pytest.mark.parametrize(("source", "columns"), [
    ("objects from ztf via alerce\ninside (10, 2, 10arcsec)\nfilter summary.position.ra > 100", [POSITION]),
    (f"object {FIRST} from ztf via alerce\nfetch lightcurve where any points.photometry.g.psf.mag < 10mag",
     ["lightcurve@ztf:alerce.points", "lightcurve@ztf:alerce.points.photometry.g.psf.mag"]),
])
def test_empty_export_resolves_columns_from_filtered_retrievals(tmp_path, graph, source, columns):
    output = tmp_path / "filtered.csv"
    result = api.execute_dsl(f'{source}\nexport as csv to "{output}"',
                             continue_from=None, graph=graph, executor=Broker())

    assert not result.portfolios
    assert output.read_text() == ",".join(["survey", "object_id", "ra", "dec", *columns]) + "\n"


def test_incremental_export_preserves_an_existing_output(tmp_path, graph):
    executor = Broker()
    initial = tmp_path / "initial.json"
    final = tmp_path / "final.jsonl"
    first = api.execute_dsl(f'{LOOKUP}\nexport as json to "{initial}"',
                            continue_from=None, graph=graph, executor=executor)
    initial.write_text("unchanged by continuation")
    second = api.execute_dsl(f'filter summary.position.ra > 15\nexport as jsonl to "{final}"',
                             continue_from=first, graph=graph, executor=executor)
    assert sorted(executor.calls) == [FIRST, SECOND]
    assert len(second.portfolios) == 1
    assert initial.read_text() == "unchanged by continuation"
    assert [json.loads(line) for line in final.read_text().splitlines()] == second.to_dict()["portfolios"]


def test_duplicate_destinations_fail_before_provider_calls(tmp_path, graph):
    output = tmp_path / "same"
    executor = Broker()
    source = f'{LOOKUP}\nexport as json to "{output}"\nexport as csv to "{output}"'
    with pytest.raises(ValueError, match="export destination conflicts"):
        api.execute_dsl(source, continue_from=None, graph=graph, executor=executor)
    assert not executor.calls and not output.exists()
