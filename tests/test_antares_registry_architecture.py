from pathlib import Path

import pytest
import yaml

ROOT = Path("alertissimo/data_layer/providers/antares")
EXPECTED_ENDPOINTS = {
    "lsst": {"get_by_lsst_dia_object_id", "get_by_lsst_ss_object_id", "get_by_id", "cone_search", "search", "latest_thumbnail_links"},
    "ztf": {"get_by_ztf_object_id", "get_by_id", "cone_search", "search", "latest_thumbnail_links"},
}
FORBIDDEN_ENDPOINT_KEYS = {"provides", "output_type", "capabilities", "binding", "input", "value_from"}
ALLOWED_MAPPING_KEYS = {"broker", "origin", "payloads", "mappings", "transforms"}
OLD_REST_PATHS = {"/loci", "/loci/{locus_id}", "/alerts/{alert_id}/thumbnails"}


def load(origin, filename):
    return yaml.safe_load((ROOT / origin / filename).read_text(encoding="utf-8"))


@pytest.mark.parametrize("origin", EXPECTED_ENDPOINTS)
def test_python_client_endpoints(origin):
    endpoints = load(origin, "endpoints.yaml")["endpoints"]
    assert set(endpoints) == EXPECTED_ENDPOINTS[origin]
    assert "spatial_search" not in endpoints["cone_search"].get("operation_types", [])
    for name, endpoint in endpoints.items():
        assert endpoint["method"] == "python"
        module = ("alertissimo.data_layer.execution.antares" if name in {
            "get_by_ztf_object_id", "get_by_lsst_dia_object_id", "latest_thumbnail_links",
        } else "antares_client.search")
        assert endpoint["path"] == f"{module}.{name}"
        assert endpoint["path"] not in OLD_REST_PATHS
        assert not FORBIDDEN_ENDPOINT_KEYS & endpoint.keys()
        assert "survey" not in endpoint.get("params", {})
        if name == "latest_thumbnail_links":
            assert endpoint["output"] == {"type": "object", "item": "cutout_links"}
        else:
            assert endpoint["output"]["type"] in {"object_or_null", "iterator"}
        params = endpoint.get("params", {})
        assert set(endpoint.get("server_filters", [])) <= set(params)
        assert all(definition["description"].strip() for definition in params.values())


def test_no_extra_antares_registry_yaml_files():
    # Classifier inventory is reviewed provider-local data, alongside the existing
    # endpoint/mapping/recipe declarations. Keep the inventory closed: require
    # all five files for both surveys and reject extra or misplaced YAML files.
    required = {
        "endpoints.yaml", "mappings.yaml", "unmapped_fields.yaml",
        "capabilities.yaml", "classifiers.yaml",
    }
    expected = {f"{origin}/{name}" for origin in EXPECTED_ENDPOINTS for name in required}
    assert {path.relative_to(ROOT).as_posix() for path in ROOT.rglob("*.yaml")} == expected


@pytest.mark.parametrize("origin", EXPECTED_ENDPOINTS)
def test_minimal_mappings_and_payload_shapes(origin):
    document = load(origin, "mappings.yaml")
    endpoints = load(origin, "endpoints.yaml")["endpoints"]
    assert set(document) <= ALLOWED_MAPPING_KEYS
    mapped = set()
    for payload in document["payloads"].values():
        assert payload["endpoint"] in endpoints
        path = payload["path"]
        assert path in {".", "[]"} or path.endswith("[]")
        if "row_filter" in payload:
            assert path == "catalog_match_response.data[]"
            assert set(payload["row_filter"]) == {"meta.catalog_name"}
    for refs in document["mappings"].values():
        assert isinstance(refs, list) and refs
        for ref in refs:
            payload, field = ref.split("#")
            assert payload in document["payloads"] and field
            mapped.add(ref)
    unmapped = load(origin, "unmapped_fields.yaml")["unmapped"]
    unmapped_refs = {next(iter(entry)) for entry in unmapped}
    assert mapped.isdisjoint(unmapped_refs)
    for semantic, specifications in document.get("transforms", {}).items():
        assert semantic in document["mappings"]
        assert set(specifications) <= set(document["mappings"][semantic])


def test_client_model_mapping_corrections_and_transforms():
    lsst = load("lsst", "mappings.yaml")
    assert lsst["mappings"]["measurement@lsst:antares.identity.alert_id"] == ["locus_alerts#alert_id"]
    assert lsst["mappings"]["measurement@lsst:antares.time.mjd"] == ["locus_alerts#properties.lsst_diaSource_midpointMjdTai"]
    assert lsst["transforms"]["measurement@lsst:antares.image_metrics.is_positive"]["locus_alerts#properties.lsst_diaSource_isNegative"]["type"] == "boolean_not"
    ztf = load("ztf", "mappings.yaml")
    assert ztf["transforms"]["measurement@ztf:antares.image_metrics.is_positive"]["locus_alerts#properties.ztf_isdiffpos"]["type"] == "value_map"


@pytest.mark.parametrize(
    ("origin", "endpoint"),
    [
        ("ztf", "get_by_ztf_object_id"),
        ("lsst", "get_by_lsst_dia_object_id"),
    ],
)
def test_survey_object_lookup_realizes_lightcurve_from_alert_history(origin, endpoint):
    registry = load(origin, "endpoints.yaml")["endpoints"]
    mappings = load(origin, "mappings.yaml")["mappings"]
    recipe, = load(origin, "capabilities.yaml")["recipes"]["get_lightcurve"]
    call, = recipe["calls"]
    parameter = "ztf_object_id" if origin == "ztf" else "lsst_object_id"
    assert call["endpoint"] == endpoint
    assert call["params"] == {parameter: {"from": "step.target.ids"}}
    assert {"object_lookup", "lightcurve_lookup"}.isdisjoint(
        registry[endpoint].get("operation_types", [])
    )
    assert registry[endpoint]["params"][parameter]["bind"] == "target_id"
    assert f"lightcurve@{origin}:antares.points.time.mjd" in mappings


class FakeAlert:
    def __init__(self, alert_id, mjd, properties):
        self.alert_id, self.mjd, self.properties = alert_id, mjd, properties

class FakeLocus:
    def __init__(self):
        self.locus_id, self.ra, self.dec = "ANT2020nb5h6", 50.8, 37.4
        self.properties = {"ztf_object_id": "ZTF20aafqubg"}
        self.alerts = [FakeAlert("ztf_candidate:1", 60000.0, {"ztf_candid": 1})]
        self.catalog_objects = {"gaia_dr3_gaia_source": [{"source_id": 123, "parallax": 1.2}]}

def test_python_client_model_payload_refs_resolve():
    from alertissimo.data_layer.runtime.payload_paths import extract_raw_field, resolve_payload_items
    locus=FakeLocus()
    assert extract_raw_field(locus, "properties.ztf_object_id") == "ZTF20aafqubg"
    alerts=resolve_payload_items(locus,payload_key="alerts",payload_path="alerts[]")
    assert extract_raw_field(alerts[0].value,"properties.ztf_candid")==1
    gaia=resolve_payload_items(locus,payload_key="gaia",payload_path="catalog_objects.gaia_dr3_gaia_source[]")
    assert extract_raw_field(gaia[0].value,"parallax")==1.2

def test_private_or_callable_attributes_are_not_payload_data():
    from alertissimo.data_layer.runtime.payload_paths import RawFieldMissing, extract_raw_field
    locus=FakeLocus()
    with pytest.raises(RawFieldMissing): extract_raw_field(locus,"__dict__")
    with pytest.raises(RawFieldMissing): extract_raw_field(locus,"alerts.append")


# Reviewed pass-1c source fields plus the approved photometric excess factor.
GAIA_FIELDS = set('''ag_gspphot ag_gspphot_lower ag_gspphot_upper
astrometric_excess_noise astrometric_excess_noise_sig astrometric_gof_al astrometric_sigma5d_max
b bp_g bp_rp classprob_dsc_combmod_galaxy classprob_dsc_combmod_quasar classprob_dsc_combmod_star
dec dec_error distance_gspphot distance_gspphot_lower distance_gspphot_upper duplicated_source
ebpminrp_gspphot ebpminrp_gspphot_lower ebpminrp_gspphot_upper ecl_lat ecl_lon g_rp
grvs_mag grvs_mag_error ipd_frac_multi_peak ipd_gof_harmonic_amplitude l
logg_gspphot logg_gspphot_lower logg_gspphot_upper mh_gspphot mh_gspphot_lower mh_gspphot_upper
non_single_star parallax parallax_error phot_bp_mean_flux phot_bp_mean_flux_error phot_bp_mean_mag
phot_bp_rp_excess_factor phot_g_mean_flux phot_g_mean_flux_error phot_g_mean_mag
phot_rp_mean_flux phot_rp_mean_flux_error phot_rp_mean_mag phot_variable_flag
pmdec pmdec_error pmra pmra_error ra ra_error ref_epoch ruwe
source_id teff_gspphot teff_gspphot_lower teff_gspphot_upper'''.split())
ESA_GAIA = 'https://gea.esac.esa.int/archive/documentation/GDR3/Gaia_archive/chap_datamodel/sec_dm_main_source_catalogue/ssec_dm_gaia_source.html'


def gaia_rows(origin):
    import json
    root = Path('tests/fixtures/antares') / origin
    if origin == 'ztf':
        return json.loads((root / 'catalog_objects.json').read_text())['gaia_dr3_gaia_source']
    return [row for match in json.loads((root / 'catalog_crossmatch_probe.json').read_text())['matches']
            for row in match['catalog_objects'].get('gaia_dr3_gaia_source', [])]


def build_gaia(origin, row):
    return build_catalogue(origin, 'gaia_dr3_gaia_source', 'gaia_dr3', row)


