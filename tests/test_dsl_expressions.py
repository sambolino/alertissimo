import pytest

from alertissimo.dsl import (
    BooleanExpression,
    ComparisonExpression,
    DSLParseError,
    ExistsExpression,
    ExpressionParseError,
    LiteralExpression,
    NotExpression,
    ReferenceExpression,
    expression_grammar_text,
    extract_semantic_record_references,
    iter_references,
    parse_expression,
    parse_surface_fragment,
    parse_surface_script,
    resolve_expression_references,
)


_RECORD_TYPES = frozenset(
    {"summary", "classification", "crossmatch", "lightcurve"}
)


def test_expression_grammar_is_hand_authored_and_predicate_focused():
    grammar = expression_grammar_text()

    assert "comparison: operand COMP_OP operand" in grammar
    assert "exists_expr" in grammar
    assert "AND.3" in grammar and "OR.3" in grammar and "NOT.3" in grammar
    assert "AUTO-GENERATED" not in grammar
    assert "WorkflowIR" not in grammar


def test_comparison_builds_typed_reference_and_literal_nodes():
    expression = parse_expression('best.class = "SN"')

    assert isinstance(expression, ComparisonExpression)
    assert expression.operator == "="
    assert isinstance(expression.left, ReferenceExpression)
    assert expression.left.root == "best"
    assert expression.left.path == ("class",)
    assert isinstance(expression.right, LiteralExpression)
    assert expression.right.value == "SN"


def test_boolean_precedence_and_parentheses_are_structural():
    expression = parse_expression(
        'summary.time.last_mjd > 60000 or '
        '(classification@lc_classifier.best.class = "SN" and not crossmatch exists)'
    )

    assert isinstance(expression, BooleanExpression)
    assert expression.operator == "or"
    assert len(expression.operands) == 2

    conjunction = expression.operands[1]
    assert isinstance(conjunction, BooleanExpression)
    assert conjunction.operator == "and"
    assert isinstance(conjunction.operands[1], NotExpression)
    assert isinstance(conjunction.operands[1].operand, ExistsExpression)


def test_exists_is_accepted_in_prefix_and_postfix_forms():
    prefix = parse_expression("exists crossmatch")
    postfix = parse_expression("crossmatch exists")

    assert isinstance(prefix, ExistsExpression)
    assert isinstance(postfix, ExistsExpression)
    assert prefix.operand.root == "crossmatch"
    assert postfix.operand.root == "crossmatch"


def test_literals_support_numbers_booleans_and_single_quoted_strings():
    expression = parse_expression(
        "probability >= -1.2e-3 and active = true and class_name = 'SN Ia'"
    )

    assert isinstance(expression, BooleanExpression)
    values = [
        node.right.value
        for node in expression.operands
        if isinstance(node, ComparisonExpression)
        and isinstance(node.right, LiteralExpression)
    ]
    assert values == [-0.0012, True, "SN Ia"]


def test_scoped_reference_resolution_inherits_product_producer_and_channel():
    expression = parse_expression(
        'best.class = "SN" and best.probability >= 0.8'
    )

    resolved = resolve_expression_references(
        expression,
        _RECORD_TYPES,
        scoped_noun="classification",
        scoped_producer="lc_classifier",
        scoped_channel="alerce",
    )

    refs = tuple(iter_references(resolved))
    assert [ref.field_path for ref in refs] == [
        "best.class",
        "best.probability",
    ]
    assert all(ref.record_type == "classification" for ref in refs)
    assert all(ref.producer == "lc_classifier" for ref in refs)
    assert all(ref.channel == "alerce" for ref in refs)
    assert all(ref.resolution == "scoped" for ref in refs)


def test_explicit_semantic_reference_resolves_absolutely():
    expression = parse_expression(
        'classification@lc_classifier.best.class = "SN"'
    )

    resolved = resolve_expression_references(expression, _RECORD_TYPES)
    reference = tuple(iter_references(resolved))[0]

    assert reference.record_type == "classification"
    assert reference.producer == "lc_classifier"
    assert reference.channel is None
    assert reference.field_path == "best.class"
    assert reference.resolution == "absolute"


