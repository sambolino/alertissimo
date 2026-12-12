"""Regression tests against the frozen authenticated Lasair/LSST capture."""
from __future__ import annotations
from itertools import count
import json
from pathlib import Path
import pytest
import yaml
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance, InternalPortfolioId, InternalRecordId
from alertissimo.data_layer.runtime.record_builder import build_portfolio_from_execution, build_portfolios_from_execution
from tools.audit_payload_mapping_coverage import audit_payload
CAPTURE=Path(__file__).parent/'fixtures/lasair/lsst/capture_20260813T140948Z'
MAPPINGS=Path(__file__).parents[1]/'alertissimo/data_layer/providers/lasair/lsst/mappings.yaml'
ENDPOINTS=Path(__file__).parents[1]/'alertissimo/data_layer/providers/lasair/lsst/endpoints.yaml'
def _fixture(name):return json.loads((CAPTURE/f'{name}.json').read_text())
def _build(endpoint,payload):
 eid=InternalExecutionId(f'execution:fixture:{endpoint}');ids=count()
 return build_portfolio_from_execution(ExecutionResult(payload=payload,execution_provenance=InternalExecutionProvenance(internal_execution_id=eid,broker='lasair',origin='lsst',endpoint=endpoint)),mappings_path=MAPPINGS,internal_portfolio_id=InternalPortfolioId('portfolio:fixture'),record_id_factory=lambda:InternalRecordId(f'record:{next(ids)}'),validate_semantic_model=True)
def _zero(endpoint,name):
 report=audit_payload(_fixture(name),broker='lasair',origin='lsst',endpoint=endpoint,payload_file=str(CAPTURE/f'{name}.json'));assert 'Unaccounted leaves: 0' in report

def test_live_lsst_surface_shapes_are_frozen():
 c=_fixture('object_with_context');r=_fixture('object_raw')
 assert c['diaObjectId']=='313761042336317573';assert 'lasairData' in c;assert 'lasairData' not in r
 assert len(c['diaSourcesList'])==245;assert len(c['diaForcedSourcesList'])==345
 assert c['lasairData']['nDiaSources']==259;assert r['diaObject']['nDiaSources']==259
 assert _fixture('cone_all')=={'objects':[{'object':313761042336317573,'separation':0.0}],'count':1,'nearest':{'object':313761042336317573,'separation':0.0}}
 assert _fixture('cone_nearest')=={'nearest':{'object':313761042336317573,'separation':0.0}};assert _fixture('cone_count')=={'count':1}
 assert _fixture('query_object')==[{'diaObjectId':313761042336317573}];assert _fixture('query_object_qualified')==[{'diaObjectId':313761042336317573}]
 assert yaml.safe_load(ENDPOINTS.read_text())['endpoints']['cone']['output']['type']=='object'

def test_live_object_variants_are_fully_accounted_and_build_records():
 for name in ('object_default','object_with_context','object_raw'):_zero('object',name)
 p=_fixture('object_with_context');portfolio=_build('object',p)
 summary=next(r for r in portfolio.records if r.semantic_type=='summary@lsst:lasair');f=dict(summary.fields)
 assert f['identity.object_id']=='313761042336317573';assert f['detection_count']==259
 assert f['time.first_mjd']==pytest.approx(61003.324393250674);assert f['time.last_mjd']==pytest.approx(61235.41918367943)
 types={r.semantic_type for r in portfolio.records};assert 'measurement@lsst:lasair' in types;assert 'classification@sherlock:lasair' in types;assert 'crossmatch@desi:lasair' in types
 det=[r for r in portfolio.records if r.semantic_type=='measurement@lsst:lasair'];assert len(det)>=len(p['diaSourcesList'])
 assert any(any(k.startswith('photometry.') and k.endswith('.psf.flux') for k in r.fields) for r in det)
 assert any(any(k.startswith('forced_photometry.') and k.endswith('.psf.flux') for k in r.fields) for r in det)
 lightcurves=[r for r in portfolio.records if r.semantic_type=='lightcurve@lsst:lasair'];assert len(lightcurves)==1
 lightcurve=dict(lightcurves[0].fields)
 assert len(lightcurve['points'])==len(p['diaSourcesList'])==245
 assert len(lightcurve['forced_photometry_points'])==len(p['diaForcedSourcesList'])==345
 first_source=p['diaSourcesList'][0];first_point=lightcurve['points'][0]
 assert first_point['identity.source_id']==first_source['diaSourceId'];assert first_point['time.mjd']==first_source['midpointMjdTai']
 assert first_point[f"photometry.{first_source['band']}.psf.flux"]==first_source['psfFlux']
 first_forced=p['diaForcedSourcesList'][0];first_forced_point=lightcurve['forced_photometry_points'][0]
 assert first_forced_point['identity.source_id']==first_forced['diaForcedSourceId'];assert first_forced_point['time.mjd']==first_forced['midpointMjdTai']
 assert first_forced_point[f"forced_photometry.{first_forced['band']}.psf.flux"]==first_forced['psfFlux']