def build_catalogue(origin, catalogue, producer, row):
    from alertissimo.data_layer.execution import ExecutionResult
    from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
    from alertissimo.data_layer.runtime.record_builder import build_portfolio_from_execution
    import json
    endpoint = 'get_by_ztf_object_id' if origin == 'ztf' else 'get_by_lsst_dia_object_id'
    payload = json.loads((Path('tests/fixtures/antares') / origin / (endpoint + '.json')).read_text())
    payload['catalog_objects'] = {catalogue: [row]}
    portfolio = build_portfolio_from_execution(ExecutionResult(
        payload, InternalExecutionProvenance(InternalExecutionId('gaia:fixture'), 'antares', origin, endpoint)),
        validate_semantic_model=True)
    record, = portfolio.records_of_type(f'crossmatch@{producer}:antares')
    return portfolio, record


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
def test_gaia_approved_source_fields_have_exact_accounting_and_source_descriptions(origin):
    doc = load(origin, 'mappings.yaml')
    mappings = {k: v for k, v in doc['mappings'].items() if k.startswith('crossmatch@gaia_dr3:antares.')}
    mapped = {ref.split('#')[1] for refs in mappings.values() for ref in refs}
    assert mapped == GAIA_FIELDS and len(mapped) == 62
    assert len(mappings) == 74
    ledger = {k.split('#')[1]: v for entry in load(origin, 'unmapped_fields.yaml')['unmapped']
              for k, v in entry.items() if k.startswith('locus_catalog_gaia#')}
    observed = set().union(*(row.keys() for row in gaia_rows(origin)))
    assert mapped.isdisjoint(ledger)
    assert mapped | ledger.keys() == observed
    assert len(ledger) == 90
    assert {v['reason'] for v in ledger.values()} <= {
        'bookkeeping', 'redundancy', 'unestablished meaning', 'specialist detail: kept raw, mapped on request'}
    text = (ROOT / origin / 'mappings.yaml').read_text()
    for key in mappings:
        comment = text.split('  ' + key + ':', 1)[0].splitlines()[-1]
        assert comment.startswith('  # description: ') and ESA_GAIA + '#gaia_source-' in comment
    assert not any('.gaia_dsc_' in key for key in mappings)


@pytest.mark.parametrize('origin,index', [('ztf', 0), *(('lsst', i) for i in range(5))])
def test_frozen_gaia_quantities_keep_their_scientific_units_and_source_scope(origin, index):
    row = gaia_rows(origin)[index]
    portfolio, record = build_gaia(origin, row)
    assert type(record.get('identity.object_id')) is int
    assert record.get('identity.object_id') == row['source_id']
    assert record.get('position.ra') == row['ra'] and 0 <= row['ra'] < 360
    assert record.get('position.dec') == row['dec'] and -90 <= row['dec'] <= 90
    for axis in ('ra', 'dec'):
        assert record.get('position.' + axis + '.error') == pytest.approx(row[axis + '_error'] / 3_600_000, rel=1e-12, abs=0)
    for path, raw in {
        'astrometric_solution.parallax': 'parallax',
        'astrometric_solution.parallax.error': 'parallax_error',
        'astrometric_solution.proper_motion.ra': 'pmra',
        'astrometric_solution.proper_motion.dec': 'pmdec',
        'astrometric_solution.proper_motion.ra.error': 'pmra_error',
        'astrometric_solution.proper_motion.dec.error': 'pmdec_error',
        'astrometric_solution.epoch': 'ref_epoch',
        'astrometric_solution.ruwe': 'ruwe',
        'astrometric_solution.maximum_5d_error_axis': 'astrometric_sigma5d_max',
        'astrometric_solution.excess_noise': 'astrometric_excess_noise',
        'astrometric_solution.excess_noise.significance': 'astrometric_excess_noise_sig',
        'astrometric_solution.goodness_of_fit': 'astrometric_gof_al',
        'astrometric_solution.image_fit.harmonic_amplitude': 'ipd_gof_harmonic_amplitude',
        'position.ecliptic.longitude': 'ecl_lon', 'position.ecliptic.latitude': 'ecl_lat',
        'position.galactic.longitude': 'l', 'position.galactic.latitude': 'b',
        'color.BP-G.diff': 'bp_g', 'color.BP-RP.diff': 'bp_rp', 'color.G-RP.diff': 'g_rp',
        'classification.assessment.variability.flag': 'phot_variable_flag',
        'quality.flux_excess_factor': 'phot_bp_rp_excess_factor',
    }.items():
        assert record.get(path) == row[raw]
    assert record.get('astrometric_solution.image_fit.multi_peak_fraction') == row['ipd_frac_multi_peak'] / 100
    assert record.get('classification.assessment.duplicated_source.flag') is False
    assert record.get('classification.assessment.non_single_star.flag') == row['non_single_star']
    for band in ('G', 'BP', 'RP'):
        raw = 'phot_' + band.lower() + '_mean_'
        assert record.get(f'photometry.{band}.mag') == row[raw + 'mag']
        assert -5 < record.get(f'photometry.{band}.mag') < 30  # Fixture sanity, never a runtime cut.
        assert record.get(f'photometry.{band}.flux.native') == row[raw + 'flux']
        assert record.get(f'photometry.{band}.flux.native.error') == row[raw + 'flux_error']
        assert record.get(f'photometry.{band}.flux.native.unit') == 'electron_per_second'
        assert record.get(f'photometry.{band}.flux.native.method') == 'catalogue_mean'
        assert f'photometry.{band}.flux' not in record.fields
    for kind in ('galaxy', 'quasar', 'star'):
        assert record.get(f'classification.assessment.dsc_{kind}.probability') == row[f'classprob_dsc_combmod_{kind}']
    assert not any(key.startswith('classification.best.') for key in record.fields)
    assert not any(key.startswith('classification.assessment.gaia_dsc_') for key in record.fields)
    for path, native in [('stellar_parameters.effective_temperature', 'teff_gspphot'),
                         ('stellar_parameters.log_surface_gravity', 'logg_gspphot'),
                         ('stellar_parameters.metallicity', 'mh_gspphot'),
                         ('photometry.G.extinction', 'ag_gspphot'),
                         ('color.BP-RP.reddening', 'ebpminrp_gspphot'),
                         ('distance.estimate.gspphot', 'distance_gspphot')]:
        assert record.get(path) == row[native]
        assert record.get(path + '.lower') == row[native + '_lower']
        assert record.get(path + '.upper') == row[native + '_upper']
        if row[native] is not None:
            assert record.get(path + '.lower') <= record.get(path) <= record.get(path + '.upper')
        if native != 'distance_gspphot':
            assert record.get(path + '.method') == ('GSP-Phot Aeneas best library' if row[native] is not None else None)
    if row['distance_gspphot'] is not None:
        assert record.get('distance.estimate.gspphot.unit') == 'pc'
        assert record.get('distance.estimate.gspphot') > 0
        assert record.get('stellar_parameters.effective_temperature.method') == 'GSP-Phot Aeneas best library'
    else:
        assert record.get('distance.estimate.gspphot.unit') is None
        assert record.get('stellar_parameters.effective_temperature.method') is None
    assert record.get('photometry.Grvs.mag') == row['grvs_mag']
    assert record.get('photometry.Grvs.mag.error') == row['grvs_mag_error']
    assert portfolio.edges == ()


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
def test_gaia_signed_parallax_percent_and_missing_values_are_not_reinterpreted(origin):
    from copy import deepcopy
    row = deepcopy(gaia_rows(origin)[0])
    row.update(parallax=-0.4, ipd_frac_multi_peak=25, duplicated_source='unknown', phot_g_mean_flux=None)
    _, record = build_gaia(origin, row)
    assert record.get('astrometric_solution.parallax') == -0.4
    assert record.get('astrometric_solution.image_fit.multi_peak_fraction') == .25
    assert record.get('classification.assessment.duplicated_source.flag') is None
    assert record.get('photometry.G.flux.native') is None
    assert record.get('photometry.G.flux.native.unit') is None
    assert record.get('photometry.G.flux.native.method') is None


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
def test_gaia_fixture_query_executes_replays_and_continues_without_extra_calls(origin):
    """Offline composition of recorded catalogue rows, not a live match claim."""
    import json
    from copy import deepcopy
    from alertissimo.api import execute_dsl, validate_dsl
    from alertissimo.data_layer.execution import ExecutionResult
    from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
    from alertissimo.orchestration.normalization.normalize import normalize_workflow_execution
    from alertissimo.orchestration.normalization import summary_object_identity
    endpoint = 'get_by_ztf_object_id' if origin == 'ztf' else 'get_by_lsst_dia_object_id'
    payload = json.loads((Path('tests/fixtures/antares') / origin / (endpoint + '.json')).read_text())
    payload['catalog_objects'] = {'gaia_dr3_gaia_source': [gaia_rows(origin)[0]]}
    oid = payload['properties']['ztf_object_id'] if origin == 'ztf' else payload['properties']['survey']['lsst']['dia_object_id'][0]

    expected_route = ('antares', origin, endpoint)

    class Executor:
        def __init__(self):
            self.calls = []

        def execute(self, broker, origin, endpoint, params=None, headers=None):
            assert (broker, origin, endpoint) == expected_route
            self.calls.append((endpoint, deepcopy(dict(params or {}))))
            return ExecutionResult(deepcopy(payload), InternalExecutionProvenance(
                InternalExecutionId('gaia:public'), broker, origin, endpoint, params=params))

    source = (f'objects {oid} from {origin} via antares\nwith crossmatch from gaia_dr3 via antares\n'
              'filter for every {filter} in [G, BP, RP]: (crossmatch@gaia_dr3:antares.photometry.{filter}.mag < 30)')
    validation = validate_dsl(source, continue_from=None)
    assert validation.is_runnable, validation
    executor = Executor()
    result = execute_dsl(source, executor=executor, continue_from=None)
    assert len(result.portfolios) == 1 and len(executor.calls) == 1
    calls = deepcopy(executor.calls)
    replay = normalize_workflow_execution(result.staged.execution)
    assert {summary_object_identity(p) for p in replay.steps[-1].portfolios} == {summary_object_identity(p) for p in result.portfolios}
    child = execute_dsl('filter exists crossmatch@gaia_dr3:antares.position.ra.error', executor=executor, continue_from=result)
    assert len(child.portfolios) == 1 and executor.calls == calls


def catalogue_rows(origin, catalogue):
    import json
    root = Path('tests/fixtures/antares') / origin
    if origin == 'ztf':
        return json.loads((root / 'catalog_objects.json').read_text()).get(catalogue, [])
    return [row for match in json.loads((root / 'catalog_crossmatch_probe.json').read_text())['matches']
            for row in match['catalog_objects'].get(catalogue, [])]


