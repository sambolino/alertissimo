"""Opt-in local photometry preserves broker products and declared array ownership."""
from copy import deepcopy
from dataclasses import replace
from itertools import count
import json
import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from alertissimo.api import DSLExecutionResult, execute_dsl, validate_dsl
from alertissimo.data_layer.execution import EndpointRegistry, ExecutionResult
from alertissimo.data_layer.representations import (
    InternalExecutionId, InternalExecutionProvenance, InternalPortfolioId,
    InternalRecordId, Portfolio, SemanticRecord,
)
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.data_layer.semantic_model import SemanticPathModel
from alertissimo.dsl import compile_surface_fragment, parse_surface_fragment
from alertissimo.dsl.predicate_lowering import lower_expression_predicate
from alertissimo.orchestration.derivation import derive_portfolio
from stored_ir_fixtures import v45_snapshot
from alertissimo.orchestration.ir import DeriveLightcurveStep, WorkflowIR
from alertissimo.orchestration.ir.models import LIGHTCURVE_DERIVATION_METHOD as METHOD
from alertissimo.orchestration.local_semantics import finalize_local_semantics
from alertissimo.orchestration.normalization import normalize_workflow_execution
from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth
from alertissimo.orchestration.pipeline import execute_staged_workflow_run
from alertissimo.orchestration.planner import plan_workflow
from alertissimo.orchestration.runtime import WorkflowRun

LOOKUP = 'objects ZTF18abbuksn from ztf via alerce\n'
GET = 'fetch lightcurve via alerce\n'
USING = f'derive lightcurve using {METHOD}\n'
DERIVED = 'lightcurve@photometry_v1:alertissimo'


@pytest.fixture(scope='module')
def graph():
    return build_capability_graph()


@pytest.fixture(scope='module')
def paths():
    return SemanticPathModel.from_ontology()


def condition(text, paths, origin='ztf'):
    return lower_expression_predicate(text, paths.record_types, semantic_paths=paths, origins=(origin,))


def point(time, band='g', mag=20., error=.1, *, limit=False):
    return {'time.mjd': time, f'photometry.{band}.upper_limit': limit,
            f'photometry.{band}.' + ('limit.mag' if limit else 'psf.mag'): mag,
            **({} if limit else {f'photometry.{band}.psf.mag.error': error})}


def portfolio(*curves, origin='ztf'):
    return Portfolio(InternalPortfolioId('candidate'), records=(
        SemanticRecord(InternalRecordId('summary'), f'summary@{origin}:alerce', {'identity.object_id': 'object-1'}),
        *(SemanticRecord(InternalRecordId(f'source:{index}'), kind, fields)
          for index, (kind, fields) in enumerate(curves)),
    ))


def derive(source):
    return derive_portfolio(DeriveLightcurveStep(method="photometry_v1"), source, step_index=2)


class Executor:
    def __init__(self):
        self.calls, self.serial = [], count()

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = dict(params or {})
        self.calls.append((broker, origin, endpoint, params))
        assert (broker, origin) == ('alerce', 'ztf')
        if endpoint == 'query_object':
            payload = {'oid': params['oid'], 'meanra': 120., 'meandec': -6.,
                       'ndet': 3, 'firstmjd': 60000., 'lastmjd': 60002.}
        elif endpoint == 'query_lightcurve':
            payload = {'detections': [
                {'candid': str(i + 1), 'mjd': 60001. + i, 'fid': 1,
                 'magpsf': 20. - i, 'sigmapsf': .1, 'isdiffpos': 1}
                for i in range(2)],
                'non_detections': [{'mjd': 60000., 'fid': 1, 'diffmaglim': 21.}]}
        else:
            assert endpoint == 'query_forced_photometry'
            payload = []
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            InternalExecutionId(f'photometry:{next(self.serial)}'), broker, origin, endpoint, params=params))


