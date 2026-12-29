"""Scientific counterexamples for collections, using synthetic offline evidence.

Completeness inputs here are invented test proofs, never route declarations.
Public workflow execution remains gated until the separate admission slice.
"""
from dataclasses import replace
from functools import lru_cache
from itertools import product
import re

import pytest

from alertissimo.data_layer.representations import (
    InternalPortfolioId, InternalRecordId, Portfolio, SemanticRecord,
)
from alertissimo.data_layer.semantic_model import SemanticPathModel
from alertissimo.dsl.predicate_lowering import lower_expression_predicate
from alertissimo.orchestration.ir.predicates import (
    AggregateOperand, ComparisonPredicate, NotPredicate, PredicateLiteral, QuantifierPredicate, SemanticReference,
)
from alertissimo.orchestration.normalization import ExecutionPortfolioResult, StepPortfolioResult
from alertissimo.orchestration.normalization.normalize import (
    filter_execution_groups, normalize_workflow_execution,
)
from alertissimo.orchestration.normalization.predicate import (
    evaluate_portfolio_predicate, evaluate_portfolio_predicate_truth, prune_portfolios,
)
from alertissimo.orchestration.pipeline import _filter_view

LC = 'lightcurve@ztf:fink'
CLASS = 'classification@lc_classifier:alerce'
ABSENT = object()


@lru_cache(maxsize=1)
def paths():
    return SemanticPathModel.from_ontology()


@lru_cache(maxsize=128)
def predicate(text, origin='ztf'):
    # Saved pre-v44 workflows still evaluate extrema from their canonical IR.
    if text.startswith('not (') and text[5:].startswith(('min(', 'max(')):
        return NotPredicate(operand=predicate(text[5:-1], origin))
    legacy = re.fullmatch(r"(min|max)\(lightcurve@ztf:fink\.([^()]+)\) (<=|>=|!=|=|<|>) ([0-9.]+)", text)
    if legacy:
        function, path, operator, threshold = legacy.groups()
        reference = SemanticReference(semantic_type="lightcurve", producer="ztf", channel="fink", field_path=path)
        return ComparisonPredicate(operator=operator, left=AggregateOperand(function=function, reference=reference),
                                   right=PredicateLiteral(value=float(threshold)))
    return lower_expression_predicate(text, paths().record_types, semantic_paths=paths(), origins=(origin,))


def candidate(*rows, origin='ztf', name='candidate'):
    return Portfolio(
        internal_portfolio_id=InternalPortfolioId(name),
        records=tuple(SemanticRecord(
            internal_record_id=InternalRecordId(f'{name}:{index}'), semantic_type=kind, fields=fields,
        ) for index, (kind, fields) in enumerate([
            (f'summary@{origin}:fink', {'identity.object_id': 'object-1', 'detection_count': 100000}),
            *rows,
        ])),
    )


def curve(points, *, forced=ABSENT, kind=LC):
    fields = {'points': tuple(points)}
    if forced is not ABSENT:
        fields['forced_photometry_points'] = tuple(forced)
    return kind, fields


def point(band='g', mag=18.5, limit=False, score=0.9, *, nested=False):
    fields = {f'photometry.{band}.psf.mag': mag, 'time.mjd': 60000.0}
    if limit is not ABSENT:
        fields[f'photometry.{band}.upper_limit'] = limit
    if score is not ABSENT:
        fields['quality.real_bogus'] = score
    if nested:
        fields = {'photometry': {band: {'psf': {'mag': mag}, **(
            {} if limit is ABSENT else {'upper_limit': limit})}}, 'time': {'mjd': 60000.0}}
    return fields


def proof(p, bands=('g', 'r', 'i'), *, field='points', record=1, complete=True):
    return {(p.records[record].internal_record_id.value, field): (complete, frozenset(bands))}


def truth(p, text, evidence=None, diagnostics=None, *, origin='ztf'):
    return evaluate_portfolio_predicate_truth(
        p, predicate(text, origin), collection_evidence=evidence, diagnostics=diagnostics,
    )


def test_count_crossmatch_cannot_join_distance_and_label_from_different_records():
    expression = ('count(crossmatch@desi:lasair where separation.total < 2 '
                  'and classification.assessment.catalogue.class = "galaxy") >= 1')
    kind = 'crossmatch@desi:lasair'
    close_star = (kind, {'separation.total': 1.0, 'classification.assessment.catalogue.class': 'star'})
    far_galaxy = (kind, {'separation.total': 4.0, 'classification.assessment.catalogue.class': 'galaxy'})
    close_galaxy = (kind, {**far_galaxy[1], 'separation.total': 1.5})
    assert truth(candidate(close_star, far_galaxy), expression) is None
    assert truth(candidate(close_star, far_galaxy, close_galaxy), expression) is True