@pytest.mark.parametrize("clause", ["where", "filter"])
@pytest.mark.parametrize("condition, producer, channel, field", [
    ("crossmatch@2mass_psc.separation.angular < 1", "2mass_psc", None, "separation.angular"),
    ("crossmatch@3hsp:fink.identity.object_id exists", "3hsp", "fink", "identity.object_id"),
    ("crossmatch@4lac:fink.identity.object_id exists", "4lac", "fink", "identity.object_id"),
    ("measurement@ztf:fink.photometry.g.psf.mag < 19", "ztf", "fink", "photometry.g.psf.mag"),
])
def test_native_qualifiers_parse_and_resolve_in_both_predicate_slots(
    clause, condition, producer, channel, field,
):
    surface = parse_surface_script("objects from ztf via fink\n" + clause + " " + condition)
    expression = parse_expression(surface.clauses[0].condition)
    resolved = resolve_expression_references(expression, _RECORD_TYPES | {"measurement"})
    reference, = iter_references(resolved)
    assert (reference.producer, reference.channel, reference.field_path) == (producer, channel, field)
    assert reference.resolution == "absolute"


@pytest.mark.parametrize("reference", [
    "crossmatch@123.identity.object_id",
    "crossmatch@123:fink.identity.object_id",
    "crossmatch@123_4:fink.identity.object_id",
    "crossmatch@123-4:fink.identity.object_id",
    "crossmatch@_3hsp:fink.identity.object_id",
    "crossmatch@3hsp:3fink.identity.object_id",
    "3crossmatch@3hsp:fink.identity.object_id",
])
def test_digit_leading_producer_rule_does_not_admit_numeric_names_or_channels(reference):
    with pytest.raises(ExpressionParseError):
        parse_expression(reference + " exists")


def test_digit_leading_producer_keeps_numeric_literals_distinct():
    expression = parse_expression(
        "crossmatch@3hsp:fink.separation.angular < 123 and "
        "crossmatch@2mass_psc.separation.angular >= -1.2e-3"
    )
    assert [node.right.value for node in expression.operands] == [123, -0.0012]
    assert all(isinstance(node.right, LiteralExpression) for node in expression.operands)

    exponent = parse_expression("crossmatch@1e3:fink.separation.angular < 1e3")
    assert exponent.left.producer == "1e3"
    assert isinstance(exponent.right, LiteralExpression)
    assert exponent.right.value == 1000


def test_native_producer_names_in_scoped_requirements_and_fragments():
    fragment = parse_surface_fragment(
        "fetch crossmatch from 3hsp via fink where identity.object_id exists\n"
        "filter crossmatch@3hsp:fink.identity.object_id exists\n"
    )
    assert fragment.clauses[0].source == "3hsp"
    assert fragment.clauses[0].predicates == ("identity.object_id exists",)
    reference, = iter_references(parse_expression(fragment.clauses[1].condition))
    assert (reference.producer, reference.channel) == ("3hsp", "fink")


@pytest.mark.parametrize("clause", ["where", "filter"])
def test_native_qualifier_preserves_original_multiline_error_position(clause):
    lines = [
        "objects from ztf via fink",
        f"    {clause} (crossmatch@2mass_psc.separation.angular < 1 and",
        "        crossmatch@3hsp:fink.identity.object_id exists and @)",
    ]
    with pytest.raises(DSLParseError) as error:
        parse_surface_script("\n".join(lines))
    assert error.value.line == 3
    assert error.value.column == lines[2].rindex("@") + 1


def test_record_root_without_qualifier_resolves_absolutely():
    expression = parse_expression("summary.time.last_mjd > 60000")

    resolved = resolve_expression_references(expression, _RECORD_TYPES)
    reference = tuple(iter_references(resolved))[0]

    assert reference.record_type == "summary"
    assert reference.field_path == "time.last_mjd"


