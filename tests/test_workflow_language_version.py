"""Current workflow IR and historical load-time meaning checks."""

import json

import pytest
from pydantic import TypeAdapter, ValidationError

from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.ir.models import CURRENT_DSL_VERSION
from alertissimo.orchestration.runtime.models import WorkflowRun
from stored_ir_fixtures import v45_snapshot


def test_new_ir_defaults_to_current_and_round_trips_without_version_drift():
    workflow = WorkflowIR(steps=[])
    assert workflow.dsl_version == 50
    assert WorkflowIR.model_validate(workflow.model_dump()) == workflow
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow
    assert WorkflowIR.model_json_schema()["properties"]["dsl_version"]["default"] == 50


def test_unversioned_ir_loads_as_legacy_without_mutating_the_input():
    legacy = {"steps": []}
    python = WorkflowIR.model_validate(legacy)
    serialized = WorkflowIR.model_validate_json(json.dumps(legacy))
    assert python.dsl_version == serialized.dsl_version == 50
    assert WorkflowIR.model_validate_json(python.model_dump_json()) == python
    assert legacy == {"steps": []}


def test_nested_and_adapter_deserialization_also_use_the_legacy_version():
    raw = {"workflow": {"steps": []}, "steps": []}
    assert WorkflowRun.model_validate(raw).workflow.dsl_version == 50
    assert WorkflowRun.model_validate_json(json.dumps(raw)).workflow.dsl_version == 50
    adapter = TypeAdapter(list[WorkflowIR])
    assert adapter.validate_python([{"steps": []}])[0].dsl_version == 50
    assert adapter.validate_json('[{"steps": []}]')[0].dsl_version == 50
    workflow = WorkflowIR(steps=[])
    assert WorkflowRun(workflow=workflow, steps=()).workflow.dsl_version == 50


@pytest.mark.parametrize("version", [0, -1, True, False, 1.0, "1", None])
def test_version_is_a_positive_integer_without_coercion(version):
    with pytest.raises(ValidationError):
        WorkflowIR(steps=[], dsl_version=version)
    with pytest.raises(ValidationError):
        WorkflowIR.model_validate({"steps": [], "dsl_version": version})


def test_newer_versions_are_refused_on_all_deserialization_paths():
    raw = {"steps": [], "dsl_version": CURRENT_DSL_VERSION + 1}
    for load in (
        lambda: WorkflowIR(**raw),
        lambda: WorkflowIR.model_validate(raw),
        lambda: WorkflowIR.model_validate_json(json.dumps(raw)),
        lambda: WorkflowRun.model_validate({"workflow": raw, "steps": []}),
        lambda: WorkflowRun.model_validate_json(json.dumps({"workflow": raw, "steps": []})),
    ):
        with pytest.raises(ValidationError, match="newer than supported"):
            load()


def test_paired_contest_quantifier_requires_v31_without_changing_single_parameters(monkeypatch):
    raw = {'dsl_version': 31, 'steps': [{'op': 'filter', 'predicate': {
        'kind': 'quantifier', 'quantifier': 'any', 'parameter': ['positive', 'reference'],
        'operand': {'kind': 'exists', 'reference': {'kind': 'reference', 'semantic_type': 'classification',
                    'field_path': 'contest.{positive}.{reference}.probability'}},
    }}]}
    workflow = WorkflowIR.model_validate(raw)
    assert workflow.model_dump(mode='json')['steps'][0]['where']['parameter'] == ['positive', 'reference']
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow
    old = {**raw, 'dsl_version': 30}
    with pytest.raises(ValidationError, match='contest quantifiers require DSL version 31; recompile'):
        WorkflowRun.model_validate_json(json.dumps({'workflow': old, 'steps': []}))

    single = {'dsl_version': 30, 'steps': [{'op': 'filter', 'predicate': {
        'kind': 'quantifier', 'quantifier': 'any', 'parameter': 'output',
        'operand': {'kind': 'exists', 'reference': {'kind': 'reference', 'semantic_type': 'classification',
                    'field_path': 'assessment.{output}.probability'}},
    }}]}
    assert WorkflowIR.model_validate(single).dsl_version == 50
    import alertissimo.orchestration.ir.models as models
    monkeypatch.setattr(models, 'CURRENT_DSL_VERSION', 30)
    with pytest.raises(ValidationError, match='DSL version 31 is newer than supported version 30'):
        WorkflowIR.model_validate(raw)


def test_contest_every_requires_v32_and_v31_any_still_loads(monkeypatch):
    raw = {'dsl_version': 31, 'steps': [{'op': 'filter', 'predicate': {
        'kind': 'quantifier', 'quantifier': 'every', 'parameter': ['positive', 'reference'],
        'operand': {'kind': 'exists', 'reference': {'kind': 'reference', 'semantic_type': 'classification',
                    'producer': 'snn', 'channel': 'fink', 'field_path': 'contest.{positive}.{reference}'}},
    }}]}
    with pytest.raises(ValidationError, match='for every over contests requires DSL version 32; recompile'):
        WorkflowIR.model_validate_json(json.dumps(raw))
    workflow = WorkflowIR.model_validate({**raw, 'dsl_version': 32})
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow
    raw['steps'][0]['predicate']['quantifier'] = 'any'
    assert WorkflowIR.model_validate(raw).dsl_version == 50

    import alertissimo.orchestration.ir.models as models
    monkeypatch.setattr(models, 'CURRENT_DSL_VERSION', 31)
    with pytest.raises(ValidationError, match='DSL version 32 is newer than supported version 31'):
        WorkflowIR.model_validate({**raw, 'dsl_version': 32})


@pytest.mark.parametrize("noun,path", [
    ("classification", "assessment.SNIa.taxon"),
    ("crossmatch", "classification.assessment.dsc_star.taxon"),
])
def test_old_assessment_taxon_references_require_recompilation(noun, path):
    reference = {"kind": "reference", "semantic_type": noun, "field_path": path}
    raw = {"dsl_version": 26, "steps": [
        {"op": "filter", "predicate": {"kind": "exists", "reference": reference}},
    ]}
    with pytest.raises(ValidationError, match="version 27; recompile from its DSL text"):
        WorkflowIR.model_validate_json(json.dumps(raw))
    reference["field_path"] = path.removesuffix("taxon") + "probability"
    assert WorkflowIR.model_validate(raw).dsl_version == 50


@pytest.mark.parametrize('path', ('contest.SNIa.taxon', 'contest.SNIa.taxon.score'))
def test_version_27_contest_taxon_reference_requires_recompilation(path):
    raw = {'dsl_version': 27, 'steps': [{'op': 'filter', 'predicate': {'kind': 'exists',
        'reference': {'kind': 'reference', 'semantic_type': 'classification', 'field_path': path}}}]}
    with pytest.raises(ValidationError, match='version 28; recompile from its DSL text'):
        WorkflowIR.model_validate(raw)
    raw['steps'][0]['predicate']['reference']['field_path'] = 'contest.SNIa.within.score'
    assert WorkflowIR.model_validate(raw).dsl_version == 50


@pytest.mark.parametrize('producer,path', [
    ('tns', 'classification.best.class'),
    ('tns', 'classification.assessment.catalogue.class'),
    ('gaia_dr3_variability', 'classification.assessment.variability.class'),
    ('gaia_dr3_variability', 'classification.assessment.catalogue'),
])
def test_pre_29_fink_catalogue_label_selectors_require_recompilation(producer, path):
    ref = {'kind': 'reference', 'semantic_type': 'crossmatch', 'field_path': path,
           'producer': producer, 'channel': 'fink'}
    raw = {'dsl_version': 28, 'steps': [{'op': 'filter', 'predicate': {'kind': 'exists', 'reference': ref}}]}
    with pytest.raises(ValidationError, match='version 29; recompile from its DSL text'):
        WorkflowIR.model_validate_json(json.dumps(raw))


def test_pre_29_existing_antares_catalogue_assessments_still_load():
    raw = {'dsl_version': 28, 'steps': [
        {'op': 'lookup', 'sources': [{'broker': 'antares', 'origin': 'ztf'}],
         'target': {'kind': 'object', 'ids': ['ZTF20aafqubg']}},
        {'op': 'filter', 'predicate': {'kind': 'exists', 'reference': {
            'kind': 'reference', 'semantic_type': 'crossmatch',
            'field_path': 'classification.assessment.catalogue.class'}}},
    ]}
    assert WorkflowIR.model_validate(raw).dsl_version == 50