def test_count_best_taxon_keeps_unknown_status_and_legacy_ir():
    from alertissimo.orchestration.ir import WorkflowIR

    expression = 'count(classification@tns:lasair where best.taxon = "snii") >= 1'
    fields = {'best.taxon': (2224,), 'best.scope': 'candidate', 'best.status': 'available'}
    kind = 'classification@tns:lasair'
    available = candidate((kind, fields))
    assert truth(available, expression) is True
    for change in ({'best.status': 'missing'}, {'best.scope': 'catalogue'}):
        missing = candidate((kind, {**fields, **change}))
        assert truth(missing, expression) is None
        assert truth(missing, expression.replace(' = ', ' != ')) is None

    saved = predicate(expression).model_dump()
    del saved['left']['combine']
    saved['left']['condition']['right']['value'] = 'snii'
    for version in (37, 38):
        legacy = WorkflowIR.model_validate({'dsl_version': version, 'steps': [{'op': 'filter', 'predicate': saved}]})
        assert evaluate_portfolio_predicate_truth(available, legacy.steps[0].condition) is None


def test_default_six_band_domain_short_band_is_unknown_until_complete():
    points = [point(band) for band, n in zip('ugrizy', (5, 5, 5, 5, 5, 4)) for _ in range(n)]
    p = candidate(curve(points, kind='lightcurve@lsst:fink'), origin='lsst')
    text = ('for every {band}: (count(lightcurve.points where '
            'photometry.{band}.upper_limit = false) >= 5)')
    assert truth(p, text, origin='lsst') is None
    assert truth(p, text, proof(p, 'ugrizy'), origin='lsst') is False
    # Complete response size, summary counts and observed bands prove neither completeness nor domain.
    assert truth(p, text, proof(p, 'ugrizy', complete=False), origin='lsst') is None


@pytest.mark.parametrize('known,expected', [(5, True), (4, None)])
def test_count_range_includes_unknown_members_and_unseen_members(known, expected):
    p = candidate(curve([point() for _ in range(known)] + [{**point(score=ABSENT), 'quality': {}}]))
    text = f'count({LC}.points where quality.real_bogus >= 0.8)'
    assert truth(p, text + ' >= 5') is expected
    assert truth(p, text + ' >= 5', proof(p)) is expected
    assert truth(p, text + ' = 5', proof(p)) is None
    assert truth(p, text + ' = 5') is None
    if known == 5:
        assert truth(p, text + ' <= 4') is False
        assert truth(p, 'not (' + text + ' >= 5)') is False


@pytest.mark.parametrize('op,value,open_result,closed_result', [
    ('=', 2, None, True), ('!=', 2, None, False),
    ('<', 2, False, False), ('<=', 2, None, True),
    ('>', 2, None, False), ('>=', 2, True, True),
    ('=', 1, False, False), ('!=', 1, True, True),
    ('=', 2.5, False, False), ('!=', 2.5, True, True),
    ('<', 2.5, None, True), ('>=', 2.5, None, False),
])
def test_all_count_comparisons_use_integer_ranges(op, value, open_result, closed_result):
    p = candidate(curve([point(), point()]))
    expression = f'count({LC}.points) {op} {value}'
    assert truth(p, expression) is open_result
    assert truth(p, expression, proof(p)) is closed_result
    inverse = {'=': '=', '!=': '!=', '<': '>', '<=': '>=', '>': '<', '>=': '<='}[op]
    assert truth(p, f'{value} {inverse} count({LC}.points)', proof(p)) is closed_result


@pytest.mark.parametrize('rows', [(), (curve([]),), ((LC, {}),)])
def test_no_material_or_open_empty_is_not_zero(rows):
    p = candidate(*rows)
    assert truth(p, f'count({LC}.points) = 0') is None
    assert truth(p, f'count({LC}.points) >= 0') is True
    assert truth(p, f'count({LC}.points) < 0') is False
    assert truth(p, f'min({LC}.points.time.mjd) < 1') is None


def test_only_explicit_applicable_evidence_closes_the_exact_array():
    p = candidate(curve([], forced=[]))
    assert truth(p, f'count({LC}.points) = 0', proof(p)) is True
    assert truth(p, f'count({LC}.forced_photometry_points) = 0', proof(p)) is None
    assert truth(p, f'count({LC}.points) = 0', proof(p, field='other')) is None
    malformed = candidate((LC, {'points': None}))
    assert truth(malformed, f'count({LC}.points) = 0', proof(malformed)) is None


@pytest.mark.parametrize('function,relation,threshold,result', [
    ('min', '<', 19, True), ('min', '>', 19, False),
    ('min', '>', 18, None), ('min', '=', 18.5, None),
    ('max', '>', 18, True), ('max', '<', 18, False),
    ('max', '<', 19, None), ('max', '=', 18.5, None),
])
def test_extrema_with_a_known_value_and_unknown_value(function, relation, threshold, result):
    p = candidate(curve([point(), point(mag=None)]))
    text = f'{function}({LC}.points.photometry.g.psf.mag) {relation} {threshold}'
    assert truth(p, text) is result
    assert truth(p, text, proof(p)) is result


@pytest.mark.parametrize('function', ['min', 'max'])
def test_complete_empty_extremum_is_unknown_and_never_zero(function):
    p = candidate(curve([]))
    for suffix in (' = 0', ' != 0', ' < 100', ' >= 0'):
        expression = f'{function}({LC}.points.photometry.g.psf.mag)' + suffix
        assert truth(p, expression, proof(p)) is None
        assert truth(p, f'not ({expression})', proof(p)) is None