@pytest.mark.parametrize('body,reason', [
    ('with lightcurve', 'fetch lightcurve'),
    ('with lightcurve using photometry_v1', 'derive lightcurve using photometry_v1'),
    ('fetch lightcurve using photometry_v1', 'using'),
    ('derive lightcurve using missing_method', 'use composite or photometry_v1'),
    ('derive lightcurve via alerce using photometry_v1', 'derive cannot use from or via'),
])
def test_derivation_requires_a_registered_method_and_refuses_retired_syntax(graph, body, reason):
    result = validate_dsl(LOOKUP + body, graph=graph, continue_from=None)
    assert not result.is_runnable
    assert reason in str(result.semantic.errors if result.semantic else '') + str(result.parse_error) + str(result.lowering_error)


def test_derive_acquires_its_evidence_and_a_derived_filter_needs_its_own_clause(graph):
    question = f'filter count({DERIVED}.points) >= 1'
    assert not validate_dsl(LOOKUP + question, graph=graph, continue_from=None).is_runnable
    executor = Executor()
    result = execute_dsl(LOOKUP + 'derive lightcurve\n' + question, graph=graph,
                         executor=executor, continue_from=None)
    assert len(result.portfolios) == 1
    assert result.workflow.steps[1].evidence_for == 2
    assert result.run.steps[1].execution_ids
    assert not result.run.steps[2].execution_ids


def test_ordinary_count_without_using_keeps_its_candidate_and_makes_no_derivation(graph):
    executor = Executor()
    result = execute_dsl(LOOKUP + GET + 'filter count(lightcurve.points) >= 1',
                         executor=executor, graph=graph, continue_from=None)
    assert len(result.portfolios) == 1
    assert all(step.op != 'lightcurve' for step in result.workflow.steps)
    assert not any(r.semantic_type.startswith('lightcurve@') and r.semantic_type.endswith(':alertissimo') for r in result.portfolios[0].records)


def test_local_step_owns_no_calls_and_filters_derived_material_before_replay(graph, monkeypatch):
    executor = Executor()
    source = LOOKUP + GET + USING + f'filter count({DERIVED}.points) >= 1'
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    assert validation.compilation.workflow.steps[1].required_components == ()
    result = execute_dsl(source, executor=executor, graph=graph, continue_from=None)
    assert len(result.portfolios) == 1
    assert result.workflow.dsl_version == 50
    assert [s.op for s in result.workflow.steps] == ['population', 'get_lightcurve', 'lightcurve', 'prune']
    assert result.run.steps[2].state.value == 'succeeded'
    assert result.run.steps[2].endpoint_plans == result.run.steps[2].execution_ids == ()
    assert result.staged.bindings[2].bound_calls == ()
    before, calls = result.to_dict(), deepcopy(executor.calls)
    native = result.result.steps[1].portfolios[0]
    assert not any(r.semantic_type.startswith('lightcurve@') and r.semantic_type.endswith(':alertissimo') for r in native.records)
    derived, = result.portfolios[0].records_of_type(DERIVED)
    edge, = [e for e in result.portfolios[0].edges if e.subject == derived.internal_record_id]
    assert edge.edge_type == '--derived_from-->' and edge.fields['method'] == METHOD
    assert edge.target in {r.internal_record_id for r in native.records}
    def forbidden(*args, **kwargs):
        raise AssertionError('local derivation/replay must not retrieve anything')
    monkeypatch.setattr(executor, 'execute', forbidden)
    replay = finalize_local_semantics(normalize_workflow_execution(result.staged.execution, graph=graph))
    assert len(replay.steps[-1].portfolios) == len(result.portfolios)
    assert [(r.semantic_type, r.fields) for r in replay.steps[-1].portfolios[0].records] == [
        (r.semantic_type, r.fields) for r in result.portfolios[0].records]
    replay_derived, = replay.steps[-1].portfolios[0].records_of_type(DERIVED)
    assert any(e.subject == replay_derived.internal_record_id and e.fields.get('method') == METHOD
               for e in replay.steps[-1].portfolios[0].edges)
    continued = execute_dsl(f'filter count({DERIVED}.points) >= 1',
                            executor=executor, graph=graph, continue_from=result)
    assert continued.portfolios == result.portfolios
    assert executor.calls == calls and result.to_dict() == before


