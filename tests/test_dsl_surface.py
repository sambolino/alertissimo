import pytest

from alertissimo.dsl.surface import (
    DSLParseError,
    FilterClause,
    InsideClause,
    LatestClause,
    MatchClause,
    OrderByClause,
    RankedByClause,
    RequirementClause,
    WhereClause,
    WithinClause,
    parse_surface_script,
)


def test_objects_require_fixed_candidate_origins_and_optional_default_broker():
    result = parse_surface_script("objects from lsst, ztf via fink")

    assert result.candidates.origins == ("lsst", "ztf")
    assert result.candidates.broker == "fink"
    assert result.clauses == ()


@pytest.mark.parametrize("producer", [
    "3hsp", "4lac", "2mass_psc", "3-HSP", "123_a", "123a", "a123", "a", "1e3",
])
def test_requirement_from_accepts_native_producer_slugs(producer):
    result = parse_surface_script(
        "objects from ztf via fink\n"
        f"with crossmatch from {producer} via fink\n"
    )
    assert result.clauses[0].source == producer.lower()
    assert result.clauses[0].via == "fink"
    assert result.candidates.origins == ("ztf",)


@pytest.mark.parametrize("source, line, invalid", [
    ("objects from ztf via 3fink", 1, "3fink"),
    ("objects from 3ztf via fink", 1, "3ztf"),
    ("object ZTF20abc from 3ztf via fink", 1, "3ztf"),
    ("objects from ztf, 3lsst via fink", 1, "3lsst"),
    ("objects from ztf\nwith crossmatch from 123", 2, "123"),
    ("objects from ztf\nwith crossmatch from 123_4", 2, "123_4"),
    ("objects from ztf\nwith crossmatch from 123-4", 2, "123-4"),
    ("objects from ztf\nwith crossmatch from _3hsp", 2, "_3hsp"),
    ("objects from ztf\nwith crossmatch from 3hsp via 3fink", 2, "3fink"),
    ("objects from ztf\nwith classification via fink, 3fink", 2, "3fink"),
    ("objects from ztf\nconfirm by 2 via fink, 3fink", 2, "3fink"),
    # MATCH FROM names a counterpart origin, not a catalogue/producer.
    ("objects from ztf\nmatch from 3hsp on position inside 1arcsec", 2, "3hsp"),
    ("objects from ztf\nwith classification using 3method", 2, "3method"),
])
def test_native_producer_admission_does_not_widen_other_name_slots(source, line, invalid):
    with pytest.raises(DSLParseError) as error:
        parse_surface_script(source)
    assert error.value.line == line
    assert error.value.column == source.splitlines()[line - 1].index(invalid) + 1


@pytest.mark.parametrize(
    ("source", "kind", "ids", "singular"),
    [
        ("object ZTF20abc from ztf via antares", "object", ("ZTF20abc",), True),
        (
            "objects ZTF20abc, ZTF21def from ztf via lasair",
            "object",
            ("ZTF20abc", "ZTF21def"),
            False,
        ),
        ("alert 123456 from ztf via fink", "alert", ("123456",), True),
        ("alerts 123, 456 from lsst via alerce", "alert", ("123", "456"), False),
    ],
)
def test_identifier_candidate_forms_are_unambiguous_lookups(
    source, kind, ids, singular
):
    result = parse_surface_script(source)
    assert result.candidates.kind == "lookup"
    assert result.candidates.target_kind == kind
    assert result.candidates.ids == ids
    assert result.candidates.singular is singular


def test_singular_lookup_spelling_requires_exactly_one_id():
    with pytest.raises(DSLParseError, match="exactly one"):
        parse_surface_script("object A, B from ztf via fink")


@pytest.mark.parametrize("clause", [
    "inside (1, 2, 3arcsec)", "within 7d", "first within 7d", "latest 2",
])
def test_lookup_population_rejects_search_only_constraints(clause):
    with pytest.raises(DSLParseError, match="lookup candidates"):
        parse_surface_script(f"object ZTF20abc from ztf via fink\n{clause}\n")


