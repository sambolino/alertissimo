"""Version-26 assertion owners over frozen data; no broker calls or guessed taxa."""
from copy import deepcopy
from itertools import count
import json
from pathlib import Path

import pytest

from stored_ir_fixtures import v45_snapshot
from pydantic import ValidationError

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import (
    InternalExecutionId, InternalExecutionProvenance, InternalPortfolioId,
    InternalRecordId, Portfolio, SemanticRecord,
)
from alertissimo.data_layer.runtime.classification_headline import load_policy
from alertissimo.data_layer.runtime.record_builder import build_portfolios_from_execution
from alertissimo.data_layer.presentation.portfolio_classification import classification_rows
from alertissimo.dsl import compile_surface_fragment, parse_surface_fragment
from alertissimo.dsl.predicate_lowering import lower_expression_predicate
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.confirmation.capability import reviewed_classifier_voice
from alertissimo.orchestration.normalization import normalize_workflow_execution
from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth
from alertissimo.orchestration.runtime.models import WorkflowRun
from scripts.audit_classifiers import mapping_outputs, observe_probe


FIXTURES = Path(__file__).parent / 'fixtures/fink'


def fixture(origin, endpoint):
    filename = {'objects': 'objects_core', 'sso': 'sso_core'}.get(endpoint, endpoint) if origin == 'ztf' else endpoint
    return json.loads((FIXTURES / origin / (filename + '.json')).read_text())


def build(origin, endpoint, rows):
    return build_portfolios_from_execution(ExecutionResult(
        payload=rows, execution_provenance=InternalExecutionProvenance(
            InternalExecutionId('split:fixture'), 'fink', origin, endpoint)),
        validate_semantic_model=True)


@pytest.mark.parametrize('endpoint', ['objects', 'sso', 'latests', 'anomaly'])
def test_ztf_models_keep_each_native_number_and_payload_row(endpoint):
    rows = fixture('ztf', endpoint)
    snapshot = deepcopy(rows)
    portfolios = build('ztf', endpoint, rows)
    by_row = {(record.semantic_type, record.internal_source.payload_index): record
              for portfolio in portfolios for record in portfolio.records}
    expected = [
        ('random_forest_snia', 'contest.SNIa.nonIa.probability', 'd:rf_snia_vs_nonia'),
        ('snn', 'contest.supernova.all.probability', 'd:snn_sn_vs_all'),
        ('snn', 'contest.SNIa.nonIa.probability', 'd:snn_snia_vs_nonia'),
        ('kilonova', 'contest.kilonova.nonKilonova.probability', 'd:rf_kn_vs_nonkn'),
        ('microlensing', 'assessment.microlensing.score', 'd:mulens'),
        ('superluminous', 'assessment.SLSN.score', 'd:slsn_score'),
        ('anomaly_detection', 'assessment.anomaly.score', 'd:anomaly_score'),
        ('sextractor', 'contest.star.galaxy.score', 'i:classtar'),
    ]
    for index, row in enumerate(rows):
        for producer, path, raw in expected:
            record = by_row.get((f'classification@{producer}:fink', index))
            value = row.get(raw)
            sentinels = {
                'anomaly_detection': (0.0,),
                'random_forest_snia': (-1, 0.0),
                'snn': (-1, 0.0),
                'kilonova': (-1, 0.0),
                'microlensing': (-1, 0.0),
            }.get(producer, (-1,))
            if value is None or value in sentinels:
                assert record is None or record.get(path) is None
            else:
                assert record is not None, (endpoint, index, producer)
                assert record.get(path) == value
                assert record.internal_source == by_row[('measurement@ztf:fink', index)].internal_source
                if producer != 'sextractor' and row.get('i:fink_science_version') is not None and endpoint in {'objects','anomaly'}:
                    assert by_row[('measurement@ztf:fink', index)].get('provenance.channel.science_version') == row['i:fink_science_version']
                    assert record.get('provenance.producer.version') is None
        anomaly = by_row.get(('classification@anomaly_detection:fink', index))
        if endpoint == 'anomaly':
            assert anomaly.get('assessment.anomaly.flag') is True
        elif anomaly is not None:
            assert 'assessment.anomaly.flag' not in anomaly.fields
        composite = by_row.get(('classification@fink', index))
        if composite is not None:
            assert not any(key.startswith('assessment.') for key in composite.fields)
    if endpoint == 'sso':
        zeros = [row for row in rows if row.get('d:anomaly_score') == 0.0]
        assert len(zeros) == 18
        assert all(row['d:nalerthist'] == 1 for row in zeros)
    assert rows == snapshot
    for portfolio in portfolios:
        measurements = {r.internal_source: r for r in portfolio.records if r.semantic_type == 'measurement@ztf:fink'}
        native = [r for r in portfolio.records if r.semantic_type.startswith('classification@')
                  and r.semantic_type != 'classification@tns:fink' and r.internal_source in measurements]
        assert native
        assert [(e.edge_type, e.subject, e.target, e.internal_source) for e in portfolio.edges] == [
            ('--derived_from-->', r.internal_record_id, measurements[r.internal_source].internal_record_id, r.internal_source)
            for r in native
        ]


