"""Authoritative audit of frozen antares-client 1.14.0 LSST evidence."""
from __future__ import annotations
import copy,json
from itertools import count
from pathlib import Path
import pytest,yaml
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId,InternalExecutionProvenance,InternalPortfolioId,InternalRecordId
from alertissimo.data_layer.runtime.record_builder import build_portfolio_from_execution
from tools.audit_payload_mapping_coverage import audit_payload
FIXTURES=Path(__file__).parent/'fixtures/antares/lsst'
MAPPINGS=Path(__file__).parents[1]/'alertissimo/data_layer/providers/antares/lsst/mappings.yaml'
def fixture(n):return json.loads((FIXTURES/n).read_text())
def rich_locus(catalogs=False):
 x=copy.deepcopy(fixture('get_by_lsst_dia_object_id.json'));x['alerts']=fixture('alerts.json');x['catalog_objects']={}
 if catalogs:
  for match in fixture('catalog_crossmatch_probe.json')['matches']:
   for family,rows in match['catalog_objects'].items():x['catalog_objects'].setdefault(family,[]).extend(rows)
 return x
class LazyLocus(dict):
 @property
 def lightcurve(self):raise AssertionError('production normalization accessed lazy Locus.lightcurve')
def build(endpoint,payload):
 ids=count();return build_portfolio_from_execution(ExecutionResult(payload=payload,execution_provenance=InternalExecutionProvenance(internal_execution_id=InternalExecutionId('execution:fixture'),broker='antares',origin='lsst',endpoint=endpoint)),mappings_path=MAPPINGS,internal_portfolio_id=InternalPortfolioId('portfolio:fixture'),record_id_factory=lambda:InternalRecordId(f'record:{next(ids)}'),validate_semantic_model=True)
def records(p,k):return [r for r in p.records if r.semantic_type==k]
@pytest.mark.parametrize(('name','endpoint'),[('get_by_lsst_dia_object_id.json','get_by_lsst_dia_object_id'),('get_by_id.json','get_by_id'),('search.json','search'),('cone_search.json','cone_search')])
def test_locus_surfaces_zero_unaccounted(name,endpoint):assert 'Unaccounted leaves: 0' in audit_payload(fixture(name),broker='antares',origin='lsst',endpoint=endpoint)
def test_authoritative_alert_semantics_and_aliases():
 alerts=fixture('alerts.json');assert len(alerts)==16 and all(a['alert_id'].startswith('lsst:') for a in alerts)
 assert all(a['mjd']==a['properties']['ant_mjd']==a['properties']['lsst_diaSource_midpointMjdTai'] for a in alerts)
 assert all(a['properties']['ant_ra']==a['properties']['lsst_diaSource_ra'] and a['properties']['ant_dec']==a['properties']['lsst_diaSource_dec'] for a in alerts)
 assert all(a['properties']['ant_maglim']==a['properties']['ant_mag'] for a in alerts)
 p=build('get_by_lsst_dia_object_id',rich_locus());ds=records(p,'measurement@lsst:antares');assert len(ds)==16
 sf=dict(records(p,'summary@lsst:antares')[0].fields);assert sf['identity.object_id']==170587117485817955 and isinstance(sf['identity.object_id'],int) and sf['identity.antares_locus_id']=='ANT2026rq61krn5dipt';assert sf['detection_count']==16 and sf['time.first_mjd']==61217.42118006405 and sf['time.last_mjd']==61235.41918367943
 assert all(dict(d.fields)['identity.object_id']==170587117485817955 and isinstance(dict(d.fields)['identity.object_id'],int) for d in ds)
 index=next(i for i,a in enumerate(alerts) if a['properties'].get('lsst_diaSource_reliabilityVersion') is not None and a['properties'].get('lsst_diaSource_trailAlgorithm') is not None)
 f=dict(ds[index].fields);assert {'identity.alert_id','identity.source_id','identity.object_id','identity.visit_id','identity.detector_id'}<=f.keys();assert f['quality.signal_to_noise']==alerts[index]['properties']['lsst_diaSource_snr'];assert isinstance(f['image_metrics.is_positive'],bool);assert p.edges==()
 props=alerts[index]['properties'];band=props['lsst_diaSource_band']
 assert f['time.processed_mjd']==props['lsst_diaSource_timeProcessedMjdTai']
 assert f['quality.reliability.version']==props['lsst_diaSource_reliabilityVersion']
 assert f['image_metrics.trail.algorithm']=={1:'sdss_shape',2:'hsm_shape'}[props['lsst_diaSource_trailAlgorithm']]
 assert f['image_metrics.trail.fit_failed'] is props['lsst_diaSource_trail_flag'] is False
 assert f[f'science_image.forced_photometry.{band}.psf.flux']==props['lsst_diaSource_scienceFlux']
 assert f[f'science_image.forced_photometry.{band}.psf.flux.error']==props['lsst_diaSource_scienceFluxErr']
 assert f[f'reference_image.forced_photometry.{band}.psf.flux']==props['lsst_diaSource_templateFlux']
 assert f[f'reference_image.forced_photometry.{band}.psf.flux.error']==props['lsst_diaSource_templateFluxErr']
 assert f[f'science_image.forced_photometry.{band}.psf.flags.failed'] is props['lsst_diaSource_forced_PsfFlux_flag']
 assert f[f'science_image.forced_photometry.{band}.psf.flags.edge'] is props['lsst_diaSource_forced_PsfFlux_flag_edge']
 assert f[f'science_image.forced_photometry.{band}.psf.flags.no_good_pixels'] is props['lsst_diaSource_forced_PsfFlux_flag_noGoodPixels']