@pytest.mark.parametrize('value', [None, float('nan'), float('inf'), True, '18.5'])
def test_invalid_extremum_value_is_unknown(value):
    p = candidate(curve([point(mag=value)]))
    assert truth(p, f'min({LC}.points.photometry.g.psf.mag) < 19', proof(p)) is None


def test_complete_known_extrema_and_negative_flux_do_not_get_reinterpreted():
    p = candidate(curve([point(mag=20), point(mag=21)]))
    assert truth(p, f'min({LC}.points.photometry.g.psf.mag) > 19') is None
    assert truth(p, f'min({LC}.points.photometry.g.psf.mag) > 19', proof(p)) is True
    assert truth(p, f'max({LC}.points.photometry.g.psf.mag) = 21', proof(p)) is True
    flux_only = candidate(curve([{'photometry.g.psf.flux': -5.0}]))
    assert truth(flux_only, f'min({LC}.points.photometry.g.psf.mag) < 19') is None


@pytest.mark.parametrize('nested', [False, True])
def test_branch_membership_is_not_shared_across_bands_even_under_not(nested):
    p = candidate(curve([point('g', nested=nested)]))
    assert truth(p, f'count({LC}.points where photometry.r.upper_limit != true) >= 1') is None
    assert truth(p, f'count({LC}.points where not (photometry.r.upper_limit = true)) = 0', proof(p)) is True
    assert truth(p, f'count({LC}.points where photometry.g.upper_limit = false) = 1', proof(p)) is True
    assert truth(p, f'min({LC}.points.photometry.r.psf.mag) < 19', proof(p)) is None


def test_missing_leaf_in_present_branch_is_unknown_but_other_band_is_not_a_member():
    p = candidate(curve([point('g'), {'photometry.r.psf.mag.error': 0.1, 'photometry.r.upper_limit': False}]))
    expression = f'count({LC}.points where photometry.r.psf.mag < 19)'
    assert truth(p, expression + ' >= 1', proof(p)) is None
    assert truth(p, expression + ' > 1', proof(p)) is False
    assert truth(p, expression + ' = 0', proof(p)) is None


@pytest.mark.parametrize('nested', [False, True])
def test_value_quantifiers_include_limits_when_the_limit_branch_is_requested(nested):
    limit = ({'photometry': {'g': {'upper_limit': True, 'limit': {'mag': 20.4}}}} if nested else
             {'photometry.g.upper_limit': True, 'photometry.g.limit.mag': 20.4})
    p = candidate(curve([point('g', mag=18.5, nested=nested), limit]))
    collection = f'{LC}.points'
    evidence = proof(p)
    assert truth(p, f'every {collection}.photometry.g.psf.mag < 30mag', evidence) is True
    assert truth(p, f'any {collection}.photometry.g.psf.mag < 16mag', evidence) is False
    assert truth(p, f'count({collection} where photometry.g.psf.mag < 30mag) = 1', evidence) is True
    assert truth(p, f'count({collection}) = 2', evidence) is True
    assert truth(p, f'every {collection}: (photometry.g.psf.mag < 19mag '
                    'or photometry.g.limit.mag < 19mag)', evidence) is None
    assert truth(p, f'every {collection}: (photometry.g.psf.mag < 30mag '
                    'or photometry.g.limit.mag < 30mag)', evidence) is True
    assert truth(p, f'every {collection}.photometry.g.psf.mag < 19mag and not any {collection}: '
                    '(photometry.g.upper_limit = true and photometry.g.limit.mag >= 19mag)', evidence) is False


def test_proven_empty_value_quantification_is_unknown_even_under_negation():
    p = candidate(curve([point('r')]))
    collection = f'{LC}.points'
    evidence = proof(p)
    for quantifier in ('any ', 'every ', ''):
        comparison = f'{quantifier}{collection}.photometry.g.psf.mag < 19mag'
        assert truth(p, comparison, evidence) is None
        assert truth(p, f'not ({comparison})', evidence) is None
        condition = predicate(comparison)
        assert condition.left.require_members
        assert ComparisonPredicate.model_validate_json(condition.model_dump_json()) == condition
    count = f'count({collection} where photometry.g.psf.mag < 19mag) = 0'
    assert truth(p, count, evidence) is True
    assert "require_members" not in predicate(count).model_dump()["left"]