def test_derivation_can_be_added_in_continuation_without_calls_or_prefix_changes(graph, monkeypatch):
    executor = Executor()
    native = execute_dsl(LOOKUP + GET, executor=executor, graph=graph, continue_from=None)
    calls = deepcopy(executor.calls)
    monkeypatch.setattr(executor, 'execute', lambda *a, **k: pytest.fail('unexpected retrieval'))
    result = execute_dsl(USING, executor=executor, graph=graph, continue_from=native)
    assert result.workflow.steps[:-1] == native.workflow.steps
    assert len(result.portfolios[0].records_of_type(DERIVED)) == 1
    assert executor.calls == calls


def test_rates_colours_and_snr_use_one_composite_source_immutable_and_limit_rate_unknown():
    points = (point(60000., mag=21., limit=True),
              {**point(60001.), 'photometry.g.psf.flux': 100., 'photometry.g.psf.flux.error': 10.},
              point(60002., mag=19., error=.2),
              point(60001.1, 'r', mag=19.5, error=.2))
    forced = ({'time.mjd': 59999., 'forced_photometry.g.psf.flux': -4.,
               'forced_photometry.g.psf.flux.error': 2.},)
    source = portfolio(('lightcurve@ztf:alerce', {'points': points, 'forced_photometry_points': forced}),
                       ('lightcurve@ztf:lasair', {'points': (point(60002., mag=30.),)}))
    result = derive(source)
    alerce, = result.records_of_type(DERIVED)
    assert alerce.fields['points'][0]['photometry.g.limit.mag'] == points[0]['photometry.g.limit.mag']
    p = alerce.fields['points'][1]
    assert p['photometry.g.psf.flux'] == 100.
    assert p['photometry.g.psf.snr'] == 10.
    merged = next(p for p in alerce.fields['points'] if p['time.mjd'] == 60002.)
    assert merged['provenance.broker'] == 'alerce' and merged['photometry.g.psf.mag'] == 19.
    assert alerce.fields['forced_photometry_points'][0]['forced_photometry.g.psf.snr'] == -2.
    limit, measured = alerce.fields['magnitude_rate_points']
    assert limit['from_upper_limit'] is True and limit['time.delta'] == -1.
    assert limit['photometry.g.mag.rate'] is None
    assert measured['from_upper_limit'] is False and measured['photometry.g.mag.rate'] == -1.
    assert measured['photometry.g.mag.rate.error'] == pytest.approx(math.hypot(.1, .2))
    color, = alerce.fields['color_points']
    assert color['color.g-r.diff'] == .5 and color['time.delta'] == pytest.approx(.1)
    assert result.records[:len(source.records)] == source.records
    assert derive(result) == result  # deterministic identities, no duplicate edges


def test_native_estimates_are_retained_alongside_the_opted_in_method():
    source = portfolio(('lightcurve@ztf:fink', {'points': (point(1.), point(2., mag=19.))}),
                       ('lightcurve@fast_transient_rate:fink', {'magnitude_rate_points': ({'photometry.g.mag.rate': 99.},)}))
    result = derive(source)
    assert result.records[:len(source.records)] == source.records
    local, = result.records_of_type('lightcurve@photometry_v1:alertissimo')
    assert local.fields['magnitude_rate_points'][0]['photometry.g.mag.rate'] == -1.


def test_tied_epochs_missing_operands_and_invalid_errors_never_manufacture_rates_or_snr():
    source = portfolio(('lightcurve@ztf:alerce', {'points': (
        point(1.), point(2.), point(2., mag=18.), point(3.),
        {'time.mjd': 4., 'photometry.r.psf.mag': None},
        {'time.mjd': 5., 'photometry.r.psf.mag': 19.},
        {'time.mjd': 6., 'photometry.i.psf.flux': 1., 'photometry.i.psf.flux.error': 0.},
    )}))
    derived, = derive(source).records_of_type(DERIVED)
    assert derived.fields['magnitude_rate_points'] == ()
    assert 'photometry.i.psf.snr' not in derived.fields['points'][-1]


