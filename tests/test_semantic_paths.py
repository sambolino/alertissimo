from pathlib import Path
import re

import pytest

from alertissimo.data_layer.semantic_model import SemanticPathModel


def test_projection_reference_flattens_ordinary_container_contents():
    model = SemanticPathModel.from_ontology()

    assert model.is_valid(
        "measurement@lsst:test.forced_photometry.g.psf.flux"
    )
    assert not model.is_valid(
        "measurement@lsst:test.forced_photometry.photometry.g.psf.flux"
    )


def test_declared_internal_trait_is_still_flattened():
    model = SemanticPathModel.from_ontology()

    assert model.is_valid("classification@sherlock:lasair.best.description")
    assert not model.is_valid(
        "classification@sherlock:lasair.best._classification_core.description"
    )


@pytest.mark.parametrize(
    "semantic_path",
    [
        "classification@fink.best.class",
        "classification@fink:lasair.best.class",
        "classification@sherlock:lasair.best.description",
    ],
)
def test_valid_record_qualifiers(semantic_path):
    model = SemanticPathModel.from_ontology()

    assert model.is_valid(semantic_path)


@pytest.mark.parametrize(
    "semantic_path",
    [
        "classification@fink@lasair.best.class",
        "classification@@fink.best.class",
        "classification@:lasair.best.class",
        "classification@fink:.best.class",
        "classification@fink:lasair:api.best.class",
    ],
)
def test_invalid_record_qualifiers(semantic_path):
    model = SemanticPathModel.from_ontology()

    assert not model.is_valid(semantic_path)


@pytest.mark.parametrize(
    "semantic_path",
    [
        "measurement@lsst:test.photometry.g.mag",
        "measurement@lsst:test.photometry.g.mag.error",
        "summary@lsst:antares.photometry.i.feature.mean_magn",
        "summary@lsst:antares.photometry.i.feature.amplitude_magn",
        "summary@lsst:antares.photometry.i.feature.chi2_flux",
        "measurement@lsst:test.photometry.g.psf.flux",
        "measurement@lsst:test.photometry.g.psf.flux.error",
        "summary@lsst:test.photometry.g.psf.flux.mean",
        "summary@lsst:test.photometry.g.psf.flux.mean.error",
        "summary@lsst:test.photometry.g.psf.flux.error.mean",
        "measurement@lsst:test.photometry.g.psf.mag",
        "measurement@lsst:test.photometry.g.psf.mag.error",
        "measurement@lsst:test.photometry.g.aperture.mag",
        "measurement@lsst:test.photometry.g.aperture.mag.error",
    ],
)
def test_photometric_quantities_and_their_children_are_materializable(semantic_path):
    model = SemanticPathModel.from_ontology()

    assert model.is_valid(semantic_path)


@pytest.mark.parametrize(
    "relative_path",
    [
        "forced_photometry.g.mag",
        "forced_photometry.g.mag.error",
        "forced_photometry.g.mag.corrected",
        "forced_photometry.g.mag.corrected.error",
        "forced_photometry.g.mag.corrected.extended_component.error",
        "photometry.g.psf.mag.corrected",
        "photometry.g.psf.mag.corrected.error",
        "photometry.g.psf.mag.corrected.extended_component.error",
    ],
)
def test_corrected_magnitude_paths_are_materializable(relative_path):
    model = SemanticPathModel.from_ontology()

    assert model.is_valid(f"measurement@ztf:alerce.{relative_path}")


@pytest.mark.parametrize(
    "relative_path",
    [
        "forced_photometry.g.forced_magnitude",
        "forced_photometry.g.forced_magnitude_error",
        "forced_photometry.g.forced_magnitude_corrected",
        "forced_photometry.g.forced_magnitude_corrected_error",
        "forced_photometry.g.forced_magnitude_corrected_extended_error",
    ],
)
def test_provider_shaped_forced_magnitude_paths_are_invalid(relative_path):
    model = SemanticPathModel.from_ontology()

    assert not model.is_valid(f"measurement@ztf:alerce.{relative_path}")


def test_generic_photometric_flux_is_materializable_and_unit_neutral():
    model = SemanticPathModel.from_ontology()

    assert model.is_valid("measurement@lsst:test.photometry.g.flux")
    assert model.is_valid("measurement@lsst:test.photometry.g.flux.error")

    ontology_path = (
        Path(__file__).parents[1]
        / "alertissimo"
        / "data_layer"
        / "semantic_model"
        / "ontology.yaml"
    )
    ontology = ontology_path.read_text(encoding="utf-8")
    generic_flux = ontology.split("    [flux]:", 1)[1].split(
        "    [mag_minus_psf]:", 1
    )[0]

    assert "      unit:" not in generic_flux


