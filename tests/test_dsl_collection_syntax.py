"""Collection syntax, scope and admission remain separate contracts."""

import pytest
from stored_ir_fixtures import v45_snapshot
from pydantic import TypeAdapter, ValidationError

from alertissimo.api import validate_dsl
from alertissimo.data_layer.semantic_model import SemanticPathModel
from alertissimo.dsl import (
    DSLParseError, compile_surface_fragment, parse_expression, parse_surface_fragment,
    parse_surface_script, validate_surface_semantics,
)
from alertissimo.dsl.expression import (
    AggregateExpression, Expression, QuantifierExpression, iter_references, map_references,
)
from alertissimo.dsl.predicate_lowering import lower_expression_predicate
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.ir.predicates import (
    AggregateOperand, ElementReference, iter_semantic_references,
)


PREFIX = "objects from ztf via fink\n"


@pytest.fixture(scope="module")
def paths():
    return SemanticPathModel.from_ontology()


def test_crossmatch_count_resolves_an_embedded_record_noun(paths):
    text = 'count(crossmatch@desi:lasair where classification.assessment.catalogue.class = "galaxy") >= 1'
    condition = lower_expression_predicate(text, paths.record_types)
    assert condition.left.condition.left == ElementReference(field_path="classification.assessment.catalogue.class")
    assert [(ref.qualified_record_type, ref.field_path) for ref in iter_semantic_references(condition)] == [
        ("crossmatch@desi:lasair", ""),
        ("crossmatch@desi:lasair", "classification.assessment.catalogue.class"),
    ]
    for field in ("classification@tns:lasair.best.class", "summary.detection_count"):
        with pytest.raises(ValueError, match="paths relative to the current element"):
            lower_expression_predicate(f'count(crossmatch where {field} = "galaxy") >= 1', paths.record_types)


@pytest.mark.parametrize("tail,op,codes", [
    ('best.taxon = "snii"', "=", (2224,)),
    ('"snii" != best.taxon', "!=", (2224,)),
    ('best.taxon = 2224', "=", (2224,)),
])
def test_count_best_taxon_lowers_known_aliases_and_codes(paths, tail, op, codes):
    text = f'count(classification@tns:lasair where {tail}) >= 1'
    result = lower_expression_predicate(text, paths.record_types)
    comparison = result.left.condition
    assert comparison.operator == op
    assert next(operand.value for operand in (comparison.left, comparison.right) if operand.kind == "literal") == codes


@pytest.mark.parametrize("condition,message", [
    ('best.taxon > "snii"', "requires = or !="),
    ('best.taxon = best.class', "requires = or !="),
    ('best.taxon = "made-up-alias"', "Unknown classification taxon"),
])
def test_count_best_taxon_rejects_unsupported_comparisons(paths, condition, message):
    with pytest.raises(ValueError, match=message):
        lower_expression_predicate(f"count(classification@tns:lasair where {condition}) > 0", paths.record_types)


@pytest.mark.parametrize("requirement,condition", [
    ("fetch crossmatch from desi via lasair",
     'count(crossmatch@desi:lasair where classification.assessment.catalogue.class = "galaxy") >= 1'),
    ("fetch classification via lasair",
     'count(classification@tns:lasair where best.taxon = "snii") >= 1'),
])
def test_extended_counts_upgrade_only_the_new_continuation(requirement, condition):
    source = "object 170587117485817955 from lsst via lasair\n" + requirement
    initial = validate_dsl(source, continue_from=None).compilation.workflow
    old = WorkflowIR.model_validate(v45_snapshot(initial, 37))
    compiled = compile_surface_fragment(parse_surface_fragment("filter " + condition), old).workflow
    assert compiled.dsl_version == 48
    assert compiled.steps[:-1] == old.steps
    assert old.dsl_version == 48
    assert WorkflowIR.model_validate_json(compiled.model_dump_json()) == compiled
    with pytest.raises(ValidationError, match="value quantification requires dsl_version 44"):
        WorkflowIR.model_validate(v45_snapshot(compiled, 37))