def test_no_implicit_censoring_or_quality_policy_and_missing_flags_stay_unknown():
    p = candidate(curve([point(mag=None, limit=True), point(mag=18, limit=ABSENT), point(mag=20, score=0.1)]))
    expression = f'count({LC}.points where photometry.g.psf.mag exists and photometry.g.upper_limit = false)'
    assert truth(p, expression + ' = 1', proof(p)) is None
    assert truth(p, expression + ' >= 1') is True
    # No automatic score threshold: the explicitly non-limit, faint point is counted.
    assert truth(p, f'count({LC}.points where photometry.g.upper_limit = false) >= 1') is True
    # A bright limiting depth alone is no measured magnitude or qualifying detection.
    only_limit = candidate(curve([{'photometry.g.limit.mag': 17, 'photometry.g.upper_limit': True}]))
    assert truth(only_limit, expression + ' >= 1', proof(only_limit)) is False
    # If an explicit magnitude is present on a limit, extrema do not silently discard it.
    supplied_mag = candidate(curve([point(mag=17, limit=True)]))
    assert truth(supplied_mag, f'min({LC}.points.photometry.g.psf.mag) < 19') is True
    assert truth(supplied_mag, expression + ' >= 1', proof(supplied_mag)) is False


def test_delivered_bands_are_not_inferred_and_explicit_domain_restriction_is_respected():
    p = candidate(curve([point(band) for band in ('g', 'r') for _ in range(5)]))
    body = f'count({LC}.points where photometry.{{band}}.psf.mag exists) >= 5'
    assert truth(p, 'for every {band}: (' + body + ')') is None
    assert truth(p, 'for every {band}: (' + body + ')', proof(p)) is False
    assert truth(p, 'for every {band}: (' + body + ')', proof(p, ('g', 'r'))) is None
    assert truth(p, 'for every {band} in [g, r]: (' + body + ')') is True
    absent = f'count({LC}.points where photometry.i.psf.mag exists) = 0'
    assert truth(p, absent, proof(p, ('g', 'r'))) is None
    assert truth(p, absent, proof(p)) is True


@pytest.mark.parametrize('left,right', list(product((True, False, None), repeat=2)))
def test_kleene_quantifier_truth_tables_and_exact_not_duality(left, right):
    # min < 19: true has a witness, false needs complete values, unknown has a missing value.
    points = [point(band, mag=(18 if result is True else 20 if result is False else None))
              for band, result in (('g', left), ('r', right))]
    p = candidate(curve(points))
    body = f'any {LC}.points.photometry.{{band}}.psf.mag < 19'
    expected_any = True if True in (left, right) else None if None in (left, right) else False
    expected_every = False if False in (left, right) else None if None in (left, right) else True
    for quantifier, dual, expected in (('any', 'every', expected_any), ('every', 'any', expected_every)):
        condition = predicate(f'for {quantifier} {{band}} in [g, r]: ({body})')
        negated = NotPredicate(operand=condition)
        dual_form = QuantifierPredicate(quantifier=dual, parameter='band', values=('g', 'r'),
                                       operand=NotPredicate(operand=condition.operand))
        kwargs = {'collection_evidence': proof(p)}
        assert evaluate_portfolio_predicate_truth(p, condition, **kwargs) is expected
        expected_not = None if expected is None else not expected
        assert evaluate_portfolio_predicate_truth(p, negated, **kwargs) is expected_not
        assert evaluate_portfolio_predicate_truth(p, dual_form, **kwargs) is expected_not


def test_output_domains_bind_one_record_and_never_cross_versions():
    p = candidate((CLASS, {'assessment.SN.class': 'SN', 'assessment.SN.probability': 0.2}),
                  (CLASS, {'assessment.SN.class': 'AGN', 'assessment.SN.probability': 0.99}))
    assert truth(p, 'for any {output}: (classification.assessment.{output}.probability >= 0.8)') is True
    split = ('for any {output}: (classification.assessment.{output}.class = "SN" and '
             'classification.assessment.{output}.probability >= 0.8)')
    assert truth(p, split) is False
    for quantifier in ('any', 'every'):
        messages = []
        text = f'for {quantifier} {{output}}: ({CLASS}.assessment.{{output}}.probability >= 0.8)'
        assert truth(p, text, diagnostics=messages) is None
        assert len(messages) == 1 and 'ambiguous_product' in messages[0]
    one = candidate((CLASS, {'assessment': {'SN': {'probability': 0.9}, 'AGN': {'probability': 0.2}}}))
    assert truth(one, f'for any {{output}}: ({CLASS}.assessment.{{output}}.probability >= 0.8)') is True
    assert truth(one, f'for every {{output}}: ({CLASS}.assessment.{{output}}.probability >= 0.8)') is False


@pytest.mark.parametrize('rows', [(), ((CLASS, {}),)])
@pytest.mark.parametrize('quantifier', ['any', 'every'])
def test_empty_data_derived_domain_and_its_negation_are_unknown(rows, quantifier):
    p = candidate(*rows)
    text = f'for {quantifier} {{output}}: ({CLASS}.assessment.{{output}}.probability > 0.5)'
    assert truth(p, text) is None
    assert truth(p, f'not ({text})') is None


def test_count_record_condition_output_domain_stays_on_its_element():
    p = candidate((CLASS, {'assessment.SN.probability': 0.9}),
                  (CLASS, {'assessment.AGN.probability': 0.1}))
    expression = ('count(classification where for any {output}: '
                  '(assessment.{output}.probability >= 0.8))')
    assert truth(p, expression + ' >= 1') is True
    assert truth(p, expression + ' >= 2') is None
    assert truth(p, expression + ' = 1') is None