@pytest.mark.parametrize("version", [None, 1, 2, 3, 4])
@pytest.mark.parametrize("after_step", [None, 1])
def test_old_confirm_latest_workflows_are_refused_on_all_loading_paths(version, after_step):
    raw = {"steps": [
        {"op": "semantic_search", "semantic_type": "summary", "selection": {"latest": 1, "after_step": after_step}},
        {"op": "confirm", "sources": [{"broker": "fink", "origin": "ztf"}]},
    ]}
    if version is not None:
        raw["dsl_version"] = version
    serialized = json.dumps(raw)
    adapter = TypeAdapter(list[WorkflowIR])
    loaders = [
        lambda: WorkflowIR.model_validate(raw),
        lambda: WorkflowIR.model_validate_json(serialized),
        lambda: WorkflowRun.model_validate({"workflow": raw, "steps": []}),
        lambda: WorkflowRun.model_validate_json(json.dumps({"workflow": raw, "steps": []})),
        lambda: adapter.validate_python([raw]),
        lambda: adapter.validate_json(json.dumps([raw])),
    ]
    if version is not None:
        loaders.append(lambda: WorkflowIR(**raw))
    for load in loaders:
        with pytest.raises(ValidationError, match="this workflow's meaning changed in version 5; recompile from its DSL text"):
            load()
    assert json.dumps(raw) == serialized


@pytest.mark.parametrize("version", [1, 2, 3, 4])
@pytest.mark.parametrize("steps", [
    [{"op": "semantic_search", "semantic_type": "summary", "sources": [{"broker": "fink"}], "selection": {"latest": 1}}],
    [{"op": "semantic_search", "semantic_type": "summary", "sources": [{"broker": "fink"}]},
     {"op": "confirm", "sources": [{"broker": "fink"}]}],
])
def test_old_workflows_with_only_latest_or_confirm_still_load(version, steps):
    raw = {"steps": steps, "dsl_version": version}
    workflow = WorkflowIR.model_validate_json(json.dumps(raw))
    assert workflow.dsl_version == 50
    assert WorkflowIR.model_validate(workflow.model_dump()) == workflow


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5, 6, 7, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, CURRENT_DSL_VERSION])
def test_scalar_fragment_continuation_preserves_the_existing_ir_version(version):
    from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
    from alertissimo.dsl import compile_surface, compile_surface_fragment, parse_surface_fragment, parse_surface_script

    graph = build_capability_graph()
    base = compile_surface(parse_surface_script(
        "objects from ztf via lasair\ninside (124.879961, -6.020500, 5arcsec)"
    ), graph=graph).workflow
    if version < CURRENT_DSL_VERSION:
        base = WorkflowIR.model_validate({"dsl_version": version, "steps": [{
            "op": "cone_search", "semantic_type": "summary", "ra": 124.879961, "dec": -6.020500,
            "radius": 5, "sources": [{"broker": "lasair", "origin": "ztf"}],
        }]})
    fragment = parse_surface_fragment("fetch lightcurve via fink")
    extended = compile_surface_fragment(fragment, base, graph=graph).workflow
    assert extended.dsl_version == 50
    assert extended.steps[:len(base.steps)] == base.steps


@pytest.mark.parametrize("path", [
    "position.ra_error", "position.dec_error", "redshift.value", "distance.value",
    " .position.ra_error. ",
    "distance.estimate.geometric.value", "distance.estimate.geometric.scale_unit",
    "astrometric_solution.parallax_error", "astrometric_solution.proper_motion_ra",
    "astrometric_solution.proper_motion_dec_error",
    # These containers now denote scalar values; old presence tests need recompilation.
    "redshift", "distance", "distance.estimate.geometric",
])
def test_version_sixteen_recompile_guard_is_specific_and_precedes_path_validation(path):
    raw = {"dsl_version": 15, "steps": [{"op": "filter", "predicate": {
        "kind": "exists", "reference": {"kind": "reference",
        "semantic_type": "crossmatch", "field_path": path},
    }}]}
    before = json.dumps(raw)
    for load in (
        lambda: WorkflowIR.model_validate(raw),
        lambda: WorkflowIR.model_validate_json(before),
        lambda: WorkflowIR(**raw),
        lambda: WorkflowRun.model_validate({"workflow": raw, "steps": []}),
        lambda: TypeAdapter(list[WorkflowIR]).validate_python([raw]),
    ):
        with pytest.raises(ValidationError, match="recompile from its DSL text"):
            load()
    assert json.dumps(raw) == before


@pytest.mark.parametrize("version", [15, 45])
@pytest.mark.parametrize("slot", ["component", "element", "aggregate", "analysis", "relative", "magnitude"])
def test_renamed_references_are_caught_in_each_semantic_slot(slot, version):
    ref = {"kind": "reference", "semantic_type": "lightcurve",
           "field_path": "magnitude_rate_points.photometry.g.mag.rate_error"}
    if slot == "component":
        step = {"op": "get_crossmatch", "required_components": [
            {**ref, "semantic_type": "crossmatch", "field_path": "redshift.value"}]}
    elif slot == "analysis":
        step = {"op": "aggregate", "field": "crossmatch.redshift.value"}
    elif slot == "relative":
        step = {"op": "aggregate", "field": "redshift.value"}
    elif slot == "magnitude":
        step = {"op": "color_magnitude", "color": "g-r",
                "magnitude_field": "photometry.g.mag.corrected.extended_component_error"}
    else:
        aggregate = {"kind": "aggregate", "function": "max", "reference": ref}
        if slot == "element":
            aggregate = {"kind": "aggregate", "function": "count", "reference": {
                **ref, "field_path": "magnitude_rate_points"}, "condition": {
                "kind": "comparison", "operator": ">", "left": {
                    "kind": "element_reference", "field_path": "photometry.g.mag.rate_error"},
                "right": {"kind": "literal", "value": 0}}}
        step = {"op": "filter", "predicate": {"kind": "comparison", "operator": ">",
                "left": aggregate, "right": {"kind": "literal", "value": 0}}}
    with pytest.raises(ValidationError, match="recompile from its DSL text"):
        WorkflowIR.model_validate({"dsl_version": version, "steps": [step]})


def test_version_fifteen_unaffected_paths_and_opaque_text_load_unchanged():
    raw = {"dsl_version": 15, "steps": [{"op": "filter", "predicate": {
        "kind": "comparison", "operator": "=", "left": {"kind": "reference",
        "semantic_type": "classification", "field_path": "best.value"},
        "right": {"kind": "literal", "value": "crossmatch.redshift.value"}},
        "criteria": {"raw": "position.ra_error"}}, {"op": "get_crossmatch",
        "required_components": [{"semantic_type": "crossmatch", "field_path": "redshift.error"}]}]}
    with pytest.raises(ValidationError, match="cannot migrate FilterStep.criteria"):
        WorkflowIR.model_validate(raw)
    raw["steps"][0].pop("criteria")
    workflow = WorkflowIR.model_validate(raw)
    assert workflow.dsl_version == 50
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow
    assert workflow.steps[0].where.right.value == "crossmatch.redshift.value"
    assert workflow.steps[1].required_components[0].field_path == "redshift.error"


def test_version_sixteen_refused_by_version_fifteen_runtime(monkeypatch):
    import alertissimo.orchestration.ir.models as models
    current = json.dumps({"steps": [], "dsl_version": 16})
    monkeypatch.setattr(models, "CURRENT_DSL_VERSION", 15)
    with pytest.raises(ValidationError, match="DSL version 16 is newer than supported version 15"):
        WorkflowIR.model_validate_json(current)


@pytest.mark.parametrize('path', ['classification.assessment.gaia_dsc_galaxy.probability',
                                  'classification.assessment.gaia_dsc_star',
                                  'photometry.G.flux', 'photometry.BP.flux.error',
                                  'position.ra.error', 'position.dec.error'])