def test_live_query_and_cone_all_are_fully_accounted():
 _zero('query','query_object');_zero('query','query_object_qualified');_zero('cone','cone_all')
 q=next(r for r in _build('query',_fixture('query_object')).records if r.semantic_type=='summary@lsst:lasair');assert q.fields['identity.object_id']==313761042336317573
 c=next(r for r in _build('cone',_fixture('cone_all')).records if r.semantic_type=='summary@lsst:lasair');assert c.fields['identity.object_id']==313761042336317573


@pytest.mark.parametrize('name', ('object_default', 'object_with_context'))
def test_r0b_links_only_the_blamed_detection_in_the_capture(name):
    payload = _fixture(name)
    portfolio = _build('object', payload)
    edge, = portfolio.edges
    score = portfolio.get_record(edge.subject)
    detection = portfolio.get_record(edge.target)
    index, annotation = next((i, row) for i, row in enumerate(payload['lasairData']['annotations'])
                             if row['topic'] == 'r0b_lvra')
    assert edge.edge_type == '--derived_from-->'
    assert score.semantic_type == 'classification@r0b_lvra:lasair'
    assert dict(score.fields) == {'contest.real.bogus.score': float(annotation['classification']),
                                  'provenance.producer.version': annotation['version']}
    assert edge.internal_source == score.internal_source
    assert edge.internal_source.payload_index == index
    assert detection.internal_source.payload_key == 'diaSourcesList'
    assert detection.get('identity.source_id') == int(json.loads(annotation['classdict'])['blame_diaSourceId'])


@pytest.mark.parametrize('mode', ('missing', 'malformed', 'forced-only', 'ambiguous', 'rounded'))
def test_r0b_score_survives_an_unusable_source_pointer(mode):
    payload = _fixture('object_with_context')
    detection = payload['diaSourcesList'][0]
    source_id = detection['diaSourceId']
    metadata = {
        'missing': '{}',
        'malformed': '{?',
        'forced-only': json.dumps({'blame_diaSourceId': str(payload['diaForcedSourcesList'][0]['diaForcedSourceId'])}),
        'ambiguous': json.dumps({'blame_diaSourceId': str(source_id)}),
        'rounded': json.dumps({'blame_diaSourceId': float(source_id)}),
    }[mode]
    if mode == 'ambiguous':
        payload['diaSourcesList'].append({**detection, 'midpointMjdTai': detection['midpointMjdTai'] + 1})
    payload['lasairData']['annotations'] = [
        {'topic': 'LVRA', 'classification': '0.8', 'classdict': json.dumps({'blame_diaSourceId': source_id})},
        {'topic': 'r0b_lvra', 'classification': 'NaN', 'classdict': json.dumps({'blame_diaSourceId': source_id})},
        {'topic': 'r0b_lvra', 'classification': '0', 'classdict': metadata,
         'timestamp': detection['midpointMjdTai']},
    ]
    portfolio = _build('object', payload)
    score, = [r for r in portfolio.records if r.semantic_type == 'classification@r0b_lvra:lasair']
    assert dict(score.fields) == {'contest.real.bogus.score': 0.0}
    assert score.internal_source.payload_index == 2
    assert all(r.semantic_type != 'classification@lvra:lasair' for r in portfolio.records)
    assert not portfolio.edges

def test_live_sherlock_lite_and_full_are_fully_accounted():
 for endpoint,names in (('sherlock_object',('sherlock_object_lite','sherlock_object_full')),('sherlock_position',('sherlock_position_lite','sherlock_position_full'))):
  for name in names:_zero(endpoint,name)
 full=_fixture('sherlock_object_full');assert len(full['crossmatches'])==2;portfolio=_build('sherlock_object',full)
 types={r.semantic_type for r in portfolio.records};assert 'classification@sherlock:lasair' in types;assert 'crossmatch@desi:lasair' in types
 matches=[r for r in portfolio.records if r.semantic_type=='crossmatch@desi:lasair'];assert sorted(r.fields['rank'] for r in matches)==[1,2]
 first=next(r for r in matches if r.fields['rank']==1);assert first.fields['photometry.W1.mag']==pytest.approx(18.4319);assert first.fields['photometry.r.mag']==pytest.approx(20.4716)