@pytest.mark.parametrize(
    "relative_path",
    [
        "photometry.g.mag_error",
        "photometry.g.flux_error",
        "photometry.g.magnitude.mean",
        "photometry.g.magnitude.half_amplitude",
        "photometry.g.magnitude_rate",
        "photometry.g.magnitude_rate_error",
        "photometry.g.psf.mag_error",
        "photometry.g.psf.flux_error",
        "photometry.g.psf.mean",
        "photometry.g.psf.mean_error",
        "photometry.g.psf.flux_error_mean",
        "photometry.g.aperture.mag_error",
        "photometry.g.aperture.flux_error",
        "photometry.g.aperture.large.mag_error",
    ],
)
def test_obsolete_photometry_paths_are_invalid(relative_path):
    model = SemanticPathModel.from_ontology()

    assert not model.is_valid(f"measurement@lsst:test.{relative_path}")
    assert not model.is_valid(f"summary@antares.{relative_path}")


def test_forced_points_reuse_calibration_and_preserve_zero_point_unit():
    model = SemanticPathModel.from_ontology()
    assert model.is_valid("lightcurve@ztf:lasair.forced_photometry_points.calibration.r.zero_point")
    assert model.is_valid_element_path("lightcurve@ztf:lasair.forced_photometry_points", "calibration.r.zero_point")
    # Unit belongs to the reused calibration declaration, not a new FP field.
    ontology = (Path(__file__).parents[1] / "alertissimo/data_layer/semantic_model/ontology.yaml").read_text()
    # Ordered ontology declarations such as [zero_point]: are not plain YAML.
    calibration = ontology.split("<calibration>:", 1)[1].split("\n<color>:", 1)[0]
    zero_point = calibration.split("    [zero_point]:", 1)[1].split("\n    [", 1)[0]
    assert "unit: mag" in {line.strip() for line in zero_point.splitlines()}


def test_quantity_names_have_no_value_wrappers_or_qualifier_suffixes():
    """Quantities are leaves with children; classification.value is a measure kind."""
    model = SemanticPathModel.from_ontology()
    assert "agreement" not in model.roots  # An edge attribute, not a reusable quantity.
    from alertissimo.data_layer.paths import ONTOLOGY_PATH
    root = None
    values = []
    # Inspect all declarations, including edge attributes and unused traits.
    for line in ONTOLOGY_PATH.read_text().splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            root = line
        leaf = re.match(r"\s*\[([^]]+)\]:", line)
        if leaf:
            name = leaf.group(1)
            assert not name.endswith(("_error", "_unit")), (root, name)
            if name == "value":
                values.append(root)
    assert values == ["<_classification_core>:"]
    for path in (
        "crossmatch@ned:alerce.distance", "crossmatch@ned:alerce.distance.error",
        "crossmatch@ned:alerce.distance.estimate.geometric",
        "crossmatch@ned:alerce.distance.estimate.geometric.scale.unit",
        "crossmatch@ned:alerce.redshift", "crossmatch@ned:alerce.redshift.error",
        "measurement@ztf:test.gamma_ray.hardness_ratio",
        "measurement@ztf:test.gamma_ray.hardness_ratio.error",
        "lightcurve@fink:fink.feature_vector_points.g",
        "survey@test.selection.bright", "survey@test.selection.bright.lower",
        "classification@test.best.value", "classification@test.assessment.target.value",
        "classification@test.assessment.distance.value",
        "crossmatch@test.classification.assessment.redshift.value",
    ):
        assert model.is_valid(path), path
        assert model.is_scalar_path(path), path


@pytest.mark.parametrize("path", [
    "crossmatch@gaia_dr3:antares.position.ra_error",
    "crossmatch@gaia_dr3:antares.astrometric_solution.parallax_error",
    "crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion_ra",
    "crossmatch@ned:alerce.redshift.value",
    "crossmatch@ned:alerce.distance.value",
    "crossmatch@ned:alerce.distance.estimate.geometric.value",
    "crossmatch@ned:alerce.distance.estimate.geometric.scale_unit",
    "lightcurve@fink:fink.feature_vector_points.g.value",
    "survey@test.selection.bright.value",
    "summary@lsst:test.photometry.g.psf.flux.mean_error",
    "summary@lsst:test.photometry.g.psf.flux.error_mean",
])
def test_retired_quantity_paths_do_not_fall_through_dynamic_fields(path):
    model = SemanticPathModel.from_ontology()
    assert not model.is_valid(path)
    assert not model.is_scalar_path(path)


