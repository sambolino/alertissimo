"""Crossmatch naming, candidate geometry and receipt-only replay; offline."""
from copy import deepcopy
from itertools import count
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult, EndpointRegistry
from alertissimo.data_layer.execution import transports
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.data_layer.runtime.record_builder import build_portfolios_from_execution
from alertissimo.orchestration.ir import WorkflowIR, ExistsPredicate, FilterStep, GetCrossmatchStep, SemanticReference, Source
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.local_semantics import finalize_local_semantics
from alertissimo.orchestration.runtime import WorkflowExecutionError
from scripts.audit_classifiers import sherlock_catalogue_findings

FIXTURES = Path(__file__).parent / "fixtures/alerce/catshtm"
NGC_CAPTURE = json.loads((FIXTURES / "alerce_catshtm_redshift_ngc4526.json").read_text())
ROWS = NGC_CAPTURE["responses"][0]["payload"]
XMM_CAPTURES = json.loads((FIXTURES / "xmm_repaired.json").read_text())["captures"]
NAMES = {'2MASS':'twomass_psc', '2MASSxsc':'twomass_xsc', 'GAIA/DR1':'gaia_dr1',
         'GAIA/DR2':'gaia_dr2', 'SDSS/DR10':'sdss_dr10', 'NEDz':'ned', 'AAVSO_VSX':'vsx',
         'UCAC4':'ucac4', 'HSCv2':'hsc_v2', 'ROSATfsc':'rosat_fsc', 'FIRST':'first',
         'NVSS':'nvss', 'WISE':'wise_allsky', 'unWISE':'unwise', 'DECaLS':'decals_dr5',
         'UKIDSS':'ukidss_dr10', 'APASS':'apass'}

FOOTPRINT_PROBES = json.loads((FIXTURES / "footprint_probes_20261213.json").read_text())["probes"]
FOOTPRINT_CATALOGUES = [
    ("CRTS_per_var", "crts_periodic_variables", None, None, None),
    ("Cosmos", "cosmos", "Bmag", "e_Bmag", "photometry.B.mag"),
    ("IPHAS", "iphas_dr2", "ha", "haErr", "photometry.Ha.aperture.mag"),
    ("IRACgc", "spitzer_irac_gc", "Mag3.6", "ErrMag3.6", "photometry.IRAC1.mag"),
    ("SAGE", "spitzer_sage", "Mag4.5", "ErrMag4.5", "photometry.IRAC2.mag"),
    ("PTFpc", "ptf_photometric_catalogue", "R_PTF", "errR_PTF", "photometry.R_PTF.mag"),
    ("SpecSDSS", "sdss_dr14_spectroscopic", "modelMag_g", "modelMagErr_g", "photometry.g.mag"),
    ("VISTAviking", "vista_viking", "Ksap3", "e_Ksap3", "photometry.Ks.aperture.mag"),
    ("VSTatlas", "vst_atlas_dr3", "Rap3", "e_Rap3", "photometry.r.aperture.mag"),
    ("VSTkids", "vst_kids_dr3", "gmag", "e_gmag", "photometry.g.mag"),
]

@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def result(payload, origin="ztf", endpoint="catshtm_crossmatch", params=None, eid="fixture"):
    return ExecutionResult(deepcopy(payload), InternalExecutionProvenance(
        InternalExecutionId(eid), "alerce", origin, endpoint, params=params or {}))


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("native,canonical", NAMES.items())
def test_captured_catalogue_keeps_its_own_separation_and_native_identity(origin, native, canonical):
    row = next(row for row in ROWS if native in row)
    portfolio, = build_portfolios_from_execution(result([row], origin, params=NGC_CAPTURE["request"]),
                                                 validate_semantic_model=True)
    record, = [r for r in portfolio.records if r.semantic_type.startswith("crossmatch@")]
    assert record.semantic_type == f"crossmatch@{canonical}:alerce"
    assert record.get("separation.total") == row[native]["distance"]["value"]
    if native == "NEDz":
        assert record.get("redshift") == 0.002058
    if native in {"WISE", "unWISE", "GAIA/DR1", "GAIA/DR2"}:
        assert record.get("identity.object_id") is None
    ra = "MatchRA" if native == "HSCv2" else "RA"
    assert record.get("position.ra") == row[native][ra]["value"]
    assert record.get("search_radius") == NGC_CAPTURE["request"]["radius"]


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("capture,expected", zip(XMM_CAPTURES, (16.02, 1.874)))
def test_repaired_xmm_projects_only_verified_geometry(origin, capture, expected):
    raw = next(row for row in capture["rows"] if "XMM" in row)
    execution = result([raw], origin, params=capture["request"])
    portfolio, = build_portfolios_from_execution(execution, validate_semantic_model=True)
    record, = portfolio.records_of_type("crossmatch@xmm_dr7:alerce")
    assert dict(record.fields) == {
        "position.ra": raw["XMM"]["RA"]["value"],
        "position.dec": raw["XMM"]["DEC"]["value"],
        "separation.total": pytest.approx(expected, abs=0.001),
        "search_radius": capture["request"]["radius"],
    }
    assert execution.payload == [raw]
    assert not build_portfolios_from_execution(result([raw], origin))


def test_legacy_xmm_geometry_is_still_held_and_receipt_stays_intact():
    raw = next(row for row in ROWS if "XMM" in row)
    execution = result([raw], params=XMM_CAPTURES[1]["request"])
    assert not build_portfolios_from_execution(execution)
    assert execution.payload == [raw]


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_catshtm_integral_float_ids_are_exact_strings(origin):
    capture = XMM_CAPTURES[1]
    ids = {"HSCv2": "257111", "UCAC4": "111489645", "APASS": "20150341"}
    for native, expected in ids.items():
        captured = next(row[native] for row in capture["rows"] if native in row)
        raw = [{native: {**captured, **catshtm_geometry(native, capture["request"])}}]
        portfolio, = build_portfolios_from_execution(result(raw, origin, params=capture["request"]))
        record, = portfolio.records_of_type(f"crossmatch@{NAMES[native]}:alerce")
        assert record.get("identity.object_id") == expected
    for raw_value, expected in [(" 00123 ", "00123"), (2**60, str(2**60)), (123.5, None),
                                (float(2**53), None), (True, None)]:
        raw = [{"HSCv2": {**catshtm_geometry("HSCv2", capture["request"]),
                          "MatchID": {"value": raw_value}}}]
        portfolio, = build_portfolios_from_execution(result(raw, origin, params=capture["request"]))
        record, = portfolio.records_of_type("crossmatch@hsc_v2:alerce")
        assert record.get("identity.object_id") == expected


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_catshtm_unit_guards_use_the_same_row_and_keep_both_wise_spellings(origin):
    params = {"ra": 3, "dec": 7, "radius": 10}
    raw = [{"WISE": {**catshtm_geometry("WISE", params), "ErrDec": {"unit": unit, "value": 0.36}}}
           for unit in ("arcsec", "arcse", "deg", None)]
    raw.append({"DECaLS": {**catshtm_geometry("DECaLS", params),
                           "Flux_g": {"value": 4, "unit": "Jy"}, "FluxErr_g": {"value": 4}}})
    portfolio, = build_portfolios_from_execution(result(raw, origin, params=params))
    assert [record.get("position.dec.error") for record in portfolio.records_of_type("crossmatch@wise_allsky:alerce")] == [
        pytest.approx(0.0001), pytest.approx(0.0001), None, None,
    ]
    record, = portfolio.records_of_type("crossmatch@decals_dr5:alerce")
    assert dict(record.fields) == {"position.ra": 3, "position.dec": 7, "separation.total": 0, "search_radius": 10}