CONTEST = 'classification@snn:fink.contest'
PAIR = f'{CONTEST}.{{positive}}.{{reference}}'
ANY_CONTEST = 'for any {positive}, {reference}: '


@pytest.mark.parametrize('nested', [False, True])
def test_contest_domain_contains_only_delivered_pairs_and_keeps_case(nested):
    fields = {'contest': {'SNIa': {'nonIa': {'probability': 0.2}, 'taxon': (2222,)},
                          'star': {'galaxy': {'probability': 0.99}, 'taxon': (1200,)}}} if nested else {
        'contest.SNIa.nonIa.probability': 0.2, 'contest.SNIa.taxon': (2222,),
        'contest.star.galaxy.probability': 0.99, 'contest.star.taxon': (1200,),
    }
    p = candidate(('classification@snn:fink', fields))
    assert truth(p, ANY_CONTEST + f'(not (exists {PAIR}.probability))') is False
    matches_ia = f'{CONTEST}.{{positive}}.taxon = "snia"'
    assert truth(p, ANY_CONTEST + f'({matches_ia} and {PAIR}.probability > 0.8)') is False
    assert truth(p, ANY_CONTEST + f'({matches_ia} and {PAIR}.probability <= 0.2)') is True


def test_contest_pairs_never_join_measures_from_different_assertions():
    p = candidate(('classification@snn:fink', {'contest.SNIa.nonIa.score': 0.95}),
                  ('classification@snn:fink', {'contest.SNIa.nonIa.probability': 0.95}))
    assert truth(p, ANY_CONTEST + f'({PAIR}.probability >= 0.8)') is True
    assert truth(p, ANY_CONTEST + '(classification.contest.{positive}.{reference}.probability >= 0.8)') is True
    assert truth(p, ANY_CONTEST + f'({PAIR}.score >= 0.8 and {PAIR}.probability >= 0.8)') is None
    assert truth(p, ANY_CONTEST + f'(not (exists {PAIR}.probability))') is True
    condition = 'count(classification@snn:fink where ' + ANY_CONTEST + '(contest.{positive}.{reference}.probability > 0.8))'
    assert truth(p, condition + ' >= 1') is True


@pytest.mark.parametrize('fields', [{}, {'contest.SNIa.taxon': (2222,), 'contest.SNIa.within': (2220,)},
                                    {'contest.SNIa.nonIa.probability': None}])
@pytest.mark.parametrize('quantifier', ['any', 'every'])
def test_empty_or_unavailable_paired_measures_stay_unknown_under_negation(fields, quantifier):
    p = candidate(('classification@snn:fink', fields))
    expression = f'for {quantifier} {{positive}}, {{reference}}: ({PAIR}.probability > 0.5)'
    assert truth(p, expression) is None
    assert truth(p, f'not ({expression})') is None


@pytest.mark.parametrize('scores,expected', [((0.8, 0.9), True), ((0.8, 0.4), False),
                                             ((0.8, None), None), ((0.4, None), False)])
def test_every_uses_only_the_named_producers_delivered_pairs(scores, expected):
    p = candidate(('classification@snn:fink', {'contest.SNIa.nonIa.probability': scores[0],
                                               'contest.supernova.all.probability': scores[1]}),
                  ('classification@kilonova:fink', {'contest.kilonova.nonKilonova.probability': 0.01}))
    condition = f'for every {{positive}}, {{reference}}: ({PAIR}.probability > 0.5)'
    assert truth(p, condition) is expected
    assert truth(p, f'not ({condition})') is (None if expected is None else not expected)
    assert truth(p, ANY_CONTEST + f'({PAIR}.probability <= 0.5)') is (None if expected is None else not expected)


def test_every_contest_keeps_assertion_ambiguity_and_count_element_scope():
    p = candidate(('classification@snn:fink', {'contest.SNIa.nonIa.probability': 0.9}),
                  ('classification@snn:fink', {'contest.SNIa.nonIa.probability': 0.4}))
    messages = []
    binder = 'for every {positive}, {reference}: '
    assert truth(p, binder + f'({PAIR}.probability > 0.5)', diagnostics=messages) is None
    assert len(messages) == 1 and 'matches=2' in messages[0]
    condition = 'count(classification@snn:fink where ' + binder + '(contest.{positive}.{reference}.probability > 0.5))'
    assert truth(p, condition + ' >= 1') is True


def test_contest_taxon_stays_unknown_for_an_unreviewed_positive():
    p = candidate(('classification@snn:fink', {'contest.SNIa.nonIa.probability': 0.9}))
    expression = ANY_CONTEST + f'({CONTEST}.{{positive}}.taxon = "snia" and {PAIR}.probability > 0.8)'
    assert truth(p, expression) is None