@pytest.mark.parametrize("source", [
    "count(measurement@ztf:fink where quality.real_bogus > 0.9) >= 5",
    "count(lightcurve@ztf:fink.points) = 0",
    "any lightcurve.points.photometry.g.psf.mag < 19",
    "any lightcurve.points.photometry.r.psf.mag >= 20",
    "5 <= count(lightcurve.points)",
    "for every {band}: (count(lightcurve.points where photometry.{band}.upper_limit = false) >= 5)",
    "for any {band} in [g, r]: (any lightcurve.points.photometry.{band}.psf.mag < 19)",
    "for any {output}: (classification.assessment.{output}.probability >= 0.8)",
    "for every {output}: (classification@lc_classifier:alerce.assessment.{output}.probability >= 0.8)",
])
def test_conditions_plan_the_product_they_test(source):
    result = validate_dsl("object ZTF20acpwljl from ztf via alerce\nfilter " + source, continue_from=None)
    assert result.is_runnable, result.lowering_error
    evidence, = result.compilation.workflow.steps[1:]
    expected = "measurement" if "measurement" in source else "classification" if "classification" in source else "lightcurve"
    assert evidence.op == f"get_{expected}"
    assert evidence.sources[0].broker == ("fink" if ":fink" in source else "alerce")
    assert evidence.evidence_for == 1 and evidence.condition is not None

def test_multiline_quantifier_comments_and_json_round_trip(paths):
    source = """objects from ztf via fink
    fetch lightcurve via fink
    filter for every {band} in [g, r]: (
        # The repetition domain is declared, never inferred from this payload.
        count(lightcurve@ztf:fink.points
              where photometry.{band}.psf.mag exists
                and photometry.{band}.upper_limit = false) >= 5
    )
"""
    surface = parse_surface_script(source)
    assert validate_surface_semantics(surface).is_valid
    expression = parse_expression(surface.clauses[-1].condition)
    assert isinstance(expression, QuantifierExpression)
    assert isinstance(expression.operand.left, AggregateExpression)
    adapter = TypeAdapter(Expression)
    assert adapter.validate_json(adapter.dump_json(expression)) == expression
    assert map_references(expression, lambda ref: ref) == expression
    predicate = lower_expression_predicate(expression, paths.record_types, origins=("ztf",))
    assert isinstance(predicate.operand.left, AggregateOperand)
    assert isinstance(predicate.operand.left.condition.operands[0].reference, ElementReference)
    fields = [ref.field_path for ref in iter_semantic_references(predicate)]
    assert fields == ["points", "points.photometry.{band}.psf.mag",
                      "points.photometry.{band}.upper_limit"]
    refs = list(iter_references(expression))
    assert refs[1].path == ("points", "photometry", "{band}", "psf", "mag")


def test_multiline_error_coordinates_refer_to_original_indented_source():
    lines = ["objects from ztf via fink", "    filter for any {band}: (",
             "        any lightcurve.points.photometry.{band}.psf.mag < @", "    )"]
    with pytest.raises(DSLParseError) as error:
        parse_surface_script("\n".join(lines))
    assert error.value.line == 3
    assert error.value.column == lines[2].index("@") + 1


def test_quoted_parentheses_and_comment_markers_do_not_change_group_depth():
    source = PREFIX + 'filter classification@fink.best.class = "AGN (#1)"'
    surface = parse_surface_script(source)
    assert surface.clauses[0].condition.endswith('"AGN (#1)"')


@pytest.mark.parametrize("source", [
    "count(lightcurve.points) >=\n5",
    "for every {band}:\n(count(lightcurve.points) >= 5)",
    "count(lightcurve.points as p) > 1",
    "count(lightcurve.points) > $number",
    "exists count(lightcurve.points)",
    "count(lightcurve.points) exists",
    "count(lightcurve.points) > min(lightcurve.points.time.mjd)",
    "count(lightcurve.points) > summary.detection_count",
    "count(lightcurve.points) > true",
    "for any {band} in []: (count(lightcurve.points) > 1)",
    "for any {band} in [g, g]: (count(lightcurve.points) > 1)",
    "for any {band}, {output}: (exists classification.assessment.{output}.class)",
    "for any {positive}, {reference} in [SNIa]: (exists classification.contest.{positive}.{reference})",
    "for every {positive}, {reference} in [SNIa]: (exists classification@snn:fink.contest.{positive}.{reference})",
])
def test_unagreed_or_structurally_invalid_syntax_is_rejected(source):
    with pytest.raises(DSLParseError):
        parse_surface_script(PREFIX + "filter " + source)


@pytest.mark.parametrize('header', ['any {reference}, {positive}', 'any {positive}', 'every {positive}'])
def test_contest_binder_errors_show_the_paired_form(header):
    source = PREFIX + 'filter for ' + header + ': (exists classification@snn:fink.contest.{positive}.{reference})'
    result = validate_dsl(source, continue_from=None)
    assert result.parse_error.message == 'contest quantifiers are written `for any|every {positive}, {reference}`'