@pytest.mark.parametrize("requirement", ["", "with classification via fink\n"])
def test_lookup_population_preserves_general_where_after_initial_retrievals(requirement):
    result = parse_surface_script(
        "object ZTF20abc from ztf via fink\n" + requirement
        + 'where classification@fink:fink.best.class = "SN candidate"\n'
    )
    assert isinstance(result.clauses[-1], WhereClause)
    assert result.clauses[-1].condition == (
        'classification@fink:fink.best.class = "SN candidate"'
    )


def test_lookup_general_where_still_cannot_follow_an_explicit_filter():
    with pytest.raises(DSLParseError, match="where belongs to the initial candidate pass"):
        parse_surface_script(
            "object ZTF20abc from ztf via fink\nwith classification via fink\n"
            'filter summary.detection_count >= 1\nwhere classification.best.class = "SN"\n'
        )


def test_objects_without_origin_are_rejected():
    with pytest.raises(DSLParseError, match="first statement must be"):
        parse_surface_script("objects via fink")


def test_candidate_origins_cannot_be_redeclared_later():
    with pytest.raises(DSLParseError, match="candidate origins are fixed"):
        parse_surface_script("objects from lsst\nobjects from ztf\n")


def test_first_pass_preserves_selection_enrichment_and_view_clauses():
    result = parse_surface_script(
        """
        objects from lsst via fink
            inside (34, 33, 0.5deg)
            within 7d
            latest 100
            where classification = "SN Ia"
            with lightcurve
            with crossmatch from gaia via fink
            order by summary.photometry.r.psf.flux.mean asc
            ranked by chance coincidence
        """
    )

    assert isinstance(result.clauses[0], InsideClause)
    assert result.clauses[0].radius.value == 0.5
    assert result.clauses[0].radius.unit == "deg"
    assert isinstance(result.clauses[1], WithinClause)
    assert result.clauses[1].relative_to == "now"
    assert result.clauses[1].duration.value == 7
    assert result.clauses[1].duration.unit == "d"
    assert isinstance(result.clauses[2], LatestClause)
    assert result.clauses[2].count == 100
    assert isinstance(result.clauses[3], WhereClause)
    assert result.clauses[3].condition == 'classification = "SN Ia"'
    assert isinstance(result.clauses[4], RequirementClause)
    assert result.clauses[4].product == "lightcurve"
    crossmatch = result.clauses[5]
    assert isinstance(crossmatch, RequirementClause)
    assert crossmatch.source == "gaia"
    assert crossmatch.via == "fink"
    assert isinstance(result.clauses[6], OrderByClause)
    assert result.clauses[6].keys[0].direction == "asc"
    assert isinstance(result.clauses[7], RankedByClause)


def test_requirement_can_select_explicit_method_without_changing_candidate_scope():
    result = parse_surface_script(
        "objects from lsst\nwith classification using alertissimo:clasMeV2\n"
    )

    requirement = result.clauses[0]
    assert isinstance(requirement, RequirementClause)
    assert requirement.product == "classification"
    assert requirement.method == "alertissimo:clasMeV2"
    assert result.candidates.origins == ("lsst",)


def test_last_clause_does_not_require_a_trailing_newline():
    result = parse_surface_script(
        "objects from ztf via lasair\n"
        "inside (124.87996115142856, -6.0205001, 5arcsec)\n"
        "with lightcurve via fink\n"
        "with lightcurve via lasair"
    )

    assert len(result.clauses) == 3
    assert isinstance(result.clauses[-1], RequirementClause)
    assert result.clauses[-1].via == "lasair"


def test_with_scoped_predicate_is_inline_and_uses_explicit_boolean_logic():
    result = parse_surface_script(
        "objects from lsst via alerce\n"
        'with classification from lc_classifier where best.class = "SN" AND '
        "best.probability >= 0.8\n"
    )

    requirement = result.clauses[0]
    assert isinstance(requirement, RequirementClause)
    assert requirement.product == "classification"
    assert requirement.source == "lc_classifier"
    assert requirement.predicates == (
        'best.class = "SN" AND best.probability >= 0.8',
    )


