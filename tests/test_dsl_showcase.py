"""Curated beta DSL corpus: every runnable entry executes against offline evidence.

CASES is also a source of complete DSL strings for the phase-6 NLP handoff.
Executors are reused from the owning regression modules: recorded ALeRCE payloads
and controlled synthetic evidence. These are offline acceptance examples, not
claims of live provider coverage. Expected empty/unknown results are explicit.
"""
from dataclasses import dataclass
from typing import Callable

import pytest

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.dsl import SurfaceLoweringError
from alertissimo.orchestration.ir.models import LIGHTCURVE_DERIVATION_METHOD as METHOD
from alertissimo.orchestration.results import apply_result_view
from alertissimo.orchestration.normalization import summary_object_identity
from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth

from test_dsl_required_components import Executor as RecordedExecutor
from test_dsl_photometry import Executor as PhotometryExecutor
from test_orchestration_collection_admission import Executor as CollectionExecutor, IDS as COLLECTION_IDS
from test_dsl_source_lists import (
    Executor as PairExecutor, EvidenceExecutor, SHARED, FINK_ONLY, ALERCE_ONLY,
)
from test_orchestration_confirm_downstream import _ConfirmThenGetExecutor, TARGET
from test_dsl_counterpart_match import Executor as CounterpartExecutor, IDS as COUNTERPART_IDS
from test_dsl_result_ordering import Executor as OrderingExecutor
from test_antares_registry_architecture import CatalogueExecutor


@dataclass(frozen=True)
class Showcase:
    name: str
    source: str
    executor: Callable
    expected: frozenset[tuple[str, str]] = frozenset()
    deferred_reason: str | None = None


def ztf(*ids):
    return frozenset(('ztf', oid) for oid in ids)


LOOKUP = 'objects ZTF18abbuksn from ztf via alerce\n'
GET = 'fetch lightcurve via alerce\n'
LC = 'lightcurve@ztf:alerce'
LOCAL = 'lightcurve@photometry_v1:alertissimo'
USING = f'derive lightcurve using {METHOD}\n'
COLLECTION_LOOKUP = f'objects {", ".join(COLLECTION_IDS)} from ztf via alerce\nfetch lightcurve via fink\n'
FINK_LC = 'lightcurve@ztf:fink'
CONE = 'inside (120, -6, 5arcsec)\n'
# This is a literal UTC-MJD boundary, not a correlated first/last-epoch query.
LIMIT_THEN_DETECTION = (
    f'filter (count({LC}.points where photometry.g.upper_limit = true and time.mjd < 60000.5) >= 1\n'
    f'and count({LC}.points where photometry.g.upper_limit = false and time.mjd >= 60000.5) >= 1)\n'
)


class NoCalls:
    def __init__(self):
        self.calls = []

    def execute(self, *args, **kwargs):
        pytest.fail('a deferred showcase must never call a provider')