def test_bare_record_noun_comparison_does_not_imply_best_or_scalar_semantics():
    expression = parse_expression('classification = "SN"')

    resolved = resolve_expression_references(expression, _RECORD_TYPES)
    reference = tuple(iter_references(resolved))[0]

    assert reference.record_type is None
    assert reference.resolution == "unresolved"


def test_bare_nonontology_alias_remains_unresolved_for_later_semantic_aliasing():
    expression = parse_expression("decline_rate > 0.3")

    resolved = resolve_expression_references(expression, _RECORD_TYPES)
    reference = tuple(iter_references(resolved))[0]

    assert reference.record_type is None
    assert reference.resolution == "unresolved"


def test_semantic_dependency_extraction_is_ast_based_and_deduplicated():
    refs = extract_semantic_record_references(
        'classification@lc_classifier.best.class = "SN" and '
        "classification@lc_classifier.best.probability >= 0.8",
        _RECORD_TYPES,
    )

    assert len(refs) == 1
    assert refs[0].noun == "classification"
    assert refs[0].producer == "lc_classifier"


def test_invalid_expression_syntax_is_rejected_by_expression_parser():
    with pytest.raises(ExpressionParseError):
        parse_expression("summary.time.last_mjd >>> 60000")


def test_surface_where_uses_expression_grammar_as_actual_syntax_gate():
    with pytest.raises(DSLParseError, match="invalid expression syntax"):
        parse_surface_script(
            "objects from lsst\n"
            "where summary.time.last_mjd >>> 60000\n"
        )


def test_scoped_with_predicate_uses_expression_grammar_as_actual_syntax_gate():
    with pytest.raises(DSLParseError, match="invalid expression syntax"):
        parse_surface_script(
            "objects from lsst via alerce\n"
            "fetch classification from lc_classifier where best.probability >>> 0.8\n"
        )


@pytest.mark.parametrize('text,path', [
    ('Crossmatch@gaia_dr3:antares.PHOTOMETRY.G.MAG', 'photometry.G.mag'),
    ('crossmatch@allwise:antares.Photometry.W1.Psf.Mag', 'photometry.W1.psf.mag'),
    ('classification@lc_classifier:alerce.Assessment.SNIa.Probability', 'assessment.SNIa.probability'),
    ('crossmatch@test:broker.Distance.Estimate.MyMethod.Lower', 'distance.estimate.MyMethod.lower'),
    ('survey@test:broker.Selection.MySelection.Operator', 'selection.MySelection.operator'),
])
def test_fixed_keys_canonicalize_and_all_parameter_values_keep_their_spelling(text, path):
    resolved = resolve_expression_references(text + ' exists', _RECORD_TYPES | {'survey'})
    reference, = iter_references(resolved)
    assert reference.field_path == path


@pytest.mark.parametrize('source,canonical', [
    ('classification@MyProducer:MyChannel.Assessment.SNIa.Probability',
     'classification@myproducer:mychannel.assessment.SNIa.probability'),
    ('crossmatch@GAIA_DR3:ANTARES.Photometry.G.Mag',
     'crossmatch@gaia_dr3:antares.photometry.G.mag'),
    ('crossmatch@AllWISE:Antares.Photometry.W1.Psf.Mag',
     'crossmatch@allwise:antares.photometry.W1.psf.mag'),
])
def test_qualifier_slugs_canonicalize_without_folding_parameter_values(source, canonical):
    parsed = parse_expression(source + ' > 0')
    qualifiers = canonical.split('@', 1)[1].split('.', 1)[0]
    assert (parsed.left.producer, parsed.left.channel) == tuple(qualifiers.split(':'))
    assert parsed.left.path == tuple(source.split('.')[1:])
    resolved = resolve_expression_references(parsed, _RECORD_TYPES)
    assert resolved.left.semantic_record_type + '.' + resolved.left.field_path == canonical