def test_one_sided_scores_get_target_taxa_without_becoming_voices():
    first = {**fixture('ztf', 'objects')[0], 'd:mulens': 0.1, 'd:slsn_score': 0.01}
    sentinel = {**first, 'd:mulens': -1, 'd:slsn_score': -1}
    portfolio, = build('ztf', 'objects', [first, sentinel])
    for producer, output, code, score in [
        ('microlensing', 'microlensing', 2235, 0.1), ('superluminous', 'SLSN', 2242, 0.01),
    ]:
        record, = [r for r in portfolio.records if r.semantic_type == f'classification@{producer}:fink']
        assert record.get(f'assessment.{output}.taxon') == (code,)
        assert record.get(f'assessment.{output}.score') == score
        assert not record.has('best.class') and not record.has('best.taxon')
        assert not reviewed_classifier_voice('fink', 'ztf', producer)


def test_contest_uses_the_delivered_question_and_its_reviewed_positive():
    row = {**fixture('ztf', 'objects')[0], 'd:snn_snia_vs_nonia': 0.2,
           'd:snn_sn_vs_all': -1, 'd:rf_snia_vs_nonia': 0.6, 'd:rf_kn_vs_nonkn': 0.07}
    portfolio, = build('ztf', 'objects', [row])
    records = {r.semantic_type: r for r in portfolio.records}
    snn = records['classification@snn:fink']
    assert dict(snn.fields) == {'contest.SNIa.nonIa.probability': 0.2, 'contest.SNIa.taxon': (2222,)}
    assert not snn.has('contest.SNIa.within')
    assert not records['classification@random_forest_snia:fink'].has('contest.SNIa.taxon')
    kn = records['classification@kilonova:fink']
    assert kn.get('contest.kilonova.taxon') == (2232,)  # Only its within domain is unresolved.
    outputs = [r for r in classification_rows(portfolio) if r['producer'] == 'snn']
    output, = outputs
    assert output['output'] == 'contest.SNIa.nonIa' and output['taxon'] == '2222 Ia'
    condition = lower_expression_predicate('exists classification@snn:fink.contest.SNIa.within',
                                           frozenset({'classification'}))
    assert evaluate_portfolio_predicate_truth(portfolio, condition) is False


def test_cats_keeps_only_the_delivered_class_and_native_maximum_probability():
    rows = fixture('lsst', 'sources')[:1]
    rows += [{**deepcopy(rows[0]), 'f:clf_cats_class': 21, 'f:clf_cats_score': 0.65}]
    snapshot = deepcopy(rows)
    portfolio, = build('lsst', 'sources', rows)
    cats = [record for record in portfolio.records if record.semantic_type == 'classification@cats:fink']
    assert len(cats) == 2
    for record, row, output, taxon in zip(cats, rows, ['SN_like','Periodic'], [2220, 2320]):
        assert record.get(f'assessment.{output}.class') == row['f:clf_cats_class']
        assert record.get(f'assessment.{output}.probability') == row['f:clf_cats_score']
        assert record.get(f'assessment.{output}.taxon') == (taxon,)
        assert record.get('best.class') == row['f:clf_cats_class']
        assert record.get('best.probability') == row['f:clf_cats_score']
        assert {key.split('.')[1] for key in record.fields if key.startswith('assessment.')} == {output}
        measurement, = [r for r in portfolio.records if r.semantic_type == 'measurement@lsst:fink'
                         and r.internal_source == record.internal_source]
        assert measurement.get('provenance.channel.science_version') == '8.52.0'
        assert measurement.get('provenance.channel.version') == '5.0rc0'
        assert record.get('provenance.producer.version') is None
        edge, = [edge for edge in portfolio.edges if edge.subject == record.internal_record_id]
        assert edge.edge_type == '--derived_from-->' and edge.target == measurement.internal_record_id
    assert rows == snapshot