def test_rubin_low_snr_forced_epoch_becomes_a_five_sigma_limit_only_in_the_composite():
    forced = {'time.mjd': 60000., 'forced_photometry.r.psf.flux': -.1, 'forced_photometry.r.psf.flux.error': 1.}
    source = portfolio(('lightcurve@lsst:fink', {'forced_photometry_points': (forced,)}), origin='lsst')
    derived, = derive(source).records_of_type(DERIVED)
    assert derived.fields['magnitude_rate_points'] == ()
    p, = derived.fields['points']
    assert p['photometry.r.psf.flux'] == -.1
    assert p['photometry.r.psf.flux.error'] == 1.
    assert p['photometry.r.upper_limit'] is True
    assert p['photometry.r.limit.flux'] == 5.
    assert p['photometry.r.limit.mag'] == pytest.approx(31.4 - 2.5 * math.log10(5.))
    assert p['provenance.origin'] == 'lsst' and p['provenance.broker'] == 'fink'
    assert p['provenance.converted'] and p['provenance.derived']
    assert 'photometry.r.psf.mag' not in p
    assert source.records[1].fields['forced_photometry_points'] == (forced,)


def test_composite_merges_overlapping_17_december_epochs_using_via_order():
    # The archived payload is ALeRCE-only. Pair its actual epochs with a
    # synthetic second broker to exercise the cross-broker merge boundary.
    capture = Path(__file__).parent / "fixtures/alerce/ztf/lightcurve_20261217.json"
    call = next(row for row in json.loads(capture.read_text())["raw_calls"]
                if row["endpoint"] == "query_lightcurve")
    rows = call["payload"]["detections"][:3]
    alerce = tuple(point(row["mjd"], mag=row["magpsf"], error=row["sigmapsf"]) for row in rows)
    fink = tuple(point(row["mjd"] + 0.75 / 86400, mag=row["magpsf"] + 0.1) for row in rows)
    source = portfolio(('lightcurve@ztf:alerce', {'points': alerce}),
                       ('lightcurve@ztf:fink', {'points': fink}))
    result = derive_portfolio(DeriveLightcurveStep(method="composite"), source, step_index=2,
                              broker_order=("fink", "alerce"))
    merged, = result.records_of_type("lightcurve@composite:alertissimo")
    assert len(merged.fields["points"]) == len(rows)
    assert {p["provenance.origin"] for p in merged.fields["points"]} == {"ztf"}
    assert {p["provenance.broker"] for p in merged.fields["points"]} == {"fink"}
    assert [p["photometry.g.psf.mag"] for p in merged.fields["points"]] == [p["photometry.g.psf.mag"] for p in fink]
    assert {e.target for e in result.edges} == {r.internal_record_id for r in source.records[1:]}
    assert result.records[:-1] == source.records


def test_composite_records_only_brokers_that_filled_gaps_in_via_order():
    winner = {key: value for key, value in point(60000.).items() if not key.endswith(".mag.error")}
    source = portfolio(
        ("lightcurve@ztf:fink", {"points": (winner, point(60001.))}),
        ("lightcurve@ztf:lasair", {"points": ({**winner, "photometry.g.limit.mag": 22.},)}),
        ("lightcurve@ztf:alerce", {"points": (point(60000., mag=19.),)}),
        ("lightcurve@ztf:antares", {"points": (point(60000., mag=21., error=.3),)}),
    )
    result = derive_portfolio(DeriveLightcurveStep(method="composite"), source, step_index=2,
                              broker_order=("fink", "alerce", "lasair", "antares"))
    record, = result.records_of_type("lightcurve@composite:alertissimo")
    merged, untouched = record.fields["points"]
    assert merged["provenance.broker"] == "fink"
    assert merged["provenance.filled_from"] == ("alerce", "lasair")
    assert merged["photometry.g.psf.mag"] == 20.
    assert merged["photometry.g.psf.mag.error"] == .1
    assert merged["photometry.g.limit.mag"] == 22.
    assert "provenance.filled_from" not in untouched
    assert result.records[:-1] == source.records