def test_old_colon_scoped_with_syntax_is_rejected():
    with pytest.raises(DSLParseError, match="with predicates are inline"):
        parse_surface_script(
            """objects from lsst via alerce
with classification from lc_classifier:
    best.class = "SN" AND best.probability >= 0.8
"""
        )


@pytest.mark.parametrize("indent", ["", "    "])
def test_newline_where_after_with_is_not_treated_as_scoped_predicate(indent):
    condition = 'best.class = "LPV" AND best.probability >= 0.8'
    result = parse_surface_script(
        "objects from lsst via alerce\n"
        "with classification from lc_classifier\n"
        f"{indent}where {condition}\n"
    )

    assert len(result.clauses) == 2
    requirement, where = result.clauses
    assert isinstance(requirement, RequirementClause)
    assert requirement.product == "classification"
    assert requirement.source == "lc_classifier"
    assert requirement.predicates == ()
    assert isinstance(where, WhereClause)
    assert where.condition == condition


def test_filter_then_with_remains_top_level_when_indentation_is_cosmetic():
    result = parse_surface_script(
        """
        objects from lsst via fink
            within 7d
        filter decline_rate > 0.3
            with crossmatch from erosita via antares
        """
    )

    assert isinstance(result.clauses[1], FilterClause)
    requirement = result.clauses[2]
    assert isinstance(requirement, RequirementClause)
    assert requirement.source == "erosita"
    assert requirement.via == "antares"
    assert result.candidates.origins == ("lsst",)
    assert result.candidates.broker == "fink"


def test_only_one_general_where_is_allowed():
    with pytest.raises(DSLParseError, match="only one general where"):
        parse_surface_script(
            "objects from lsst\nwhere x = 1\nwhere y = 2\n"
        )


def test_general_where_is_not_allowed_after_filter():
    with pytest.raises(
        DSLParseError, match="where belongs to the initial candidate pass"
    ):
        parse_surface_script(
            "objects from lsst\nfilter decline_rate > 0.3\nwhere x = 1\n"
        )


def test_general_where_after_with_remains_an_initial_condition():
    surface = parse_surface_script(
        "objects from lsst\nwith lightcurve\nwhere summary.time.last_mjd > 60000\n"
    )
    assert isinstance(surface.clauses[0], RequirementClause)
    assert isinstance(surface.clauses[1], WhereClause)
    assert surface.clauses[1].condition == "summary.time.last_mjd > 60000"


def test_match_can_associate_candidate_origins_without_external_counterpart():
    result = parse_surface_script(
        "objects from lsst, ztf\nmatch on position inside 1arcsec\n"
    )

    match = result.clauses[0]
    assert isinstance(match, MatchClause)
    assert match.counterpart_origin is None
    assert match.on == "position inside 1arcsec"
    assert result.candidates.origins == ("lsst", "ztf")


def test_match_temporal_within_and_spatial_inside_remain_distinct():
    result = parse_surface_script(
        "objects from lsst via fink\n"
        "filter classification = \"SN\"\n"
        "match from icecube within 3d on position inside 2deg\n"
    )

    match = result.clauses[1]
    assert isinstance(match, MatchClause)
    assert match.counterpart_origin == "icecube"
    assert match.within.value == 3
    assert match.within.unit == "d"
    assert match.on == "position inside 2deg"
    assert result.candidates.origins == ("lsst",)


def test_explicit_within_window_is_preserved_without_resolving_runtime_time():
    result = parse_surface_script(
        "objects from lsst\nwithin 2026-08-01, 2026-08-15\n"
    )

    window = result.clauses[0]
    assert isinstance(window, WithinClause)
    assert window.start == "2026-08-01"
    assert window.end == "2026-08-15"
    assert window.duration is None
    assert window.relative_to is None


def test_latest_requires_positive_count():
    with pytest.raises(DSLParseError, match="positive integer"):
        parse_surface_script("objects from lsst\nlatest 0\n")


def test_unknown_clause_is_rejected_with_line_number():
    with pytest.raises(DSLParseError, match=r"Line 2: unknown DSL clause"):
        parse_surface_script("objects from lsst\nclassify everything")