def test_scoped_and_element_references_use_their_own_ontology_context():
    from alertissimo.dsl.predicate_lowering import lower_expression_predicate
    resolved = resolve_expression_references('Assessment.SNIa.Probability > 0', _RECORD_TYPES,
        scoped_noun='classification', scoped_producer='lc_classifier', scoped_channel='alerce')
    assert resolved.left.field_path == 'assessment.SNIa.probability'
    assert resolve_expression_references(resolved, _RECORD_TYPES, scoped_noun='classification') == resolved
    condition = lower_expression_predicate(
        'count(lightcurve.Points where Photometry.G.Psf.Mag < 30) >= 1', _RECORD_TYPES)
    assert condition.left.condition.left.field_path == 'photometry.G.psf.mag'
    assert condition.left.reference.field_path == 'points'
    feature = lower_expression_predicate('count(lightcurve.Feature_Vector_Points where G > 0) >= 1', _RECORD_TYPES)
    assert feature.left.condition.left.field_path == 'G'


@pytest.mark.parametrize('qualifiers', ['lc_classifier:alerce', 'LC_CLASSIFIER:ALERCE', 'Lc_Classifier:ALeRCE'])
def test_literal_case_sensitive_alerce_output_matches_captured_probability(qualifiers):
    import json
    from pathlib import Path
    from alertissimo.api import execute_dsl
    from test_dsl_required_components import Executor
    executor = Executor()
    payload = json.loads(Path('tests/fixtures/alerce/ztf/query_probabilities.json').read_text())
    executor.payloads['query_probabilities'] = payload
    executor.payloads['query_objects'] = json.loads(Path('tests/fixtures/alerce/ztf/query_objects.json').read_text())
    value = next(row['probability'] for row in payload
                 if row['classifier_name'] == 'lc_classifier' and row['class_name'] == 'SNIa')
    source = (executor.lookup + 'fetch classification from lc_classifier via alerce\n'
              f'filter classification@{qualifiers}.Assessment.SNIa.Probability = {value}')
    result = execute_dsl(source, executor=executor, continue_from=None)
    portfolio, = result.portfolios
    assert any(record.get('assessment.SNIa.probability') == value
               for record in portfolio.records_of_type('classification@lc_classifier:alerce'))
    assert result.workflow.steps[-1].condition.left.field_path == 'assessment.SNIa.probability'
    assert result.workflow.steps[-1].condition.left.qualified_record_type == 'classification@lc_classifier:alerce'
    assert result.workflow.dsl_version == 50
    from alertissimo.api import validate_dsl
    lower = f'filter classification@lc_classifier:alerce.assessment.snia.probability = {value}'
    validation = validate_dsl(lower, continue_from=result)
    assert validation.is_runnable
    assert any("did you mean 'SNIa'?" in warning.message for warning in validation.semantic.warnings)
    calls = list(executor.calls)
    assert not execute_dsl(lower, executor=executor, continue_from=result).portfolios
    assert executor.calls == calls  # A hint never aliases or retrieves another output.


@pytest.mark.parametrize(("path", "literal", "expected"), [
    ("crossmatch.separation.total", "2deg", 7200),
    ("crossmatch.separation.total", "2arcmin", 120),
    ("crossmatch.separation.total", "2arcsec", 2),
    ("crossmatch.separation.total", "2mas", 0.002),
    ("measurement.time.exposure", "2s", 2),
    ("measurement.time.exposure", "2min", 120),
    ("measurement.time.exposure", "2h", 7200),
    ("measurement.time.delta", "2d", 2),
    ("measurement.photometry.g.psf.flux", "2nJy", 2),
    ("measurement.photometry.g.psf.flux", "2uJy", 2000),
    ("measurement.photometry.g.psf.flux", "-2e-3mJy", -2000),
    ("measurement.photometry.g.psf.flux", "2Jy", 2e9),
    ("measurement.photometry.g.psf.mag", "19mag", 19),
    ("crossmatch.separation.projected", "2pc", 0.002),
    ("crossmatch.separation.projected", "2kpc", 2),
    ("crossmatch.separation.projected", "2Mpc", 2000),
    ("crossmatch.kinematics.radial_velocity", "-2km/s", -2),
    ("spectrum.wavelength_min", "2Angstrom", 2),
    ("spectrum.wavelength_min", "2nm", 20),
    ("spectrum.wavelength_min", "2um", 20000),
    ("measurement.xray.energy_min", "2eV", 0.002),
    ("measurement.xray.energy_min", "2keV", 2),
    ("measurement.radio.frequency", "2Hz", 2),
    ("measurement.radio.frequency", "2MHz", 2e6),
    ("measurement.radio.frequency", "2GHz", 2e9),
    ("crossmatch.astrometric_solution.proper_motion.ra", "2mas/yr", 2),
])
def test_comparison_units_use_the_ontology_conversion(path, literal, expected):
    from alertissimo.data_layer.semantic_model import SemanticPathModel
    from alertissimo.dsl.predicate_lowering import lower_expression_predicate

    ontology = SemanticPathModel.from_ontology()
    predicate = lower_expression_predicate(f"{path} >= {literal}", ontology.record_types, semantic_paths=ontology)

    assert predicate.operator == ">="
    assert predicate.right.value == pytest.approx(expected)
    assert predicate.right.authored_literal == literal