def test_lsst_sherlock_does_not_restore_known_bad_shortcuts():
 d=yaml.safe_load(MAPPINGS.read_text());m=d['mappings'];t=d['transforms'];p=d['payloads']
 assert p['diaSourcesList']=={'endpoint':'object','path':'diaSourcesList[]','object_partition':{'mode':'single'}}
 assert p['diaForcedSourcesList']=={'endpoint':'object','path':'diaForcedSourcesList[]','object_partition':{'mode':'single'}}
 endpoint=yaml.safe_load(ENDPOINTS.read_text())['endpoints']['object']
 assert endpoint['params']['objectId']['bind']=='target_id'
 assert p['cone_objects']=={'endpoint':'cone','path':'objects[]','object_partition':{'mode':'field','field':'object'}}
 assert all('photoZ' not in r for r in m.get('crossmatch@{producer}:lasair.redshift',[]));assert 'crossmatch@{producer}:lasair.redshift.error' not in m
 assert all('merged_rank' not in r for r in m['crossmatch@{producer}:lasair.rank'])
 for spec in t['crossmatch@{producer}:lasair.provenance.producer.id'].values():assert spec.get('default')=='unknown';assert spec['map']['DESI']=='desi'

@pytest.mark.parametrize('name',('sherlock_object_lite','sherlock_object_full'))
def test_authoritative_lsst_object_sherlock_remains_one_portfolio(name):
 _zero('sherlock_object',name);payload=_fixture(name)
 provenance=InternalExecutionProvenance(InternalExecutionId(f'execution:{name}'),'lasair','lsst','sherlock_object')
 (portfolio,)=build_portfolios_from_execution(ExecutionResult(payload,provenance),mappings_path=MAPPINGS,validate_semantic_model=True)
 assert set(payload['classifications'])=={'313761042336317573'}
 assert {row['transient_object_id'] for row in payload['crossmatches']}=={'313761042336317573'}
 assert {r.internal_source.payload_key.rsplit('_',1)[-1] for r in portfolio.records if r.internal_source is not None}>={'classifications','crossmatches'}
 assert 'sherlock_objects' not in yaml.safe_load(ENDPOINTS.read_text())['endpoints']


@pytest.mark.parametrize('endpoint,name', [
    ('object', 'object_with_context'), ('sherlock_object', 'sherlock_object_lite'),
    ('sherlock_object', 'sherlock_object_full'), ('sherlock_position', 'sherlock_position_lite'),
    ('sherlock_position', 'sherlock_position_full'),
])
def test_lsst_sherlock_hypothesis_is_separate_from_source_type(endpoint, name):
    payload = _fixture(name)
    portfolio = _build(endpoint, payload)
    matches = [r for r in portfolio.records if r.semantic_type == 'crossmatch@desi:lasair']
    native = [payload['lasairData']['sherlock']] if endpoint == 'object' else payload['crossmatches']
    assert len(matches) == len(native)
    for record, row in zip(matches, native, strict=True):
        assert record.get('classification.assessment.catalogue.class') == 'galaxy'
        assert record.get('transient.classification.best.class') == row.get('association_type') == 'SN'
        assert record.get('transient.classification.best.taxon') == (2220, 2242, 2246)
        assert record.get('transient.classification.best.method') == 'association'
        assert record.get('search_radius') == row.get('original_search_radius_arcsec')
        assert not any(k.startswith(('classification.best', 'classification.assessment.sherlock'))
                       or k in {'transient.classification.best.score', 'redshift.photometric'} for k in record.fields)


@pytest.mark.parametrize('variant, branch', [('object_default', 'lasairData'), ('object_raw', 'diaObject')])
def test_lsst_non_crossmatch_aliases_keep_packet_units_and_unknowns(variant, branch):
    payload = _fixture(variant)
    row = payload[branch]
    portfolio = _build('object', payload)
    summary = next(record for record in portfolio.records if record.semantic_type == 'summary@lsst:lasair')
    assert summary.get('detection_count') == 259
    assert summary.get('time.snapshot_mjd') == pytest.approx(61235.42093666764)
    assert summary.get('photometry.g.psf.flux.mean') == row['g_psfFluxMean']
    assert summary.get('photometry.g.psf.flux.mean') < 0
    assert summary.get('photometry.g.psf.flux.mean.error') == row['g_psfFluxMeanErr']
    assert summary.get('photometry.g.psf.flux.maximum_slope') is None
    assert summary.get('photometry.g.psf.flux.measurement_count') == row['g_psfFluxNdata']
    for band in ('g', 'r'):
        path = f'science_image.forced_photometry.{band}.psf.flux.mean'
        assert summary.get(path) == row[f'{band}_scienceFluxMean']
        assert summary.get(path + '.error') == row[f'{band}_scienceFluxMeanErr']
    if branch == 'lasairData':
        assert summary.get('position.galactic.latitude') == pytest.approx(-46.0374)
        assert summary.get('position.ecliptic.longitude') == pytest.approx(37.6485665274)
        assert summary.get('position.ecliptic.latitude') == pytest.approx(-67.8200571948)
    first = next(r for r in portfolio.records if r.semantic_type == 'measurement@lsst:lasair'
                 and r.internal_source.payload_key == 'diaSourcesList')
    native_algorithm = payload['diaSourcesList'][0]['trailAlgorithm']
    assert native_algorithm == (1 if branch == 'lasairData' else None)
    assert first.get('image_metrics.trail.algorithm') == ('sdss_shape' if native_algorithm == 1 else None)
    assert first.get('image_metrics.trail.fit_failed') is payload['diaSourcesList'][0]['trail_flag']