@pytest.mark.parametrize('origin,index', [('ztf', 0), ('lsst', 0), ('lsst', 1)])
def test_gaia_variability_keeps_five_native_source_fields_and_no_best(origin, index):
    row = catalogue_rows(origin, 'gaia_dr3_variability')[index]
    portfolio, record = build_catalogue(origin, 'gaia_dr3_variability', 'gaia_dr3_variability', row)
    assert dict(record.fields) == {
        'identity.object_id': row['source'], 'position.ra': row['ra_icrs'], 'position.dec': row['de_icrs'],
        'classification.assessment.catalogue.class': row['class'],
        'classification.assessment.catalogue.method': row['classifier'],
    }
    assert type(record.get('identity.object_id')) is int
    assert record.get('classification.assessment.catalogue.method') == 'nTransits:5+'
    assert 0 <= record.get('position.ra') < 360 and -90 <= record.get('position.dec') <= 90
    assert not any(key.startswith('classification.best.') for key in record.fields)
    debt = {k: v for entry in load(origin, 'unmapped_fields.yaml')['unmapped'] for k, v in entry.items()
            if k.startswith('locus_catalog_gaia_variability#')}
    assert set(debt) == {'locus_catalog_gaia_variability#solid'}
    assert debt['locus_catalog_gaia_variability#solid']['reason'] == 'bookkeeping'
    assert portfolio.edges == ()


def test_bailer_jones_uses_cds_pc_quantiles_with_case_disambiguated_upper_bounds():
    row, = catalogue_rows('ztf', 'gaia_edr3_distances_bailer_jones')
    portfolio, record = build_catalogue('ztf', 'gaia_edr3_distances_bailer_jones', 'bailer_jones_edr3', row)
    assert dict(record.fields) == {
        'identity.object_id': row['source'], 'position.ra': row['ra_icrs'], 'position.dec': row['de_icrs'],
        'distance.flag': row['flag'],
        'distance.estimate.geometric': row['rgeo'], 'distance.estimate.geometric.lower': row['b_rgeo'],
        'distance.estimate.geometric.unit': 'pc', 'distance.estimate.geometric.upper': row['b_rgeo2'],
        'distance.estimate.photogeometric': row['rpgeo'], 'distance.estimate.photogeometric.lower': row['b_rpgeo'],
        'distance.estimate.photogeometric.unit': 'pc', 'distance.estimate.photogeometric.upper': row['b_rpgeo2'],
    }
    assert record.get('distance.estimate.geometric') == 1937.23474
    assert record.get('distance.estimate.photogeometric') == 1897.83618
    assert type(record.get('identity.object_id')) is int
    assert record.get('distance.flag') == '10033' and isinstance(record.get('distance.flag'), str)
    for method in ('geometric', 'photogeometric'):
        assert 0 < record.get('distance.estimate.' + method + '.lower') < record.get('distance.estimate.' + method) < record.get('distance.estimate.' + method + '.upper')
        assert record.get('distance.estimate.' + method + '.error') is None
    assert record.get('distance') is None
    debt = {k: v for entry in load('ztf', 'unmapped_fields.yaml')['unmapped'] for k, v in entry.items()
            if k.startswith('locus_catalog_bailer_jones#')}
    assert debt == {}
    assert catalogue_rows('lsst', 'gaia_edr3_distances_bailer_jones') == []
    assert not any('bailer_jones' in key for key in load('lsst', 'mappings.yaml')['payloads'])
    assert portfolio.edges == ()


def test_bailer_jones_flag_and_missing_estimates_are_not_coerced_or_filled():
    from copy import deepcopy
    row = deepcopy(catalogue_rows('ztf', 'gaia_edr3_distances_bailer_jones')[0])
    row.update(flag='00003', rgeo=None, rpgeo=None, b_rgeo=None, b_rpgeo=None, b_rgeo2=None, b_rpgeo2=None)
    _, record = build_catalogue('ztf', 'gaia_edr3_distances_bailer_jones', 'bailer_jones_edr3', row)
    assert record.get('distance.flag') == '00003'
    for method in ('geometric', 'photogeometric'):
        assert record.get('distance.estimate.' + method) is None
        assert record.get('distance.estimate.' + method + '.unit') is None
        assert record.get('distance.estimate.' + method + '.upper') is None


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
@pytest.mark.parametrize('band', ['G', 'BP', 'RP'])
@pytest.mark.parametrize('state', ['null', 'missing', 'zero'])
def test_every_native_flux_unit_constant_respects_null_missing_and_zero(origin, band, state):
    from copy import deepcopy
    row = deepcopy(gaia_rows(origin)[0])
    raw = 'phot_' + band.lower() + '_mean_flux'
    if state == 'missing':
        row.pop(raw)
    else:
        row[raw] = None if state == 'null' else 0
    _, record = build_gaia(origin, row)
    unit = f'photometry.{band}.flux.native.unit'
    method = f'photometry.{band}.flux.native.method'
    assert record.get(unit) == ('electron_per_second' if state == 'zero' else None)
    assert record.get(method) == ('catalogue_mean' if state == 'zero' else None)
    spec = load(origin, 'mappings.yaml')['transforms'][f'crossmatch@gaia_dr3:antares.{unit}']
    assert spec['locus_catalog_gaia#' + raw]['skip_null'] is True


def test_bailer_jones_bound_only_estimate_still_declares_pc_without_filling_the_median():
    from copy import deepcopy
    row = deepcopy(catalogue_rows('ztf', 'gaia_edr3_distances_bailer_jones')[0])
    row.update(rgeo=None, b_rgeo=None)
    _, record = build_catalogue('ztf', 'gaia_edr3_distances_bailer_jones', 'bailer_jones_edr3', row)
    assert record.get('distance.estimate.geometric') is None
    assert record.get('distance.estimate.geometric.upper') == row['b_rgeo2']
    assert record.get('distance.estimate.geometric.unit') == 'pc'


@pytest.mark.parametrize('origin,index', [('ztf', 0), ('lsst', 0), ('lsst', 1), ('lsst', 2), ('lsst', 3)])
def test_allwise_reviewed_fixture_quantities_keep_units_flags_and_source_scope(origin, index):
    from copy import deepcopy
    row = catalogue_rows(origin, 'allwise')[index]
    snapshot = deepcopy(row)
    portfolio, record = build_catalogue(origin, 'allwise', 'allwise', row)
    expected = {
        'identity.object_id': row['source_id'], 'position.ra': row['ra'], 'position.dec': row['decl'],
        'position.dec.error': row['sigdec'] / 3600,
        'position.galactic.longitude': row['glon'], 'position.galactic.latitude': row['glat'],
        'position.ecliptic.longitude': row['elon'], 'position.ecliptic.latitude': row['elat'],
        'classification.assessment.extended_source.flag': row['ext_flg'],
        'classification.assessment.active_deblend.flag': row['na'],
    }
    for index, band in enumerate(('W1', 'W2', 'W3', 'W4')):
        raw, path = band.lower(), 'photometry.' + band
        expected.update({
            path + '.psf.mag': row[raw + 'mpro'], path + '.psf.snr': row[raw + 'snr'],
            path + '.psf.reduced_chi2': row[raw + 'rchi2'],
            path + '.aperture.mag': row[raw + 'mag'],
            path + '.aperture.upper_limit': bool(row[raw + 'flg'] & 32),
            path + '.flux.native': row[raw + 'flux'], path + '.flux.native.unit': 'dn',
            path + '.flux.native.method': 'profile_fit',
            path + '.upper_limit': row['ph_qual'][index] == 'U',
            path + '.variability.flag': row['var_flg'][index],
        })
        if row['ph_qual'][index] not in 'UXZ':
            expected[path + '.psf.mag.error'] = row[raw + 'sigmpro']
        if row['ph_qual'][index] not in 'XZ':
            expected[path + '.flux.native.error'] = row[raw + 'sigflux']
        if not row[raw + 'flg'] & 40:
            expected[path + '.aperture.mag.error'] = row[raw + 'sigm']
        assert -5 < record.get(path + '.psf.mag') < 30
        assert not record.get(path + '.psf.mag.error') or record.get(path + '.psf.mag.error') > 0
    assert dict(record.fields) == expected
    assert 0 <= record.get('position.ra') < 360 and -90 <= record.get('position.dec') <= 90
    assert record.get('position.dec.error') == pytest.approx(row['sigdec'] / 3600)
    assert record.get('redshift') is None and record.get('classification.best.class') is None
    assert not any(key.startswith('photometry.W1.mag') for key in record.fields)
    assert row == snapshot and portfolio.edges == ()
    debt = {k: v for entry in load(origin, 'unmapped_fields.yaml')['unmapped'] for k, v in entry.items()
            if k.startswith('locus_catalog_allwise#')}
    assert len(debt) == 251
    assert {v['reason'] for v in debt.values()} == {'bookkeeping', 'redundancy', 'specialist detail: kept raw, mapped on request'}


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
@pytest.mark.parametrize('band', ['W1', 'W2', 'W3', 'W4'])
@pytest.mark.parametrize('value', [None, 0, -5.0])
def test_allwise_native_flux_metadata_is_null_guarded_and_signed_flux_is_preserved(origin, band, value):
    from copy import deepcopy
    row = deepcopy(catalogue_rows(origin, 'allwise')[0])
    row[band.lower() + 'flux'] = value
    _, record = build_catalogue(origin, 'allwise', 'allwise', row)
    path = 'photometry.' + band + '.flux.native'
    assert record.get(path) == value
    assert record.get(path + '.unit') == ('dn' if value is not None else None)
    assert record.get(path + '.method') == ('profile_fit' if value is not None else None)


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
def test_allwise_public_query_uses_catalogue_bands_and_receipt_only_replay(origin):
    import json
    from copy import deepcopy
    from alertissimo.api import execute_dsl, validate_dsl
    from alertissimo.data_layer.execution import ExecutionResult
    from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
    from alertissimo.orchestration.normalization.normalize import normalize_workflow_execution
    from alertissimo.orchestration.normalization import summary_object_identity
    endpoint = 'get_by_ztf_object_id' if origin == 'ztf' else 'get_by_lsst_dia_object_id'
    payload = json.loads((Path('tests/fixtures/antares') / origin / (endpoint + '.json')).read_text())
    payload['catalog_objects'] = {'allwise': [catalogue_rows(origin, 'allwise')[0]]}
    oid = payload['properties']['ztf_object_id'] if origin == 'ztf' else payload['properties']['survey']['lsst']['dia_object_id'][0]
    calls = []
    expected_route = ('antares', origin, endpoint)

    class Executor:
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            assert (broker, origin, endpoint) == expected_route
            calls.append((endpoint, deepcopy(dict(params or {}))))
            return ExecutionResult(deepcopy(payload), InternalExecutionProvenance(
                InternalExecutionId('allwise:public'), broker, origin, endpoint, params=params))

    source = (f'objects {oid} from {origin} via antares\nwith crossmatch from allwise via antares\n'
              'filter for every {filter} in [W1, W2]: (crossmatch@allwise:antares.photometry.{filter}.psf.mag exists)')
    assert validate_dsl(source, continue_from=None).is_runnable
    executor = Executor()
    result = execute_dsl(source, executor=executor, continue_from=None)
    assert len(result.portfolios) == 1 and len(calls) == 1
    replay = normalize_workflow_execution(result.staged.execution)
    assert {summary_object_identity(p) for p in replay.steps[-1].portfolios} == {summary_object_identity(p) for p in result.portfolios}
    child = execute_dsl('filter for every {filter} in [W1]: (crossmatch@allwise:antares.photometry.{filter}.flux.native.unit = "dn")',
                        executor=executor, continue_from=result)
    assert len(child.portfolios) == 1 and len(calls) == 1
    retired = source.replace('.psf.mag', '.mag')
    validation = validate_dsl(retired, continue_from=None)
    assert not validation.is_valid and 'renamed to' in str(validation.semantic)


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
@pytest.mark.parametrize('code', ['A', 'B', 'C', 'U', 'X', 'Z'])
def test_allwise_quality_codes_only_suppress_their_declared_uncertainties(origin, code):
    from copy import deepcopy
    row = deepcopy(catalogue_rows(origin, 'allwise')[0])
    row.update(ph_qual=code + 'ABC', w1sigmpro=0.0, w1sigflux=2.0, w1sigm=0.3, w1flg=0)
    snapshot = deepcopy(row)
    _, record = build_catalogue(origin, 'allwise', 'allwise', row)
    assert record.get('photometry.W1.psf.mag') == row['w1mpro']
    assert record.get('photometry.W1.psf.mag.error') == (None if code in 'UXZ' else 0.0)
    assert record.get('photometry.W1.flux.native.error') == (None if code in 'XZ' else 2.0)
    assert record.get('photometry.W1.aperture.mag.error') == 0.3
    assert record.get('photometry.W1.upper_limit') is ({'U': True, 'X': None}.get(code, False))
    assert row == snapshot