def test_strict_unknown_band_is_omitted():
 x=rich_locus();x['alerts']=[copy.deepcopy(x['alerts'][0])];x['alerts'][0]['properties']['lsst_diaSource_band']='X';f=dict(records(build('get_by_lsst_dia_object_id',x),'measurement@lsst:antares')[0].fields);assert not any(k.startswith(('photometry.','calibration.')) or '{filter}' in k or 'photometry.X' in k for k in f)
def test_optional_ss_object_id_suppresses_zero_and_preserves_integer():
 x=rich_locus()
 detections=records(build('get_by_lsst_dia_object_id',x),'measurement@lsst:antares')
 assert all('solar_system.identity.object_id' not in d.fields for d in detections)

 row=copy.deepcopy(x['alerts'][0])
 row['properties']['lsst_diaSource_ssObjectId']=123456789
 x['alerts']=[row]
 fields=dict(records(build('get_by_lsst_dia_object_id',x),'measurement@lsst:antares')[0].fields)
 assert fields['solar_system.identity.object_id']==123456789
 assert type(fields['solar_system.identity.object_id']) is int
def test_lightcurve_is_fixture_only_and_lazy_untouched():
 light=fixture('lightcurve.json');cols={k for r in light for k in r};debt=yaml.safe_load((FIXTURES/'lightcurve_secondary_debt.yaml').read_text())['lightcurve_secondary'];assert len(light)==16 and len(cols)==14 and cols==set(debt);assert all(v['reason']=='secondary_duplicate_representation' for v in debt.values())
 registry=yaml.safe_load(MAPPINGS.read_text());assert all('lightcurve' not in d['path'] for d in registry['payloads'].values())
 portfolio=build('get_by_lsst_dia_object_id',LazyLocus(rich_locus()));assert len(records(portfolio,'measurement@lsst:antares'))==16
 lightcurves=records(portfolio,'lightcurve@lsst:antares');assert len(lightcurves)==1;assert len(lightcurves[0].fields['points'])==16
 assert 'forced_photometry_points' not in lightcurves[0].fields