@pytest.mark.parametrize('body', [
    'classification.contest.{positive}.{reference}.probability > 0.5',
    'classification@snn:fink.contest.{positive}.{reference}.probability > 0.5 and '
    'classification@kilonova:fink.contest.{positive}.taxon = 2232',
])
def test_every_contest_reports_the_single_producer_requirement(body):
    result = validate_dsl(PREFIX + 'filter for every {positive}, {reference}: (' + body + ')', continue_from=None)
    assert result.parse_error is None
    issue, = result.semantic.errors
    assert issue.message == '`for every` over contests needs a single producer, for example `classification@snn:fink.contest…`'


@pytest.mark.parametrize("source", [
    "count(lightcurve.points.time.mjd) > 1",
    "any lightcurve.points.photometry.g.psf < 19",
    "max(summary.time.last_mjd) > 60000",
    "count(lightcurve.points where measurement@ztf:fink.quality.real_bogus > 0.9) > 1",
    "count(lightcurve.points where summary.detection_count > 1) > 1",
    "count(lightcurve.points where photometry.{band}.psf.mag < 19) > 1",
    "for any {band} in [u]: (count(lightcurve.points where photometry.{band}.psf.mag < 19) > 1)",
    "for every {output}: (classification.assessment.{output}.probability > 0.8)",
    "for any {band}: (for every {band}: (any lightcurve.points.photometry.{band}.psf.mag < 19))",
    "for any {band}: (classification.assessment.{output}.probability > 0.8)",
])
def test_ontology_scope_and_domains_reject_invalid_programs(source):
    result = validate_dsl(PREFIX + "filter " + source, continue_from=None)
    assert not result.is_valid


def test_combined_counts_admit_unqualified_and_qualified_paths():
    source = "object ZTF20acpwljl from ztf via alerce\nfetch lightcurve via fink\nfetch lightcurve via lasair\nfilter count(lightcurve.points) >= 5"
    result = validate_dsl(source, continue_from=None)
    assert result.is_runnable, result.lowering_error
    qualified = source.replace("count(lightcurve.points)", "count(lightcurve@ztf:fink.points)")
    result = validate_dsl(qualified, continue_from=None)
    assert result.is_valid
    assert result.is_runnable, result.lowering_error


def test_distinct_nested_parameters_are_allowed_without_shadowing():
    source = ("for any {band}: (for any {output}: ("
              "any lightcurve.points.photometry.{band}.psf.mag < 19 and "
              "classification.assessment.{output}.probability >= 0.8))")
    assert validate_dsl(PREFIX + "fetch lightcurve\nfetch classification\nfilter " + source, continue_from=None).is_valid


def test_lsst_explicit_filter_members_use_lsst_domain():
    source = "objects from lsst via alerce\nfetch lightcurve\nfilter for any {band} in [u, y]: (any lightcurve.points.photometry.{band}.psf.mag < 19)"
    result = validate_dsl(source, continue_from=None)
    assert result.is_valid
    assert not result.is_runnable


@pytest.mark.parametrize("clause", [
    "filter count(measurement@ztf:alerce where photometry.y.psf.mag < 30) >= 1",
    "filter any lightcurve.points.photometry.y.psf.mag < 30",
    "filter exists measurement@ztf:alerce.forced_photometry.y.psf.flux",
    "fetch summary.photometry.y.psf.mag.mean via alerce",
    "order by summary.photometry.y.psf.mag.mean",
])
def test_fixed_band_rejection_lists_ztf_domain(clause):
    source = "object ZTF23aaklqou from ztf via alerce\nfetch lightcurve via alerce\n" + clause
    result = validate_dsl(source, continue_from=None)
    assert not result.is_valid
    assert result.plan is None
    (issue,) = result.semantic.errors
    assert "band 'y' is outside the declared domain for ztf" in issue.message
    assert "declared bands: g, r, i" in issue.message


def test_fixed_band_on_mixed_surveys_respects_the_producer_qualifier():
    source = ("objects from ztf, lsst via alerce\ninside (120, -6, 5arcsec)\n"
              "fetch measurement via alerce\nfilter exists measurement.photometry.y.psf.mag")
    assert validate_dsl(source, continue_from=None).is_runnable
    qualified = source.replace("measurement.", "measurement@ztf:alerce.")
    result = validate_dsl(qualified, continue_from=None)
    assert not result.is_valid
    assert "declared bands: g, r, i" in result.semantic.errors[0].message