def test_rubin_detection_wins_at_the_same_visit_and_flux_and_magnitude_select_the_same_points():
    def flux_row(mjd, flux, error, prefix):
        return {"time.mjd": mjd, f"{prefix}.r.psf.flux": flux, f"{prefix}.r.psf.flux.error": error}

    detections = (flux_row(60000., 100000., 10., "photometry"), flux_row(60001., 10., 1., "photometry"))
    forced = (flux_row(60000. + 0.5 / 86400, -2., 1., "forced_photometry"),
              flux_row(60002., 10000., 10., "forced_photometry"))
    source = portfolio(('lightcurve@lsst:fink', {'points': detections, 'forced_photometry_points': forced}), origin='lsst')
    result = derive_portfolio(DeriveLightcurveStep(method="composite"), source, step_index=2)
    merged, = result.records_of_type("lightcurve@composite:alertissimo")
    rows = merged.fields["points"]
    assert len(rows) == 3 and rows[0]["photometry.r.psf.flux"] == 100000.
    for item in rows:
        flux = item["photometry.r.psf.flux"]
        assert item["photometry.r.psf.mag"] == pytest.approx(31.4 - 2.5 * math.log10(flux))
        assert (item["photometry.r.psf.mag"] < 19.) == (flux > 10 ** ((31.4 - 19.) / 2.5))


def test_composite_replays_fink_rubin_flux_and_ab_magnitude(graph, paths):
    capture = Path(__file__).parent / "fixtures/ui/sources/fink_pair"

    class CapturedFink:
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            assert (broker, origin) == ("fink", "lsst")
            payload = json.loads((capture / f"lsst_{endpoint}.json").read_text())
            return ExecutionResult(
                payload=payload,
                execution_provenance=InternalExecutionProvenance(
                    InternalExecutionId(f"rubin-capture:{endpoint}"), broker, origin, endpoint, params=params,
                ),
            )

    result = execute_dsl(
        "object 313936986529333309 from lsst via fink\nderive lightcurve using composite",
        executor=CapturedFink(), graph=graph, continue_from=None,
    )
    source, = result.portfolios
    composite, = source.records_of_type("lightcurve@composite:alertissimo")
    detected, = [curve for curve in source.records_of_type("lightcurve@lsst:fink") if "points" in curve.fields]
    observed = {}
    for point in composite.fields["points"]:
        assert point["provenance.origin"] == "lsst"
        assert point["provenance.broker"] == "fink"
        for key, flux in point.items():
            if not key.endswith(".psf.flux"):
                continue
            field = key.removesuffix(".flux")
            if flux > 0:
                assert point[f"{field}.mag"] == pytest.approx(31.4 - 2.5 * math.log10(flux))
                assert point["provenance.converted"] is True
            else:
                assert f"{field}.mag" not in point
            observed[(point["time.mjd"], key)] = point
    original_thresholds = []
    composite_thresholds = []
    for point in detected.fields["points"]:
        if "photometry.g.psf.flux" not in point:
            continue
        flux = point["photometry.g.psf.flux"]
        if flux <= 0:
            continue
        current = observed[(point["time.mjd"], "photometry.g.psf.flux")]
        original_thresholds.append(flux > 10 ** ((31.4 - 19.) / 2.5))
        composite_thresholds.append(current["photometry.g.psf.mag"] < 19.)
    assert set(original_thresholds) == {False, True}
    assert original_thresholds == composite_thresholds
    native = condition("any lightcurve@lsst:fink.points.photometry.g.psf.flux > 19mag", paths, origin="lsst")
    derived = condition("any lightcurve@composite:alertissimo.points.photometry.g.psf.mag < 19mag", paths, origin="lsst")
    assert evaluate_portfolio_predicate_truth(source, native, graph=graph) is True
    assert evaluate_portfolio_predicate_truth(source, derived, graph=graph) is True