CASES = (
    Showcase('01-object-lookup', LOOKUP, RecordedExecutor, ztf('ZTF18abbuksn')),
    Showcase('02-broker-lightcurve', LOOKUP + GET, RecordedExecutor, ztf('ZTF18abbuksn')),
    Showcase('03-measurement-retrieval', LOOKUP + 'fetch measurement via alerce', RecordedExecutor, ztf('ZTF18abbuksn')),
    Showcase('04-required-forced-component', LOOKUP + 'fetch lightcurve.forced_photometry_points via alerce',
             RecordedExecutor, ztf('ZTF18abbuksn')),
    Showcase('05-summary-filter', LOOKUP + 'filter summary.detection_count >= 1', RecordedExecutor, ztf('ZTF18abbuksn')),
    Showcase('06-point-count', LOOKUP + GET + f'filter count({LC}.points) >= 1', RecordedExecutor, ztf('ZTF18abbuksn')),
    Showcase('07-scoped-component-existence', LOOKUP + 'fetch lightcurve via alerce where forced_photometry_points exists',
             RecordedExecutor, ztf('ZTF18abbuksn')),
    Showcase('08-limit-then-detection', LOOKUP + GET + LIMIT_THEN_DETECTION, PhotometryExecutor, ztf('ZTF18abbuksn')),
    Showcase('09-every-band', COLLECTION_LOOKUP +
             f'filter for every {{band}} in [g, r]: (count({FINK_LC}.points where '
             'photometry.{band}.psf.mag exists and photometry.{band}.upper_limit = false) >= 5)',
             CollectionExecutor, ztf(COLLECTION_IDS[0])),
    Showcase('10-ten-measured-points', COLLECTION_LOOKUP + f'filter count({FINK_LC}.points) >= 10',
             CollectionExecutor, ztf(COLLECTION_IDS[0])),
    Showcase('11-any-band-extremum', COLLECTION_LOOKUP +
             f'filter for any {{band}} in [g, r]: (any {FINK_LC}.points.photometry.{{band}}.psf.mag < 19)',
             CollectionExecutor, ztf(*COLLECTION_IDS)),
    Showcase('12-boolean-band-witnesses', COLLECTION_LOOKUP +
             f'filter count({FINK_LC}.points where photometry.g.psf.mag exists) >= 5 '
             f'or count({FINK_LC}.points where photometry.r.psf.mag exists) >= 5', CollectionExecutor, ztf(*COLLECTION_IDS)),
    Showcase('13-opt-in-local-product', LOOKUP + GET + USING,
             PhotometryExecutor, ztf('ZTF18abbuksn')),
    Showcase('14-derived-measured-rate', LOOKUP + GET + USING +
             f'filter count({LOCAL}.magnitude_rate_points where photometry.g.mag.rate < 0) >= 1',
             PhotometryExecutor, ztf('ZTF18abbuksn')),
    # The route has no full mixed-history proof: from_upper_limit stays unknown.
    Showcase('15-limit-predecessor-unknown', LOOKUP + GET + USING +
             f'filter count({LOCAL}.magnitude_rate_points where from_upper_limit = true) >= 1', PhotometryExecutor),
    Showcase('16-two-broker-cone', 'objects from ztf via fink, alerce\n' + CONE,
             PairExecutor, ztf(SHARED, FINK_ONLY, ALERCE_ONLY)),
    Showcase('17-two-survey-two-broker-cone', 'objects from lsst, ztf via fink, alerce\n' + CONE,
             PairExecutor, frozenset((survey, oid) for survey in ('lsst', 'ztf') for oid in (SHARED, FINK_ONLY, ALERCE_ONLY))),
    Showcase('18-two-broker-taxon-quorum', 'objects from ztf via fink, alerce\n' + CONE +
             'fetch classification via fink, alerce\nconfirm by 2 where classification.best.taxon = "supernova"', EvidenceExecutor, ztf(SHARED)),
    Showcase('19-confirm-latest-lightcurve', 'objects from ztf via alerce\n'
             'inside (124.87996115142856, -6.0205001, 1arcsec)\nlatest 1\n'
             'confirm by 2 via fink, lasair\nfetch lightcurve via fink',
             lambda: _ConfirmThenGetExecutor(lasair_attests=True), ztf(TARGET)),
    Showcase('20-multi-key-result-view', 'objects ZTF20bbbbbbb, ZTF20aaaaaaa from ztf via alerce\n'
             'order by summary.detection_count asc, summary.time.last_mjd desc',
             OrderingExecutor, ztf('ZTF20bbbbbbb', 'ZTF20aaaaaaa')),
    Showcase('21-cross-survey-counterpart', f'objects {", ".join(COUNTERPART_IDS)} from ztf via alerce\n'
             'match from lsst via alerce on position inside 1arcsec', CounterpartExecutor,
             frozenset((origin, COUNTERPART_IDS[0]) for origin in ('ztf', 'lsst'))),
    Showcase('22-temporal-match-deferred', LOOKUP + 'match within 3d on position inside 1arcsec',
             NoCalls, deferred_reason='time anchors'),
    Showcase('23-multi-messenger-deferred', LOOKUP + 'match from icecube on position inside 1arcsec',
             NoCalls, deferred_reason='counterpart source capability'),
    Showcase('24-fink-ztf-position-deferred', 'objects 123456789123456789 from lsst via alerce\n'
             'match from ztf via fink on position inside 1arcsec', NoCalls,
             deferred_reason='measurement positions cannot substitute'),
    Showcase('25-unaudited-taxon-discovery', 'objects from ztf via fink\nfetch classification where classification.best.taxon = "supernova"',
             NoCalls, deferred_reason='class index covers past alerts'),  # D17 declared reason
    Showcase('26-literal-catalogue-bands', 'objects ZTF20aafqubg from ztf via antares\n'
             'fetch crossmatch from gaia_dr3 via antares\nfetch crossmatch from allwise via antares\n'
             'filter crossmatch@gaia_dr3:antares.photometry.G.mag < 30 AND '
             'crossmatch@allwise:antares.photometry.W1.psf.mag < 30',
             CatalogueExecutor, ztf('ZTF20aafqubg')),
)


@pytest.fixture(scope='module')
def graph():
    return build_capability_graph()


@pytest.mark.parametrize('case', CASES, ids=lambda case: case.name)
def test_showcase_status_agrees_with_offline_execution(case, graph):
    executor = case.executor()
    validation = validate_dsl(case.source, graph=graph, continue_from=None)
    assert executor.calls == []  # Validation is pure, including all complex examples.
    assert validation.is_valid, validation.parse_error or validation.semantic.errors
    if case.deferred_reason is not None:
        assert not validation.is_runnable
        assert case.deferred_reason in str(validation.lowering_error)
        with pytest.raises(SurfaceLoweringError):
            execute_dsl(case.source, graph=graph, executor=executor, continue_from=None)
        assert executor.calls == []
        return

    assert validation.is_runnable, validation.lowering_error
    result = execute_dsl(case.source, graph=graph, executor=executor, continue_from=None)
    assert frozenset(summary_object_identity(p) for p in result.portfolios) == case.expected
    assert executor.calls  # No runnable case passes solely because validation succeeded.
    assert result.workflow == validation.compilation.workflow
    if case.name == '15-limit-predecessor-unknown':
        # Prove this is unknown, not false, using the actual unfiltered fixture view.
        portfolio, = result.result.steps[-2].portfolios
        assert evaluate_portfolio_predicate_truth(portfolio, result.workflow.steps[-1].condition, graph=graph) is None
    if case.name == '20-multi-key-result-view':
        assert len(result.view.order_by) == 2
        assert [summary_object_identity(p)[1] for p in apply_result_view(result.portfolios, result.view)] == [
            'ZTF20aaaaaaa', 'ZTF20bbbbbbb']
    if case.name.startswith(('13-', '14-')):
        assert any(r.semantic_type == LOCAL for p in result.portfolios for r in p.records)
        assert any(e.fields.get('method') == METHOD for p in result.portfolios for e in p.edges)