def test_gaia_domains_use_declared_native_bands_and_generic_new_quantity_descriptions():
    model = SemanticPathModel.from_ontology()
    assert model.parameter_domain('photometry.{filter}', 'ztf', producer='gaia_dr3') == ('G', 'BP', 'RP', 'Grvs')
    assert model.parameter_domain('photometry.{filter}', 'lsst', producer='gaia_dr3') == ('G', 'BP', 'RP', 'Grvs')
    assert model.parameter_domain('photometry.{filter}', 'ztf', producer='missing') is None
    assert model.parameter_domain('photometry.{filter}', 'ztf') == ('g', 'r', 'i')
    for producer in ('gaia_dr3_variability', 'bailer_jones_edr3'):
        for origin in ('ztf', 'lsst'):
            assert model.parameter_domain('photometry.{filter}', origin, producer=producer) == ()
    for tail in ('stellar_parameters.effective_temperature', 'stellar_parameters.effective_temperature.lower',
                 'stellar_parameters.metallicity.method', 'photometry.G.extinction', 'color.BP-RP.reddening',
                 'photometry.G.flux.native', 'photometry.G.flux.native.error', 'photometry.G.flux.native.unit',
                 'astrometric_solution.excess_noise.significance', 'astrometric_solution.image_fit.multi_peak_fraction',
                 'quality.flux_excess_factor', 'distance.estimate.gspphot.unit', 'position.ecliptic.latitude'):
        assert model.is_valid('crossmatch@gaia_dr3:antares.' + tail), tail
        assert model.is_scalar_path('crossmatch@gaia_dr3:antares.' + tail), tail
    from alertissimo.data_layer.paths import ONTOLOGY_PATH
    text = ONTOLOGY_PATH.read_text()
    assert 'GSP-Phot' not in text and '16th' not in text and '84th' not in text


@pytest.mark.parametrize('declaration', ['gaia_dr3: [G, G]', 'gaia_dr3: [1]', 'gaia_dr3: [G]\n      gaia_dr3: [BP]'])
def test_bad_producer_domain_declarations_fail(declaration):
    from alertissimo.data_layer.paths import ONTOLOGY_PATH
    content = ONTOLOGY_PATH.read_text().replace('gaia_dr3: [G, BP, RP, Grvs]', declaration)
    with pytest.raises(ValueError, match='parameter domains'):
        SemanticPathModel.from_ontology(content=content.encode())


@pytest.mark.parametrize('old,new', [
    ('crossmatch@gaia_dr3:antares.classification.assessment.gaia_dsc_star.probability',
     'crossmatch@gaia_dr3:antares.classification.assessment.dsc_star.probability'),
    ('crossmatch.classification.assessment.gaia_dsc_galaxy', 'crossmatch.classification.assessment.dsc_galaxy'),
    ('crossmatch@gaia_dr3:antares.classification.assessment.gaia_dsc_unlisted.score',
     'crossmatch@gaia_dr3:antares.classification.assessment.dsc_unlisted.score'),
    ('crossmatch@gaia_dr3_variability:antares.classification.assessment.gaia_variability.class',
     'crossmatch@gaia_dr3_variability:antares.classification.assessment.catalogue.class'),
    ('crossmatch@gaia_dr3_variability:fink.classification.assessment.variability.class',
     'crossmatch@gaia_dr3_variability:fink.classification.assessment.catalogue.class'),
    ('crossmatch@tns:fink.classification.best.class',
     'crossmatch@tns:fink.classification.assessment.catalogue.class'),
    ('crossmatch.classification.best', 'crossmatch.classification.assessment.catalogue'),
    ('crossmatch@allwise:antares.photometry.W1.mag', 'crossmatch@allwise:antares.photometry.W1.psf.mag'),
    ('crossmatch@allwise:antares.photometry.w4.mag.error', 'crossmatch@allwise:antares.photometry.W4.psf.mag.error'),
])
def test_retired_source_outputs_cannot_fall_through_ontology_wildcards(old, new):
    from alertissimo.data_layer.semantic_model.semantic_paths import renamed_output_path, reject_renamed_output_path
    model = SemanticPathModel.from_ontology()
    assert renamed_output_path(old) == new
    assert not model.is_scalar_path(old)
    if '@' in old:
        assert not model.is_valid(old)
    with pytest.raises(ValueError, match='renamed to') as caught:
        reject_renamed_output_path(old)
    assert new in str(caught.value)