@pytest.mark.parametrize('slot', ['predicate', 'component', 'analysis'])
def test_version_seventeen_refuses_only_affected_historical_gaia_references(path, slot):
    ref = {'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': 'gaia_dr3',
           'channel': 'antares', 'field_path': path}
    step = ({'op': 'filter', 'predicate': {'kind': 'exists', 'reference': ref}} if slot == 'predicate'
            else {'op': 'get_crossmatch', 'required_components': [ref]})
    if slot == 'analysis':
        step = {'op': 'aggregate', 'field': 'crossmatch@gaia_dr3:antares.' + path}
    raw = {'dsl_version': 16, 'steps': [step]}
    before = json.dumps(raw)
    for load in (lambda: WorkflowIR.model_validate(raw),
                 lambda: WorkflowIR.model_validate_json(before),
                 lambda: WorkflowRun.model_validate({'workflow': raw, 'steps': []})):
        with pytest.raises(ValidationError, match='version 17; recompile from its DSL text'):
            load()
    assert json.dumps(raw) == before
    # Recompiling to the reviewed paths remains representable at today's version.
    current = json.loads(before)
    current['dsl_version'] = 45
    new_path = path.replace('assessment.gaia_dsc_', 'assessment.dsc_')
    if path.startswith('photometry.'):
        new_path = new_path.replace('.flux', '.flux.native')
    if slot == 'analysis':
        current['steps'][0]['field'] = 'crossmatch@gaia_dr3:antares.' + new_path
    else:
        new_ref = current['steps'][0]['predicate']['reference'] if slot == 'predicate' else current['steps'][0]['required_components'][0]
        new_ref['field_path'] = new_path
    assert WorkflowIR.model_validate(current).dsl_version == CURRENT_DSL_VERSION


def test_version_seventeen_refuses_historical_catalogue_quantifier_before_domain_validation():
    raw = {'dsl_version': 16, 'steps': [{'op': 'filter', 'predicate': {
        'kind': 'quantifier', 'quantifier': 'every', 'parameter': 'filter',
        'operand': {'kind': 'exists', 'reference': {'kind': 'reference', 'semantic_type': 'crossmatch',
                    'producer': 'gaia_dr3', 'channel': 'antares', 'field_path': 'photometry.{band}.mag'}}}}]}
    with pytest.raises(ValidationError, match='version 17; recompile from its DSL text'):
        WorkflowIR.model_validate_json(json.dumps(raw))


@pytest.mark.parametrize('producer,channel,path', [
    ('gaia_dr3', 'antares', 'astrometric_solution.parallax'),
    ('gaia_dr3', 'antares', 'photometry.G.mag'),
    ('gaia_dr3', 'lasair', 'position.ra.error'),
    ('allwise', 'antares', 'photometry.W1.flux'),
])
def test_version_sixteen_catalogue_references_keep_their_version_except_literal_parameters(producer, channel, path):
    raw = {'dsl_version': 16, 'steps': [{'op': 'filter', 'predicate': {'kind': 'exists', 'reference': {
        'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': producer, 'channel': channel,
        'field_path': path}}}]}
    if path.startswith('photometry.'):
        with pytest.raises(ValidationError, match='spelling contract changed in version 22; recompile from its DSL text'):
            WorkflowIR.model_validate(raw)
        return
    workflow = WorkflowIR.model_validate(raw)
    assert workflow.dsl_version == 50
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow


def test_version_seventeen_is_refused_by_version_sixteen_runtime(monkeypatch):
    import alertissimo.orchestration.ir.models as models
    snapshot = json.dumps({"steps": [], "dsl_version": 17})
    monkeypatch.setattr(models, 'CURRENT_DSL_VERSION', 16)
    with pytest.raises(ValidationError, match='DSL version 17 is newer than supported version 16'):
        WorkflowIR.model_validate_json(snapshot)


def test_version_sixteen_unqualified_scalar_path_without_antares_material_is_unchanged():
    raw = {'dsl_version': 16, 'steps': [{'op': 'lookup', 'target': {'kind': 'object', 'ids': ['A']},
            'sources': [{'broker': 'fink', 'origin': 'ztf'}]}, {'op': 'filter', 'predicate': {
            'kind': 'exists', 'reference': {'kind': 'reference', 'semantic_type': 'crossmatch',
                                          'field_path': 'position.ra.error'}}}]}
    workflow = WorkflowIR.model_validate(raw)
    assert workflow.dsl_version == 50
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow


@pytest.mark.parametrize('slot', ['predicate', 'component', 'element', 'analysis'])
def test_version_seventeen_variability_references_require_named_recompilation(slot):
    ref = {'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': 'gaia_dr3_variability',
           'channel': 'antares', 'field_path': 'classification.assessment.gaia_variability.class'}
    if slot == 'component':
        step = {'op': 'get_crossmatch', 'required_components': [ref]}
    elif slot == 'analysis':
        step = {'op': 'aggregate', 'field': 'crossmatch@gaia_dr3_variability:antares.' + ref['field_path']}
    elif slot == 'element':
        step = {'op': 'filter', 'predicate': {'kind': 'comparison', 'operator': '>=', 'left': {
            'kind': 'aggregate', 'function': 'count', 'reference': {**ref, 'field_path': ''}, 'condition': {
                'kind': 'exists', 'reference': {'kind': 'element_reference', 'field_path': ref['field_path']}}},
            'right': {'kind': 'literal', 'value': 1}}}
    else:
        step = {'op': 'filter', 'predicate': {'kind': 'exists', 'reference': ref}}
    raw = {'dsl_version': 17, 'steps': [step]}
    before = json.dumps(raw)
    for load in (lambda: WorkflowIR.model_validate(raw), lambda: WorkflowIR.model_validate_json(before),
                 lambda: WorkflowRun.model_validate({'workflow': raw, 'steps': []})):
        with pytest.raises(ValidationError, match='renamed to') as caught:
            load()
        assert 'assessment.catalogue.class' in str(caught.value) and 'recompile from its DSL text' in str(caught.value)
    assert json.dumps(raw) == before


def test_version_eighteen_run_is_refused_by_version_seventeen_runtime(monkeypatch):
    import alertissimo.orchestration.ir.models as models
    snapshot = json.dumps({"steps": [], "dsl_version": 18})
    monkeypatch.setattr(models, 'CURRENT_DSL_VERSION', 17)
    with pytest.raises(ValidationError, match='DSL version 18 is newer than supported version 17'):
        WorkflowRun.model_validate({'workflow': json.loads(snapshot), 'steps': []})


@pytest.mark.parametrize('path', ['photometry.W1.mag', 'photometry.W4.mag.error', 'photometry.{band}.mag'])
@pytest.mark.parametrize('slot', ['predicate', 'component', 'analysis'])
def test_version_eighteen_allwise_generic_magnitudes_require_recompilation(path, slot):
    ref = {'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': 'allwise',
           'channel': 'antares', 'field_path': path}
    step = ({'op': 'filter', 'predicate': {'kind': 'exists', 'reference': ref}} if slot == 'predicate'
            else {'op': 'get_crossmatch', 'required_components': [ref]})
    if slot == 'analysis':
        step = {'op': 'aggregate', 'field': 'crossmatch@allwise:antares.' + path}
    raw = {'dsl_version': 18, 'steps': [step]}
    before = json.dumps(raw)
    with pytest.raises(ValidationError, match='renamed to') as caught:
        WorkflowIR.model_validate_json(before)
    assert '.psf.mag' in str(caught.value) and 'recompile from its DSL text' in str(caught.value)
    assert json.dumps(raw) == before


def test_version_eighteen_empty_band_predicate_loads_unchanged_for_historical_replay():
    raw = {'dsl_version': 18, 'steps': [{'op': 'filter', 'predicate': {
        'kind': 'quantifier', 'quantifier': 'every', 'parameter': 'filter', 'operand': {
            'kind': 'exists', 'reference': {'kind': 'reference', 'semantic_type': 'crossmatch',
                'producer': 'gaia_dr3_variability', 'channel': 'antares', 'field_path': 'photometry.{band}.mag'}}}}]}
    assert WorkflowIR.model_validate(raw).steps[0].where.model_dump(mode='json', exclude_unset=True) == raw['steps'][0]['predicate']