@pytest.mark.parametrize(("expression", "reason"), [
    ("summary.detection_count > 2d", "no declared unit"),
    ("summary.position.ra > 2s", "not convertible"),
    ("summary.position.ra > 2rad", "unsupported comparison unit"),
    ("summary.position.ra > 2DEG", "unsupported comparison unit"),
    ("summary.time.last_mjd > 2d", "is an epoch (MJD)"),
    ("summary.position.ra > 1e309deg", "must be finite"),
    ("crossmatch.separation.total > 1e308deg", "not finite after conversion"),
    ("any lightcurve.points.photometry.g.psf.mag < 2nJy", "catalogue magnitude"),
    ("count(lightcurve.points) > 2s", "count has no declared unit"),
    ("2s > 1", "requires a comparison with an ontology field"),
    ("2s > 1s", "requires a comparison with an ontology field"),
    ("summary@ztf:alerce.time.first_mjd > 2d", "is an epoch (MJD) and takes a plain MJD number"),
])
def test_invalid_unit_comparison_has_a_specific_diagnostic(expression, reason):
    from alertissimo.api import validate_dsl

    result = validate_dsl("object ZTF23aaklqou from ztf via alerce\nfilter " + expression, continue_from=None)

    assert not result.is_runnable
    assert any(issue.code == "invalid_unit_literal" and reason in issue.message for issue in result.semantic.errors)


@pytest.mark.parametrize("expression", [
    "summary.position.ra > 1",
    "summary.position.ra > 1e3and(summary.position.dec < 20)",
    "summary.position.ra > 1or(summary.position.dec < 20)",
    "summary.position.ra > 1andnot(summary.position.dec < 20)",
])
def test_plain_scientific_literals_keep_their_original_shape(expression):
    from alertissimo.dsl.predicate_lowering import lower_expression_predicate

    assert "authored_literal" not in lower_expression_predicate(expression, _RECORD_TYPES).model_dump_json()


def test_ab_magnitude_threshold_inside_count_keeps_the_flux_operator():
    from alertissimo.dsl.predicate_lowering import lower_expression_predicate

    predicate = lower_expression_predicate(
        "count(lightcurve.points where photometry.g.psf.flux > 19mag) >= 1", _RECORD_TYPES, origins=("ztf",)
    )
    condition = predicate.left.condition
    assert condition.operator == ">"
    assert condition.right.value == pytest.approx(1e9 * 10 ** ((8.9 - 19) / 2.5))
    assert condition.right.authored_literal == "19mag"
    assert predicate.right.value == 1