@pytest.mark.parametrize('bits', [0, 1, 8, 16, 32, 40, 48])
def test_allwise_aperture_guard_uses_confirmed_bits_and_leaves_the_magnitude(bits):
    from copy import deepcopy
    row = deepcopy(catalogue_rows('ztf', 'allwise')[0])
    row.update(w1flg=bits, w1sigm=0.25)
    _, record = build_catalogue('ztf', 'allwise', 'allwise', row)
    assert record.get('photometry.W1.aperture.mag.error') == (None if bits & 40 else 0.25)
    assert record.get('photometry.W1.aperture.mag') == row['w1mag']


@pytest.mark.parametrize('field,value', [('ph_qual', None), ('ph_qual', ''), ('ph_qual', 'A'), ('ph_qual', []),
                                         ('w4flg', None), ('w4flg', '32'), ('w4flg', True)])
def test_allwise_missing_or_unusable_guard_data_makes_only_the_error_unknown(field, value):
    from copy import deepcopy
    row = deepcopy(catalogue_rows('ztf', 'allwise')[0])
    row.update(ph_qual='AAAA', w4flg=0, w4sigmpro=0.2, w4sigflux=3.0, w4sigm=0.4)
    row[field] = value
    _, record = build_catalogue('ztf', 'allwise', 'allwise', row)
    suffixes = ('psf.mag.error', 'flux.native.error') if field == 'ph_qual' else ('aperture.mag.error',)
    for suffix in suffixes:
        assert record.get('photometry.W4.' + suffix) is None
    assert record.get('photometry.W4.psf.mag') == row['w4mpro']
    # Missing fields, as opposed to present nulls, follow the same rule.
    row.pop(field)
    _, record = build_catalogue('ztf', 'allwise', 'allwise', row)
    assert all(record.get('photometry.W4.' + suffix) is None for suffix in suffixes)


def test_twomass_reviewed_source_fields_use_total_errors_and_native_ellipse_units():
    from copy import deepcopy
    row, = catalogue_rows('ztf', '2mass_psc')
    snapshot = deepcopy(row)
    portfolio, record = build_catalogue('ztf', '2mass_psc', 'twomass_psc', row)
    expected = {
        'identity.object_id': row['designation'], 'position.ra': row['ra'], 'position.dec': row['decl'],
        'position.galactic.longitude': row['glon'], 'position.galactic.latitude': row['glat'],
        'astrometric_solution.error_ellipse.semi_major_axis': row['err_maj'],
        'astrometric_solution.error_ellipse.semi_minor_axis': row['err_min'],
        'astrometric_solution.error_ellipse.position_angle': row['err_ang'],
        'provenance.time.mjd': row['jdate'] - 2400000.5,
        'classification.assessment.duplicate_source.flag': row['dup_src'],
        'classification.assessment.extended_source_contamination.flag': row['gal_contam'],
        'classification.assessment.minor_planet_association.flag': row['mp_flg'],
    }
    for band in ('J', 'H', 'K'):
        prefix, path = band.lower(), 'photometry.' + band
        expected.update({path + '.mag': row[prefix + '_m'], path + '.mag.error': row[prefix + '_msigcom'],
                         path + '.aperture.mag': row[prefix + '_m_stdap'],
                         path + '.aperture.mag.error': row[prefix + '_msig_stdap'],
                         path + '.psf.reduced_chi2': row[prefix + '_psfchi'], path + '.upper_limit': False})
        assert record.get(path + '.mag.error') != row[prefix + '_cmsig']
        assert -5 < record.get(path + '.mag') < 30
        assert 0 < record.get(path + '.mag.error') < 1
    assert dict(record.fields) == expected
    assert record.get('identity.object_id') == '03232355+3728045 '
    assert record.get('astrometric_solution.error_ellipse.semi_major_axis') >= record.get('astrometric_solution.error_ellipse.semi_minor_axis') > 0
    assert 0 <= record.get('astrometric_solution.error_ellipse.position_angle') < 180
    assert 0 <= record.get('position.ra') < 360 and -90 <= record.get('position.dec') <= 90
    assert row == snapshot and portfolio.edges == ()
    assert record.get('classification.best.class') is None
    debt = {k: v for entry in load('ztf', 'unmapped_fields.yaml')['unmapped'] for k, v in entry.items()
            if k.startswith('locus_catalog_2mass#')}
    assert len(debt) == 39
    assert all(debt['locus_catalog_2mass#' + band + '_cmsig']['reason'] == 'redundancy' for band in 'jhk')
    assert catalogue_rows('lsst', '2mass_psc') == []
    assert not any('2mass' in name for name in load('lsst', 'mappings.yaml')['payloads'])


@pytest.mark.parametrize('band,index', [('J', 0), ('H', 1), ('K', 2)])
@pytest.mark.parametrize('code', ['A', 'B', 'C', 'D', 'E', 'F', 'U', 'X', '?'])
def test_twomass_total_error_guard_and_primary_limits_follow_the_native_quality_code(band, index, code):
    from copy import deepcopy
    row = deepcopy(catalogue_rows('ztf', '2mass_psc')[0])
    row['ph_qual'] = 'AAA'[:index] + code + 'AAA'[index + 1:]
    row[band.lower() + '_msigcom'] = 8.888 if code == 'F' else 0.04
    snapshot = deepcopy(row)
    _, record = build_catalogue('ztf', '2mass_psc', 'twomass_psc', row)
    assert record.get('photometry.' + band + '.mag.error') == (None if code in 'FUX' else row[band.lower() + '_msigcom'])
    upper = True if code == 'U' else None if code in 'X?' else False
    assert record.get('photometry.' + band + '.upper_limit') is upper
    assert record.get('photometry.' + band + '.mag') == row[band.lower() + '_m']
    assert row == snapshot


@pytest.mark.parametrize('code', [None, '', 'A'])
def test_twomass_missing_quality_data_does_not_assert_a_total_error(code):
    from copy import deepcopy
    row = deepcopy(catalogue_rows('ztf', '2mass_psc')[0]); row['ph_qual'] = code
    _, record = build_catalogue('ztf', '2mass_psc', 'twomass_psc', row)
    assert record.get('photometry.K.mag.error') is None and record.get('photometry.K.upper_limit') is None
    row.pop('ph_qual')
    _, record = build_catalogue('ztf', '2mass_psc', 'twomass_psc', row)
    assert record.get('photometry.K.mag.error') is None


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
@pytest.mark.parametrize('primary,aperture', [('U', 0), ('A', 32), ('U', 32), ('A', 8), ('A', None)])
def test_allwise_aperture_limit_is_independent_of_primary_photometry(origin, primary, aperture):
    from copy import deepcopy
    row = deepcopy(catalogue_rows(origin, 'allwise')[0]); row.update(ph_qual=primary + 'AAA', w1flg=aperture)
    snapshot = deepcopy(row)
    _, record = build_catalogue(origin, 'allwise', 'allwise', row)
    assert record.get('photometry.W1.upper_limit') is (primary == 'U')
    assert record.get('photometry.W1.aperture.upper_limit') is (None if aperture is None else bool(aperture & 32))
    assert record.get('photometry.W1.psf.mag') == row['w1mpro']
    assert record.get('photometry.W1.aperture.mag') == row['w1mag']
    assert row == snapshot


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
def test_allwise_ra_uncertainty_stays_raw_without_a_verified_on_sky_definition(origin):
    row = catalogue_rows(origin, 'allwise')[0]
    _, record = build_catalogue(origin, 'allwise', 'allwise', row)
    assert record.get('position.ra.error') is None
    debt = {k: v for entry in load(origin, 'unmapped_fields.yaml')['unmapped'] for k, v in entry.items()}
    note = debt['locus_catalog_allwise#sigra']['note']
    assert 'One-sigma uncertainty in right ascension coordinate from the non-moving source extraction.' in note
    assert 'sec2_1a.html' in note and 'sigma(alpha cos delta)' in note