def test_derive_window_includes_both_endpoints_and_replays(graph):
    result = execute_dsl(
        LOOKUP + 'derive lightcurve using composite within "2023-02-25T00:00:00Z", "2023-02-26T00:00:00Z"',
        executor=Executor(), graph=graph, continue_from=None,
    )
    composite = "lightcurve@composite:alertissimo"
    record, = result.portfolios[0].records_of_type(composite)
    assert [p["time.mjd"] for p in record.fields["points"]] == [60000., 60001.]
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    replayed, = replay.steps[-1].portfolios[0].records_of_type(composite)
    assert replayed.fields == record.fields


@pytest.mark.parametrize('complete,expected', [(False, None), (True, True)])
def test_limit_flags_need_full_source_completeness_and_proofs_are_not_mutated(paths, graph, complete, expected):
    source = portfolio(('lightcurve@ztf:alerce', {'points': (point(1., limit=True), point(2.))}))
    result = derive(source)
    proof = {(source.records[1].internal_record_id.value, 'points'): (complete, frozenset({'g'}))}
    before = deepcopy(proof)
    text = f'count({DERIVED}.magnitude_rate_points where from_upper_limit = true) >= 1'
    assert evaluate_portfolio_predicate_truth(result, condition(text, paths), graph=graph, collection_evidence=proof) is expected
    assert proof == before
    # A detection-only population does not prove the immediately preceding limit.
    detection_only = {(*key, 'detections'): value for key, value in proof.items()}
    assert evaluate_portfolio_predicate_truth(result, condition(text, paths), graph=graph,
                                              collection_evidence=detection_only) is None


def test_derived_points_inherit_full_source_array_completeness(paths, graph):
    source = portfolio(('lightcurve@ztf:alerce', {'points': (point(1.), point(2.))}))
    result = derive(source)
    proof = {(source.records[1].internal_record_id.value, 'points'): (True, frozenset({'g'}))}
    assert evaluate_portfolio_predicate_truth(result, condition(f'count({DERIVED}.points) = 2', paths),
                                              graph=graph, collection_evidence=proof) is True


def test_derived_and_native_arrays_can_be_counted_together(graph):
    source = LOOKUP + GET + USING
    unqualified = validate_dsl(source + 'filter count(lightcurve.points) >= 1', graph=graph, continue_from=None)
    assert unqualified.is_runnable, unqualified.lowering_error
    qualified = validate_dsl(source + f'filter count({DERIVED}.points) >= 1', graph=graph, continue_from=None)
    assert qualified.is_runnable, qualified.lowering_error
    example = validate_dsl(source + f'filter count({DERIVED}.magnitude_rate_points where from_upper_limit = true) >= 1',
                           graph=graph, continue_from=None)
    assert example.is_runnable, example.lowering_error


def test_fink_points_ignore_declared_rate_only_products_at_validation_and_runtime(paths, graph):
    source = LOOKUP + 'fetch lightcurve via fink\nfilter count(lightcurve.points) >= 1'
    assert validate_dsl(source, graph=graph, continue_from=None).is_runnable
    p = portfolio(('lightcurve@ztf:fink', {'points': (point(1.),)}),
                  ('lightcurve@fink', {'magnitude_rate_points': ({'photometry.g.mag.rate': .5},),
                                      'points': (point(2.),)}),
                  ('lightcurve@fast_transient_rate:fink', {'magnitude_rate_points': ()}))
    assert evaluate_portfolio_predicate_truth(p, condition('count(lightcurve.points) >= 1', paths), graph=graph) is True
    pooled_rates = validate_dsl(source.replace('lightcurve.points', 'lightcurve.magnitude_rate_points'),
                                graph=graph, continue_from=None)
    assert pooled_rates.is_runnable, pooled_rates.lowering_error


def test_absent_array_cannot_erase_a_witness_or_close_the_pooled_count(paths, graph):
    for missing in ({}, {'color_points': ()}, {'magnitude_rate_points': ()}):
        p = portfolio(('lightcurve@fink', {'magnitude_rate_points': ({'photometry.g.mag.rate': .5},)}),
                      ('lightcurve@fast_transient_rate:fink', missing))
        assert evaluate_portfolio_predicate_truth(p, condition('count(lightcurve.magnitude_rate_points) >= 1', paths),
                                                  graph=graph) is True
        assert evaluate_portfolio_predicate_truth(p, condition('count(lightcurve.magnitude_rate_points) = 1', paths),
                                                  graph=graph) is None