@pytest.mark.parametrize(("comparison", "side", "expected"), [
    ("any lightcurve@ztf:alerce.points.photometry.g.psf.mag < +1.9e1mag", "right", 19),
    ("every lightcurve@ztf:alerce.points.photometry.g.psf.mag < +1.9e1mag", "right", 19),
])
def test_unit_extrema_validate_and_serialize_the_authored_threshold(comparison, side, expected):
    from alertissimo.api import validate_dsl
    from alertissimo.orchestration.ir import WorkflowIR

    source = ("object ZTF23aaklqou from ztf via alerce\nfetch lightcurve via alerce\nfilter " + comparison)
    result = validate_dsl(source, continue_from=None)

    assert result.is_runnable, result.lowering_error
    workflow = result.compilation.workflow
    assert workflow.dsl_version == 50
    restored = WorkflowIR.model_validate_json(workflow.model_dump_json())
    condition = restored.steps[-1].condition.left.condition
    comparison = condition.operand if condition.kind == "not" else condition
    literal = getattr(comparison, side)
    assert literal.value == expected
    assert literal.authored_literal == "+1.9e1mag"


def test_confirm_uses_its_own_authored_unit():
    from alertissimo.api import validate_dsl

    source = (
        "object ZTF23aaklqou from ztf via alerce\n"
        "fetch summary via alerce where position.ra > 60arcmin\n"
        "fetch summary via alerce where position.ra > 1deg\n"
        "confirm by 1 via alerce where summary@ztf:alerce.position.ra > 60arcmin"
    )
    result = validate_dsl(source, continue_from=None)

    assert result.is_runnable, result.lowering_error
    predicate = result.compilation.workflow.steps[-1].condition
    assert predicate.left.channel == "alerce"
    assert predicate.right.value == pytest.approx(1)
    assert predicate.right.authored_literal == "60arcmin"


@pytest.mark.parametrize(("condition", "expected"), [
    ("summary.position.ra - 1deg + 30arcmin * 2 = 2deg", True),
    ("(summary.position.ra - 1deg + 30arcmin) * 2 = 3deg", True),
    ("summary.position.ra / 2 / 2 = 30arcmin", True),
    ("summary.position.ra − summary.position.dec < 1deg + 30arcmin", True),
    ("summary.position.ra / 1arcmin > 119", True),
    ("summary.position.ra / 1arcmin = 2", False),
    ("summary.photometry.g.psf.mag.mean - summary.photometry.r.psf.mag.mean > 0.5mag", True),
    ("summary.position.ra - summary.position.dec > 2deg", False),
    ("summary.position.ra / (1 - 1) > 2deg", None),
    ("not summary.position.ra / (1 - 1) > 2deg", None),
    ("summary.position.ra * 1e308 > 2deg", None),
    ("summary.time.last_mjd - summary.time.first_mjd <= 48h", True),
    ("summary.time.last_mjd - 24h > summary.time.first_mjd", True),
])
def test_arithmetic_evaluates_in_ontology_units(condition, expected):
    from dataclasses import replace
    from test_orchestration_predicate_evidence import predicate, portfolio
    from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth

    candidate = portfolio(("summary@ztf:alerce", {
        "position.ra": 2, "position.dec": 0.75,
        "time.first_mjd": 60000, "time.last_mjd": 60001.75,
        "photometry.g.psf.mag.mean": 18.0, "photometry.r.psf.mag.mean": 17.3,
    }))
    candidate = replace(candidate, records=candidate.records[1:])
    assert evaluate_portfolio_predicate_truth(candidate, predicate(condition)) is expected


@pytest.mark.parametrize("fields", [
    {"position.ra": 2},
    {"position.ra": 2, "position.dec": None},
    {"position.ra": 2, "position.dec": "1"},
    {"position.ra": 2, "position.dec": float("nan")},
])
def test_missing_or_nonnumeric_arithmetic_operand_stays_unknown_under_not(fields):
    from test_orchestration_predicate_evidence import predicate, portfolio
    from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth

    expression = predicate("not summary.position.ra - summary.position.dec > 0.5deg")
    assert evaluate_portfolio_predicate_truth(portfolio(("summary@ztf:alerce", fields)), expression) is None