def test_multiple_products_never_pool_or_pick_first_even_with_complete_test_proofs():
    p = candidate(curve([point()] * 4), curve([point()] * 5))
    for expression in (f'count({LC}.points) >= 5', f'min({LC}.points.photometry.g.psf.mag) < 19'):
        messages = []
        evidence = {**proof(p, record=1), **proof(p, record=2)}
        assert truth(p, expression, evidence, messages) is None
        assert not evaluate_portfolio_predicate(p, predicate(expression), diagnostics=messages)
        assert len(messages) == 1 and 'matches=2' in messages[0]
    qualified = candidate(curve([point()] * 5), curve([point()] * 4, kind='lightcurve@ztf:lasair'))
    assert truth(qualified, f'count({LC}.points) >= 5') is True
    assert truth(qualified, 'count(lightcurve.points) = 9', {**proof(qualified), **proof(qualified, record=2)}) is True


def test_point_arrays_and_incidental_measurements_count_separately_and_stay_open():
    # Use a product whose mappings declare both arrays; Fink/ZTF does not
    # declare a forced array, and response contents cannot invent that claim.
    kind = 'lightcurve@ztf:alerce'
    p = candidate(curve([point()] * 2, forced=[{'forced_photometry.g.psf.mag': 20.0}] * 3, kind=kind),
                  ('measurement@ztf:fink', point()), ('measurement@ztf:fink', point()))
    assert truth(p, f'count({kind}.points) = 2', proof(p)) is True
    assert truth(p, f'count({kind}.forced_photometry_points) = 3', proof(p, field='forced_photometry_points')) is True
    assert truth(p, 'count(measurement@ztf:fink) >= 2') is True
    assert truth(p, 'count(measurement@ztf:fink) >= 4') is None
    assert truth(p, 'count(measurement@ztf:fink) = 2', proof(p)) is None


def test_material_audit_projection_does_not_reevaluate_partial_physical_products():
    p = candidate(curve([point()] * 5))
    raw = candidate(name='raw')  # Same object; physical call alone does not contain the array.
    source = StepPortfolioResult(step_index=0, executions=(
        ExecutionPortfolioResult(execution_id='physical', portfolios=(raw,)),
    ), materialized_portfolios=(p,))
    condition = predicate(f'count({LC}.points) >= 5')
    assert filter_execution_groups(source, condition, (p,))[0].portfolios == (raw,)
    assert prune_portfolios((raw,), condition) == ()
    assert source.portfolios == (p,)  # Immutable input snapshot.
    from alertissimo.orchestration.ir import PruneStep
    assert _filter_view(PruneStep(where=condition), 1, source).executions[0].portfolios == (raw,)


def test_ambiguity_warning_survives_rejection_run_serialization_and_replay():
    from alertissimo.orchestration.ir import PruneStep, RetrievePopulationStep, TargetSelector, WorkflowIR
    from alertissimo.orchestration.runtime import (
        CandidateInputRef, StepExecutionResult, StepRun, StepRunState, WorkflowExecutionResult, WorkflowRun,
    )
    p = candidate(curve([point()] * 5), curve([point()] * 5))
    condition = predicate(f'count({LC}.points) >= 5')
    source = StepPortfolioResult(step_index=0, executions=(), materialized_portfolios=(p,))
    workflow = WorkflowIR(steps=[RetrievePopulationStep(target=TargetSelector(kind='object', ids=['object-1'])),
                                 PruneStep(where=condition)])
    run = WorkflowRun(workflow=workflow, steps=(
        StepRun(step_index=0, state=StepRunState.SUCCEEDED),
        StepRun(step_index=1, state=StepRunState.SUCCEEDED,
                candidate_input_from=CandidateInputRef(step_index=0), warnings=('existing warning', 'existing warning')),
    ))
    physical = WorkflowExecutionResult(run=run, steps=(StepExecutionResult(0, ()), StepExecutionResult(1, ())))
    normalized = normalize_workflow_execution(physical, preserved_steps=(source,))
    assert normalized.steps[1].portfolios == ()
    assert normalized.run.steps[1].warnings[:2] == ('existing warning', 'existing warning')
    assert len(normalized.run.steps[1].warnings) == 3
    assert 'ambiguous_product' in normalized.run.steps[1].warnings[2]
    assert run.steps[1].warnings == ('existing warning', 'existing warning')
    loaded = WorkflowRun.model_validate_json(normalized.run.model_dump_json())
    assert loaded.steps[1].warnings == normalized.run.steps[1].warnings
    replay = normalize_workflow_execution(replace(physical, run=loaded), preserved_steps=(source,))
    assert replay.run.steps[1].warnings == normalized.run.steps[1].warnings
    diagnostics = []
    assert _filter_view(workflow.steps[1], 1, source, diagnostics=diagnostics).portfolios == ()
    assert diagnostics == [normalized.run.steps[1].warnings[2]]


def test_scalar_not_keeps_existential_record_semantics():
    p = candidate((CLASS, {'best.class': 'SN'}), (CLASS, {'best.class': 'AGN'}))
    assert truth(p, f'{CLASS}.best.class = "SN"') is True
    assert truth(p, f'not ({CLASS}.best.class = "SN")') is True
    assert truth(p, f'{CLASS}.best.probability >= 0.8') is None
    assert truth(p, f'not ({CLASS}.best.probability >= 0.8)') is None


