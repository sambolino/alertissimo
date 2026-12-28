import pytest

from alertissimo.dsl import (
    DSLParseError,
    SurfaceValidationReport,
    extract_semantic_record_references,
    grammar_text,
    parse_surface_script,
    validate_surface_semantics,
)


class _FakeSemanticPaths:
    record_types = frozenset(
        {"summary", "lightcurve", "crossmatch", "classification", "color_magnitude"}
    )

    def is_valid(self, semantic_path: str) -> bool:
        # Structural field availability is independent of producer/channel.
        head, _, field = semantic_path.partition(".")
        return head.partition("@")[0] + "." + field in {
            "summary.photometry.r.psf.flux.mean",
            "classification.best.class",
            "classification.best.probability",
        }


def test_formal_grammar_is_hand_authored_requirement_centric_and_indentless():
    grammar = grammar_text()

    assert "candidate_statement" in grammar
    assert '"objects"i "from"i' in grammar
    assert "object_lookup_statement" in grammar
    assert "alerts_lookup_statement" in grammar
    assert "requirement: PRODUCT from_clause? requirement_via? using_clause?" in grammar
    assert 'requirement_via: "via"i broker_list' in grammar
    assert 'broker_list: NAME ("," NAME)*' in grammar
    assert 'via_clause: "via"i NAME' in grammar
    assert "match_on" in grammar
    assert "WITHIN expresses temporal extent" in grammar
    assert "INSIDE expresses spatial extent" in grammar
    assert "indentation is cosmetic everywhere" in grammar
    assert "scoped_where" in grammar
    assert "_INDENT" not in grammar and "_DEDENT" not in grammar
    assert "with_colon" not in grammar and "with_where" not in grammar
    assert "VERB" not in grammar
    assert "AUTO-GENERATED" not in grammar


def test_production_parser_enforces_formal_qualifier_order():
    with pytest.raises(DSLParseError):
        parse_surface_script(
            "objects from lsst\nwith crossmatch via fink from gaia\n"
        )


def test_static_validation_accepts_ontology_product_but_defers_capability():
    surface = parse_surface_script(
        "objects from lsst via fink\n"
        "with crossmatch from erosita via antares\n"
        "match from icecube on position inside 2deg\n"
    )

    report = validate_surface_semantics(
        surface,
        semantic_paths=_FakeSemanticPaths(),
    )

    assert isinstance(report, SurfaceValidationReport)
    assert report.is_valid


@pytest.mark.parametrize("production_ontology", [False, True])
def test_scoped_classification_paths_are_validated_relative_to_requirement(production_ontology):
    from alertissimo.data_layer.semantic_model import SemanticPathModel
    surface = parse_surface_script(
        "objects from lsst via alerce\n"
        'with classification from lc_classifier where best.class = "SN" AND '
        "best.probability >= 0.8\n"
    )

    paths = SemanticPathModel.from_ontology() if production_ontology else _FakeSemanticPaths()
    report = validate_surface_semantics(surface, semantic_paths=paths)

    assert report.is_valid


@pytest.mark.parametrize("production_ontology,field", [
    (False, "best.nonsense"),
    (False, "best.probability.nonsense"),
    (True, "best.probability.nonsense"),
])
def test_invalid_scoped_path_fails_ontology_validation(production_ontology, field):
    from alertissimo.data_layer.semantic_model import SemanticPathModel
    surface = parse_surface_script(
        "objects from lsst via alerce\n"
        f'with classification from lc_classifier where {field} = "SN"\n'
    )

    paths = SemanticPathModel.from_ontology() if production_ontology else _FakeSemanticPaths()
    report = validate_surface_semantics(surface, semantic_paths=paths)

    assert not report.is_valid
    assert report.errors[0].code == "invalid_requirement_predicate_path"


def test_fully_qualified_general_where_exposes_implicit_semantic_dependency():
    condition = (
        'classification@lc_classifier.best.class = "SN" and '
        "classification@lc_classifier.best.probability >= 0.8"
    )

    refs = extract_semantic_record_references(
        condition, _FakeSemanticPaths.record_types
    )

    assert len(refs) == 1
    assert refs[0].noun == "classification"
    assert refs[0].producer == "lc_classifier"
    assert refs[0].channel is None


def test_static_validation_accepts_fully_qualified_general_where():
    surface = parse_surface_script(
        "objects from lsst via alerce\n"
        'with classification from lc_classifier where classification@lc_classifier.best.class = "SN" and '
        "classification@lc_classifier.best.probability >= 0.8\n"
    )

    assert validate_surface_semantics(
        surface, semantic_paths=_FakeSemanticPaths()
    ).is_valid


def test_static_validation_resolves_hyphenated_record_noun_in_phrase():
    surface = parse_surface_script(
        "objects from lsst\nwith color-magnitude g-r vs r\n"
    )

    report = validate_surface_semantics(surface, semantic_paths=_FakeSemanticPaths())

    assert report.is_valid


def test_static_validation_rejects_unknown_requirement_product():
    surface = parse_surface_script("objects from lsst\nwith bananas\n")

    report = validate_surface_semantics(surface, semantic_paths=_FakeSemanticPaths())

    assert not report.is_valid
    assert report.errors[0].code == "unknown_requirement_product"


def test_static_validation_rejects_invalid_explicit_order_path():
    with pytest.raises(DSLParseError, match="ontology scalar reference"):
        parse_surface_script(
            "objects from lsst\norder by summary.photometry.r.mag.maximum\n"
        )


def test_static_validation_resolves_spaced_compound_record_noun():
    surface = parse_surface_script(
        "objects from lsst\nwith color magnitude g-r vs r\n"
    )

    report = validate_surface_semantics(surface, semantic_paths=_FakeSemanticPaths())

    assert report.is_valid


def test_inline_comment_is_not_part_of_requirement_product():
    surface = parse_surface_script(
        "objects from lsst\nwith crossmatch from gaia # catalog enrichment\n"
    )

    assert surface.clauses[0].product == "crossmatch"
    assert surface.clauses[0].source == "gaia"