def test_version_12_run_loads_and_continues_unchanged_and_version_12_runtime_refuses_13(graph, monkeypatch):
    from alertissimo.orchestration.ir import models
    validation = validate_dsl(LOOKUP + GET, graph=graph, continue_from=None)
    legacy = WorkflowIR.model_validate(v45_snapshot(validation.compilation.workflow, 12))
    run = plan_workflow(legacy, graph)
    assert WorkflowRun.model_validate_json(run.model_dump_json()) == run
    executor = Executor()
    staged = execute_staged_workflow_run(run, EndpointRegistry(), executor, graph=graph)
    previous = DSLExecutionResult(source=LOOKUP + GET, surface=validation.surface,
        compilation=validation.compilation.model_copy(update={'workflow': legacy}),
        staged=staged, result=finalize_local_semantics(staged.normalized))
    calls = deepcopy(executor.calls)
    child = execute_dsl('filter count(lightcurve.points) >= 1', executor=executor, graph=graph, continue_from=previous)
    assert child.workflow.dsl_version == 50 and executor.calls == calls
    assert child.workflow.steps[:len(legacy.steps)] == legacy.steps
    assert previous.workflow.dsl_version == 50
    addition = compile_surface_fragment(parse_surface_fragment(USING), legacy, graph=graph)
    assert addition.workflow.dsl_version == 50 and addition.workflow.steps[:-1] == legacy.steps
    current = execute_dsl(LOOKUP + GET + USING, executor=Executor(), graph=graph, continue_from=None)
    monkeypatch.setattr(models, 'CURRENT_DSL_VERSION', 12)
    with pytest.raises(ValidationError, match='newer than supported version 12'):
        WorkflowRun.model_validate_json(current.run.model_dump_json())


def test_colour_window_is_declared_and_nearest_r_can_pair_with_each_g_like_fink():
    from alertissimo.orchestration.derivation.derive import PHOTOMETRY_V1_COLOR_WINDOW_DAYS
    assert PHOTOMETRY_V1_COLOR_WINDOW_DAYS == .3
    source = portfolio(('lightcurve@ztf:alerce', {'points': (
        point(1., mag=20.), point(1.2, mag=21.), point(1.1, 'r', mag=19.),
        point(3., mag=22.), point(3.5, 'r', mag=18.),
    )}))
    local, = derive(source).records_of_type(DERIVED)
    assert [p['color.g-r.diff'] for p in local.fields['color_points']] == [1., 2.]


@pytest.mark.parametrize("version", [12, 46])
def test_older_photometry_derivation_must_be_recompiled(version):
    steps = [{"op": "lightcurve"}]
    with pytest.raises(ValidationError, match="changed in version 47; recompile"):
        WorkflowIR.model_validate({"dsl_version": version, "steps": steps})


def test_each_using_occurrence_consumes_the_material_available_at_that_point(graph):
    source = LOOKUP + GET + USING + 'fetch lightcurve via fink\n' + USING
    result = validate_dsl(source, graph=graph, continue_from=None)
    assert result.is_runnable, result.lowering_error
    assert [s.op for s in result.compilation.workflow.steps] == [
        'population', 'get_lightcurve', 'lightcurve', 'get_lightcurve', 'lightcurve']
    assert result.plan.steps[-1].material_input_from.step_index == 3


def test_provider_mapped_limit_magnitude_produces_a_limit_preceded_interval(graph):
    result = execute_dsl(LOOKUP + GET + USING, executor=Executor(), graph=graph, continue_from=None)
    local, = result.portfolios[0].records_of_type(DERIVED)
    limit, measured = local.fields['magnitude_rate_points']
    assert limit['from_upper_limit'] is True and limit['time.delta'] == -1.
    assert limit['photometry.g.mag.rate'] is None
    assert measured['from_upper_limit'] is False and measured['photometry.g.mag.rate'] == -1.