def test_fink_does_not_link_another_row_at_the_same_time_or_an_object_label():
    row = {'i:objectId': 'ZTF-synthetic', 'i:jd': 2459000.5}
    classified = {'i:objectId': row['i:objectId'], 'd:snn_snia_vs_nonia': 0.6}
    portfolio, = build('ztf', 'objects', [row, classified])
    assert not portfolio.edges
    assert any(r.semantic_type == 'classification@snn:fink' for r in portfolio.records)

    source = {**fixture('lsst', 'sources')[0], 'f:main_label_classifier': 'SN candidate',
              'f:xm_tns_type': 'SN Ia'}
    portfolio, = build('lsst', 'conesearch', [source])
    object_labels = {r.internal_record_id for r in portfolio.records
                     if r.semantic_type in {'classification@fink', 'classification@tns:fink'}}
    assert len(object_labels) == 2
    assert portfolio.edges and all(e.subject not in object_labels for e in portfolio.edges)


def test_feature_relocations_keep_false_zero_null_and_source_versions():
    row = {'i:objectId': 'ZTF-synthetic', 'd:is_transient': False,
           'd:blazar_stats_cdf_quantile': 0.0, 'd:blazar_stats_instantness_low': 0.2,
           'd:blazar_stats_robustness_low': 0.3, 'd:blazar_stats_instantness_high': 0.4,
           'd:blazar_stats_robustness_high': 0.5, 'i:fink_science_version': 'native-version'}
    portfolio, = build('ztf', 'anomaly', [row])
    summary, = [record for record in portfolio.records if record.semantic_type == 'summary@ztf:fink']
    assert summary.get('feature.is_transient') is False
    for key, value in row.items():
        if key.startswith('d:blazar_stats'):
            assert summary.get('feature.' + key[2:]) == value
    assert summary.get('provenance.channel.science_version') == 'native-version'
    anomaly, = [record for record in portfolio.records if record.semantic_type.startswith('classification@')]
    assert anomaly.semantic_type == 'classification@anomaly_detection:fink'
    assert dict(anomaly.fields) == {'assessment.anomaly.flag': True}
    source = fixture('lsst', 'sources')[0]
    for values in [(0.2, 0.4), (None, None)]:
        row = {**deepcopy(source), 'f:clf_elephant_kstest_science': values[0],
               'f:clf_elephant_kstest_template': values[1]}
        p, = build('lsst', 'sources', [row])
        summary, = [r for r in p.records if r.semantic_type == 'summary@lsst:fink']
        assert summary.get('feature.clf_elephant_kstest_science') == values[0]
        assert summary.get('feature.clf_elephant_kstest_template') == values[1]
        assert summary.get('provenance.channel.science_version') == '8.52.0'
        assert not any(key.startswith('assessment.elephant') for r in p.records for key in r.fields)
        assert 'elephant' not in observe_probe('fink','lsst',[row],mapping_outputs('fink','lsst'))


class Executor:
    def __init__(self, *, first_alert_only=False):
        self.calls, self.ids = [], count()
        self.first_alert_only = first_alert_only

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        assert broker == 'fink' and endpoint in {'objects','sources'}
        self.calls.append((origin,endpoint))
        payload = fixture(origin, endpoint)
        if self.first_alert_only:
            payload = payload[:1]
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            InternalExecutionId(f'split:{next(self.ids)}'),broker,origin,endpoint,params=dict(params or {})))