def test_version_nineteen_run_is_refused_by_version_eighteen_runtime(monkeypatch):
    import alertissimo.orchestration.ir.models as models
    snapshot = json.dumps({"steps": [], "dsl_version": 19})
    monkeypatch.setattr(models, 'CURRENT_DSL_VERSION', 18)
    with pytest.raises(ValidationError, match='DSL version 19 is newer than supported version 18'):
        WorkflowRun.model_validate({'workflow': json.loads(snapshot), 'steps': []})


@pytest.mark.parametrize('path', ['photometry.J.mag.error', 'photometry.k.mag.error', 'photometry.{band}.mag.error'])
@pytest.mark.parametrize('slot', ['predicate', 'component', 'analysis', 'element'])
def test_version_nineteen_twomass_measurement_errors_require_recompilation_to_total_errors(path, slot):
    ref = {'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': 'twomass_psc',
           'channel': 'antares', 'field_path': path}
    if slot == 'component':
        step = {'op': 'get_crossmatch', 'required_components': [ref]}
    elif slot == 'analysis':
        step = {'op': 'aggregate', 'field': 'crossmatch@twomass_psc:antares.' + path}
    elif slot == 'element':
        step = {'op': 'filter', 'predicate': {'kind': 'comparison', 'operator': '>=', 'left': {
            'kind': 'aggregate', 'function': 'count', 'reference': {**ref, 'field_path': ''}, 'condition': {
                'kind': 'exists', 'reference': {'kind': 'element_reference', 'field_path': path}}},
            'right': {'kind': 'literal', 'value': 1}}}
    else:
        step = {'op': 'filter', 'predicate': {'kind': 'exists', 'reference': ref}}
    raw = {'dsl_version': 19, 'steps': [step]}; before = json.dumps(raw)
    for load in (lambda: WorkflowIR.model_validate(raw), lambda: WorkflowIR.model_validate_json(before),
                 lambda: WorkflowRun.model_validate({'workflow': raw, 'steps': []})):
        with pytest.raises(ValidationError, match='combined total uncertainties in version 20; recompile from its DSL text'):
            load()
    assert json.dumps(raw) == before


@pytest.mark.parametrize('producer,channel,path', [
    ('twomass_psc', 'antares', 'photometry.J.mag'),
    ('twomass_psc', 'antares', 'position.ra'),
    ('twomass_psc', 'antares', 'photometry.J.aperture.mag.error'),
    ('twomass_psc', 'alerce', 'photometry.J.mag.error'),
    ('gaia_dr3', 'antares', 'photometry.G.mag.error'),
])
def test_version_nineteen_source_fields_preserve_fixed_paths_but_literal_bands_require_recompilation(producer, channel, path):
    raw = {'dsl_version': 19, 'steps': [{'op': 'filter', 'predicate': {'kind': 'exists', 'reference': {
        'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': producer, 'channel': channel, 'field_path': path}}}]}
    before = json.dumps(raw)
    if path.startswith('photometry.'):
        with pytest.raises(ValidationError, match='spelling contract changed in version 22; recompile from its DSL text'):
            WorkflowIR.model_validate_json(before)
        assert json.dumps(raw) == before
        return
    loaded = WorkflowIR.model_validate_json(before)
    assert loaded.dsl_version == 50 and json.dumps(raw) == before
    assert WorkflowIR.model_validate_json(loaded.model_dump_json()) == loaded


def test_version_twenty_run_is_refused_by_version_nineteen_runtime(monkeypatch):
    import alertissimo.orchestration.ir.models as models
    snapshot = json.dumps({"steps": [], "dsl_version": 20})
    monkeypatch.setattr(models, 'CURRENT_DSL_VERSION', 19)
    with pytest.raises(ValidationError, match='DSL version 20 is newer than supported version 19'):
        WorkflowRun.model_validate({'workflow': json.loads(snapshot), 'steps': []})


def test_version_nineteen_lsst_only_material_does_not_acquire_a_ztf_total_error_refusal():
    raw = {'dsl_version': 19, 'steps': [
        {'op': 'get_crossmatch', 'sources': [{'broker': 'antares', 'origin': 'lsst'}]},
        {'op': 'filter', 'predicate': {'kind': 'exists', 'reference': {
            'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': 'twomass_psc',
            'channel': 'antares', 'field_path': 'photometry.J.mag.error'}}},
    ]}
    with pytest.raises(ValidationError, match='spelling contract changed in version 22; recompile from its DSL text') as caught:
        WorkflowIR.model_validate(raw)
    assert 'combined total uncertainties' not in str(caught.value)


@pytest.mark.parametrize('path', ['identity', 'identity.object_id'])
@pytest.mark.parametrize('slot', ['predicate', 'component', 'analysis', 'element'])
@pytest.mark.parametrize('producer,channel', [('gsc', 'antares'), ('gsc', None), (None, 'antares'), (None, None)])
def test_version_twenty_gsc_identity_references_require_recompilation(path, slot, producer, channel):
    ref = {'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': producer, 'channel': channel, 'field_path': path}
    if slot == 'component':
        step = {'op': 'get_crossmatch', 'required_components': [ref]}
    elif slot == 'analysis':
        qualifier = ('@' + (producer or '*') + (':' + channel if channel else '')) if producer or channel else ''
        step = {'op': 'aggregate', 'field': 'crossmatch' + qualifier + '.' + path}
    elif slot == 'element':
        step = {'op': 'filter', 'predicate': {'kind': 'comparison', 'operator': '>=', 'left': {
            'kind': 'aggregate', 'function': 'count', 'reference': {**ref, 'field_path': ''}, 'condition': {
                'kind': 'exists', 'reference': {'kind': 'element_reference', 'field_path': path}}},
            'right': {'kind': 'literal', 'value': 1}}}
    else:
        step = {'op': 'filter', 'predicate': {'kind': 'exists', 'reference': ref}}
    raw = {'dsl_version': 20, 'steps': [step]}; before = json.dumps(raw)
    for load in (lambda: WorkflowIR.model_validate(raw), lambda: WorkflowIR.model_validate_json(before),
                 lambda: WorkflowRun.model_validate({'workflow': raw, 'steps': []})):
        with pytest.raises(ValidationError, match='GSC source identity changed') as caught:
            load()
        assert 'gscID2 to public hstID in version 21; recompile from its DSL text' in str(caught.value)
    assert json.dumps(raw) == before


@pytest.mark.parametrize('producer,channel,path', [
    ('gsc', 'antares', 'position.ra'), ('gsc', 'antares', 'photometry.Fpg.mag'),
    ('gsc', 'lasair', 'identity.object_id'), ('gaia_dr3', 'antares', 'identity.object_id'),
    ('allwise', 'antares', 'identity.object_id'),
])
def test_version_twenty_catalogue_intent_keeps_identity_and_requires_literal_band_recompilation(producer, channel, path):
    raw = {'dsl_version': 20, 'steps': [{'op': 'filter', 'predicate': {'kind': 'exists', 'reference': {
        'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': producer, 'channel': channel, 'field_path': path}}}]}
    before = json.dumps(raw)
    if path.startswith('photometry.'):
        with pytest.raises(ValidationError, match='spelling contract changed in version 22; recompile from its DSL text'):
            WorkflowIR.model_validate_json(before)
        assert json.dumps(raw) == before
        return
    loaded = WorkflowIR.model_validate_json(before)
    assert loaded.dsl_version == 50 and json.dumps(raw) == before
    assert WorkflowIR.model_validate_json(loaded.model_dump_json()) == loaded


def test_version_twenty_one_run_is_refused_by_version_twenty_runtime(monkeypatch):
    import alertissimo.orchestration.ir.models as models
    snapshot = json.dumps({"steps": [], "dsl_version": 21})
    monkeypatch.setattr(models, 'CURRENT_DSL_VERSION', 20)
    with pytest.raises(ValidationError, match='DSL version 21 is newer than supported version 20'):
        WorkflowRun.model_validate({'workflow': json.loads(snapshot), 'steps': []})


def test_version_twenty_candidate_identity_and_foreign_broker_intent_stay_compatible():
    raw = {'dsl_version': 20, 'steps': [{'op': 'filter', 'predicate': {'kind': 'exists', 'reference': {
        'kind': 'reference', 'semantic_type': 'summary', 'field_path': 'identity.object_id'}}}]}
    assert WorkflowIR.model_validate(raw).dsl_version == 50
    raw['steps'] = [
        {'op': 'get_crossmatch', 'sources': [{'broker': 'lasair', 'origin': 'ztf'}]},
        {'op': 'filter', 'predicate': {'kind': 'exists', 'reference': {
            'kind': 'reference', 'semantic_type': 'crossmatch', 'field_path': 'identity.object_id'}}},
    ]
    assert WorkflowIR.model_validate(raw).dsl_version == 50