def test_catalog_probe_direct_rows_zero_unaccounted_and_no_edges():
 x=rich_locus(True);report=audit_payload(x,broker='antares',origin='lsst',endpoint='get_by_lsst_dia_object_id');assert 'Unaccounted leaves: 0' in report
 p=build('get_by_lsst_dia_object_id',x);assert {r.semantic_type for r in p.records if r.semantic_type.startswith('crossmatch@')}=={'crossmatch@allwise:antares','crossmatch@gsc:antares','crossmatch@gaia_dr3:antares','crossmatch@gaia_dr3_variability:antares','crossmatch@milliquas:antares','crossmatch@ned:antares'};assert len(records(p,'measurement@lsst:antares'))==16 and p.edges==()
 gaia=[dict(r.fields) for r in records(p,'crossmatch@gaia_dr3:antares')]
 expected={'color.BP-RP.diff':0.6110668,'color.BP-G.diff':0.053186417,'color.G-RP.diff':0.5578804,'classification.assessment.dsc_galaxy.probability':1.3322759e-08,'classification.assessment.dsc_quasar.probability':0.97776324,'classification.assessment.dsc_star.probability':0.022236746}
 assert any(all(row.get(key)==value for key,value in expected.items()) for row in gaia)
 assert any(all(row.get(f'classification.assessment.dsc_{label}.taxon') == (code,)
                for label, code in [('star', 1200), ('galaxy', 1300), ('quasar', 2332)]) for row in gaia)
 milliquas=records(p,'crossmatch@milliquas:antares')
 assert len(milliquas)==3
 assert [(r.get('photometry.B.mag'),r.get('photometry.R.mag'),r.get('redshift')) for r in milliquas]==[(18.68,17.9,0.1),(20.58,20.05,1.7),(21.7,21.09,None)]
 assert all(r.get('classification.best.class') is None and r.get('classification.assessment.catalogue.probability') is None for r in milliquas)
def test_search_cone_and_by_id_summaries():
 for name,endpoint in [('get_by_id.json','get_by_id'),('search.json','search'),('cone_search.json','cone_search')]:assert len(records(build(endpoint,fixture(name)), 'summary@lsst:antares'))==1

def test_promoted_antares_features_have_locus_surface_parity():
 expected=None
 paths={'photometry.i.feature.mean_magn','photometry.i.feature.amplitude_magn','photometry.i.feature.chi2_flux'}
 debt=(MAPPINGS.parent/'unmapped_fields.yaml').read_text()
 for name,endpoint in [('get_by_lsst_dia_object_id.json','get_by_lsst_dia_object_id'),('get_by_id.json','get_by_id'),('search.json','search'),('cone_search.json','cone_search')]:
  values=dict(records(build(endpoint,fixture(name)),'summary@lsst:antares')[0].fields)
  current={path:values[path] for path in paths}
  expected=current if expected is None else expected
  assert current==expected
  prefix={'get_by_lsst_dia_object_id':'locus','get_by_id':'locus_by_id','search':'search_loci','cone_search':'cone_loci'}[endpoint]
  assert all(f'{prefix}#properties.feature_{raw}:' not in debt for raw in ('mean_magn_i','amplitude_magn_i','chi2_flux_i'))