def test_inner_filter_domain_membership_precedes_negated_condition():
    p = candidate(curve([point('g')]))
    expression = (f'count({LC}.points where for any {{band}} in [r]: '
                  '(not (photometry.{band}.upper_limit = true))) = 0')
    assert truth(p, expression, proof(p)) is True


def test_negated_output_existence_remains_on_the_bound_assertion():
    # Literal DSL path components normalize to lowercase. Keep the output key
    # lowercase too; the class label is a separate, case-preserved value.
    p = candidate((CLASS, {'assessment.sn.class': 'SN'}),
                  (CLASS, {'assessment.sn.probability': 0.9}))
    expression = ('for any {output}: '
                  '(not (classification.assessment.{output}.probability exists))')
    assert truth(p, expression) is True
    # Existing scalar NOT EXISTS still asks about the complete current view.
    assert truth(p, 'not (classification.assessment.sn.probability exists)') is False


def test_quantified_output_case_and_canonical_scalar_absence_keep_their_scope():
    from alertissimo.orchestration.ir.predicates import ExistsPredicate, SemanticReference
    p = candidate((CLASS, {'assessment.SN.class': 'SN'}),
                  (CLASS, {'assessment.SN.probability': 0.9}))
    expression = ('for any {output}: '
                  '(not (classification.assessment.{output}.probability exists))')
    # Runtime domains retain delivered case; they are not literal surface paths.
    assert truth(p, expression) is True
    explicit = NotPredicate(operand=ExistsPredicate(reference=SemanticReference(
        semantic_type='classification', field_path='assessment.SN.probability')))
    assert evaluate_portfolio_predicate_truth(p, explicit) is False


def test_output_fields_never_mix_between_outputs_in_one_record():
    p = candidate((CLASS, {'assessment.SN.class': 'SN', 'assessment.SN.probability': 0.1,
                          'assessment.AGN.class': 'AGN', 'assessment.AGN.probability': 0.99}))
    expression = ('for any {output}: (classification.assessment.{output}.class = "SN" '
                  'and classification.assessment.{output}.probability >= 0.8)')
    assert truth(p, expression) is False


def test_ambiguity_identity_is_stable_when_the_material_portfolio_is_rebuilt():
    p = candidate(curve([point()] * 5), curve([point()] * 5))
    diagnostics = []
    condition = predicate(f'count({LC}.points) >= 5')
    assert not evaluate_portfolio_predicate(p, condition, diagnostics=diagnostics)
    rebuilt = replace(p, internal_portfolio_id=InternalPortfolioId('rebuilt'))
    assert not evaluate_portfolio_predicate(rebuilt, condition, diagnostics=diagnostics)
    assert len(diagnostics) == 1
    assert 'candidate=ztf/object-1' in diagnostics[0]


def test_mixed_band_conditions_treat_absent_branches_as_false_not_unknown():
    p = candidate(curve([point('g', mag=20)]))
    for condition in ('photometry.g.psf.mag exists and photometry.r.psf.mag < 19',
                      'photometry.g.psf.mag < 19 or photometry.r.psf.mag < 19'):
        expression = f'count({LC}.points where {condition}) = 0'
        assert truth(p, expression, proof(p)) is True


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
def test_catalogue_filter_domain_is_declared_by_producer_not_survey_or_data(origin):
    selector = 'crossmatch@gaia_dr3:antares'
    p = candidate((selector, {f'photometry.{band}.mag': 15. for band in ('G', 'BP', 'RP', 'Grvs')}), origin=origin)
    text = f'for every {{band}}: ({selector}.photometry.{{band}}.mag < 20)'
    assert truth(p, text, origin=origin) is True
    # Grvs remains in the declared domain when the delivered record lacks it.
    missing = candidate((selector, {f'photometry.{band}.mag': 15. for band in ('G', 'BP', 'RP')}), origin=origin)
    assert truth(missing, text, origin=origin) is None
    assert truth(missing, f'for every {{band}} in [G, BP, RP]: ({selector}.photometry.{{band}}.mag < 20)', origin=origin) is True
    with pytest.raises(ValueError, match='declared domain'):
        predicate(f'for every {{band}} in [g]: ({selector}.photometry.{{band}}.mag < 20)', origin)
    for unknown in ('crossmatch', 'crossmatch@not_declared:antares'):
        with pytest.raises(ValueError, match='declared domain'):
            predicate(f'for every {{band}}: ({unknown}.photometry.{{band}}.mag < 20)', origin)


def test_one_quantifier_never_unions_incompatible_producer_and_survey_domains():
    with pytest.raises(ValueError, match='incompatible declared producer domains'):
        predicate('for every {band}: (crossmatch@gaia_dr3:antares.photometry.{band}.mag < 20 '
                  'and summary@ztf:fink.photometry.{band}.mag < 20)')