@pytest.mark.parametrize('path', [
    'classification@test.assessment.gaia_variability.class',
    'crossmatch@other:antares.classification.assessment.gaia_variability.class',
    'crossmatch@gaia_dr3:fink.classification.assessment.variability.flag',
    'crossmatch@gaia_dr3:antares.classification.assessment.variability.flag',
    'classification@tns:fink.best.class',
    'crossmatch@sdss:lasair.transient.classification.best.class',
    'crossmatch@allwise:lasair.photometry.W1.mag',
    'crossmatch@gaia_dr3:antares.photometry.G.mag',
    'crossmatch@dsl.photometry.{filter}.mag',
])
def test_output_retirement_preserves_other_selectors_and_property_flags(path):
    from alertissimo.data_layer.semantic_model.semantic_paths import renamed_output_path
    assert renamed_output_path(path) is None
    assert SemanticPathModel.from_ontology().is_valid(path)


def test_all_provider_mappings_put_matched_catalogue_labels_outside_best():
    from alertissimo.data_layer.paths import PROVIDERS_ROOT
    from alertissimo.data_layer.runtime import safe_load_yaml

    for path in PROVIDERS_ROOT.glob('*/*/mappings.yaml'):
        mappings = safe_load_yaml(path.read_bytes(), source=path)['mappings']
        assert not [key for key in mappings if key.startswith('crossmatch@')
                    and key.partition('.')[2].startswith('classification.best.')], path


def test_future_output_rename_uses_the_same_compiler_path_and_does_not_retire_sibling_measures(monkeypatch):
    from alertissimo.data_layer.semantic_model import semantic_paths
    from alertissimo.dsl.predicate_lowering import lower_expression_predicate
    model = SemanticPathModel.from_ontology()
    monkeypatch.setattr(semantic_paths, '_OUTPUT_RENAMES', (*semantic_paths._OUTPUT_RENAMES,
                         ('test_catalogue', 'test_broker', 'old_output.class', 'catalogue.class', 18)))
    prefix = 'crossmatch@test_catalogue:test_broker.classification.assessment.'
    with pytest.raises(ValueError, match='renamed to'):
        lower_expression_predicate(prefix + 'old_output.class = "native"', model.record_types, semantic_paths=model)
    assert semantic_paths.renamed_output_path(prefix + 'old_output.flag') is None
    assert model.is_valid(prefix + 'old_output.flag')


def test_canonical_paths_preserve_dynamic_values_and_prefer_fixed_children():
    model = SemanticPathModel.from_ontology()
    assert model.canonical_path('Crossmatch@MyProducer:MyChannel.Photometry.G.Flux.Native.Error') == (
        'crossmatch@MyProducer:MyChannel.photometry.G.flux.native.error')
    assert model.canonical_path('crossmatch@test.Quality.Flux_Excess_Factor') == 'crossmatch@test.quality.flux_excess_factor'
    assert model.canonical_path('classification@test.Assessment.SNIa.Probability') == 'classification@test.assessment.SNIa.probability'
    assert model.canonical_path('crossmatch@test.Distance.Estimate.MyMethod.Lower') == 'crossmatch@test.distance.estimate.MyMethod.lower'
    assert model.canonical_path('crossmatch@test.Quality.MyDiagnostic') == 'crossmatch@test.quality.MyDiagnostic'
    assert model.canonical_path('crossmatch@test.Photometry.{FILTER}.Mag') == 'crossmatch@test.photometry.{filter}.mag'


def test_fixed_key_canonicalization_uses_declared_spelling_instead_of_lowercase():
    model = SemanticPathModel.from_ontology(content=b'<example>:\n  <{name}>:\n    [FixedKey]:\n')
    assert model.canonical_path('EXAMPLE.MyValue.fixedkey') == 'example.MyValue.FixedKey'


def test_ned_fixed_containers_are_not_dynamic_parameters_or_scalar_values():
    model = SemanticPathModel.from_ontology()
    for path in ('photometry.unbanded', 'distance.estimate.cosmological', 'morphology', 'kinematics'):
        full = 'crossmatch@ned:antares.' + path
        assert not model.parameter_scopes(full)
        assert not model.is_scalar_path(full)
    for path in ('photometry.unbanded.mag', 'photometry.unbanded.band_label', 'photometry.unbanded.magnitude_system',
                 'distance.estimate.cosmological.luminosity', 'distance.estimate.cosmological.comoving_radial',
                 'distance.estimate.cosmological.comoving_transverse', 'distance.estimate.cosmological.angular_diameter',
                 'distance.estimate.cosmological.scale.unit', 'distance.estimate.cosmological.cosmology.hubble_constant',
                 'kinematics.radial_velocity.error', 'morphology.type', 'distance.estimate.hubble_flow.modulus.error'):
        assert model.is_valid('crossmatch@ned:antares.' + path)
        assert model.is_scalar_path('crossmatch@ned:antares.' + path)
    assert model.canonical_path('crossmatch@ned:antares.Photometry.UNBANDED.Mag') == 'crossmatch@ned:antares.photometry.unbanded.mag'
    assert not model.is_valid('crossmatch@ned:antares.photometry.unbanded.psf.mag')
    assert model.parameter_scopes('crossmatch@ned:antares.photometry.B.extinction') == (
        ('crossmatch@ned:antares.photometry.B', 'filter'),)
    assert 'unbanded' not in model.parameter_domain('photometry.{filter}', 'lsst', producer='ned')