@pytest.mark.parametrize('noun,path', [
    ('crossmatch', 'photometry.g.mag'), ('crossmatch', 'photometry.w1.psf.mag'),
    ('classification', 'assessment.snia.probability'),
    ('crossmatch', 'photometry.G.mag'), ('crossmatch', 'photometry.W1.psf.mag'),
    ('classification', 'assessment.SNIa.probability'),
    ('crossmatch', 'distance.estimate.mymethod.lower'),
    ('survey', 'selection.myselection.operator'),
    ('lightcurve', 'feature_vector_points.g'),
])
@pytest.mark.parametrize('slot', ['predicate', 'component', 'analysis', 'element'])
def test_possibly_folded_literal_parameters_require_recompilation_on_historical_load(noun, path, slot):
    ref = {'kind': 'reference', 'semantic_type': noun, 'field_path': path}
    if slot == 'predicate':
        step = {'op': 'filter', 'predicate': {'kind': 'exists', 'reference': ref}}
    elif slot == 'component':
        step = {'op': 'get_crossmatch', 'required_components': [ref]}
    elif slot == 'analysis':
        step = {'op': 'aggregate', 'field': noun + '.' + path}
    else:
        step = {'op': 'filter', 'predicate': {'kind': 'comparison', 'operator': '>=', 'left': {
            'kind': 'aggregate', 'function': 'count', 'reference': {**ref, 'field_path': ''},
            'condition': {'kind': 'exists', 'reference': {'kind': 'element_reference', 'field_path': path}}},
            'right': {'kind': 'literal', 'value': 1}}}
    raw = {'dsl_version': 21, 'steps': [step]}; snapshot = json.dumps(raw)
    for load in (lambda: WorkflowIR.model_validate(raw), lambda: WorkflowIR.model_validate_json(snapshot),
                 lambda: WorkflowRun.model_validate({'workflow': raw, 'steps': []})):
        with pytest.raises(ValidationError, match='spelling contract changed in version 22; recompile from its DSL text'):
            load()
    assert json.dumps(raw) == snapshot


@pytest.mark.parametrize('field', ['position.ra', 'redshift', 'distance.estimate.MyMethod.lower'])
def test_historical_unfolded_parameter_and_fixed_paths_keep_their_version(field):
    raw = {'dsl_version': 21, 'steps': [{'op': 'filter', 'predicate': {'kind': 'exists', 'reference': {
        'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': 'test', 'field_path': field}}}]}
    assert WorkflowIR.model_validate(raw).dsl_version == 50


def test_historical_parameter_placeholders_and_literal_values_are_not_folded_paths():
    raw = {'dsl_version': 21, 'steps': [{'op': 'filter', 'predicate': {
        'kind': 'quantifier', 'quantifier': 'any', 'parameter': 'output', 'operand': {
            'kind': 'comparison', 'operator': '=', 'left': {'kind': 'reference', 'semantic_type': 'classification',
                'producer': 'lc_classifier', 'field_path': 'assessment.{output}.class'},
            'right': {'kind': 'literal', 'value': 'photometry.g.mag'}}}}]}
    assert WorkflowIR.model_validate(raw).dsl_version == 50


def test_version_twenty_two_run_is_refused_by_version_twenty_one_runtime(monkeypatch):
    import alertissimo.orchestration.ir.models as models
    snapshot = json.dumps({"steps": [], "dsl_version": 22})
    monkeypatch.setattr(models, 'CURRENT_DSL_VERSION', 21)
    with pytest.raises(ValidationError, match='DSL version 22 is newer than supported version 21'):
        WorkflowRun.model_validate({'workflow': json.loads(snapshot), 'steps': []})


@pytest.mark.parametrize('base_source,fragment', [
    ('objects ZTF20aafqubg from ztf via antares\nfetch crossmatch from gaia_dr3 via antares\n',
     'filter crossmatch@gaia_dr3:antares.photometry.G.mag < 30'),
    ('objects ZTF20aafqubg from ztf via antares\nfetch crossmatch from gaia_dr3 via antares\n',
     'order by crossmatch@gaia_dr3:antares.photometry.G.mag asc'),
    ('objects ZTF18abbuksn from ztf via alerce\nfetch classification from lc_classifier via alerce\n',
     'filter classification@lc_classifier:alerce.assessment.SNIa.probability > 0'),
])
def test_new_case_sensitive_fragment_raises_version_without_reinterpreting_old_prefix(base_source, fragment):
    from alertissimo.dsl import compile_surface, compile_surface_fragment, parse_surface_fragment, parse_surface_script
    base = compile_surface(parse_surface_script(base_source)).workflow
    base = WorkflowIR.model_validate(v45_snapshot(base, 21))
    snapshot = base.model_dump_json()
    result = compile_surface_fragment(parse_surface_fragment(fragment), base)
    assert result.workflow.dsl_version == 50
    assert result.workflow.steps[:len(base.steps)] == base.steps
    assert base.model_dump_json() == snapshot and base.dsl_version == 50


def test_new_fragment_cannot_upgrade_away_an_unsafe_old_prefix():
    raw = {"dsl_version": 21, "steps": [
        {"op": "lookup", "target": {"ids": ["A"], "kind": "object"},
         "sources": [{"broker": "antares", "origin": "ztf"}]},
        {"op": "filter", "predicate": {"kind": "exists", "reference": {
            "kind": "reference", "semantic_type": "crossmatch", "producer": "gaia_dr3",
            "channel": "antares", "field_path": "photometry.g.mag",
        }}},
    ]}
    with pytest.raises(ValidationError, match="version 22; recompile from its DSL text"):
        WorkflowIR.model_validate(raw)


@pytest.mark.parametrize('path', [
    'photometry.unbanded', 'photometry.unbanded.mag',
    'distance.estimate.cosmological', 'distance.estimate.cosmological.scale',
    'morphology', 'kinematics',
])
@pytest.mark.parametrize('slot', ['predicate', 'component', 'analysis', 'relative', 'element'])
def test_reserved_quantity_namespaces_refuse_older_intent_with_recompile(path, slot):
    ref = {'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': 'ned', 'channel': 'antares', 'field_path': path}
    if slot == 'predicate':
        step = {'op': 'filter', 'predicate': {'kind': 'exists', 'reference': ref}}
    elif slot == 'component':
        step = {'op': 'get_crossmatch', 'required_components': [ref]}
    elif slot in ('analysis', 'relative'):
        step = {'op': 'aggregate', 'field': ('crossmatch@ned:antares.' if slot == 'analysis' else '') + path}
    else:
        step = {'op': 'filter', 'predicate': {'kind': 'comparison', 'operator': '>=', 'left': {
            'kind': 'aggregate', 'function': 'count', 'reference': {**ref, 'field_path': ''},
            'condition': {'kind': 'exists', 'reference': {'kind': 'element_reference', 'field_path': path}}},
            'right': {'kind': 'literal', 'value': 1}}}
    raw = {'dsl_version': 22, 'steps': [step]}; snapshot = json.dumps(raw)
    for load in (lambda: WorkflowIR.model_validate(raw), lambda: WorkflowIR.model_validate_json(snapshot),
                 lambda: WorkflowRun.model_validate({'workflow': raw, 'steps': []})):
        with pytest.raises(ValidationError, match='changed in version 23; recompile from its DSL text'):
            load()
    assert json.dumps(raw) == snapshot


@pytest.mark.parametrize('path', ['redshift', 'position.ra', 'photometry.B.extinction', 'distance.estimate.geometric.upper'])
def test_unaffected_version_twenty_two_ned_intent_keeps_its_version(path):
    raw = {'dsl_version': 22, 'steps': [{'op': 'filter', 'predicate': {'kind': 'exists', 'reference': {
        'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': 'ned', 'channel': 'antares', 'field_path': path}}}]}
    loaded = WorkflowIR.model_validate(raw)
    assert loaded.dsl_version == 50
    assert WorkflowIR.model_validate_json(loaded.model_dump_json()) == loaded