@pytest.mark.parametrize('origin,oid,producer,condition', [
    ('ztf','ZTF21abfmbix','snn','classification@snn:fink.contest.SNIa.nonIa.probability >= 0'),
    ('ztf','ZTF21abfmbix','snn','classification@snn:fink.contest.SNIa.taxon = "snia"'),
    ('lsst','170587117485817955','cats','classification@cats:fink.assessment.SN_like.probability > 0.9'),
    ('lsst','170587117485817955','cats','classification@cats:fink.assessment.SN_like.taxon = "supernova"'),
])
def test_named_model_retrieval_continuation_and_receipt_replay(origin,oid,producer,condition):
    executor = Executor()
    source = f'objects {oid} from {origin} via fink\nfetch classification from {producer} via fink\nfilter {condition}\n'
    validation = validate_dsl(source,continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    result = execute_dsl(source,executor=executor,continue_from=None)
    assert len(result.portfolios) == 1
    before, calls = result.to_dict(), list(executor.calls)
    child = execute_dsl('filter '+condition,executor=executor,continue_from=result)
    assert len(child.portfolios) == 1 and executor.calls == calls
    assert result.to_dict() == before
    replay = normalize_workflow_execution(result.staged.execution)
    assert len(replay.steps[-1].portfolios) == 1 and executor.calls == calls
    saved = WorkflowRun.model_validate_json(result.run.model_dump_json())
    assert saved.workflow == result.workflow
    rows = classification_rows(result.portfolios[0])
    assert any(row['producer'] == producer and row['output'].startswith(('contest.','assessment.')) for row in rows)


def test_two_snn_questions_still_require_one_assertion_witness():
    prefix = 'classification@snn:fink.contest.'
    predicate = lower_expression_predicate(prefix+'SNIa.nonIa.probability > 0.8 and '+prefix+'supernova.all.probability > 0.8', frozenset({'classification'}))
    def record(identifier, ia, sn):
        return SemanticRecord(InternalRecordId(identifier), 'classification@snn:fink', {
            'contest.SNIa.nonIa.probability': ia, 'contest.supernova.all.probability': sn})
    p = Portfolio(InternalPortfolioId('witness'), (record('one',0.95,0.2),record('two',0.2,0.95)))
    assert evaluate_portfolio_predicate_truth(p,predicate) is False
    good = Portfolio(p.internal_portfolio_id, p.records+(record('three',0.95,0.95),))
    assert evaluate_portfolio_predicate_truth(good,predicate) is True


@pytest.mark.parametrize('placement', ['where', 'filter', 'count', 'crossmatch'])
def test_paired_contest_quantifier_uses_existing_offline_material(placement):
    start = 'object ZTF21abfmbix from ztf via fink\n'
    names = 'for any {positive}, {reference}: '
    condition = names + ('(classification@snn:fink.contest.{positive}.taxon = "snia" and '
                         'classification@snn:fink.contest.{positive}.{reference}.probability >= 0)')
    retrieval = 'fetch classification from snn via fink\n'
    if placement == 'count':
        condition = 'count(classification@snn:fink where ' + condition.replace('classification@snn:fink.', '') + ') >= 1'
    elif placement == 'crossmatch':
        retrieval = 'fetch crossmatch from panstarrs_dr1 via fink\n'
        condition = names + '(crossmatch@panstarrs_dr1:fink.classification.contest.{positive}.{reference}.score >= 0)'
    source = start + retrieval + ('where ' if placement == 'where' else 'filter ') + condition
    executor = Executor()
    result = execute_dsl(source, executor=executor, continue_from=None)
    assert len(result.portfolios) == 1 and executor.calls == [('ztf', 'objects')]
    assert result.workflow.dsl_version == 49
    assert WorkflowRun.model_validate_json(result.run.model_dump_json()).workflow == result.workflow
    assert len(normalize_workflow_execution(result.staged.execution).steps[-1].portfolios) == 1

    snapshot = result.to_dict()
    child = execute_dsl('filter ' + condition, executor=executor, continue_from=result)
    assert len(child.portfolios) == 1 and executor.calls == [('ztf', 'objects')]
    assert result.to_dict() == snapshot

    prefix = validate_dsl(start + retrieval, continue_from=None).compilation.workflow.steps
    if placement == 'crossmatch':
        # An older workflow can have all crossmatches without the new DR1 selector.
        prefix = validate_dsl(start + 'fetch crossmatch via fink', continue_from=None).compilation.workflow.steps
    old = WorkflowIR.model_validate(v45_snapshot(WorkflowIR(steps=prefix), 30))
    continued = compile_surface_fragment(parse_surface_fragment('filter ' + condition), old)
    assert continued.workflow.dsl_version == 49
    assert continued.workflow.steps[:len(prefix)] == prefix
    assert old.dsl_version == 49


@pytest.mark.parametrize('threshold,expected', [(0.0, 1), (0.5, 0)])
def test_every_contest_executes_and_upgrades_a_v31_continuation(threshold, expected):
    source = 'object ZTF21abfmbix from ztf via fink\nfetch classification from snn via fink\n'
    fragment = ('filter for every {positive}, {reference}: ('
                f'classification@snn:fink.contest.{{positive}}.{{reference}}.probability > {threshold})')
    executor = Executor(first_alert_only=True)
    result = execute_dsl(source + fragment, executor=executor, continue_from=None)
    assert len(result.portfolios) == expected and executor.calls == [('ztf', 'objects')]
    prefix = validate_dsl(source, continue_from=None).compilation.workflow.steps
    old = WorkflowIR.model_validate(v45_snapshot(WorkflowIR(steps=prefix), 31))
    continued = compile_surface_fragment(parse_surface_fragment(fragment), old)
    assert continued.workflow.dsl_version == 49
    assert continued.workflow.steps[:len(prefix)] == old.steps and old.dsl_version == 49


@pytest.mark.parametrize('path,new', [
    ('classification@fink:fink.assessment.rf_snia_vs_nonia.probability','classification@random_forest_snia:fink.contest.SNIa.nonIa.probability'),
    ('classification@fink:fink.assessment.sn_vs_all.probability','classification@snn:fink.contest.supernova.all.probability'),
    ('classification@fink:fink.assessment.cats.score','classification@cats:fink.assessment.{output}.probability'),
    ('classification@sextractor:fink.assessment.star_galaxy.score','classification@sextractor:fink.contest.star.galaxy.score'),
    ('crossmatch@panstarrs:fink.classification.assessment.star_galaxy.score','crossmatch@panstarrs_dr1:fink.classification.contest.star.galaxy.score'),
    ('classification@fink:fink.assessment.transient.value','summary@ztf:fink.feature.is_transient'),
    ('classification@fink:fink.assessment.elephant.hostless_science_score','summary@lsst:fink.feature.clf_elephant_kstest_science'),
])
def test_retired_paths_explain_recompile_in_both_new_dsl_and_stored_ir(path,new):
    script = 'objects ZTF21abfmbix from ztf via fink\nfilter '+path+' >= 0'
    validation = validate_dsl(script,continue_from=None)
    assert not validation.is_valid
    message = ' '.join(issue.message for issue in validation.semantic.errors)
    assert 'renamed to' in message and new in message
    noun, field = path.split('.',1)
    family, qualifier = noun.split('@',1)
    producer, channel = qualifier.split(':')
    raw = {'dsl_version':25,'steps':[{'op':'filter','predicate':{'kind':'comparison','operator':'>=',
        'left':{'kind':'reference','semantic_type':family,'field_path':field,'producer':producer,'channel':channel},
        'right':{'kind':'literal','value':0}}}]}
    snapshot = deepcopy(raw)
    for load in (lambda: WorkflowIR.model_validate(raw),lambda: WorkflowRun.model_validate({'workflow':raw,'steps':[]})):
        version = 34 if path.startswith('crossmatch@panstarrs:') else 26
        with pytest.raises(ValidationError, match=f'version {version}; recompile from its DSL text'):
            load()
    assert raw == snapshot


def test_unaffected_version_25_workflow_and_newer_runtime_boundary(monkeypatch):
    from alertissimo.orchestration.ir import models
    raw = {'dsl_version':25,'steps':[{'op':'filter','predicate':{'kind':'comparison','operator':'=',
        'left':{'kind':'reference','semantic_type':'classification','field_path':'best.class','producer':'fink','channel':'fink'},
        'right':{'kind':'literal','value':'SN candidate'}}}]}
    assert WorkflowIR.model_validate(raw).dsl_version == 49
    current = WorkflowIR(steps=[], dsl_version=26).model_dump()
    monkeypatch.setattr(models,'CURRENT_DSL_VERSION',25)
    with pytest.raises(ValidationError,match='DSL version 49 is newer than supported version 25'):
        WorkflowIR.model_validate(current)


def test_split_inventory_keeps_unknown_contest_domains_and_no_feature_classifiers():
    ztf = {method['producer']:method for method in load_policy('fink','ztf')['classifiers']}
    assert len(ztf['snn']['vocabulary']) == 2
    assert ztf['random_forest_snia']['vocabulary'][0]['positive'] is None
    assert ztf['kilonova']['vocabulary'][0]['within'] is None
    assert not {'sn_vs_all','snn_snia_vs_nonia','kn_vs_nonkn','transient','elephant'} & ztf.keys()
    assert not any(name.startswith('blazar_extreme_state_') for name in ztf)
    lsst = {method['producer']:method for method in load_policy('fink','lsst')['classifiers']}
    assert lsst['snn']['vocabulary'][0]['status'] == 'unreviewed'
    assert lsst['random_forest_snia']['vocabulary'][0]['status'] == 'unreviewed'


def test_unprocessed_cats_sentinel_keeps_raw_value_but_has_no_probability():
    row = {**fixture('lsst', 'sources')[0], 'f:clf_cats_class': -1, 'f:clf_cats_score': 0}
    portfolio, = build('lsst', 'sources', [row])
    record, = [r for r in portfolio.records if r.semantic_type == 'classification@cats:fink']
    assert record.get('best.class') == -1
    assert record.get('best.probability') is None
    assert record.get('best.taxon') is None
    assert record.get('assessment.unknown.probability') is None
    assert record.get('assessment.unknown.taxon') is None
    assert row['f:clf_cats_score'] == 0


def test_version_25_cannot_silently_gain_new_model_material_on_continuation():
    for step in [
        {'op': 'get_classification', 'classifier': 'CATS', 'sources': [{'broker': 'fink', 'origin': 'lsst'}]},
        {'op': 'filter', 'predicate': {'kind': 'exists', 'reference': {
            'semantic_type': 'classification', 'producer': 'snn', 'channel': 'fink',
            'field_path': 'contest.supernova.all.probability'}}},
    ]:
        with pytest.raises(ValidationError, match='version 26; recompile from its DSL text'):
            WorkflowIR.model_validate({'dsl_version': 25, 'steps': [step]})


def test_legacy_unqualified_best_cannot_gain_cats_as_an_extra_assertion():
    raw = {'dsl_version': 25, 'steps': [{'op': 'filter', 'predicate': {
        'kind': 'exists', 'reference': {'semantic_type': 'classification', 'field_path': 'best.class'}}}]}
    with pytest.raises(ValidationError, match='version 26; recompile from its DSL text'):
        WorkflowIR.model_validate(raw)
    # A survey-bounded ZTF request has no newly selected CATS best.
    raw['steps'].insert(0, {'op': 'lookup', 'target': {'ids': ['ZTF21abfmbix'], 'kind': 'object'},
                           'sources': [{'broker': 'fink', 'origin': 'ztf'}]})
    assert WorkflowIR.model_validate(raw).dsl_version == 49


@pytest.mark.parametrize('field', ['best.taxon', 'best.status', 'best.source_method', 'best.native_probability'])
@pytest.mark.parametrize('channel', [None, 'fink'])
def test_legacy_headline_only_references_are_unaffected_by_native_producer_split(field, channel):
    raw = {'dsl_version': 25, 'steps': [{'op': 'filter', 'predicate': {
        'kind': 'exists', 'reference': {'semantic_type': 'classification',
                                     'field_path': field, 'channel': channel}}}]}
    assert WorkflowIR.model_validate(raw).dsl_version == 49
    assert WorkflowRun.model_validate({'workflow': raw, 'steps': [{'step_index': 0}]}).workflow.dsl_version == 49