def test_gsc_public_identity_collision_check_across_all_frozen_antares_json():
    import json
    found = []

    def walk(value, file):
        if isinstance(value, dict):
            rows = value.get('bright_guide_star_cat')
            if isinstance(rows, list):
                found.extend((file, row) for row in rows if isinstance(row, dict))
            for item in value.values():
                walk(item, file)
        elif isinstance(value, list):
            for item in value:
                walk(item, file)

    for file in Path('tests/fixtures/antares').rglob('*.json'):
        walk(json.loads(file.read_text()), file)
    assert len(found) == 6
    assert sum('ztf' in file.parts for file, row in found) == 1
    assert sum('lsst' in file.parts for file, row in found) == 5
    ids = [row['hstID'] for file, row in found]
    assert all(isinstance(value, str) and value.strip() for value in ids)
    assert len(set(ids)) == len(ids)
    assert set(ids) == {'NCMN000020', 'S2JD003906', 'S2JC006941', 'S2JD000920', 'S2HI010122', 'S2HJ012647'}


@pytest.mark.parametrize('origin,index', [('ztf', 0), *[('lsst', i) for i in range(5)]])
def test_gsc_fixture_values_keep_public_names_native_bands_and_unknown_placeholders(origin, index):
    import math
    from copy import deepcopy
    row = catalogue_rows(origin, 'bright_guide_star_cat')[index]
    snapshot = deepcopy(row)
    portfolio, record = build_catalogue(origin, 'bright_guide_star_cat', 'gsc', row)
    expected = {
        'identity.object_id': row['hstID'], 'position.ra': row['RightAsc_deg'], 'position.dec': row['Declination_deg'],
        'astrometric_solution.epoch': row['PositionEpoch'],
        'classification.assessment.catalogue.class': row['classification'],
        'classification.assessment.multiple.flag': row['multipleFlag'],
        'classification.assessment.variable.flag': row['variableFlag'],
        'astrometric_solution.proper_motion.dec': row['decProperMotion'],
        'astrometric_solution.proper_motion.dec.error': row['decProperMotionErr'],
    }
    bands = ('U', 'B', 'V', 'R', 'I', 'J', 'H', 'K', 'Jpg', 'Fpg', 'Npg')
    for band in bands:
        expected['photometry.' + band + '.mag'] = row[band + 'Mag']
        expected['photometry.' + band + '.mag.error'] = row[band + 'MagErr']
        if row[band + 'Mag'] is not None:
            assert 0 < record.get('photometry.' + band + '.mag') < 30
            assert record.get('photometry.' + band + '.mag.error') > 0
    assert dict(record.fields) == expected and len(record.fields) == 31
    assert isinstance(record.get('identity.object_id'), str)
    assert record.get('identity.object_id') != row['gscID2']
    assert type(record.get('classification.assessment.catalogue.class')) is int
    assert record.get('classification.assessment.catalogue.class') == (0 if origin == 'ztf' else 3)
    assert record.get('classification.best.class') is None
    assert 1800 < record.get('astrometric_solution.epoch') < 2100
    assert 0 <= record.get('position.ra') < 360 and -90 <= record.get('position.dec') <= 90
    assert record.get('position.ra') == pytest.approx(math.degrees(row['RightAsc']), abs=1e-9, rel=0)
    assert record.get('position.dec') == pytest.approx(math.degrees(row['Declination']), abs=1e-9, rel=0)
    assert all(record.get('photometry.' + band + '.mag') is None for band in ('J', 'H', 'K'))
    assert record.get('morphology.position_angle') is None
    assert record.get('astrometric_solution.proper_motion.ra') is None
    assert record.get('astrometric_solution.proper_motion.ra.error') is None
    assert abs(record.get('astrometric_solution.proper_motion.dec')) < 1000
    assert 0 < record.get('astrometric_solution.proper_motion.dec.error') < 1000
    assert row == snapshot and portfolio.edges == ()
    debt = {k: v for entry in load(origin, 'unmapped_fields.yaml')['unmapped'] for k, v in entry.items()
            if k.startswith('locus_catalog_bright#')}
    assert len(debt) == 30
    assert debt['locus_catalog_bright#gscID2']['reason'] == 'bookkeeping'
    assert debt['locus_catalog_bright#positionangle']['reason'] == 'unestablished meaning'
    assert all('gsc23_release_notes.htm' in value['note'] for value in debt.values())
    assert not any('locus_catalog_bright#hstID' in entry for entry in load(origin, 'unmapped_fields.yaml')['unmapped'])


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
@pytest.mark.parametrize('state', ['null', 'missing'])
def test_gsc_unknown_public_name_never_falls_back_to_internal_row_key(origin, state):
    from copy import deepcopy
    row = deepcopy(catalogue_rows(origin, 'bright_guide_star_cat')[0])
    if state == 'null':
        row['hstID'] = None
    else:
        row.pop('hstID')
    _, record = build_catalogue(origin, 'bright_guide_star_cat', 'gsc', row)
    assert record.get('identity.object_id') is None
    assert record.get('position.ra') == row['RightAsc_deg']


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
def test_gsc_public_query_preserves_candidate_identity_and_uses_receipts_for_replay_and_continuation(origin):
    import json
    from copy import deepcopy
    from alertissimo.api import execute_dsl, validate_dsl
    from alertissimo.data_layer.execution import ExecutionResult
    from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
    from alertissimo.orchestration.normalization import summary_object_identity
    from alertissimo.orchestration.normalization.normalize import normalize_workflow_execution
    endpoint = 'get_by_ztf_object_id' if origin == 'ztf' else 'get_by_lsst_dia_object_id'
    payload = json.loads((Path('tests/fixtures/antares') / origin / (endpoint + '.json')).read_text())
    row = catalogue_rows(origin, 'bright_guide_star_cat')[0]
    payload['catalog_objects'] = {'bright_guide_star_cat': [row]}
    oid = payload['properties']['ztf_object_id'] if origin == 'ztf' else payload['properties']['survey']['lsst']['dia_object_id'][0]
    expected_route = ('antares', origin, endpoint)
    calls = []

    class Executor:
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            assert (broker, origin, endpoint) == expected_route
            calls.append((endpoint, deepcopy(dict(params or {}))))
            return ExecutionResult(deepcopy(payload), InternalExecutionProvenance(
                InternalExecutionId('gsc:public'), broker, origin, endpoint, params=params))

    source = (f'objects {oid} from {origin} via antares\nwith crossmatch from gsc via antares\n'
              'filter for every {filter} in [Fpg, Jpg]: (crossmatch@gsc:antares.photometry.{filter}.mag < 30)')
    validation = validate_dsl(source, continue_from=None)
    assert validation.is_runnable, validation
    executor = Executor()
    result = execute_dsl(source, executor=executor, continue_from=None)
    identities = {summary_object_identity(p) for p in result.portfolios}
    assert identities == {(origin, str(oid))} and len(calls) == 1
    record, = result.portfolios[0].records_of_type('crossmatch@gsc:antares')
    assert record.get('identity.object_id') == row['hstID']
    assert record.get('astrometric_solution.proper_motion.dec') == row['decProperMotion']
    assert record.get('astrometric_solution.proper_motion.dec.error') == row['decProperMotionErr']
    before = result.to_dict()
    replay = normalize_workflow_execution(result.staged.execution)
    assert {summary_object_identity(p) for p in replay.steps[-1].portfolios} == identities
    continued = execute_dsl(f'filter crossmatch@gsc:antares.identity.object_id = "{row["hstID"]}"',
                            executor=executor, continue_from=result)
    assert {summary_object_identity(p) for p in continued.portfolios} == identities
    assert len(calls) == 1 and result.to_dict() == before
    unknown = execute_dsl('filter for every {filter}: (crossmatch@gsc:antares.photometry.{filter}.mag < 30)',
                          executor=executor, continue_from=continued)
    assert not unknown.portfolios and len(calls) == 1
    negated_unknown = execute_dsl('filter NOT (for every {filter}: (crossmatch@gsc:antares.photometry.{filter}.mag < 30))',
                                  executor=executor, continue_from=continued)
    assert not negated_unknown.portfolios and len(calls) == 1


class CatalogueExecutor:
    """Offline composition of captured lookup and catalogue rows, not a live join."""
    def __init__(self, origin='ztf'):
        import json
        self.origin = origin
        self.endpoint = 'get_by_ztf_object_id' if origin == 'ztf' else 'get_by_lsst_dia_object_id'
        self.payload = json.loads((Path('tests/fixtures/antares') / origin / (self.endpoint + '.json')).read_text())
        self.payload['catalog_objects'] = {'gaia_dr3_gaia_source': [gaia_rows(origin)[0]],
                                          'allwise': [catalogue_rows(origin, 'allwise')[0]]}
        self.oid = (self.payload['properties']['ztf_object_id'] if origin == 'ztf'
                    else self.payload['properties']['survey']['lsst']['dia_object_id'][0])
        self.calls = []

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        from copy import deepcopy
        from alertissimo.data_layer.execution import ExecutionResult
        from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
        assert (broker, origin, endpoint) == ('antares', self.origin, self.endpoint)
        self.calls.append((endpoint, deepcopy(dict(params or {}))))
        return ExecutionResult(deepcopy(self.payload), InternalExecutionProvenance(
            InternalExecutionId('literal:catalogues'), broker, origin, endpoint, params=params))


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
def test_literal_gaia_and_allwise_bands_execute_and_replay_with_exact_fixture_values(origin):
    from alertissimo.api import execute_dsl, validate_dsl
    from alertissimo.orchestration.normalization.normalize import normalize_workflow_execution
    executor = CatalogueExecutor(origin)
    g = gaia_rows(origin)[0]['phot_g_mean_mag']
    w1 = catalogue_rows(origin, 'allwise')[0]['w1mpro']
    source = (f'objects {executor.oid} from {origin} via antares\n'
              'with crossmatch from gaia_dr3 via antares\nwith crossmatch from allwise via antares\n'
              f'filter crossmatch@gaia_dr3:antares.Photometry.G.Mag = {g} AND '
              f'crossmatch@allwise:antares.photometry.W1.psf.mag = {w1}')
    validation = validate_dsl(source, continue_from=None)
    assert validation.is_runnable, validation
    result = execute_dsl(source, executor=executor, continue_from=None)
    portfolio, = result.portfolios
    gaia, = portfolio.records_of_type('crossmatch@gaia_dr3:antares')
    wise, = portfolio.records_of_type('crossmatch@allwise:antares')
    assert gaia.get('photometry.G.mag') == g and wise.get('photometry.W1.psf.mag') == w1
    assert len(executor.calls) == 1
    replay = normalize_workflow_execution(result.staged.execution)
    replayed, = replay.steps[-1].portfolios
    for semantic_type in ('crossmatch@gaia_dr3:antares', 'crossmatch@allwise:antares'):
        original_record, = portfolio.records_of_type(semantic_type)
        replayed_record, = replayed.records_of_type(semantic_type)
        assert dict(replayed_record.fields) == dict(original_record.fields)
    continued = execute_dsl(f'filter crossmatch@gaia_dr3:antares.photometry.G.mag = {g}',
                            executor=executor, continue_from=result)
    assert len(continued.portfolios) == 1 and len(executor.calls) == 1
    wrong_case = validate_dsl('filter crossmatch@gaia_dr3:antares.photometry.g.mag < 30',
                              continue_from=result)
    assert not wrong_case.is_runnable
    assert 'declared bands: G, BP, RP, Grvs' in wrong_case.semantic.errors[0].message
    assert len(executor.calls) == 1