@pytest.mark.parametrize('fragment', [
    'filter crossmatch@ned:antares.photometry.unbanded.mag < 30',
    'filter crossmatch@ned:antares.distance.estimate.cosmological.luminosity < 100',
    'order by crossmatch@ned:antares.photometry.unbanded.mag',
    'filter crossmatch@ned:antares.kinematics.radial_velocity < 1000',
    'filter crossmatch@ned:antares.morphology.type = "Sb"',
])
def test_new_reserved_namespace_fragment_upgrades_safe_old_prefix(fragment):
    from alertissimo.dsl import compile_surface, compile_surface_fragment, parse_surface_fragment, parse_surface_script
    base = compile_surface(parse_surface_script(
        'objects 701511966295265 from lsst via antares\nfetch crossmatch from ned via antares')).workflow
    base = WorkflowIR.model_validate(v45_snapshot(base, 22))
    before = base.model_dump_json()
    result = compile_surface_fragment(parse_surface_fragment(fragment), base)
    assert result.workflow.dsl_version == 50
    assert result.workflow.steps[:len(base.steps)] == base.steps and base.model_dump_json() == before


def test_new_fragment_cannot_bypass_reserved_namespace_recompile_guard():
    raw = {"dsl_version": 22, "steps": [
        {"op": "lookup", "target": {"ids": ["A"], "kind": "object"},
         "sources": [{"broker": "antares", "origin": "lsst"}]},
        {"op": "filter", "predicate": {"kind": "exists", "reference": {
            "kind": "reference", "semantic_type": "crossmatch", "producer": "ned",
            "channel": "antares", "field_path": "photometry.unbanded.mag",
        }}},
    ]}
    with pytest.raises(ValidationError, match="changed in version 23; recompile from its DSL text"):
        WorkflowIR.model_validate(raw)


def test_version_twenty_three_run_is_refused_by_version_twenty_two_runtime(monkeypatch):
    import alertissimo.orchestration.ir.models as models
    snapshot = json.dumps({"steps": [], "dsl_version": 23})
    monkeypatch.setattr(models, 'CURRENT_DSL_VERSION', 22)
    with pytest.raises(ValidationError, match='DSL version 23 is newer than supported version 22'):
        WorkflowRun.model_validate({'workflow': json.loads(snapshot), 'steps': []})


@pytest.mark.parametrize('version', [2, 22, 23, 24])
@pytest.mark.parametrize('slot', ['predicate', 'component', 'analysis', 'relative', 'element'])
def test_retired_query_context_path_requires_recompile_in_all_semantic_slots(version, slot):
    path = 'separation.from_search_center'
    ref = {'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': 'ned', 'channel': 'antares', 'field_path': path}
    if slot == 'predicate':
        step = {'op': 'filter', 'predicate': {'kind': 'exists', 'reference': ref}}
    elif slot == 'component':
        step = {'op': 'get_crossmatch', 'required_components': [ref]}
    elif slot in ('analysis', 'relative'):
        step = {'op': 'aggregate', 'field': ('crossmatch@ned:antares.' if slot == 'analysis' else '') + path}
    else:
        step = {'op': 'filter', 'predicate': {'kind': 'comparison', 'operator': '>=', 'left': {
            'kind': 'aggregate', 'function': 'count', 'reference': {**ref, 'field_path': ''},
            'condition': {'kind': 'exists', 'reference': {'kind': 'element_reference', 'field_path': path}}},
            'right': {'kind': 'literal', 'value': 1}}}
    raw = {'dsl_version': version, 'steps': [step]}; snapshot = json.dumps(raw)
    for load in (lambda: WorkflowIR.model_validate(raw), lambda: WorkflowIR.model_validate_json(snapshot),
                 lambda: WorkflowRun.model_validate({'workflow': raw, 'steps': []})):
        with pytest.raises(ValidationError, match='retired in version 24; recompile from its DSL text'):
            load()
    assert json.dumps(raw) == snapshot


def test_unchanged_version_twenty_three_intent_continues_without_upgrading():
    from alertissimo.dsl import compile_surface, compile_surface_fragment, parse_surface_fragment, parse_surface_script
    base = compile_surface(parse_surface_script('objects A from lsst via antares\nfetch crossmatch from ned via antares')).workflow
    base = WorkflowIR.model_validate(v45_snapshot(base, 23))
    snapshot = base.model_dump_json()
    child = compile_surface_fragment(parse_surface_fragment('filter crossmatch@ned:antares.redshift < 1'), base).workflow
    assert child.dsl_version == 50 and child.steps[:len(base.steps)] == base.steps
    assert base.model_dump_json() == snapshot


def test_retired_path_text_inside_a_literal_is_not_reinterpreted_as_a_reference():
    raw = {'dsl_version': 23, 'steps': [{'op': 'filter', 'predicate': {'kind': 'comparison', 'operator': '=',
        'left': {'kind': 'reference', 'semantic_type': 'summary', 'field_path': 'identity.object_id'},
        'right': {'kind': 'literal', 'value': 'separation.from_search_center'}}}]}
    assert WorkflowIR.model_validate(raw).dsl_version == 50


def test_version_twenty_four_is_refused_by_version_twenty_three_runtime(monkeypatch):
    import alertissimo.orchestration.ir.models as models
    raw = {"steps": [], "dsl_version": 24}
    monkeypatch.setattr(models, 'CURRENT_DSL_VERSION', 23)
    with pytest.raises(ValidationError, match='DSL version 24 is newer than supported version 23'):
        WorkflowRun.model_validate({'workflow': raw, 'steps': []})


def test_continuation_cannot_upgrade_away_a_retired_path_in_its_old_prefix():
    raw = {"dsl_version": 23, "steps": [
        {"op": "lookup", "target": {"ids": ["A"], "kind": "object"},
         "sources": [{"broker": "antares", "origin": "lsst"}]},
        {"op": "filter", "predicate": {"kind": "exists", "reference": {
            "kind": "reference", "semantic_type": "crossmatch", "producer": "ned",
            "channel": "antares", "field_path": "separation.from_search_center",
        }}},
    ]}
    with pytest.raises(ValidationError, match="retired in version 24; recompile from its DSL text"):
        WorkflowIR.model_validate(raw)


@pytest.mark.parametrize('swap', [False, True])
def test_old_code_zero_taxon_intent_requires_recompile_without_receipt_migration(swap):
    reference = {'kind': 'reference', 'semantic_type': 'classification', 'field_path': 'best.taxon', 'channel': 'alerce'}
    literal = {'kind': 'literal', 'value': [0]}
    predicate = {'kind': 'comparison', 'operator': '=', 'left': reference, 'right': literal}
    if swap:
        predicate['left'], predicate['right'] = literal, reference
    raw = {'dsl_version': 24, 'steps': [{'op': 'filter', 'predicate': predicate}]}
    snapshot = json.dumps(raw)
    for load in (lambda: WorkflowIR.model_validate(raw), lambda: WorkflowIR.model_validate_json(snapshot),
                 lambda: WorkflowRun.model_validate({'workflow': raw, 'steps': []}),
                 lambda: TypeAdapter(list[WorkflowIR]).validate_python([raw])):
        with pytest.raises(ValidationError, match='code 0.*version 25; recompile from its DSL text'):
            load()
    assert json.dumps(raw) == snapshot
    current = {**raw, 'dsl_version': 25}
    assert WorkflowIR.model_validate(current).dsl_version == 50
    literal['value'] = [2222]
    assert WorkflowIR.model_validate(raw).dsl_version == 50


@pytest.mark.parametrize('noun,path', [
    ('summary', 'feature'), ('summary', 'photometry.g.feature'),
    ('classification', 'contest'), ('crossmatch', 'transient'),
])
def test_new_classification_namespaces_require_recompilation_of_old_intent(noun, path):
    raw = {'dsl_version': 24, 'steps': [{'op': 'filter', 'predicate': {'kind': 'exists',
        'reference': {'kind': 'reference', 'semantic_type': noun, 'field_path': path, 'channel': 'alerce'}}}]}
    with pytest.raises(ValidationError, match='namespace.*version 25; recompile from its DSL text'):
        WorkflowIR.model_validate(raw)
    assert WorkflowIR.model_validate({**raw, 'dsl_version': 25}).dsl_version == 50