def test_fixed_catalogue_band_uses_the_producers_case_sensitive_domain():
    source = ("object ZTF23aaklqou from ztf via alerce\nfetch crossmatch from gaia_dr2 via alerce\n"
              "filter count(crossmatch@gaia_dr2:alerce where photometry.G.mag < 20) >= 1")
    result = validate_dsl(source, continue_from=None)
    assert result.is_runnable, result.lowering_error
    rejected = validate_dsl(source.replace("photometry.G.", "photometry.g."), continue_from=None)
    assert not rejected.is_valid
    assert "declared bands: G, BP, RP" in rejected.semantic.errors[0].message


def test_comments_between_function_tokens_inside_an_open_body():
    source = PREFIX + """fetch lightcurve\nfilter for any {band}: (
        count # comment before the argument parenthesis
        (lightcurve.points where photometry.{band}.psf.mag < 19) >= 1
    )"""
    result = validate_dsl(source, continue_from=None)
    assert result.is_valid
    assert not result.is_runnable


@pytest.mark.parametrize("condition,reason", [
    ("classification.contest.{positive}.taxon = 2222", "both {positive} and {reference}"),
    ("classification.contest.SNIa.{reference}.probability > 0.8", "both {positive} and {reference}"),
    ("classification@snn:fink.contest.{positive}.taxon = 2222 and "
     "classification@kilonova:fink.contest.{positive}.{reference}.probability > 0.8", "one classification"),
    ("for any {positive}, {reference}: (exists classification.contest.{positive}.{reference})", "shadows"),
])
def test_contest_pairs_require_a_joint_scope(paths, condition, reason):
    source = f"for any {{positive}}, {{reference}}: ({condition})"
    with pytest.raises(ValueError, match=reason):
        lower_expression_predicate(source, paths.record_types, semantic_paths=paths)


@pytest.mark.parametrize('condition', [
    'every lightcurve@ztf:alerce.points.time.mjd > 60000',
    'every lightcurve@ztf:alerce.points.photometry.g.psf.mag < 19',
    'count(lightcurve@ztf:alerce.points) >= 2',
    'not (any lightcurve@ztf:alerce.points.time.mjd <= 60000)',
    'for any {band} in [g, r]: (any lightcurve@ztf:alerce.points.photometry.{band}.psf.mag < 19)',
])
@pytest.mark.parametrize('placement', ['where', 'filter', 'scoped', 'continuation'])
def test_post_beta_nested_aggregates_are_rejected_at_dsl_admission(condition, placement):
    from alertissimo.dsl import (
        SurfaceLoweringError, compile_surface, compile_surface_fragment, parse_surface_fragment,
    )
    base = 'objects ZTF18abbuksn from ztf via alerce\nfetch lightcurve via alerce\n'
    expression = f'count(lightcurve@ztf:alerce.points where {condition}) >= 1'
    message = ('nested aggregates are not part of the beta DSL' if 'count(' in condition
               else 'value quantifiers require an absolute collection outside an element scope')
    if placement == 'continuation':
        previous = compile_surface(parse_surface_script(base)).workflow
        fragment = parse_surface_fragment('filter ' + expression)
        with pytest.raises(SurfaceLoweringError, match=message):
            compile_surface_fragment(fragment, previous)
        return
    source = (base.split('fetch lightcurve')[0] + 'fetch lightcurve via alerce where ' + expression
              if placement == 'scoped' else base + placement + ' ' + expression)
    result = validate_dsl(source, continue_from=None)
    assert result.parse_error is None  # Keep the expression representation, not beta admission.
    assert not result.is_valid and not result.is_runnable
    assert message in str(result.semantic.errors)
    with pytest.raises(SurfaceLoweringError, match=message):
        compile_surface(parse_surface_script(source))


def test_post_beta_nested_aggregate_rule_keeps_sibling_aggregates_and_quantifiers_runnable():
    base = 'objects ZTF18abbuksn from ztf via alerce\nfetch lightcurve via alerce\n'
    text = ('filter for every {band} in [g, r]: ('
            'count(lightcurve@ztf:alerce.points where photometry.{band}.upper_limit = false) >= 1 '
            'and any lightcurve@ztf:alerce.points.photometry.{band}.psf.mag < 19)')
    result = validate_dsl(base + text, continue_from=None)
    assert result.is_runnable, result.lowering_error or result.semantic.errors