@pytest.mark.parametrize('index', range(3))
def test_milliquas_review_preserves_native_channels_labels_and_nullable_redshift(index):
    from copy import deepcopy
    row = catalogue_rows('lsst', 'milliquas')[index]
    before = deepcopy(row)
    portfolio, record = build_catalogue('lsst', 'milliquas', 'milliquas', row)
    assert dict(record.fields) == {
        'identity.object_id': row['name'], 'position.ra': row['ra'], 'position.dec': row['dec'],
        'redshift': row['z'], 'classification.assessment.catalogue.class': row['type'],
        'photometry.B.mag': row['bmag'], 'photometry.R.mag': row['rmag'],
    }
    assert (record.get('photometry.B.mag'), record.get('photometry.R.mag'), record.get('redshift')) == [
        (18.68, 17.9, 0.1), (20.58, 20.05, 1.7), (21.7, 21.09, None),
    ][index]
    assert 0 <= record.get('position.ra') < 360 and -90 <= record.get('position.dec') <= 90
    assert all(0 < record.get('photometry.' + band + '.mag') < 30 for band in ('B', 'R'))
    assert record.get('identity.object_id') != row['sid'] and record.get('classification.assessment.catalogue.class') == ('q' if index < 2 else 'X')
    assert record.get('classification.best.class') is None
    assert record.get('classification.assessment.catalogue.probability') is None
    assert record.get('classification.best.taxon') is None and record.get('redshift.method') is None
    assert row == before and portfolio.edges == ()
    if row['z'] is None:
        from alertissimo.dsl.predicate_lowering import lower_expression_predicate
        from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth
        for text in ('crossmatch@milliquas:antares.redshift < 2', 'NOT (crossmatch@milliquas:antares.redshift < 2)'):
            assert evaluate_portfolio_predicate_truth(portfolio, lower_expression_predicate(text, frozenset({'crossmatch'}))) is None


def test_milliquas_review_has_exact_field_accounting_citations_and_no_invented_ztf_payload():
    from alertissimo.data_layer.semantic_model import SemanticPathModel
    mappings = load('lsst', 'mappings.yaml')['mappings']
    mapped = {ref.split('#')[1] for path, refs in mappings.items()
              if path.startswith('crossmatch@milliquas:antares.') for ref in refs}
    debt = {key.split('#')[1]: value for entry in load('lsst', 'unmapped_fields.yaml')['unmapped']
            for key, value in entry.items() if key.startswith('locus_catalog_milliquas#')}
    assert mapped == {'name', 'ra', 'dec', 'z', 'type', 'bmag', 'rmag'}
    assert len(debt) == 11 and not mapped & debt.keys()
    assert mapped | debt.keys() == set().union(*(row.keys() for row in catalogue_rows('lsst', 'milliquas')))
    assert debt['qpct']['reason'] == 'unestablished meaning'
    assert debt['sid']['reason'] == 'bookkeeping'
    assert all(value['reason'] == 'specialist detail: kept raw, mapped on request'
               for field, value in debt.items() if field not in ('qpct', 'sid'))
    text = (ROOT / 'lsst/mappings.yaml').read_text()
    for path in mappings:
        if path.startswith('crossmatch@milliquas:antares.'):
            description = text.split('  ' + path + ':\n')[0].rsplit('\n', 2)[-2]
            assert 'description:' in description and 'quasars.org/Milliquas-ReadMe.txt' in description
    assert all('quasars.org/Milliquas-ReadMe.txt' in value['note'] for value in debt.values())
    assert catalogue_rows('ztf', 'milliquas') == []
    assert not any('milliquas' in key for key in load('ztf', 'mappings.yaml')['payloads'])
    model = SemanticPathModel.from_ontology()
    assert model.parameter_domain('photometry.{filter}', 'lsst', producer='milliquas') == ('B', 'R')


def test_milliquas_band_domain_does_not_depend_on_missing_or_zero_values():
    from copy import deepcopy
    from alertissimo.dsl.predicate_lowering import lower_expression_predicate
    from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth
    row = deepcopy(catalogue_rows('lsst', 'milliquas')[0]); row.update(bmag=None, rmag=0.0)
    portfolio, record = build_catalogue('lsst', 'milliquas', 'milliquas', row)
    assert record.get('photometry.B.mag') is None and record.get('photometry.R.mag') == 0.0
    expression = 'for every {filter}: (crossmatch@milliquas:antares.photometry.{filter}.mag < 30)'
    for text in (expression, 'NOT (' + expression + ')'):
        predicate = lower_expression_predicate(text, frozenset({'crossmatch'}), origins=('lsst',))
        assert evaluate_portfolio_predicate_truth(portfolio, predicate) is None
    with pytest.raises(ValueError, match='declared domain'):
        lower_expression_predicate('for any {filter} in [g]: (crossmatch@milliquas:antares.photometry.{filter}.mag < 30)',
                                   frozenset({'crossmatch'}), origins=('lsst',))


@pytest.mark.parametrize('condition', [
    'crossmatch@milliquas:antares.photometry.B.mag < 30 AND crossmatch@milliquas:antares.photometry.R.mag < 30',
    'for every {filter} in [B, R]: (crossmatch@milliquas:antares.photometry.{filter}.mag < 30)',
])
def test_milliquas_capture_query_reuses_its_locus_receipt_for_replay_and_continuation(condition):
    import json
    from copy import deepcopy
    from alertissimo.api import execute_dsl, validate_dsl
    from alertissimo.data_layer.execution import ExecutionResult
    from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
    from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
    probe = json.loads(Path('tests/fixtures/antares/lsst/catalog_crossmatch_probe.json').read_text())
    match = next(item for item in probe['matches'] if item['catalog_objects'].get('milliquas'))
    payload = deepcopy(match['locus']); payload['catalog_objects'] = deepcopy(match['catalog_objects'])
    snapshot = deepcopy(payload)
    oid = str(payload['properties']['survey']['lsst']['dia_object_id'][0])
    calls = []

    class Executor:
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            assert (broker, origin, endpoint) == ('antares', 'lsst', 'get_by_lsst_dia_object_id')
            assert str(params['lsst_object_id']) == oid
            calls.append(deepcopy(dict(params)))
            return ExecutionResult(deepcopy(payload), InternalExecutionProvenance(
                InternalExecutionId('milliquas:captured'), broker, origin, endpoint, params=params))

    source = f'objects {oid} from lsst via antares\nwith crossmatch from milliquas via antares\nfilter ' + condition
    assert validate_dsl(source, continue_from=None).is_runnable
    result = execute_dsl(source, executor=Executor(), continue_from=None)
    portfolio, = result.portfolios
    assert summary_object_identity(portfolio) == ('lsst', oid)
    record, = portfolio.records_of_type('crossmatch@milliquas:antares')
    assert record.get('identity.object_id') == match['catalog_objects']['milliquas'][0]['name']
    replay = normalize_workflow_execution(result.staged.execution)
    replayed, = replay.steps[-1].portfolios
    replayed_record, = replayed.records_of_type('crossmatch@milliquas:antares')
    assert dict(replayed_record.fields) == dict(record.fields)
    continued = execute_dsl('filter crossmatch@milliquas:antares.redshift < 2', executor=Executor(), continue_from=result)
    assert {summary_object_identity(item) for item in continued.portfolios} == {('lsst', oid)}
    assert result.workflow.dsl_version == 43 and payload == snapshot and len(calls) == 1


NED_FIELDS = {
    'Object_Name', 'RA_deg', 'DEC_deg', 'Redshift_1', 'Type',
    'angular_size_distance', 'co_moving_radial_distance', 'co_moving_tangential_distance',
    'luminosity_distance', 'cosmology_corrected_scale_pc_arcsec', 'distance_moduli_3k_cmb',
    'hubble_flow_distance_3k_cmb', 'hubble_flow_distance_scale_3k_cmb_pc_arcsec',
    'unc_distance_moduli_3k_cmb', 'heliocentric_velocity', 'unc_heliocentric_velocity',
    'gal_extinc_U', 'gal_extinc_B', 'gal_extinc_V', 'gal_extinc_R', 'gal_extinc_I',
    'gal_extinc_J', 'gal_extinc_H', 'gal_extinc_K', 'gal_extinc_L',
    'gal_extinc_E_B_minus_V', 'magnitude', 'morph_type',
}