@pytest.mark.parametrize('origin', ['ztf', 'lsst'])
def test_gsc_filter_domain_retains_native_plate_bands_and_null_placeholders(origin):
    selector = 'crossmatch@gsc:antares'
    model = SemanticPathModel.from_ontology()
    bands = ('U', 'B', 'V', 'R', 'I', 'J', 'H', 'K', 'Jpg', 'Fpg', 'Npg')
    assert model.parameter_domain('photometry.{band}', origin, producer='gsc') == bands
    p = candidate((selector, {f'photometry.{band}.mag': None if band in ('J', 'H', 'K') else 15.
                              for band in bands}), origin=origin)
    text = f'for every {{band}}: ({selector}.photometry.{{band}}.mag < 20)'
    assert truth(p, text, origin=origin) is None
    assert truth(p, 'NOT (' + text + ')', origin=origin) is None
    assert truth(p, f'for every {{band}} in [Fpg, Jpg]: ({selector}.photometry.{{band}}.mag < 20)', origin=origin) is True
    with pytest.raises(ValueError, match='declared domain'):
        predicate(f'for every {{band}} in [g]: ({selector}.photometry.{{band}}.mag < 20)', origin)


def test_explicit_empty_producer_domain_is_not_a_survey_fallback(monkeypatch):
    from alertissimo.data_layer.paths import ONTOLOGY_PATH
    import alertissimo.orchestration.normalization.predicate as evaluation
    model = SemanticPathModel.from_ontology(content=ONTOLOGY_PATH.read_bytes().replace(
        b'gaia_dr3: [G, BP, RP, Grvs]', b'gaia_dr3: []'))
    assert model.parameter_domain('photometry.{band}', 'ztf', producer='gaia_dr3') == ()
    monkeypatch.setattr(evaluation, '_collection_paths', lambda: model)
    source = 'for every {band}: (crossmatch@gaia_dr3:antares.photometry.{band}.mag < 20)'
    with pytest.raises(ValueError, match='gaia_dr3 declares no photometric bands'):
        lower_expression_predicate(source, model.record_types, semantic_paths=model, origins=('ztf',))
    # A historical predicate is still unknown at replay; empty never means vacuous true.
    pred = lower_expression_predicate(source, model.record_types, origins=('ztf',))
    p = candidate(('crossmatch@gaia_dr3:antares', {'photometry.g.mag': 10., 'photometry.r.mag': 10., 'photometry.i.mag': 10.}))
    assert evaluate_portfolio_predicate_truth(p, pred) is None


def test_value_quantifiers_on_the_17_december_crossmatch_capture():
    import json
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "docs/diversity/evidence/2026-12-17-crossmatch.json"
    programs = json.loads(source.read_text())["objects"]["set_ztf"]["programs"]

    def captured(object_id):
        return candidate(*(
            (row["semantic_type"], row["fields"])
            for broker in ("fink", "lasair") for row in programs[f"{broker}_crossmatch"]["records"]
            if row["object"] == object_id and row["semantic_type"].startswith("crossmatch@")
        ))

    bright = captured("ZTF23aaklqou")
    faint = captured("ZTF26abbrrpr")
    expression = "crossmatch@*:fink.separation.total < 4.5arcsec"
    assert truth(bright, "any " + expression) is True
    assert truth(bright, "every " + expression) is False
    assert truth(faint, "any " + expression) is None
    assert truth(faint, "any " + expression.replace(":fink", ":lasair")) is True
    assert truth(bright, "count(crossmatch@*:fink where separation.total < 4.5arcsec) >= 1") is True
    assert truth(bright, "count(crossmatch@*:fink where not (separation.total < 4.5arcsec)) = 0") is False


def test_value_quantifiers_keep_scoped_witnesses_and_pool_points_without_deduplicating():
    shared = point("g", 18.1)
    p = candidate(curve([shared, point("r", 20)]),
                  curve([shared, point("g", 24)], kind="lightcurve@ztf:lasair"))
    assert truth(p, 'count(lightcurve.points where photometry.g.psf.mag < 19) >= 2') is True
    assert truth(p, 'count(lightcurve@*:fink.points where photometry.g.psf.mag < 19) >= 2') is None
    assert truth(p, 'any lightcurve.points.photometry.g.psf.mag < 19') is True
    assert truth(p, 'every lightcurve.points.photometry.g.psf.mag < 19') is False
    assert truth(p, 'any lightcurve.points: (photometry.g.psf.mag < 19 and photometry.g.psf.mag > 20)') is None
    assert truth(p, 'for every {band} in [g,r]: (any lightcurve.points.photometry.{band}.psf.mag < 21)') is True
    assert truth(p, 'any lightcurve.points: (for every {band} in [g,r]: (photometry.{band}.psf.mag < 21))') is None


def test_pooled_completeness_requires_proof_for_each_product():
    p = candidate(curve([point(mag=20)]), curve([point(mag=22)], kind="lightcurve@ztf:lasair"))
    expr = 'every lightcurve.points.photometry.g.psf.mag > 19'
    assert truth(p, expr, proof(p)) is None
    assert truth(p, expr, {**proof(p), **proof(p, record=2)}) is True
    missing = candidate(curve([point(mag=None)]))
    assert truth(missing, 'every lightcurve.points.photometry.g.psf.mag exists', proof(missing)) is None