@pytest.mark.parametrize('version', [2, 12, 13])
def test_nested_representation_remains_loadable_without_adding_a_model_admission_rule(version):
    from alertissimo.orchestration.ir import WorkflowIR
    reference = {'kind': 'reference', 'semantic_type': 'lightcurve', 'producer': 'ztf', 'channel': 'alerce',
                 'field_path': 'points'}
    nested = {'kind': 'comparison', 'operator': '>=',
        'left': {'kind': 'aggregate', 'function': 'count', 'reference': reference,
                 'condition': {'kind': 'comparison', 'operator': '>',
                     'left': {'kind': 'aggregate', 'function': 'min',
                              'reference': {**reference, 'field_path': 'points.time.mjd'}},
                     'right': {'kind': 'literal', 'value': 60000}}},
        'right': {'kind': 'literal', 'value': 1}}
    raw = {'dsl_version': version, 'steps': [{'op': 'filter', 'predicate': nested}]}
    workflow = WorkflowIR.model_validate(raw)
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow
    assert workflow.dsl_version == 48


@pytest.mark.parametrize("clause", [
    "filter lightcurve@*:fink.points.photometry.g.psf.mag < 30",
    "where lightcurve@*:fink.points.photometry.g.psf.mag < 30",
    "fetch lightcurve via fink where points.photometry.g.psf.mag < 30",
])
def test_implicit_quantification_schedules_lightcurve_material(clause):
    source = "object ZTF23aaklqou from ztf via fink\n"
    if not clause.startswith("with"):
        source += "fetch lightcurve via fink\n"
    result = validate_dsl(source + clause, continue_from=None)
    assert result.is_runnable, result.lowering_error
    condition = result.compilation.workflow.steps[-1].condition
    assert condition.left.combine and condition.left.reference.channel == "fink"
    assert condition.left.condition.left.field_path == "photometry.g.psf.mag"


def test_channel_only_qualification_with_two_crossmatch_brokers_and_order():
    source = ("object ZTF23aaklqou from ztf via fink, lasair\n"
              "fetch crossmatch via fink, lasair\n"
              "filter crossmatch@*:fink.separation.total < 4.5arcsec\n"
              "order by summary@*:fink.position.ra")
    outcome = validate_dsl(source, continue_from=None)
    assert outcome.is_runnable, outcome.lowering_error
    assert outcome.compilation.workflow.steps[-1].condition.left.qualified_record_type == "crossmatch@*:fink"
    assert outcome.compilation.view.order_by[0].reference.qualified_record_type == "summary@*:fink"


@pytest.mark.parametrize("extremum", ["min", "max"])
def test_removed_extrema_suggest_value_quantifiers(extremum):
    result = validate_dsl(PREFIX + f"filter {extremum}(lightcurve.points.time.mjd) < 2", continue_from=None)
    assert "min/max are retired" in str(result.parse_error)
    assert "any x < c" in str(result.parse_error)
    assert "every x > c" in str(result.parse_error)


def test_legacy_filter_spelling_and_extremum_load_without_rewriting():
    data = {"dsl_version": 43, "steps": [{"op": "filter", "predicate": {
        "kind": "quantifier", "quantifier": "any", "parameter": "filter", "values": ["g", "r"],
        "operand": {
            "kind": "comparison", "operator": "<",
            "left": {"kind": "aggregate", "function": "min", "reference": {
                "kind": "reference", "semantic_type": "lightcurve", "producer": "ztf", "channel": "fink",
                "field_path": "points.photometry.{filter}.psf.mag"}},
            "right": {"kind": "literal", "value": 19},
        },
    }}]}
    saved = WorkflowIR.model_validate(data)
    predicate = saved.model_dump(mode="json")["steps"][0]["where"]
    assert predicate["parameter"] == "filter"
    assert predicate["operand"]["left"]["reference"]["field_path"] == "points.photometry.{filter}.psf.mag"
    assert "combine" not in predicate["operand"]["left"]
    assert WorkflowIR.model_validate_json(saved.model_dump_json()) == saved


@pytest.mark.parametrize("prefix", ["", "any "])
def test_search_conditions_complete_material_before_later_retrieval_and_latest(prefix):
    source = ("objects from ztf via alerce\n"
              f"where {prefix}lightcurve@ztf:alerce.points.photometry.g.psf.mag < 20\n"
              "fetch lightcurve via alerce\nlatest 2")
    result = validate_dsl(source, continue_from=None)
    assert result.is_runnable, result.lowering_error
    evidence = result.compilation.workflow.steps[1]
    assert evidence.op == "get_lightcurve" and evidence.evidence_for == 1
    assert result.compilation.workflow.steps[-1].op == "latest"