def test_ned_review_accounts_for_all_136_fields_with_own_documentation():
    from collections import Counter
    from alertissimo.data_layer.semantic_model import SemanticPathModel
    mappings = load('lsst', 'mappings.yaml')['mappings']
    selected = {path: refs for path, refs in mappings.items() if path.startswith('crossmatch@ned:antares.')}
    mapped = {ref.split('#')[1] for refs in selected.values() for ref in refs}
    debt = {key.split('#')[1]: value for entry in load('lsst', 'unmapped_fields.yaml')['unmapped']
            for key, value in entry.items() if key.startswith('locus_catalog_ned#')}
    assert mapped == NED_FIELDS and len(mapped) == 28 and len(selected) == 32
    assert len(debt) == 108 and not mapped & debt.keys()
    row, = catalogue_rows('lsst', 'ned')
    assert mapped | debt.keys() == set(row) and len(row) == 136
    assert Counter(value['reason'] for value in debt.values()) == {
        'specialist detail: kept raw, mapped on request': 75, 'bookkeeping': 4,
        'unestablished meaning': 16, 'redundancy': 13,
    }
    assert debt['redshift_2']['reason'] == debt['redshift_unc']['reason'] == 'unestablished meaning'
    assert debt['diam_maj']['reason'] == debt['diam_min']['reason'] == 'unestablished meaning'
    text = (ROOT / 'lsst/mappings.yaml').read_text()
    for path in selected:
        description = text.split('  ' + path + ':\n')[0].rsplit('\n', 2)[-2]
        assert 'description:' in description and 'ned.ipac.caltech.edu/' in description
    assert all('ned.ipac.caltech.edu/' in value['note'] for value in debt.values())
    assert catalogue_rows('ztf', 'ned') == []
    assert not any('ned' in key for key in load('ztf', 'mappings.yaml')['payloads'])
    model = SemanticPathModel.from_ontology()
    assert model.parameter_domain('photometry.{filter}', 'lsst', producer='ned') == ('U', 'B', 'V', 'R', 'I', 'J', 'H', 'K', 'L')


def test_ned_capture_keeps_native_source_context_and_unknown_units():
    from copy import deepcopy
    row, = catalogue_rows('lsst', 'ned'); snapshot = deepcopy(row)
    portfolio, record = build_catalogue('lsst', 'ned', 'ned', row)
    assert record.get('identity.object_id') == 'APMUKS(BJ) B041005.43-463005.8'
    assert record.get('position.ra') == 62.90301 and record.get('position.dec') == -46.37392
    assert not any(path.startswith('separation.') for path in record.fields)
    assert row['Distance_arcmin'] == 0.0
    assert record.get('classification.assessment.catalogue.class') == 'G'
    assert record.get('photometry.unbanded.mag') == 19.27
    assert record.get('photometry.unbanded.band_label') is None
    assert record.get('photometry.unbanded.magnitude_system') is None
    expected = {'U': 0.071, 'B': 0.056, 'V': 0.043, 'R': 0.035, 'I': 0.025,
                'J': 0.012, 'H': 0.008, 'K': 0.005, 'L': 0.002}
    for band, value in expected.items():
        assert record.get('photometry.' + band + '.extinction') == value
    assert record.get('color.B-V.reddening') == 0.013
    for path in ('redshift', 'redshift.error', 'kinematics.radial_velocity', 'kinematics.radial_velocity.error',
                 'morphology.type', 'distance.estimate.cosmological.luminosity',
                 'distance.estimate.hubble_flow', 'distance.estimate.hubble_flow.modulus.error',
                 'classification.best.class', 'classification.best.taxon'):
        assert record.get(path) is None
    assert not any(path.endswith('.unit') for path in record.fields)
    assert not any('.cosmology.' in path for path in record.fields)
    assert portfolio.edges == () and row == snapshot


def test_ned_synthetic_nonnull_routing_keeps_units_frames_and_values_separate():
    """Routing probes only: the captured NED distances and velocities are null."""
    from copy import deepcopy
    row = deepcopy(catalogue_rows('lsst', 'ned')[0])
    probes = {
        'angular_size_distance': ('distance.estimate.cosmological.angular_diameter', 20.0),
        'co_moving_radial_distance': ('distance.estimate.cosmological.comoving_radial', 21.0),
        'co_moving_tangential_distance': ('distance.estimate.cosmological.comoving_transverse', 22.0),
        'luminosity_distance': ('distance.estimate.cosmological.luminosity', 23.0),
        'cosmology_corrected_scale_pc_arcsec': ('distance.estimate.cosmological.scale', 100.0),
        'hubble_flow_distance_3k_cmb': ('distance.estimate.hubble_flow', 24.0),
        'hubble_flow_distance_scale_3k_cmb_pc_arcsec': ('distance.estimate.hubble_flow.scale', 110.0),
        'distance_moduli_3k_cmb': ('distance.estimate.hubble_flow.modulus', 31.9),
        'unc_distance_moduli_3k_cmb': ('distance.estimate.hubble_flow.modulus.error', 0.2),
        'heliocentric_velocity': ('kinematics.radial_velocity', -100.0),
        'unc_heliocentric_velocity': ('kinematics.radial_velocity.error', 5.0),
    }
    row.update({field: value for field, (_, value) in probes.items()})
    row.update(Redshift_1=0.03, redshift_2=0.9, redshift_unc=0.7, morph_type='Sb')
    snapshot = deepcopy(row)
    _, record = build_catalogue('lsst', 'ned', 'ned', row)
    for field, (path, value) in probes.items():
        assert record.get(path) == value
    for method in ('cosmological', 'hubble_flow'):
        assert record.get('distance.estimate.' + method + '.unit') == 'Mpc'
        assert record.get('distance.estimate.' + method + '.scale.unit') == 'pc_per_arcsec'
    assert record.get('redshift') == 0.03 and record.get('redshift.error') is None
    assert record.get('morphology.type') == 'Sb' and record.get('separation') is None
    assert not any('.cosmology.' in path for path in record.fields)
    assert row == snapshot
    row['Redshift_1'] = None
    _, null = build_catalogue('lsst', 'ned', 'ned', row)
    assert null.get('redshift') is None  # Never borrow the unresolved second alias.


@pytest.mark.parametrize('method,field', [
    ('cosmological', 'angular_size_distance'), ('cosmological', 'co_moving_radial_distance'),
    ('cosmological', 'co_moving_tangential_distance'), ('cosmological', 'luminosity_distance'),
    ('hubble_flow', 'hubble_flow_distance_3k_cmb'),
])
def test_ned_distance_unit_requires_its_value_and_zero_is_not_unknown(method, field):
    from copy import deepcopy
    row = deepcopy(catalogue_rows('lsst', 'ned')[0])
    row['cosmology_corrected_scale_pc_arcsec'] = 1.0
    _, record = build_catalogue('lsst', 'ned', 'ned', row)
    assert record.get('distance.estimate.' + method + '.unit') is None
    assert record.get('distance.estimate.cosmological.scale.unit') == 'pc_per_arcsec'
    row[field] = 0.0
    _, record = build_catalogue('lsst', 'ned', 'ned', row)
    assert record.get('distance.estimate.' + method + '.unit') == 'Mpc'


@pytest.mark.parametrize('value', [None, ''])
def test_ned_missing_unbanded_magnitude_stays_unknown(value):
    from copy import deepcopy
    row = deepcopy(catalogue_rows('lsst', 'ned')[0]); row['magnitude'] = value
    _, record = build_catalogue('lsst', 'ned', 'ned', row)
    assert record.get('photometry.unbanded.mag') is None


def test_ned_band_quantifier_never_uses_unbanded_magnitude():
    from alertissimo.dsl.predicate_lowering import lower_expression_predicate
    from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth
    portfolio, _ = build_catalogue('lsst', 'ned', 'ned', catalogue_rows('lsst', 'ned')[0])
    for text in ('for every {filter}: (crossmatch@ned:antares.photometry.{filter}.extinction < 1)',):
        predicate = lower_expression_predicate(text, frozenset({'crossmatch'}), origins=('lsst',))
        assert evaluate_portfolio_predicate_truth(portfolio, predicate) is True
    expression = 'for any {filter}: (crossmatch@ned:antares.photometry.{filter}.mag < 30)'
    for text in (expression, 'NOT (' + expression + ')'):
        predicate = lower_expression_predicate(text, frozenset({'crossmatch'}), origins=('lsst',))
        assert evaluate_portfolio_predicate_truth(portfolio, predicate) is None
    with pytest.raises(ValueError, match='declared domain'):
        lower_expression_predicate('for any {filter} in [unbanded]: (crossmatch@ned:antares.photometry.{filter}.mag < 30)',
                                   frozenset({'crossmatch'}), origins=('lsst',))


@pytest.mark.parametrize('condition', [
    'crossmatch@ned:antares.photometry.unbanded.mag < 30 AND crossmatch@ned:antares.photometry.B.extinction < 1',
    'for every {filter}: (crossmatch@ned:antares.photometry.{filter}.extinction < 1)',
])
def test_ned_captured_locus_executes_and_reuses_receipts_without_new_calls(condition):
    import json
    from copy import deepcopy
    from alertissimo.api import execute_dsl, validate_dsl
    from alertissimo.data_layer.execution import ExecutionResult
    from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
    from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
    probe = json.loads(Path('tests/fixtures/antares/lsst/catalog_crossmatch_probe.json').read_text())
    match = next(item for item in probe['matches'] if item['catalog_objects'].get('ned'))
    payload = deepcopy(match['locus']); payload['catalog_objects'] = deepcopy(match['catalog_objects'])
    snapshot = deepcopy(payload)
    oid = str(payload['properties']['survey']['lsst']['dia_object_id'][0]); calls = []

    class Executor:
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            assert (broker, origin, endpoint) == ('antares', 'lsst', 'get_by_lsst_dia_object_id')
            assert str(params['lsst_object_id']) == oid
            calls.append(deepcopy(dict(params)))
            return ExecutionResult(deepcopy(payload), InternalExecutionProvenance(
                InternalExecutionId('ned:captured'), broker, origin, endpoint, params=params))

    source = f'objects {oid} from lsst via antares\nwith crossmatch from ned via antares\nfilter ' + condition
    assert validate_dsl(source, continue_from=None).is_runnable
    result = execute_dsl(source, executor=Executor(), continue_from=None)
    portfolio, = result.portfolios
    assert summary_object_identity(portfolio) == ('lsst', oid)
    record, = portfolio.records_of_type('crossmatch@ned:antares')
    assert record.get('identity.object_id') == match['catalog_objects']['ned'][0]['Object_Name']
    replay = normalize_workflow_execution(result.staged.execution)
    replayed, = replay.steps[-1].portfolios
    replayed_record, = replayed.records_of_type('crossmatch@ned:antares')
    assert dict(replayed_record.fields) == dict(record.fields)
    continued = execute_dsl('filter crossmatch@ned:antares.color.B-V.reddening < 1', executor=Executor(), continue_from=result)
    assert {summary_object_identity(item) for item in continued.portfolios} == {('lsst', oid)}
    assert result.workflow.dsl_version == 43 and payload == snapshot and len(calls) == 1


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
def test_gsc_closeout_maps_dec_motion_and_keeps_unestablished_ra_and_shape_raw(origin):
    from copy import deepcopy
    row = deepcopy(catalogue_rows(origin, 'bright_guide_star_cat')[0])
    for motion, error in ((-12.5, 0.0), (0.0, None), (None, None)):
        row.update(decProperMotion=motion, decProperMotionErr=error)
        snapshot = deepcopy(row)
        _, record = build_catalogue(origin, 'bright_guide_star_cat', 'gsc', row)
        assert record.get('astrometric_solution.proper_motion.dec') == motion
        assert record.get('astrometric_solution.proper_motion.dec.error') == error
        assert record.get('astrometric_solution.proper_motion.ra') is None
        assert not any(path.startswith('morphology.') for path in record.fields)
        assert row == snapshot
    debt = {key: value for entry in load(origin, 'unmapped_fields.yaml')['unmapped'] for key, value in entry.items()}
    for field in ('raProperMotion', 'raProperMotionErr', 'semiMajorAxis', 'positionangle', 'eccentricity'):
        assert 'CATALOG=GSC240' in debt['locus_catalog_bright#' + field]['note']
    assert 'cos(dec)' in debt['locus_catalog_bright#raProperMotion']['note']
    assert 'unit pixel' in debt['locus_catalog_bright#semiMajorAxis']['note']
    assert 'East of North' in debt['locus_catalog_bright#positionangle']['note']
    assert 'GSC2 obj positionangle' in debt['locus_catalog_bright#positionangle']['note']