def test_historical_diaobject_snapshots_and_antares_feature_producer():
 alerts=fixture('alerts.json');p=build('get_by_lsst_dia_object_id',rich_locus())
 snapshots=[dict(r.fields) for r in records(p,'summary@lsst:antares') if 'time.snapshot_mjd' in dict(r.fields)]
 assert len(records(p,'measurement@lsst:antares'))==len(snapshots)==16
 expected=['identity.object_id','time.snapshot_mjd','position.ra','position.dec','position.ra.error','position.dec.error','position.ra_dec_covariance','detection_count']
 for raw,snapshot in zip(alerts,snapshots,strict=True):
  props=raw['properties'];assert all(k in snapshot for k in expected)
  assert snapshot['identity.object_id']==int(props['lsst_diaObject_diaObjectId'])
  assert snapshot['time.snapshot_mjd']==props['lsst_diaObject_validityStartMjdTai']
  assert snapshot['detection_count']==props['lsst_diaObject_nDiaSources']
  for semantic,raw_name in [('position.ra','ra'),('position.dec','dec'),('position.ra.error','raErr'),('position.dec.error','decErr'),('position.ra_dec_covariance','ra_dec_Cov')]:assert snapshot[semantic]==props['lsst_diaObject_'+raw_name]
 assert [s['detection_count'] for s in snapshots]==[a['properties']['lsst_diaObject_nDiaSources'] for a in alerts]
 assert all(isinstance(s['identity.object_id'],int) for s in snapshots) and p.edges==()
 antares=dict(records(p,'summary@lsst:antares')[0].fields)
 assert {'photometry.i.feature.mean_magn','photometry.i.feature.amplitude_magn','photometry.r.feature.kurtosis_magn','photometry.i.feature.chi2_flux'}<=antares.keys()
 assert not any('magnitude.' in k or '.flux.chi2' in k for s in snapshots for k in s)

def test_diaobject_psf_aggregates_follow_frozen_alert_values():
 alerts=fixture('alerts.json');snapshots=[dict(r.fields) for r in records(build('get_by_lsst_dia_object_id',rich_locus()),'summary@lsst:antares') if 'time.snapshot_mjd' in dict(r.fields)]
 suffix={'psfFluxMean':'flux.mean','psfFluxMeanErr':'flux.mean.error','psfFluxErrMean':'flux.error.mean','psfFluxMax':'flux.maximum','psfFluxMin':'flux.minimum','psfFluxSigma':'flux.sigma','psfFluxNdata':'flux.measurement_count','psfFluxMaxSlope':'flux.maximum_slope'}
 for raw,snapshot in zip(alerts,snapshots,strict=True):
  for key,value in raw['properties'].items():
   for band in 'ugrizy':
    prefix=f'lsst_diaObject_{band}_'
    if key.startswith(prefix) and key[len(prefix):] in suffix:assert snapshot[f'photometry.{band}.psf.{suffix[key[len(prefix):]]}']==value


def test_diaobject_science_flux_means_preserve_njy_and_snapshot_membership():
    from math import fsum, sqrt

    alerts = fixture('alerts.json')
    portfolio = build('get_by_lsst_dia_object_id', rich_locus())
    snapshots = {
        record.internal_source.payload_index: record
        for record in records(portfolio, 'summary@lsst:antares')
        if record.get('time.snapshot_mjd') is not None
    }
    measurements = records(portfolio, 'measurement@lsst:antares')
    for index, raw in enumerate(alerts):
        for band in 'griz':
            mean = f'science_image.forced_photometry.{band}.psf.flux.mean'
            key = f'lsst_diaObject_{band}_scienceFluxMean'
            assert snapshots[index].get(mean) == raw['properties'].get(key)
            assert snapshots[index].get(mean + '.error') == raw['properties'].get(key + 'Err')
        assert measurements[index].get('provenance.producer.program.target_name') == raw['properties']['lsst_target_name']

    final = max(snapshots.values(), key=lambda record: record.get('detection_count'))
    for band in 'griz':
        raw_rows = [item['properties'] for item in alerts if item['properties']['lsst_diaSource_band'] == band]
        weights = [1 / raw['lsst_diaSource_scienceFluxErr'] ** 2 for raw in raw_rows]
        weighted = fsum(raw['lsst_diaSource_scienceFlux'] * w for raw, w in zip(raw_rows, weights, strict=True))
        mean = f'science_image.forced_photometry.{band}.psf.flux.mean'
        assert final.get(mean) == pytest.approx(weighted / fsum(weights), rel=2e-7)
        assert final.get(mean + '.error') == pytest.approx(sqrt(1 / fsum(weights)), rel=2e-7)