def test_ned_ontology_definitions_remain_generic_with_no_value_wrappers():
    text = Path('alertissimo/data_layer/semantic_model/ontology.yaml').read_text()
    for start, stop in (('    <cosmological>:', '    [{method}]:'),
                        ('<kinematics>:', '<morphology>:'), ('<morphology>:', '<photometry>:'),
                        ('  <unbanded>:', '  <{filter}>:')):
        block = text.split(start, 1)[1].split(stop, 1)[0]
        assert '[value]:' not in block and 'NED' not in block
        assert 'percentile' not in block and 'CMB' not in block


@pytest.mark.parametrize('path', [
    'crossmatch@ned:antares.separation.from_search_center',
    'measurement@ztf:fink.separation.from_search_center',
    'measurement@lsst:fink.separation.from_search_center',
    'lightcurve@ztf:fink.points.separation.from_search_center',
])
def test_query_context_offset_is_not_an_ontology_quantity(path):
    model = SemanticPathModel.from_ontology()
    assert not model.is_valid(path) and not model.is_scalar_path(path)
    assert '[from_search_center]:' not in Path('alertissimo/data_layer/semantic_model/ontology.yaml').read_text()
    assert model.is_valid('crossmatch@ned:antares.separation.total')


def test_retired_query_offset_cannot_be_compiled_as_a_fresh_filter_or_order():
    from alertissimo.api import validate_dsl
    for clause in ('filter crossmatch@ned:antares.separation.from_search_center < 1',
                   'order by crossmatch@ned:antares.separation.from_search_center'):
        source = 'objects 701511966295265 from lsst via antares\nwith crossmatch from ned via antares\n' + clause
        assert not validate_dsl(source, continue_from=None).is_valid


def test_classification_remodel_foundations_have_scoped_parameters_and_no_reference_taxon():
    model = SemanticPathModel.from_ontology()
    for path in (
        'classification@lc_classifier:alerce.assessment.SNIa.taxon',
        'classification@fink:fink.best.taxon',
        'classification@snn:fink.contest.SNIa.nonIa.probability',
        'classification@snn:fink.contest.SNIa.taxon',
        'classification@sextractor:fink.contest.star.galaxy.score',
        'crossmatch@panstarrs_dr1:fink.classification.contest.star.galaxy.score',
        'crossmatch@panstarrs_dr1:fink.classification.contest.star.taxon',
        'crossmatch@sdss:lasair.transient.classification.best.taxon',
        'summary@ztf:antares.photometry.g.feature.feature_amplitude_magn_g',
        'summary@lsst:alerce.feature.multiband_feature',
    ):
        assert model.is_valid(path), path
        assert model.is_scalar_path(path), path
    assert not model.is_valid('classification@snn:fink.contest.SNIa.nonIa.taxon')
    assert not model.is_valid('classification@snn:fink.contest.SNIa.taxon.score')
    within = 'classification@snn:fink.contest.SNIa.within'
    assert not model.is_scalar_path(within)
    assert model.parameter_scopes(within)[-1] == (within, 'reference')
    assert model.parameter_scopes('summary@ztf:antares.photometry.g.feature.Amplitude') == (
        ('summary@ztf:antares.photometry.g', 'filter'),
        ('summary@ztf:antares.photometry.g.feature.Amplitude', 'name'))
    text = Path('alertissimo/data_layer/semantic_model/ontology.yaml').read_text()
    core = text.split('<_classification_core>:', 1)[1].split('<classification>:', 1)[0]
    best = text.split('  <best>:', 1)[1].split('  <assessment>:', 1)[0]
    assert '  [taxon]:' in core and '[taxon]:' not in best
    assert model.parameter_domain('photometry.{filter}', 'ztf') == ('g', 'r', 'i')
