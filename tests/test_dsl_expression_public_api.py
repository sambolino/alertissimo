import pytest

from alertissimo.api import validate_dsl
from alertissimo.dsl import (
    BooleanExpression,
    ExistsExpression,
    parse_expression,
)


def test_expression_public_api_parses_boolean_existence_predicate():
    expression = parse_expression(
        "classification exists and summary.time.last_mjd > 60000"
    )

    assert isinstance(expression, BooleanExpression)
    assert isinstance(expression.operands[0], ExistsExpression)


@pytest.mark.parametrize("clause,noun_path", [
    ("where summary.photometry.g.mag < 19", "summary.photometry.g.mag"),
    ("filter summary.photometry.g.mag < 19", "summary.photometry.g.mag"),
    ("order by summary.photometry.g.mag", "summary@ztf:alerce.photometry.g.mag"),
    ("with summary via alerce where photometry.g.mag < 19", "summary@*:alerce.photometry.g.mag"),
    ("filter exists summary.photometry.g.mag", "summary.photometry.g.mag"),
    ("with lightcurve via alerce\nfilter count(measurement) > 0 and summary.photometry.g.mag < 19",
     "summary.photometry.g.mag"),
])
def test_scalar_condition_requires_a_mapped_leaf(clause, noun_path):
    result = validate_dsl("object ZTF23aaklqou from ztf via alerce\n" + clause, continue_from=None)

    assert not result.is_runnable
    [issue] = result.semantic.errors
    assert issue.code == "undeliverable_condition_path"
    assert repr(noun_path) in issue.message
    assert issue.message.endswith("(alerce)")


def test_qualified_condition_cannot_borrow_another_brokers_classifier():
    program = ('object ZTF23aaklqou from ztf via alerce\nwith classification via alerce\n'
               'filter classification@lc_classifier:{broker}.best.class = "SN"')

    assert validate_dsl(program.format(broker="alerce"), continue_from=None).is_runnable
    result = validate_dsl(program.format(broker="fink"), continue_from=None)
    [issue] = result.semantic.errors
    assert issue.code == "undeliverable_condition_path"
    assert "classification@lc_classifier:fink.best.class" in issue.message
    assert issue.message.endswith("(fink)")


@pytest.mark.parametrize("setup,condition", [
    ("objects from ztf via alerce\ninside (124.88, -6.02, 5arcsec)\n",
     "summary@alertissimo:alerce.separation.total < 1"),
    ("object ZTF23aaklqou from ztf via alerce\nwith lightcurve via alerce\nwith lightcurve using photometry_v1\n",
     "exists lightcurve@alertissimo:alerce"),
])
def test_local_condition_material_requires_its_derivation(setup, condition):
    query = f"filter {condition}"
    assert validate_dsl(setup + query, continue_from=None).is_runnable

    result = validate_dsl("object ZTF23aaklqou from ztf via alerce\n" + query, continue_from=None)
    [issue] = result.semantic.errors
    assert issue.code == "undeliverable_condition_path"