def catshtm_geometry(native, params, *, distance=0):
    ra_key, dec_key = ("MatchRA", "MatchDec") if native == "HSCv2" else ("RA", "Dec")
    return {ra_key: {"value": params["ra"], "unit": "deg"},
            dec_key: {"value": params["dec"] + distance / 3600, "unit": "deg"},
            "distance": {"value": distance, "unit": "arcsec"}}


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_catshtm_geometry_guards_each_catalogue_and_keeps_raw_rows(origin):
    params = {"ra": 3, "dec": 7, "radius": 10}
    close = catshtm_geometry("WISE", params, distance=2)
    close["distance"]["value"] = 2.009
    far = catshtm_geometry("GAIA/DR2", params, distance=2)
    far["distance"]["value"] = 2.011
    mislabeled = catshtm_geometry("DECaLS", params, distance=2)
    mislabeled["RA"]["unit"] = "rad"
    no_separation = catshtm_geometry("FIRST", params)
    del no_separation["distance"]
    raw = [{"WISE": close, "GAIA/DR2": far, "DECaLS": mislabeled, "FIRST": no_separation}]
    execution = result(raw, origin, params=params)
    portfolio, = build_portfolios_from_execution(execution, validate_semantic_model=True)
    record, = portfolio.records
    assert record.semantic_type == "crossmatch@wise_allsky:alerce"
    assert record.get("separation.total") == 2.009
    assert execution.payload == raw
    assert not build_portfolios_from_execution(result(raw, origin))


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("native, producer, mag, error, path", FOOTPRINT_CATALOGUES)
def test_footprint_catalogue_keeps_verified_geometry_and_photometry(graph, origin, native, producer, mag, error, path):
    captured = FOOTPRINT_PROBES[native]
    row = captured["response"]
    execution = result([{native: row}], origin, params=captured["params"])
    portfolio, = build_portfolios_from_execution(execution, validate_semantic_model=True)
    match, = portfolio.records
    assert match.semantic_type == f"crossmatch@{producer}:alerce"
    assert {
        "position.ra": match.get("position.ra"),
        "position.dec": match.get("position.dec"),
        "separation.total": match.get("separation.total"),
        "search_radius": match.get("search_radius"),
    } == {
        "position.ra": row["RA"]["value"], "position.dec": row["Dec"]["value"],
        "separation.total": row["distance"]["value"], "search_radius": 60,
    }
    assert match.get("identity.object_id") is None
    if path is None:
        assert len(match.fields) == 4
    else:
        assert match.get(path) == row[mag]["value"]
        assert match.get(f"{path}.error") == row[error]["value"]

    displaced = {**captured["params"], "dec": captured["params"]["dec"] + 0.001}
    assert not build_portfolios_from_execution(result(execution.payload, origin, params=displaced))
    assert execution.payload == [{native: row}]

    oid = "ZTF23aaklqou" if origin == "ztf" else "170587117485817955"
    validation = validate_dsl(f"object {oid} from {origin} via alerce\nwith crossmatch from {producer} via alerce",
                              graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    plan, = validation.plan.steps[-1].endpoint_plans
    assert plan.endpoint == "catshtm_crossmatch"


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_all_footprint_probe_leaves_are_accounted(origin):
    from tools.audit_payload_mapping_coverage import audit_payload

    payload = [{native: probe["response"]} for native, probe in FOOTPRINT_PROBES.items()]
    report = audit_payload(payload, broker="alerce", origin=origin, endpoint="catshtm_crossmatch")
    assert "Observed leaves: 378" in report
    assert "Mapped leaves: 118" in report
    assert "Intentionally unmapped leaves: 260" in report
    assert "Unaccounted leaves: 0" in report
    for native in ("AKARI", "SWIREz"):
        probe = FOOTPRINT_PROBES[native]
        assert probe["status"] == 200 and probe["response"] == {}
        assert not build_portfolios_from_execution(result([{native: probe["response"]}], origin, params=probe["params"]))


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_footprint_photometry_respects_dotted_units_and_native_missing_values(origin):
    probe = FOOTPRINT_PROBES["IRACgc"]
    irac = deepcopy(probe["response"])
    irac["Mag3.6"]["unit"] = "Jy"
    portfolio, = build_portfolios_from_execution(result([{"IRACgc": irac}], origin, params=probe["params"]))
    match, = portfolio.records
    assert match.get("photometry.IRAC1.mag") is None
    for code, wave in enumerate(("4.5", "5.8", "8.0"), 2):
        assert match.get(f"photometry.IRAC{code}.mag") == irac[f"Mag{wave}"]["value"]
        assert match.get(f"photometry.IRAC{code}.mag.error") == irac[f"ErrMag{wave}"]["value"]
    assert match.get("photometry.K.mag") is None

    probe = FOOTPRINT_PROBES["SAGE"]
    portfolio, = build_portfolios_from_execution(result([{"SAGE": probe["response"]}], origin, params=probe["params"]))
    match, = portfolio.records
    assert match.get("photometry.IRAC1.mag") is None
    assert match.get("photometry.IRAC1.mag.error") is None

    probe = FOOTPRINT_PROBES["Cosmos"]
    cosmos = deepcopy(probe["response"])
    cosmos["Bmag"]["value"] = 99
    cosmos["Vmag"]["value"] = -99
    portfolio, = build_portfolios_from_execution(result([{"Cosmos": cosmos}], origin, params=probe["params"]))
    match, = portfolio.records
    for band in ("B", "V"):
        assert match.get(f"photometry.{band}.mag") is None
        assert match.get(f"photometry.{band}.mag.error") is None


class Executor:
    """Controlled association receipts; coordinates are request-binding probes."""
    def __init__(self, origin, *, empty=False, missing=False):
        self.origin, self.empty, self.missing = origin, empty, missing
        self.calls, self.sequence = [], count()
        self.ids = ["ZTF20aaaaaaa", "ZTF20bbbbbbb"] if origin == "ztf" else ["123456", "123457"]

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = dict(params or {})
        self.calls.append((endpoint, deepcopy(dict(params or {}))))
        if endpoint in {"query_object", "query_objects"}:
            ids = [str(params["oid"])] if endpoint == "query_object" else self.ids
            rows = [{"oid": oid, "meanra": 188.5 + self.ids.index(oid), "meandec": 7.7,
                     "ra": 188.5 + self.ids.index(oid), "dec": 7.7,
                     "ndet": 2, "firstmjd": 59000, "lastmjd": 60000} for oid in ids]
            if self.missing:
                for row in rows:
                    for key in ("meanra", "meandec", "ra", "dec"):
                        row.pop(key)
            payload = rows[0] if endpoint == "query_object" else (rows if origin == "lsst" else {"items": rows, "total": len(rows)})
        else:
            assert endpoint == "catshtm_crossmatch" and params["radius"] == 10
            native = "WISE" if params["ra"] == 188.5 else "unWISE"
            payload = [] if self.empty else [{native: catshtm_geometry(native, params, distance=2)}]
        return result(payload, origin, endpoint, params, f"call:{next(self.sequence)}")


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("lookup", [False, True])
def test_candidate_position_is_used_for_each_call_and_replay_never_calls(graph, origin, lookup):
    executor = Executor(origin)
    source = ((f'objects {", ".join(executor.ids)} from {origin} via alerce\n' if lookup else
               f'objects from {origin} via alerce\ninside (10, 20, 5arcsec)\n')
              + 'with crossmatch via alerce')
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    execution = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    calls = [params for endpoint, params in executor.calls if endpoint == "catshtm_crossmatch"]
    assert [(p["ra"], p["dec"]) for p in calls] == [(188.5, 7.7), (189.5, 7.7)]
    assert len(execution.portfolios) == 2
    for portfolio in execution.portfolios:
        identity = summary_object_identity(portfolio)
        expected = "wise_allsky" if identity[1] == executor.ids[0] else "unwise"
        assert {r.semantic_type for r in portfolio.records if r.semantic_type.startswith("crossmatch@")} == {
            f"crossmatch@{expected}:alerce"}
    before = deepcopy(executor.calls)
    replay = finalize_local_semantics(normalize_workflow_execution(execution.staged.execution))
    assert {summary_object_identity(p) for p in replay.steps[-1].portfolios} == {(origin, oid) for oid in executor.ids}
    assert [record.get("search_radius") for p in replay.steps[-1].portfolios
            for record in p.records if record.semantic_type.startswith("crossmatch@")] == [10, 10]
    child = execute_dsl('filter summary.identity.object_id exists', graph=graph, executor=executor, continue_from=execution)
    assert len(child.portfolios) == 2 and executor.calls == before


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("fail_all", [False, True])
def test_where_positional_evidence_retains_receipt_alignment(graph, origin, fail_all):
    class SparseExecutor(Executor):
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            if endpoint == "catshtm_crossmatch" and (fail_all or params["ra"] == 189.5):
                self.calls.append((endpoint, dict(params)))
                raise TimeoutError("fixture catalogue unavailable")
            return super().execute(broker, origin, endpoint, params, headers)

    executor = SparseExecutor(origin)
    source = (f'objects {", ".join(executor.ids)} from {origin} via alerce\n'
              'where crossmatch@wise_allsky:alerce.separation.total < 3')
    if fail_all:
        with pytest.raises(WorkflowExecutionError, match="all requested candidates lack required evidence"):
            execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    else:
        execution = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
        assert execution.run.steps[1].execution_plan_indexes == (0,)
        assert any("evidence_unavailable:" in warning for warning in execution.run.steps[1].warnings)
        assert [summary_object_identity(p) for p in execution.portfolios] == [(origin, executor.ids[0])]
        replay = normalize_workflow_execution(execution.staged.execution, graph=graph)
        assert [summary_object_identity(p) for p in replay.steps[-1].portfolios] == [(origin, executor.ids[0])]
    assert [(p["ra"], p["dec"]) for name, p in executor.calls if name == "catshtm_crossmatch"] == [
        (188.5, 7.7), (189.5, 7.7),
    ]


@pytest.mark.parametrize("missing", [False, True])
def test_empty_and_missing_position_preserve_candidates_without_inventing_matches(graph, missing):
    executor = Executor("ztf", empty=True, missing=missing)
    execution = execute_dsl('object ZTF20aaaaaaa from ztf via alerce\nwith crossmatch via alerce',
                            graph=graph, executor=executor, continue_from=None)
    assert len(execution.portfolios) == 1
    assert execution.run.steps[-1].state.value == "succeeded"
    assert not any(r.semantic_type.startswith("crossmatch@") for p in execution.portfolios for r in p.records)
    calls = [p for endpoint, p in executor.calls if endpoint == "catshtm_crossmatch"]
    assert len(calls) == (0 if missing else 1)
    if missing:
        assert any("candidate_position_missing:" in w for w in execution.run.steps[-1].warnings)
    else:
        assert execution.staged.execution.steps[-1].executions[0].payload == []


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("catalogue", ["gaia_dr2", "xmm_dr7"])
def test_native_catalogue_request_narrows_without_redshift_helper(graph, origin, catalogue):
    source = f'object 123456 from {origin} via alerce\nwith crossmatch from {catalogue} via alerce'
    validated = validate_dsl(source, graph=graph, continue_from=None)
    assert validated.is_runnable, validated.lowering_error
    plan, = validated.plan.steps[-1].endpoint_plans
    assert plan.endpoint == "catshtm_crossmatch"
    assert plan.parameter_sources["ra"] == ("candidate", "summary", "position", "ra")
    assert not any(p.endpoint in {"catshtm_conesearch", "catshtm_redshift"}
                   for step in validated.plan.steps for p in step.endpoint_plans)


def test_python_raw_adapter_preserves_physical_units_and_declared_catalogue_translation(monkeypatch):
    response = SimpleNamespace(json=lambda: {"distance": {"value": 2, "unit": "arcsec"}},
                               raise_for_status=lambda: None)
    client = SimpleNamespace(session=SimpleNamespace(hooks={"response": []}, close=lambda: None))
    seen = []
    def method(**params):
        seen.append(params)
        for hook in client.session.hooks["response"]:
            hook(response)
        pytest.fail("JSON capture must happen before table conversion")
    client.query = method
    monkeypatch.setattr(transports.importlib, "import_module", lambda _: SimpleNamespace(Client=lambda: client))
    payload = transports.client_raw_json(client_module="fixture", client_name="Client", client_method="query",
        parameter_value_maps={"catalog_name": {"gaia_dr2": "GAIA/DR2"}}, response_key_from="catalog_name",
        request_parameters=["catalog_name", "ra", "dec", "radius", "format"], survey="ztf",
        catalog_name="gaia_dr2", ra=1, dec=2, radius=10, format="json")
    assert payload == [{"GAIA/DR2": response.json()}]
    assert seen[0]["catalog_name"] == "GAIA/DR2" and "survey" not in seen[0]
    assert client.session.hooks["response"] == []


@pytest.mark.parametrize("producer,broker,origin", [("gaia", "antares", "ztf"), ("legacydr8", "fink", "lsst"),
                                                    ("panstarrs", "lasair", "ztf"), ("milliquas", "lasair", "lsst")])
def test_renamed_qualifiers_in_old_workflows_require_recompilation(producer, broker, origin):
    predicate = ExistsPredicate(reference=SemanticReference(
        semantic_type="crossmatch", producer=producer, channel=broker, field_path="identity.object_id"
    ))
    workflow = WorkflowIR(steps=[FilterStep(predicate=predicate)])
    raw = workflow.model_dump(mode="json"); raw["dsl_version"] = 13
    with pytest.raises(ValidationError, match="recompile from its DSL text"):
        WorkflowIR.model_validate(raw)
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow


def test_unchanged_catalogue_names_keep_loading_old_workflows():
    for producer, broker, origin in [("gaia_dr1", "fink", "ztf"), ("milliquas", "antares", "lsst")]:
        step = GetCrossmatchStep(catalog=producer, sources=[Source(broker=broker, origin=origin)])
        assert WorkflowIR.model_validate({"steps": [step.model_dump()], "dsl_version": 13}).dsl_version == 13


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_audit_reports_new_sherlock_catalogues_without_guessing_a_mapping(origin):
    findings = sherlock_catalogue_findings(origin, [{"crossmatches": [
        {"catalogue_table_name": "New Catalogue 2030"}, {"catalogue_table_name": "Gaia DR3"},
        {"catalogue_table_name": "NED/SDSS/MILLIQUAS/GAIA"}, {"catalogue_table_name": "Gaia DR2"}]}])
    assert len(findings) == 1 and "New Catalogue 2030" in findings[0] and "unknown" in findings[0]


@pytest.mark.parametrize(("origin", "oid"), [("ztf", "ZTF20aaywnna"), ("lsst", "170587117485817955")])
@pytest.mark.parametrize("catalogue", ["ned", "2mass_ps1", "gsc_v2_3", "milliquas_v5_2", "ned_sdss_milliquas_gaia"])
def test_reviewed_sherlock_catalogues_can_be_requested(graph, origin, oid, catalogue):
    source = f"object {oid} from {origin} via lasair\nwith crossmatch from {catalogue} via lasair"
    validated = validate_dsl(source, graph=graph, continue_from=None)
    assert validated.is_runnable, validated
    assert validated.compilation.workflow.steps[-1].catalog == catalogue


@pytest.mark.parametrize("oid,native,producer", [
    ("170032917163016282", "SDSS/DESI/PS1", "sdss_desi_ps1"),
    ("314003014107006318", "NED/GAIA", "ned_gaia"),
    ("170503521580875964", "PS1/2MASS", "ps1_2mass"),
])
def test_rubin_sherlock_rank_one_resolves_composite_view(graph, oid, native, producer):
    capture = Path(__file__).resolve().parents[1] / "docs/diversity/evidence/2026-12-17-crossmatch.json"
    records = json.loads(capture.read_text())["objects"]["set_lsst"]["programs"]["lasair_crossmatch"]["records"]
    # The archive is normalized. Reconstruct the provider fields exercised by this request.
    fields, = [row["fields"] for row in records if row["object"] == oid and row["fields"].get("rank") == 1]
    assert fields["provenance.producer.name"] == native
    match = {"transient_object_id": oid, "catalogue_table_name": native,
             "catalogue_object_id": fields["identity.object_id"], "rank": fields["rank"]}

    class Replay:
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            if endpoint == "sherlock_object":
                assert params["objectId"] == oid
                payload = {"crossmatches": [match]}
            else:
                assert endpoint == "object"
                payload = {"diaObjectId": oid}
            return ExecutionResult(payload, InternalExecutionProvenance(
                InternalExecutionId(f"capture:{endpoint}"), broker, origin, endpoint, params=dict(params or {}),
            ))

    semantic_type = f"crossmatch@{producer}:lasair"
    source = (f"object {oid} from lsst via lasair\nwith crossmatch from {producer} via lasair\n"
              f"filter {semantic_type}.rank = 1")
    execution = execute_dsl(source, graph=graph, executor=Replay(), continue_from=None)
    portfolio, = execution.portfolios
    record, = portfolio.records_of_type(semantic_type)
    assert record.get("rank") == 1
    assert record.get("identity.object_id") == fields["identity.object_id"]
    assert record.get("provenance.producer.id") == producer
    assert record.get("provenance.producer.name") == native
    receipt, = [receipt for receipt in execution.staged.execution.steps[1].executions
                if receipt.execution_provenance.endpoint == "sherlock_object"]
    assert receipt.payload["crossmatches"][0]["catalogue_table_name"] == native
    assert not sherlock_catalogue_findings("lsst", [receipt.payload])


def test_same_position_candidates_keep_receipt_ownership_even_after_empty_call(graph):
    class SharedPosition(Executor):
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            execution = super().execute(broker, origin, endpoint, params, headers)
            if endpoint == "query_objects":
                for row in execution.payload["items"]:
                    row["meanra"] = row["ra"] = 188.5
            if endpoint == "catshtm_crossmatch" and len(self.calls) == 2:
                return result([], origin, endpoint, params, execution.internal_execution_id.value)
            return execution
    executor = SharedPosition("ztf")
    executed = execute_dsl('objects from ztf via alerce\ninside (10, 20, 5arcsec)\nwith crossmatch via alerce',
                           graph=graph, executor=executor, continue_from=None)
    assert len([p for endpoint, p in executor.calls if endpoint == "catshtm_crossmatch"]) == 2
    for view in [executed.portfolios, finalize_local_semantics(normalize_workflow_execution(
            executed.staged.execution)).steps[-1].portfolios]:
        found = {summary_object_identity(p)[1]: any(r.semantic_type.startswith("crossmatch@") for r in p.records)
                 for p in view}
        assert found == {executor.ids[0]: False, executor.ids[1]: True}


@pytest.mark.parametrize("missing", [False, True])
def test_initial_catalogue_where_uses_position_receipts_as_evidence(graph, missing):
    executor = Executor("ztf", missing=missing)
    source = ('objects from ztf via alerce\ninside (10, 20, 5arcsec)\n'
              'where crossmatch@wise_allsky:alerce.separation.total < 10\nwith crossmatch via alerce')
    validated = validate_dsl(source, graph=graph, continue_from=None)
    assert validated.is_runnable, validated.lowering_error
    executed = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert {summary_object_identity(p)[1] for p in executed.portfolios} == (set() if missing else {executor.ids[0]})
    replay = finalize_local_semantics(normalize_workflow_execution(executed.staged.execution))
    assert {summary_object_identity(p) for p in replay.steps[-1].portfolios} == {
        summary_object_identity(p) for p in executed.portfolios}


def test_v14_workflow_is_refused_by_v13_runtime(monkeypatch):
    import alertissimo.orchestration.ir.models as models
    raw = WorkflowIR(steps=[], dsl_version=14).model_dump(mode="json")
    assert raw["dsl_version"] == 14
    monkeypatch.setattr(models, "CURRENT_DSL_VERSION", 13)
    with pytest.raises(ValidationError, match="newer than supported version 13"):
        WorkflowIR.model_validate(raw)


@pytest.mark.parametrize("catalog", ["3hsp", "4lac"])
@pytest.mark.parametrize("native", ["counterpart-42", "Unknown"])
def test_fink_targeted_catalogues_retrieve_and_normalize_native_ids(graph, catalog, native):
    class FinkObjects:
        def __init__(self):
            self.calls = []
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            assert endpoint == "objects"
            self.calls.append(deepcopy(dict(params or {})))
            return ExecutionResult([{"i:objectId": "ZTF20aaaaaaa", f"d:x{catalog}": native}],
                InternalExecutionProvenance(InternalExecutionId(f"fink:{len(self.calls)}"), broker, origin, endpoint,
                                            params=dict(params or {})))
    executor = FinkObjects()
    executed = execute_dsl(f'object ZTF20aaaaaaa from ztf via fink\nwith crossmatch from {catalog} via fink',
                           graph=graph, executor=executor, continue_from=None)
    assert executor.calls and all(p["objectId"] == "ZTF20aaaaaaa" for p in executor.calls)
    records = [r for p in executed.portfolios for r in p.records if r.semantic_type == f"crossmatch@{catalog}:fink"]
    assert [r.get("identity.object_id") for r in records] == ([] if native == "Unknown" else [native])


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_lasair_uses_full_sherlock_receipts_plus_tns_context_and_replays(graph, origin):
    root = Path(__file__).parent / "fixtures/lasair" / origin
    capture = root / ("capture_20260813T110413Z" if origin == "ztf" else "capture_20260813T140948Z")
    context = json.loads((capture / ("objects_plural.json" if origin == "ztf" else "object_default.json")).read_text())
    sherlock = json.loads((capture / ("sherlock_objects_full.json" if origin == "ztf" else "sherlock_object_full.json")).read_text())
    oid = "ZTF20acpwljl" if origin == "ztf" else "313761042336317573"
    class Lasair:
        def __init__(self):
            self.calls = []
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            self.calls.append((endpoint, deepcopy(dict(params or {}))))
            if endpoint.startswith("sherlock"):
                assert params["lite"] is False
                payload = sherlock
            else:
                payload = context[0] if endpoint == "object" and isinstance(context, list) else context
            return ExecutionResult(deepcopy(payload), InternalExecutionProvenance(
                InternalExecutionId(f"lasair:{len(self.calls)}"), broker, origin, endpoint, params=dict(params or {})))
    executor = Lasair()
    source = f'object {oid} from {origin} via lasair\nwith crossmatch via lasair'
    executed = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert len(executed.portfolios) == 1
    assert summary_object_identity(executed.portfolios[0]) == (origin, oid)
    assert [(name, params["lite"]) for name, params in executor.calls if name.startswith("sherlock")] == [
        ("sherlock_objects" if origin == "ztf" else "sherlock_object", False)]
    types = {r.semantic_type for r in executed.portfolios[0].records if r.semantic_type.startswith("crossmatch@")}
    if origin == "ztf":
        assert "crossmatch@tns:lasair" in types and len(types) >= 2
    else:
        assert types == {"crossmatch@desi:lasair"}  # bare DESI, no TNS in this capture
    before = deepcopy(executor.calls)
    replay = finalize_local_semantics(normalize_workflow_execution(executed.staged.execution))
    assert {r.semantic_type for r in replay.steps[-1].portfolios[0].records if r.semantic_type.startswith("crossmatch@")} == types
    child = execute_dsl('filter summary.identity.object_id exists', graph=graph, executor=executor, continue_from=executed)
    assert len(child.portfolios) == 1 and executor.calls == before


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("filename", ["catshtm_crossmatch.json", "alerce_catshtm_redshift_sample.json",
                                     "alerce_catshtm_redshift_ngc4526.json", "southern_diagnostic.json"])
def test_catshtm_capture_leaves_are_accounted(origin, filename):
    from tools.audit_payload_mapping_coverage import audit_payload
    raw = json.loads((FIXTURES / filename).read_text())
    payload = raw["responses"][0]["payload"] if isinstance(raw, dict) and "responses" in raw else raw
    report = audit_payload(payload, broker="alerce", origin=origin, endpoint="catshtm_crossmatch",
                           payload_file=str(FIXTURES / filename))
    assert "Unaccounted leaves: 0" in report, report


@pytest.mark.parametrize("broker_list", [False, True])
def test_positional_and_id_enrichments_keep_each_brokers_records(graph, broker_list):
    class Mixed(Executor):
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            if broker == "alerce":
                return super().execute(broker, origin, endpoint, params, headers)
            params = dict(params or {})
            assert broker == "fink" and endpoint == "objects"
            self.calls.append((endpoint, params))
            rows = [{"i:objectId": oid, "d:x3hsp": "native-counterpart"} for oid in params["objectId"].split(",")]
            return ExecutionResult(rows, InternalExecutionProvenance(
                InternalExecutionId(f"call:{next(self.sequence)}"), broker, origin, endpoint, params=params))
    executor = Mixed("ztf")
    from alertissimo.orchestration.planner import plan_workflow
    from alertissimo.orchestration.pipeline import execute_staged_workflow_run
    if broker_list:
        source = f'objects {", ".join(executor.ids)} from ztf via alerce, fink\nwith crossmatch via alerce, fink'
        workflow = validate_dsl(source, graph=graph, continue_from=None).compilation.workflow
        assert [step.sources[0].broker for step in workflow.steps[1:]] == ["alerce", "fink"]
    else:
        base = validate_dsl('objects from ztf via alerce\ninside (10, 20, 5arcsec)',
                            graph=graph, continue_from=None).compilation.workflow
        workflow = WorkflowIR(steps=[*base.steps, GetCrossmatchStep(sources=[
            Source(broker="alerce", origin="ztf"), Source(broker="fink", origin="ztf")])])
    staged = execute_staged_workflow_run(plan_workflow(workflow, graph), EndpointRegistry(), executor, graph=graph)
    normalized = finalize_local_semantics(normalize_workflow_execution(staged.execution))
    portfolios = normalized.steps[-1].portfolios
    assert len(portfolios) == 2
    for portfolio in portfolios:
        types = {r.semantic_type for r in portfolio.records}
        assert "crossmatch@3hsp:fink" in types
        assert {"crossmatch@wise_allsky:alerce", "crossmatch@unwise:alerce"} & types


@pytest.mark.parametrize("lookup_brokers, get_brokers, centre_broker", [
    ("alerce, fink, lasair, antares", "alerce, fink, lasair, antares", "alerce"),
    ("lasair", "alerce", "lasair"),
    ("lasair, antares", "alerce", None),
])
def test_sn2023ixf_positional_retrieval_with_capture_extract(graph, lookup_brokers, get_brokers, centre_broker):
    evidence = Path(__file__).resolve().parents[1] / "docs/diversity/evidence/2026-12-09-crossmatch.json"
    programs = json.loads(evidence.read_text())["objects"]["sn2023ixf"]["programs"]
    frames = {broker: programs[f"{broker}_crossmatch"] for broker in ("alerce", "fink", "lasair", "antares")}
    summaries = {broker: frame["summaries"][0] for broker, frame in frames.items()}
    oid = summaries["alerce"]["identity.object_id"]

    # The archive is normalized. Reconstruct only the raw fields exercised here.
    def centre(broker):
        return summaries[broker]["position.ra"], summaries[broker]["position.dec"]

    lasair_match = frames["lasair"]["records"][0]
    sherlock = {
        "transient_object_id": oid,
        "catalogue_object_id": lasair_match["fields"]["identity.object_id"],
        "catalogue_table_name": lasair_match["fields"]["provenance.producer.name"],
    }
    antares_match = frames["antares"]["records"][0]
    fink_match = frames["fink"]["records"][0]
    native_names = {canonical: native for native, canonical in NAMES.items()}
    associations = []
    for record in frames["alerce"]["records"]:
        native = native_names[record["semantic_type"].split("@")[1].split(":")[0]]
        fields = record["fields"]
        geometry = catshtm_geometry(native, {"ra": fields["position.ra"], "dec": fields["position.dec"]})
        geometry["distance"]["value"] = fields["separation.total"]
        associations.append({native: geometry})

    calls = []

    class ReplayExtract:
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            params = dict(params or {})
            calls.append((endpoint, params))
            if endpoint == "query_object":
                ra, dec = centre("alerce")
                payload = {"oid": oid, "meanra": ra, "meandec": dec}
            elif endpoint == "catshtm_crossmatch":
                payload = associations if centre_broker == "alerce" else []
            elif broker == "fink":
                payload = [{"i:objectId": oid, "d:cdsxmatch": fink_match["fields"][
                    "classification.assessment.catalogue.class"]}]
            elif broker == "lasair":
                ra, dec = centre("lasair")
                row = {"objectId": oid, "objectData": {"ramean": ra, "decmean": dec}}
                payload = {"crossmatches": [sherlock]} if endpoint == "sherlock_objects" else (
                    [row] if endpoint == "objects" else row)
            else:
                ra, dec = centre("antares")
                payload = {"ra": ra, "dec": dec, "properties": {"ztf_object_id": oid}, "alerts": [
                    {"properties": {"ztf_objectidps1": antares_match["fields"]["identity.object_id"]}}]}
            return ExecutionResult(deepcopy(payload), InternalExecutionProvenance(
                InternalExecutionId(f"capture:{len(calls)}"), broker, origin, endpoint, params=params))

    executor = ReplayExtract()
    source = f"objects {oid} from ztf via {lookup_brokers}\nwith crossmatch via {get_brokers}"
    executed = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    positional = [params for endpoint, params in calls if endpoint == "catshtm_crossmatch"]
    if centre_broker is None:
        assert not positional
        assert any(f"candidate_position_ambiguous: alerce/ztf/catshtm_crossmatch {oid}" in warning
                   for warning in executed.run.steps[-1].warnings)
    else:
        params, = positional
        assert (params["ra"], params["dec"]) == centre(centre_broker)
        receipt, = executed.staged.execution.steps[1].executions
        assert receipt.execution_provenance.params == params
    replay = finalize_local_semantics(normalize_workflow_execution(executed.staged.execution))
    before = len(calls)
    child = execute_dsl("filter summary.identity.object_id exists", graph=graph,
                        executor=executor, continue_from=executed)
    assert len(calls) == before
    expected = {record["semantic_type"] for record in frames["alerce"]["records"]} | {
        "crossmatch@ned_d:lasair", fink_match["semantic_type"], antares_match["semantic_type"]}
    if centre_broker is None:
        expected = {antares_match["semantic_type"]}
    elif centre_broker == "lasair":
        expected = set()
    for (portfolio,) in (executed.portfolios, replay.steps[-1].portfolios, child.portfolios):
        assert summary_object_identity(portfolio) == ("ztf", oid)
        kinds = {record.semantic_type for record in portfolio.records if record.semantic_type.startswith("crossmatch@")}
        assert kinds == expected


@pytest.mark.parametrize("owned, expected_centre, ambiguous", [
    ([], (12, 20), False),
    ([None], None, False),
    ([(10, 20), (10, 20)], (10, 20), False),
    ([(10, 20), (11, 20)], None, True),
])
def test_retrieval_position_respects_owned_summary_presence(owned, expected_centre, ambiguous):
    from alertissimo.data_layer.representations import InternalPortfolioId, InternalRecordId, Portfolio, SemanticRecord
    from alertissimo.orchestration.normalization.models import StepPortfolioResult
    from alertissimo.orchestration.normalization.normalize import _retrieval_positions

    oid = "ZTF23aaklqou"
    summaries = [("lasair", (12, 20)), *(("alerce", position) for position in owned)]
    records = []
    for index, (broker, position) in enumerate(summaries):
        fields = {"identity.object_id": oid}
        if position is not None:
            fields.update({"position.ra": position[0], "position.dec": position[1]})
        records.append(SemanticRecord(InternalRecordId(str(index)), f"summary@ztf:{broker}", fields))
    view = StepPortfolioResult(0, (), (Portfolio(InternalPortfolioId(oid), tuple(records)),))
    assert list(_retrieval_positions(view, "ztf", "alerce")) == [(("ztf", oid), expected_centre, ambiguous)]


def test_missing_position_remains_unknown_under_the_whole_initial_predicate(graph):
    class PartialPosition(Executor):
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            execution = super().execute(broker, origin, endpoint, params, headers)
            if endpoint == "query_objects":
                row = execution.payload["items"][1]
                for key in ("ra", "dec", "meanra", "meandec"):
                    row.pop(key)
            return execution
    executor = PartialPosition("ztf")
    source = ('objects from ztf via alerce\ninside (10, 20, 5arcsec)\n'
              'where summary.detection_count >= 1 or crossmatch@wise_allsky:alerce.separation.total < 10\n'
              'with crossmatch via alerce')
    executed = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert len(executed.portfolios) == 2  # True OR unknown is True.
    assert len([name for name, _ in executor.calls if name == "catshtm_crossmatch"]) == 1
    assert any("candidate_position_missing:" in w for step in executed.run.steps for w in step.warnings)
    replay = finalize_local_semantics(normalize_workflow_execution(executed.staged.execution))
    assert len(replay.steps[-1].portfolios) == 2


@pytest.mark.parametrize("invalid", ["other_operation", "swapped_coordinate"])
def test_candidate_position_bindings_cannot_escape_their_declared_owner(tmp_path, invalid):
    import shutil
    import yaml
    from alertissimo.data_layer.paths import PROVIDERS_ROOT
    from alertissimo.data_layer.runtime.capability_graph import CapabilityGraphError
    root = tmp_path / "providers"
    destination = root / "alerce/ztf"
    shutil.copytree(PROVIDERS_ROOT / "alerce/ztf", destination)
    path = destination / "capabilities.yaml"
    document = yaml.safe_load(path.read_text())
    recipe = document["recipes"]["get_crossmatch"][0]
    if invalid == "other_operation":
        document["recipes"]["get_lightcurve"] = [recipe]
        message = "candidate positions are supported only by get_crossmatch"
    else:
        recipe["calls"][0]["params"]["ra"] = {"from": "candidate.summary.position.dec"}
        message = "matching direct ra/dec binding"
    path.write_text(yaml.safe_dump(document, sort_keys=False))
    with pytest.raises(CapabilityGraphError, match=message):
        build_capability_graph(root)


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("catalogue,native", [
    ("gaia_dr2", "GAIA/DR2"), ("xmm_dr7", "XMM"), ("spitzer_irac_gc", "IRACgc"), ("spitzer_sage", "SAGE"),
])
def test_catshtm_registry_transport_clears_client_defaults_before_the_physical_call(monkeypatch, origin, catalogue, native):
    from alertissimo.data_layer.execution import RegistryEndpointExecutor
    seen, closed = [], []
    client = SimpleNamespace(session=SimpleNamespace(hooks={"response": []}, close=lambda: closed.append(True)))
    def crossmatch(**params):
        seen.append(params)
        response = SimpleNamespace(json=lambda: {"distance": {"value": 2, "unit": "arcsec"}},
                                   raise_for_status=lambda: None)
        for hook in client.session.hooks["response"]:
            hook(response)
        pytest.fail("raw JSON must bypass table conversion")
    client.catshtm_crossmatch = crossmatch
    original = transports.importlib.import_module
    monkeypatch.setattr(transports.importlib, "import_module",
                        lambda name: SimpleNamespace(Alerce=lambda: client) if name == "alerce.core" else original(name))
    executed = RegistryEndpointExecutor(registry=EndpointRegistry()).execute("alerce", origin, "catshtm_crossmatch",
        {"ra": 188.5, "dec": 7.7, "radius": 10, "catalog_name": catalogue})
    assert seen == [{"ra": 188.5, "dec": 7.7, "radius": 10, "catalog_name": native, "format": "json"}]
    assert executed.payload == [{native: {"distance": {"value": 2, "unit": "arcsec"}}}]
    assert closed == [True]



def test_old_unqualified_selector_checks_enrichment_brokers_not_only_discovery():
    from alertissimo.orchestration.ir import LookupStep, TargetSelector
    lookup = LookupStep(target=TargetSelector(ids=["ZTF20aaaaaaa"], kind="object"),
                        sources=[Source(broker="fink", origin="ztf")])
    predicate = ExistsPredicate(reference=SemanticReference(
        semantic_type="crossmatch", producer="panstarrs", field_path="identity.object_id"
    ))
    workflow = WorkflowIR(steps=[lookup, GetCrossmatchStep(sources=[Source(broker="lasair", origin="ztf")]),
                                 FilterStep(predicate=predicate)])
    raw = workflow.model_dump(mode="json"); raw["dsl_version"] = 13
    with pytest.raises(ValidationError, match="recompile from its DSL text"):
        WorkflowIR.model_validate(raw)
    raw["steps"].pop(1)  # Fink/ZTF is now covered by the version-34 rename.
    with pytest.raises(ValidationError, match="version 34.*recompile"):
        WorkflowIR.model_validate(raw)


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("missing", [False, True])
def test_alerce_enrichment_family_includes_crossmatch_with_position_owned_calls(graph, origin, missing):
    class FamilyExecutor(Executor):
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            if endpoint == "get_stamps_array":
                payload = {"science": [[1]], "template": [[2]], "difference": [[-1]], "source_id": 123}
                return result(payload, origin, endpoint, params, f"call:{next(self.sequence)}")
            if endpoint in {"query_probabilities", "query_lightcurve", "query_forced_photometry"}:
                params = dict(params or {})
                self.calls.append((endpoint, deepcopy(params)))
                payload = {"detections": [], "non_detections": []} if endpoint == "query_lightcurve" else []
                return result(payload, origin, endpoint, params, f"call:{next(self.sequence)}")
            return super().execute(broker, origin, endpoint, params, headers)
    executor = FamilyExecutor(origin, missing=missing)
    executed = execute_dsl(f'object {executor.ids[0]} from {origin} via alerce\nwith enrichment',
                           graph=graph, executor=executor, continue_from=None)
    assert {step.op for step in executed.workflow.steps[1:]} == {
        "get_classification", "get_crossmatch", "get_data_product", "get_lightcurve"}
    assert {summary_object_identity(p) for p in executed.portfolios} == {(origin, executor.ids[0])}
    calls = [params for endpoint, params in executor.calls if endpoint == "catshtm_crossmatch"]
    assert [(p["ra"], p["dec"], p["radius"]) for p in calls] == ([] if missing else [(188.5, 7.7, 10)])
    if missing:
        assert any("candidate_position_missing:" in warning for step in executed.run.steps for warning in step.warnings)
    else:
        assert any(r.semantic_type == "crossmatch@wise_allsky:alerce" for p in executed.portfolios for r in p.records)
    replay = finalize_local_semantics(normalize_workflow_execution(executed.staged.execution))
    assert {summary_object_identity(p) for p in replay.steps[-1].portfolios} == {(origin, executor.ids[0])}


@pytest.mark.parametrize("broker", ["fink", "antares"])
def test_packet_ps1_rename_in_retrieval_and_stored_reference(broker):
    header = f"object ZTF21abfmbix from ztf via {broker}"
    retired = validate_dsl(header + f"\nwith crossmatch from panstarrs via {broker}", continue_from=None)
    assert not retired.is_valid
    assert "renamed to" in str(retired.semantic) and "panstarrs_dr1" in str(retired.semantic)
    current = validate_dsl(header + f"\nwith crossmatch from panstarrs_dr1 via {broker}", continue_from=None)
    assert current.is_runnable
    raw = current.compilation.workflow.model_dump(mode="json")
    raw["dsl_version"] = 33
    raw["steps"][-1]["catalog"] = "panstarrs"
    with pytest.raises(ValidationError, match="version 34.*recompile"):
        WorkflowIR.model_validate(raw)
    old_ref = f"crossmatch@panstarrs:{broker}.identity.object_id"
    retired = validate_dsl(header + f"\nfilter {old_ref} exists", continue_from=None)
    assert not retired.is_valid
    assert f"crossmatch@panstarrs_dr1:{broker}.identity.object_id" in str(retired.semantic)


@pytest.mark.parametrize("old,leaf", [("luminosity_distance", "luminosity"), ("separation.total", "angular_diameter")])
def test_mangrove_retired_paths_fail_with_their_current_spelling(old, leaf):
    query = ("object 170028510695916335 from lsst via fink\n"
             f"with crossmatch from mangrove via fink\nfilter crossmatch@mangrove:fink.{old} exists")
    result = validate_dsl(query, continue_from=None)
    assert not result.is_valid
    assert f"crossmatch@mangrove:fink.distance.estimate.cosmological.{leaf}" in str(result.semantic)
    predicate = ExistsPredicate(reference=SemanticReference(
        semantic_type="crossmatch", producer="mangrove", channel="fink", field_path=old,
    ))
    raw = {"dsl_version": 33, "steps": [FilterStep(predicate=predicate).model_dump()]}
    with pytest.raises(ValidationError, match="version 34.*recompile"):
        WorkflowIR.model_validate(raw)


@pytest.mark.parametrize("old,new", [("wise", "wise_allsky"), ("decals", "decals_dr5"), ("ukidss", "ukidss_dr10")])
def test_v36_catshtm_rename_at_dsl_and_stored_intent(graph, old, new):
    base = "object ZTF20aaaaaaa from ztf via alerce"
    legacy = validate_dsl(base + f"\nwith crossmatch from {old} via alerce", graph=graph, continue_from=None)
    assert any("renamed to" in issue.message and new in issue.message for issue in legacy.semantic.issues)

    execution = validate_dsl(base + f"\nwith crossmatch from {new} via alerce",
                             graph=graph, continue_from=None)
    assert execution.is_runnable
    raw = execution.compilation.workflow.model_dump(mode="json")
    assert raw["dsl_version"] == 44
    raw["dsl_version"] = 35
    raw["steps"][-1]["catalog"] = old
    with pytest.raises(ValidationError, match=rf"renamed to .*{new}.*version 36; recompile"):
        WorkflowIR.model_validate(raw)
    raw["steps"][-1]["catalog"] = new
    raw["steps"].append({"op": "filter", "predicate": {"kind": "exists", "reference": {
        "semantic_type": "crossmatch", "producer": old, "channel": "alerce",
        "field_path": "separation.total",
    }}})
    with pytest.raises(ValidationError, match=rf"renamed to .*{new}.*version 36; recompile"):
        WorkflowIR.model_validate(raw)


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_catshtm_depth_preserves_units_and_matched_source_taxa(origin):
    portfolio, = build_portfolios_from_execution(result(ROWS, origin, params=NGC_CAPTURE["request"]))
    records = {r.semantic_type: r for r in portfolio.records}
    decals = records["crossmatch@decals_dr5:alerce"]
    assert decals.get("photometry.g.flux") == pytest.approx(91388.9609375 * 3631)
    assert decals.get("photometry.g.flux.error") == pytest.approx(57080.723)
    assert decals.get("photometry.i.flux") is None
    assert decals.get("position.ra.error") is None
    assert decals.get("morphology.type") == "DEV"
    gaia = records["crossmatch@gaia_dr2:alerce"]
    native = next(row["GAIA/DR2"] for row in ROWS if "GAIA/DR2" in row)
    assert gaia.get("position.ra.error") == pytest.approx(native["ErrRA"]["value"] / 3600000)
    assert gaia.get("astrometric_solution.parallax") == native["Plx"]["value"]
    apass = records["crossmatch@apass:alerce"]
    assert apass.get("color.B-V.error") is not None
    ukidss = records["crossmatch@ukidss_dr10:alerce"]
    assert ukidss.get("classification.assessment.merged_star.taxon") == (1200,)
    assert ukidss.get("classification.assessment.merged_galaxy.taxon") == (1300,)
    assert ukidss.get("classification.assessment.merged_noise.taxon") is None
    sdss = records["crossmatch@sdss_dr10:alerce"]
    assert sdss.get("classification.assessment.catalogue.class") == "galaxy"
    assert sdss.get("classification.assessment.catalogue.taxon") == (1300,)
    for record in (ukidss, sdss):
        assert not any(path.startswith(("classification.best.", "transient.")) for path in record.fields)


def test_catshtm_only_publishes_valid_values_and_keeps_raw_payload():
    raw = [{"DECaLS": {
        "distance": {"value": 0, "unit": "arcsec"},
        "Flux_g": {"value": -1, "unit": "nanomaggies"},
        "FluxErr_g": {"value": 0, "unit": "nanomaggies"},
        "Flux_r": {"value": 0, "unit": "nanomaggies"},
        "FluxErr_r": {"value": 4, "unit": "nanomaggies"},
    }}, {"GALEX": {
        "distance": {"value": 1, "unit": "arcsec"},
        "fuv_mag": {"value": -999, "unit": "mag"},
        "fuv_magerr": {"value": 0.2, "unit": "mag"},
        "nuv_mag": {"value": 18, "unit": "mag"},
        "nuv_magerr": {"value": 0.3, "unit": "mag"},
    }}, {"UKIDSS": {
        "distance": {"value": 2, "unit": "arcsec"},
        "PSTAR": {"value": 0},
        "PGALAXY": {"value": 1.2},
        "PNOISE": {"value": True},
    }}]
    params = {"ra": 3, "dec": 7, "radius": 7}
    for row in raw:
        (native, fields), = row.items()
        fields.update(catshtm_geometry(native, params, distance=fields["distance"]["value"]))
    receipt = result(raw, params=params)
    portfolio, = build_portfolios_from_execution(receipt)
    decals, galex, ukidss = portfolio.records
    assert decals.get("photometry.g.flux") == -3631
    assert decals.get("photometry.g.flux.error") is None
    assert decals.get("photometry.r.flux") == 0
    assert decals.get("photometry.r.flux.error") == 1815.5
    assert galex.get("photometry.FUV.mag") is None
    assert galex.get("photometry.FUV.mag.error") is None
    assert galex.get("photometry.NUV.mag.error") == 0.3
    assert ukidss.get("classification.assessment.merged_star.probability") == 0
    assert ukidss.get("classification.assessment.merged_star.taxon") == (1200,)
    assert ukidss.get("classification.assessment.merged_galaxy.probability") is None
    assert ukidss.get("classification.assessment.merged_noise.probability") is None
    assert [record.get("search_radius") for record in portfolio.records] == [7, 7, 7]
    assert receipt.payload == raw