@pytest.mark.parametrize(("condition", "message"), [
    ("summary.position.ra - 3d > 1deg", "cannot combine arithmetic operands"),
    ("summary.position.ra - 3deg > 1mag", "cannot combine arithmetic operands"),
    ("summary.time.last_mjd + summary.time.first_mjd > 2d", "MJD epochs"),
    ("summary.position.ra + 1e309deg > 1deg", "must be finite"),
    ("summary.position.ra / 0 > 1deg", "division by zero"),
    ("summary.position.ra / 0deg > 1", "division by zero"),
    ("summary.position.ra + 2rad > 1deg", "unsupported comparison unit"),
    ('summary.position.ra + "1" > 1deg', "requires finite numeric operands"),
    ("summary.position.ra + true > 1deg", "requires finite numeric operands"),
    ("summary.position + 1 > 2", "requires a scalar field"),
    ("summary.position.missing_field + 1 > 2", "condition path is not valid in the ontology"),
    ("count(lightcurve.points) + 1 > 2", "takes field references and numeric literals"),
])
def test_invalid_arithmetic_is_refused_in_validation(condition, message):
    from alertissimo.api import validate_dsl

    result = validate_dsl("object ZTF23aaklqou from ztf via alerce\nfilter " + condition, continue_from=None)
    assert not result.is_runnable
    assert any(message in issue.message for issue in result.semantic.errors)


def test_arithmetic_keeps_its_tree_and_authored_units_in_the_receipt():
    from alertissimo.api import validate_dsl
    from alertissimo.orchestration.ir import WorkflowIR
    from alertissimo.orchestration.ir.predicates import Expression, iter_semantic_references

    result = validate_dsl(
        "object ZTF23aaklqou from ztf via alerce\n"
        "filter (summary.position.ra + 30arcmin) / 2 > 75deg",
        continue_from=None,
    )
    assert result.is_runnable, result.semantic
    workflow = result.compilation.workflow
    where = workflow.steps[-1].where
    assert isinstance(where.left, Expression)
    assert where.left.operator == "divide"
    added = where.left.operands[0]
    assert added.operator == "plus"
    assert added.operands[1].value == pytest.approx(0.5)
    assert added.operands[1].authored_literal == "30arcmin"
    assert tuple(ref.field_path for ref in iter_semantic_references(where)) == ("position.ra",)
    assert WorkflowIR.model_validate_json(workflow.model_dump_json()) == workflow


@pytest.mark.parametrize("condition", [
    "lightcurve.points.photometry.g.psf.mag + 0.5mag < 19mag",
    "any lightcurve.points.photometry.g.psf.mag + 0.5mag < 19mag",
    "count(lightcurve.points where photometry.g.psf.mag + 0.5mag < 19mag) >= 1",
])
def test_arithmetic_uses_the_same_lightcurve_point_as_its_collection(condition):
    from test_orchestration_predicate_evidence import predicate, portfolio
    from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth

    expression = predicate(condition)
    point = {"photometry.g.psf.mag": 17.5, "photometry.g.upper_limit": False, "time.mjd": 60000}
    limit = {"photometry.g.limit.mag": 17, "photometry.g.upper_limit": True, "time.mjd": 60001}
    lightcurve = "lightcurve@photometry_v1:alertissimo"
    assert evaluate_portfolio_predicate_truth(portfolio((lightcurve, {"points": [point, limit]})), expression) is True
    proof = {("candidate:1", "points"): (True, frozenset({"g"}))}
    result = evaluate_portfolio_predicate_truth(
        portfolio((lightcurve, {"points": [limit]})), expression, collection_evidence=proof,
    )
    assert result is (False if condition.startswith("count") else None)


def test_epoch_arithmetic_aligns_rubin_tai_and_ztf_utc():
    from test_orchestration_predicate_evidence import predicate, portfolio
    from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth

    candidate = portfolio(
        ("measurement@ztf:alerce", {"time.mjd": 60676.0}),
        ("measurement@lsst:alerce", {"time.mjd": 60676.0 + 37 / 86400}),
    )
    expression = predicate("measurement@lsst:alerce.time.mjd - measurement@ztf:alerce.time.mjd < 1s")
    assert evaluate_portfolio_predicate_truth(candidate, expression) is True