def test_closeout_bookkeeping_keys_do_not_become_source_identity():
    from copy import deepcopy
    for origin, catalogue, raw, producer in (
        ('ztf', '2mass_psc', 'pts_key', 'twomass_psc'),
        ('ztf', 'gaia_dr3_variability', 'solid', 'gaia_dr3_variability'),
        ('lsst', 'gaia_dr3_variability', 'solid', 'gaia_dr3_variability'),
    ):
        row = deepcopy(catalogue_rows(origin, catalogue)[0]); snapshot = deepcopy(row)
        _, record = build_catalogue(origin, catalogue, producer, row)
        assert record.get('identity.object_id') == row['designation' if producer == 'twomass_psc' else 'source']
        assert not any(raw in path for path in record.fields)
        payload_name = 'locus_catalog_2mass' if producer == 'twomass_psc' else 'locus_catalog_gaia_variability'
        debt = {key: value for entry in load(origin, 'unmapped_fields.yaml')['unmapped'] for key, value in entry.items()}
        assert debt[payload_name + '#' + raw]['reason'] == 'bookkeeping'
        assert row == snapshot


@pytest.mark.parametrize('offset', [None, 0.0, 0.5])
def test_ned_search_centre_offset_stays_raw_and_cannot_be_an_association_offset(offset):
    from copy import deepcopy
    row = deepcopy(catalogue_rows('lsst', 'ned')[0]); row['Distance_arcmin'] = offset
    snapshot = deepcopy(row)
    _, record = build_catalogue('lsst', 'ned', 'ned', row)
    assert not any(path.startswith('separation.') for path in record.fields)
    assert row == snapshot
    debt = {key: value for entry in load('lsst', 'unmapped_fields.yaml')['unmapped'] for key, value in entry.items()}
    assert debt['locus_catalog_ned#Distance_arcmin']['reason'] == 'specialist detail: kept raw, mapped on request'
    for alias in ('redshift_2', 'redshift_unc', 'Velocity_1', 'velocity_2'):
        assert debt['locus_catalog_ned#' + alias]['reason'] == 'unestablished meaning'


@pytest.fixture(scope="module")
def december_catalogues():
    import json

    return json.loads(Path("tests/fixtures/antares/catalogue_matches_20261213.json").read_text())


@pytest.mark.parametrize(("oid", "catalogue", "leaf", "value"), [
    ("ZTF23aaklqou", "rc3", "identity.object_id", "PGC50063"),
    ("ZTF23aaklqou", "tns", "photometry.unbanded.mag", 14.899999618530273),
    ("ZTF20aaywnna", "twomass_xsc", "photometry.J.aperture.mag", 11.726),
    ("ZTF20aaywnna", "xmm_dr8", "identity.source_id", "101127702010001"),
    ("ZTF26aahjpbx", "sdss_gals", "identity.object_id", "588017730300150367"),
    ("ZTF26aaonmha", "sdss_stars", "photometry.u.aperture.mag", 21.080900192260742),
    ("170032917163016282", "sdss_gals", "identity.object_id", "588017730300150367"),
    ("314003014107006318", "sdss_stars", "identity.object_id", "588848900436394145"),
    ("170503521580875964", "twomass_xsc", "identity.object_id", "16505342-1500143"),
])
def test_december_catalogue_rows_execute_and_replay(december_catalogues, oid, catalogue, leaf, value):
    from copy import deepcopy

    from alertissimo.api import execute_dsl
    from alertissimo.data_layer.execution import ExecutionResult
    from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
    from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity

    lookup = december_catalogues["lookups"][oid]
    capture = december_catalogues["loci"][lookup["locus_id"]]
    origin = lookup["origin"]
    endpoint = "get_by_ztf_object_id" if origin == "ztf" else "get_by_lsst_dia_object_id"
    payload = {"locus_id": lookup["locus_id"], "properties": lookup["properties"],
               "ra": capture["ra"], "dec": capture["dec"], "catalog_match_response": capture["response"]}
    calls = []
    route = ("antares", origin, endpoint)

    class Executor:
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            assert (broker, origin, endpoint) == route
            calls.append(endpoint)
            return ExecutionResult(deepcopy(payload), InternalExecutionProvenance(
                InternalExecutionId(f"catalogues:{len(calls)}"), broker, origin, endpoint, params=params))

    native_name = {"rc3": "RC3", "tns": "tns_public_objects", "twomass_xsc": "2mass_xsc",
                   "xmm_dr8": "xmm3_dr8"}.get(catalogue, catalogue)
    native = [row for row in capture["response"]["data"] if row["meta"]["catalog_name"] == native_name]
    semantic_type = f"crossmatch@{catalogue}:antares"
    source = f"objects {oid} from {origin} via antares\nwith crossmatch from {catalogue} via antares"
    executed = execute_dsl(source, executor=Executor(), continue_from=None)
    replayed = normalize_workflow_execution(executed.staged.execution)

    for portfolios in (executed.portfolios, replayed.steps[-1].portfolios):
        portfolio, = portfolios
        assert summary_object_identity(portfolio) == (origin, oid)
        records = portfolio.records_of_type(semantic_type)
        assert len(records) == len(native)
        assert value in [record.get(leaf) for record in records]
        assert sorted((r.get("position.ra"), r.get("position.dec"), r.get("separation.total")) for r in records) == sorted(
            (r["attributes"]["ra"], r["attributes"]["dec"], r["meta"]["separation"]) for r in native)
        assert not any(r.semantic_type == "classification@tns:antares" for r in portfolio.records)
        if catalogue == "xmm_dr8":
            assert len(records) == 7
            assert len({r.get("identity.source_id") for r in records}) == 7
            assert {r.get("identity.object_id") for r in records} == {"3XMM J122906.7+020308"}
    assert calls == [endpoint]
    assert executed.staged.execution.steps[0].executions[0].payload["catalog_match_response"] == capture["response"]


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
def test_december_match_payloads_account_for_every_reviewed_row_leaf(december_catalogues, origin):
    from alertissimo.data_layer.runtime.payload_paths import payload_rows
    from tools.audit_payload_mapping_coverage import _leaf_paths

    document = load(origin, "mappings.yaml")
    unmapped = {next(iter(entry)) for entry in load(origin, "unmapped_fields.yaml")["unmapped"]}
    mapped = {ref for refs in document["mappings"].values() for ref in refs}
    for key, definition in document["payloads"].items():
        if not key.startswith("locus_match_"):
            continue
        rows = [item.value for lookup in december_catalogues["lookups"].values() if lookup["origin"] == origin
                for item in payload_rows({"catalog_match_response": december_catalogues["loci"][lookup["locus_id"]]["response"]},
                                         key=key, definition=definition)]
        assert rows, key
        assert {f"{key}#{field}" for row in rows for field in _leaf_paths(row)} <= mapped | unmapped


@pytest.mark.parametrize(("origin", "oid"), [("ztf", "ZTF26aaonmha"), ("lsst", "314003014107006318")])
def test_registered_client_preserves_match_metadata_and_the_existing_sdk_cache(december_catalogues, origin, oid, monkeypatch):
    import io
    import json
    import sys
    from types import SimpleNamespace

    from alertissimo.data_layer.execution import EndpointRegistry
    from alertissimo.data_layer.execution import antares
    from alertissimo.data_layer.execution.transports import PythonClientTransport

    lookup = december_catalogues["lookups"][oid]
    capture = december_catalogues["loci"][lookup["locus_id"]]
    locus = SimpleNamespace(locus_id=lookup["locus_id"])
    endpoint = "get_by_ztf_object_id" if origin == "ztf" else "get_by_lsst_dia_object_id"
    target = "ztf_object_id" if origin == "ztf" else "lsst_object_id"
    requests = []

    def lookup_locus(value):
        assert value == oid
        return locus

    def fetch(url, *, timeout):
        assert timeout == 5
        assert url == capture["url"]
        requests.append(url)
        return io.BytesIO(json.dumps(capture["response"]).encode())

    monkeypatch.setitem(sys.modules, "antares_client.search", SimpleNamespace(**{endpoint: lookup_locus}))
    monkeypatch.setitem(sys.modules, "antares_client.config", SimpleNamespace(config={
        "ANTARES_API_BASE_URL": "https://api.antares.noirlab.edu/v1/", "API_TIMEOUT": 5,
    }))
    monkeypatch.setattr(antares, "urlopen", fetch)
    spec = EndpointRegistry().resolve("antares", origin, endpoint)
    result = PythonClientTransport().execute(spec, {target: oid})
    assert result.payload is locus
    assert requests == [capture["url"]]
    assert locus.catalog_match_response == capture["response"]
    gaia, = locus.catalog_objects["gaia_dr3_gaia_source"]
    assert gaia["source_id"] == 3833530685621513728