def test_version_twenty_five_is_refused_by_version_twenty_four_runtime(monkeypatch):
    from alertissimo.orchestration.ir import models
    raw = {"workflow": {"steps": [], "dsl_version": 25}, "steps": []}
    monkeypatch.setattr(models, 'CURRENT_DSL_VERSION', 24)
    with pytest.raises(ValidationError, match='DSL version 25 is newer than supported version 24'):
        WorkflowRun.model_validate(raw)


@pytest.mark.parametrize('field', ('class', 'score', 'method'))
def test_lasair_sherlock_v34_selectors_require_recompilation(field):
    path = f'classification.assessment.sherlock.{field}'
    ref = {'kind': 'reference', 'semantic_type': 'crossmatch', 'producer': 'desi',
           'channel': 'lasair', 'field_path': path}
    raw = {'dsl_version': 34, 'steps': [
        {'op': 'filter', 'predicate': {'kind': 'exists', 'reference': ref}},
    ]}
    with pytest.raises(ValidationError, match='recompile from its DSL text'):
        WorkflowIR.model_validate_json(json.dumps(raw))
    WorkflowIR.model_validate({**raw, 'steps': []})


def test_lasair_sherlock_taxon_plans_from_match_class_and_old_spelling_is_rejected():
    from alertissimo.api import validate_dsl

    query = ('object ZTF20acpwljl from ztf via lasair\n'
             'fetch crossmatch.transient.classification.best.taxon from sdss_dr12 via lasair\n'
             'filter crossmatch@sdss_dr12:lasair.transient.classification.best.taxon = "snia"')
    current = validate_dsl(query, continue_from=None)
    assert current.plan is not None
    assert current.compilation.workflow.dsl_version == 50
    old = query.replace('transient.classification.best.taxon = "snia"',
                        'classification.assessment.sherlock.class = "SN"')
    rejected = validate_dsl(old, continue_from=None)
    assert rejected.plan is None
    assert any('renamed to' in issue.message and 'transient.classification.best.class' in issue.message
               for issue in rejected.semantic.issues)


@pytest.mark.parametrize("expression", [
    "count(measurement@lsst:fink where forced_photometry.r.psf.flux < 0) >= 1",
    "count(measurement where science_image.forced_photometry.r.psf.flux < 0) >= 1",
])
def test_v38_rubin_forced_flux_predicates_require_recompilation(expression):
    from alertissimo.api import validate_dsl

    program = (
        "object 170587117485817955 from lsst via fink\n"
        "fetch measurement via fink\n"
        f"filter {expression}"
    )
    result = validate_dsl(program, continue_from=None)
    assert result.is_runnable, result.lowering_error
    workflow = result.compilation.workflow
    assert workflow.dsl_version == 50
    raw = v45_snapshot(workflow, 38)
    del raw["steps"][-1]["predicate"]["left"]["combine"]
    with pytest.raises(ValidationError, match="version 39; recompile"):
        WorkflowIR.model_validate_json(json.dumps(raw))


def test_v38_ztf_forced_photometry_stays_loadable():
    from alertissimo.api import validate_dsl

    program = ("object ZTF23aaklqou from ztf via alerce\nfetch measurement via alerce\n"
               "filter exists measurement@ztf:alerce.forced_photometry.r.mag")
    result = validate_dsl(program, continue_from=None)
    assert result.is_runnable, result.lowering_error
    raw = v45_snapshot(result.compilation.workflow, 38)
    assert WorkflowIR.model_validate(raw).dsl_version == 50


def test_v39_loads_with_valid_fixed_bands_and_refuses_out_of_domain_bands():
    from alertissimo.api import validate_dsl

    source = ("object ZTF23aaklqou from ztf via alerce\nfetch measurement via alerce\n"
              "filter count(measurement@ztf:alerce where photometry.g.psf.mag < 30) >= 1")
    result = validate_dsl(source, continue_from=None)
    assert result.is_runnable, result.lowering_error
    raw = v45_snapshot(result.compilation.workflow, 39)
    del raw["steps"][-1]["predicate"]["left"]["combine"]
    assert WorkflowIR.model_validate_json(json.dumps(raw)).dsl_version == 50
    condition = raw["steps"][-1]["predicate"]["left"]["condition"]
    condition["left"]["field_path"] = "photometry.y.psf.mag"
    with pytest.raises(ValidationError, match="version 40; recompile from its DSL text"):
        WorkflowIR.model_validate_json(json.dumps(raw))


@pytest.mark.parametrize("old_field", ["redshift", "redshift.error"])
def test_legacy_dr8_photoz_requires_the_v42_paths(old_field):
    from alertissimo.api import validate_dsl

    scope = "object 170587117485817955 from lsst via fink\nfetch crossmatch from legacy_survey_dr8 via fink"
    qualifier = "crossmatch@legacy_survey_dr8:fink"
    new_field = old_field.replace("redshift", "redshift.photometric", 1)
    current = validate_dsl(f"{scope}\nfilter {qualifier}.{new_field} < 1", continue_from=None)
    assert current.is_runnable, current.lowering_error
    assert current.compilation.workflow.dsl_version == 50

    legacy = validate_dsl(f"{scope}\nfilter {qualifier}.{old_field} < 1", continue_from=None)
    assert any(f"{qualifier}.{new_field}" in issue.message for issue in legacy.semantic.issues)
    raw = v45_snapshot(current.compilation.workflow, 41)
    raw["steps"][1]["required_components"] = []
    reference = raw["steps"][-1]["predicate"]["left"]
    reference["field_path"] = old_field
    with pytest.raises(ValidationError, match=r"version 42; recompile"):
        WorkflowIR.model_validate(raw)

    reference["producer"] = None
    with pytest.raises(ValidationError, match=r"version 42; recompile"):
        WorkflowIR.model_validate(raw)

    reference["producer"] = "tns"
    assert WorkflowIR.model_validate(raw).dsl_version == 50


def test_only_continuations_with_unit_literals_upgrade_a_version_42_workflow():
    from alertissimo.api import validate_dsl
    from alertissimo.dsl import compile_surface_fragment, parse_surface_fragment

    program = "object ZTF23aaklqou from ztf via alerce\nfilter summary.position.ra > 3"
    validation = validate_dsl(program, continue_from=None)
    assert validation.is_runnable
    raw = v45_snapshot(validation.compilation.workflow, 42)
    assert raw["steps"][-1]["predicate"]["right"] == {"kind": "literal", "value": 3}
    base = WorkflowIR.model_validate({**raw, "dsl_version": 42})
    ordinary = compile_surface_fragment(parse_surface_fragment("filter summary.position.ra > 1"), base).workflow
    assert ordinary.dsl_version == 50

    extended = compile_surface_fragment(parse_surface_fragment("filter summary.position.ra > 6arcmin"), base).workflow
    assert extended.dsl_version == 50
    assert extended.steps[:len(base.steps)] == base.steps
    assert extended.steps[-1].where.right.value == pytest.approx(0.1)
    with pytest.raises(ValidationError, match="unit literals require dsl_version 43"):
        WorkflowIR.model_validate(v45_snapshot(extended, 42))


def test_v46_load_migrates_legacy_stage_order_and_reindexes_evidence():
    from alertissimo.orchestration.ir import WorkflowIRV46
    from alertissimo.orchestration.ir.steps import EnrichStep

    condition = {"kind": "exists", "reference": {
        "kind": "reference", "semantic_type": "summary", "field_path": "time.last_mjd",
    }}
    raw = {
        "dsl_version": 45,
        "steps": [
            {"op": "lookup", "target": {"ids": ["ZTF1"], "kind": "object"}, "selection": {"latest": 5}},
            {"op": "get_summary", "evidence_for": 2},
            {"op": "filter", "predicate": condition},
            {"op": "cone_search", "semantic_type": "summary", "ra": 42, "dec": -15, "radius": 2,
             "sources": [{"broker": "lasair", "origin": "ztf"}],
             "time_context": {"mode": "first", "window": "P7D", "relative_to": "now"},
             "selection": {"latest": 10, "after_step": 4}},
            {"op": "filter", "predicate": condition},
        ],
    }
    before = json.dumps(raw)
    upgraded = WorkflowIRV46.model_validate_json(before)
    assert upgraded.dsl_version == 50
    assert [step.op for step in upgraded.steps] == [
        "population", "latest", "get_summary", "prune", "population", "prune", "latest",
    ]
    assert upgraded.steps[1].count == 5 and upgraded.steps[-1].count == 10
    assert isinstance(upgraded.steps[2], EnrichStep)
    assert upgraded.steps[2].evidence_for == 3
    spatial, temporal = upgraded.steps[4].where.operands
    assert spatial.region.center.ra == 42
    assert spatial.region.radius.unit == "arcsec"
    assert temporal.subject.element == "first"
    assert temporal.start.anchor.kind == "now"
    assert temporal.start.offset.days == -7
    assert temporal.end.offset.total_seconds() == 0
    assert json.dumps(raw) == before
    adapter = TypeAdapter(list[WorkflowIRV46])
    assert adapter.validate_python([raw, upgraded.model_dump()]) == [upgraded, upgraded]
    assert WorkflowIRV46.model_validate_json(upgraded.model_dump_json()) == upgraded