def test_lsst_forced_means_do_not_mix_unit_compatible_but_distinct_input_families():
    payload = _fixture('object_with_context')
    context = payload['lasairData']
    context['g_fpFluxMean'] = 0.0
    context['g_fpFluxMeanErr'] = None
    payload['diaObject']['i_scienceFluxMeanErr'] = 12.0
    context['i_scienceFluxMean'] = -1.0
    context['i_scienceFluxMeanErr'] = float('nan')
    first, second = payload['diaSourcesList'][:2]
    first.update(trailAlgorithm=2, trail_flag=True)
    second.update(trailAlgorithm=99, trail_flag=None)
    portfolio = _build('object', payload)
    summary = next(record for record in portfolio.records if record.semantic_type == 'summary@lsst:lasair')
    assert summary.get('forced_photometry.g.psf.flux.mean') is None
    assert summary.get('science_image.forced_photometry.g.psf.flux.mean') == context['g_scienceFluxMean']
    assert summary.get('science_image.forced_photometry.g.psf.flux.mean.error') == context['g_scienceFluxMeanErr']
    assert summary.get('science_image.forced_photometry.i.psf.flux.mean') == -1.0
    assert summary.get('science_image.forced_photometry.i.psf.flux.mean.error') is None
    detections = {r.get('identity.source_id'): r for r in portfolio.records if
                  r.semantic_type == 'measurement@lsst:lasair' and r.internal_source.payload_key == 'diaSourcesList'}
    resolved = detections[first['diaSourceId']]
    assert resolved.get('image_metrics.trail.algorithm') == 'hsm_shape'
    assert resolved.get('image_metrics.trail.fit_failed') is True
    unknown = detections[second['diaSourceId']]
    assert unknown.get('image_metrics.trail.algorithm') is None
    assert unknown.get('image_metrics.trail.fit_failed') is None


@pytest.mark.parametrize('endpoint', ('sherlock_object', 'sherlock_position'))
def test_lsst_sherlock_photometry_uses_compact_fallback_and_keeps_named_precision(endpoint):
    lite = _fixture(endpoint + '_lite')
    full = _fixture(endpoint + '_full')
    compact, = lite['crossmatches']
    first = full['crossmatches'][0]
    expected = full['crossmatches']
    assert compact['catalogue_object_id'] == first['catalogue_object_id']
    lite_matches = [r for r in _build(endpoint, lite).records if r.semantic_type == 'crossmatch@desi:lasair']
    assert lite_matches[0].get('photometry.r.mag') == compact['Mag'] == 20.472
    assert lite_matches[0].get('photometry.r.mag.error') == compact['MagErr'] == 0.002
    # Guard precedence if a broker response carries both detailed and display aliases.
    first.update({k: compact[k] for k in ('Mag', 'MagErr', 'MagFilter')})
    full_matches = [r for r in _build(endpoint, full).records if r.semantic_type == 'crossmatch@desi:lasair']
    assert full_matches[0].get('photometry.r.mag') == expected[0]['_r'] == 20.4716
    assert full_matches[0].get('photometry.r.mag.error') == expected[0]['_rErr'] == 0.00174344
    assert [record.get('morphology.type') for record in full_matches] == ['SER', 'EXP']
    compact['MagFilter'] = 'unknown'
    (record,) = [r for r in _build(endpoint, lite).records if r.semantic_type == 'crossmatch@desi:lasair']
    assert record.get('photometry.unbanded.mag') == compact['Mag']
    assert record.get('photometry.unbanded.band_label') == 'unknown'
    assert 'photometry.unknown.mag' not in record.fields