def test_v46_load_preserves_native_text_temporal_intent_and_match_geometry():
    from alertissimo.orchestration.ir import WorkflowIRV46

    native = "  SELECT objects.objectId\nFROM objects   "
    raw = {"dsl_version": 45, "steps": [
        {"op": "sql_query", "semantic_type": "summary", "query": native,
         "sources": [{"broker": "lasair", "origin": "ztf"}]},
        {"op": "match", "sources": [{"broker": "lasair", "origin": "lsst"}],
         "params": {"candidate_origins": ["ztf"], "counterpart_origin": "lsst",
                    "predicate": "position inside 1arcmin"}},
        {"op": "analyze", "method": "periodicity", "params": {"period_min": 1},
         "time_context": {"window": "P7D", "relative_to": "now"}},
        {"op": "get_crossmatch", "catalog": "ned"},
    ]}
    workflow = WorkflowIRV46.model_validate(raw)
    population, counterparts, match, analysis, crossmatch = workflow.steps
    assert population.where.text == native
    assert population.where.source == population.sources[0]
    assert counterparts.where is None and counterparts.sources[0].origin == "lsst"
    assert [binding.set for binding in match.bindings] == [population.name, counterparts.name]
    assert match.where.region.center.set == match.bindings[0].alias
    assert match.where.region.radius.value == 60
    assert analysis.method == "periodicity" and analysis.window.start.offset.days == -7
    assert crossmatch.catalog == "ned"


@pytest.mark.parametrize("step,field", [
    ({"op": "semantic_search", "semantic_type": "summary", "criteria": {"tag": True}}, "criteria"),
    ({"op": "semantic_search", "semantic_type": "summary", "time_context": {"offset": "P1D"}}, "offset"),
    ({"op": "semantic_search", "semantic_type": "summary", "time_context": {"sampling": "daily"}}, "sampling"),
    ({"op": "cone_search", "semantic_type": "summary", "ra": 1, "dec": 2, "radius": 3, "magnitude_limit": 18},
     "magnitude_limit"),
    ({"op": "get_lightcurve", "time_context": {}}, "time_context"),
    ({"op": "monitor", "time_context": {}}, "time_context"),
    ({"op": "monitor", "stream": "alerts"}, "stream"),
    ({"op": "filter", "sources": [{"broker": "lasair"}]}, "FilterStep.sources"),
])
def test_v46_migration_names_fields_with_no_translation(step, field):
    from alertissimo.orchestration.ir import WorkflowIRV46

    raw = {"dsl_version": 45, "steps": [step]}
    with pytest.raises(ValidationError, match=field):
        WorkflowIRV46.model_validate(raw)


def test_v46_load_preserves_earlier_refusals_and_refuses_future_versions():
    from alertissimo.orchestration.ir import WorkflowIRV46

    with pytest.raises(ValidationError, match="newer than supported version 50"):
        WorkflowIRV46.model_validate({"dsl_version": CURRENT_DSL_VERSION + 1, "steps": []})
    with pytest.raises(ValidationError, match="summary retrieval requires version 37"):
        WorkflowIRV46.model_validate({"dsl_version": 36, "steps": [{"op": "get_summary"}]})
    with pytest.raises(ValidationError, match="operation predicates require IR version 46"):
        WorkflowIR.model_validate({"dsl_version": 45, "steps": [{
            "op": "filter", "predicate": {
                "kind": "temporal", "subject": {"grain": "object"}, "start": {"anchor": {"kind": "now"}},
            },
        }]})


def test_v46_load_wraps_detection_windows_and_preserves_batch_monitor_settings():
    from alertissimo.orchestration.ir import WorkflowIRV46

    source = {"broker": "lasair", "origin": "ztf"}
    raw = {"dsl_version": 45, "steps": [
        {"op": "semantic_search", "semantic_type": "summary", "sources": [source],
         "provider_selection": {"kind": "topic", "text": "transients", "broker": "lasair"},
         "time_context": {"window": "P1D", "relative_to": "now"}},
        {"op": "monitor", "sources": [source], "mode": "batch", "interval": "PT1H"},
    ]}
    workflow = WorkflowIRV46.model_validate(raw)
    population, monitor = workflow.steps
    window, native = population.where.operands
    assert window.quantifier == "any" and window.subject.grain == "measurement"
    assert window.operand.subject == window.subject
    assert native.form == "topic" and native.text == "transients"
    assert monitor.mode == "batch" and monitor.interval.total_seconds() == 3600
    assert WorkflowIRV46.model_validate_json(workflow.model_dump_json()) == workflow


def test_v46_receipt_migration_remaps_material_and_preserves_physical_owners():
    raw = {"workflow": {"dsl_version": 45, "steps": [
        {"op": "lookup", "target": {"kind": "object", "ids": ["ZTF1"]},
         "sources": [{"broker": "lasair", "origin": "ztf"}], "selection": {"latest": 1}},
        {"op": "get_lightcurve", "sources": [{"broker": "lasair", "origin": "ztf"}]},
    ]}, "steps": [
        {"step_index": 0, "state": "planned", "endpoint_plans": [
            {"broker": "lasair", "origin": "ztf", "endpoint": "object"},
        ]},
        {"step_index": 1, "state": "planned", "material_input_from": {"step_index": 0}, "endpoint_plans": [
            {"broker": "lasair", "origin": "ztf", "endpoint": "lightcurves",
             "candidate_input_from": {"step_index": 0}},
        ]},
    ]}
    saved = json.dumps(raw)
    run = WorkflowRun.model_validate_json(saved)
    assert [step.op for step in run.workflow.steps] == ["population", "latest", "get_lightcurve"]
    assert run.steps[0].endpoint_plans[0].endpoint == "object"
    assert run.steps[1].material_input_from.step_index == 0
    assert run.steps[2].material_input_from.step_index == 1
    assert run.steps[2].endpoint_plans[0].candidate_input_from.step_index == 1
    assert WorkflowRun.model_validate_json(run.model_dump_json()) == run
    assert json.dumps(raw) == saved


def test_v48_workflow_upgrades_to_v49_without_changing_named_population_intent():
    from alertissimo.api import validate_dsl

    source = (
        "object ZTF18acurdih from ztf via fink as optical\n"
        "object 313936986529333309 from lsst via fink as rubin\n"
        "match optical, rubin where optical inside 1arcsec of rubin"
    )
    result = validate_dsl(source, continue_from=None)
    assert result.is_runnable, result.semantic
    workflow = result.compilation.workflow
    raw = workflow.model_dump(mode="json")
    raw["dsl_version"] = 48
    assert WorkflowIR.model_validate(raw) == workflow
    assert raw["dsl_version"] == 48


def test_v49_arithmetic_workflow_loads_with_unchanged_intent_in_v50():
    from alertissimo.api import validate_dsl

    checked = validate_dsl(
        "object ZTF18abbuksn from ztf via alerce\nfilter summary.time.last_mjd - summary.time.first_mjd <= 2d",
        continue_from=None,
    )
    assert checked.is_runnable, checked.lowering_error
    workflow = checked.compilation.workflow
    stored = workflow.model_dump(mode="json")
    stored["dsl_version"] = 49
    assert WorkflowIR.model_validate(stored) == workflow
