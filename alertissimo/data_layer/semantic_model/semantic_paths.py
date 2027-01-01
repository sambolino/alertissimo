"""Ontology-derived validation of provider semantic mapping paths."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re

from alertissimo.data_layer.paths import ONTOLOGY_PATH


_DECLARATION = re.compile(r"^(?P<indent>\s*)(?P<open><|\[)(?P<name>[^>\]]+)[>\]]:")
_REFERENCE = re.compile(r"^\s*\$ref:\s*<([^>]+)>")
_RECORD_REFERENCE = re.compile(r"^\s*\$refs:\s*<([^>]+)>@")
_FAMILY = re.compile(r"^\s*\$is:\s*<([^>]+)>\s*$")
_DOMAIN = re.compile(r"^\s*([a-z][a-z0-9_-]*):\s*\[([^\]]*)\]\s*$")

# Version-16 retired paths must not be admitted by a container's {field}
# fallback. This is a compatibility boundary, never a receipt migration.
_RENAMED_PHOTOMETRY = (
    r"(?:photometry|forced_photometry)\.[^.]+\.(?:"
    r"(?:psf\.)?mag\.(?:corrected\.extended_component_error|rate_error)|"
    r"psf\.flux\.(?:mean_error|error_mean))"
)
_RENAMED_QUANTITIES = re.compile(
    r"^(?:"
    r"(?:crossmatch|summary|measurement(?:\.reference_image\.nearest_source)?|spectrum)"
    r"\.position\.(?:ra_error|dec_error|image_x_error|image_y_error)|"
    r"crossmatch\.distance\.(?:value|estimate\.[^.]+\.(?:value|scale_unit))|"
    r"(?:crossmatch|measurement|spectrum|survey\.threshold)\.redshift\.value|"
    r"lightcurve\.feature_vector_points\.[^.]+\.value|survey\.selection\.[^.]+\.value|"
    r"(?:crossmatch|measurement\.reference_image\.nearest_source)\.astrometric_solution"
    r"\.(?:parallax_error|proper_motion_(?:ra|dec)(?:_error)?)|"
    r"(?:crossmatch|summary|measurement(?:\.reference_image(?:\.nearest_source)?|"
    r"\.solar_system\.mpc_match)?|lightcurve\.(?:points|forced_photometry_points|"
    r"magnitude_rate_points)|color_magnitude\.points|survey\.(?:threshold|aggregate))\."
    + _RENAMED_PHOTOMETRY + r"|"
    r"(?:crossmatch|measurement|color_color\.points|color_magnitude\.points|"
    r"lightcurve\.color_points|survey\.aggregate)\.color\.[^.]+\.rate_error|"
    r"measurement(?:\.reference_image\.nearest_source)?\.image_metrics\.(?:"
    r"dipole\.(?:flux_difference_error|mean_flux_error)|"
    r"trail\.(?:angle_error|length_error|flux_error|ra_error|dec_error))|"
    r"measurement\.(?:neutrino\.energy_error|radio\.flux_density_error|"
    r"(?:xray|gamma_ray)\.(?:(?:flux|flux_density)_(?:error|unit)|fluence_error|"
    r"hardness_ratio\.value|spectral_fit\.(?:amplitude|alpha|beta|epeak)_error)|"
    r"gamma_ray\.duration_t(?:90|50)_error)|spectrum\.data_product\.flux_density_error"
    r")(?:\.|$)"
)


def renamed_quantity_path(semantic_path: str) -> bool:
    """Whether a reference names a retired quantity path, including children."""
    head, dot, tail = semantic_path.partition(".")
    canonical = head.split("@", 1)[0] + dot + tail
    return _RENAMED_QUANTITIES.search(canonical) is not None


def retired_quantity_path(semantic_path: str) -> bool:
    """Whether a path names the version-24 retired query-centre offset."""
    return re.search(r"(?:^|\.)separation\.from_search_center(?:\.|$)", semantic_path) is not None


def output_taxon_path(semantic_path: str) -> bool:
    """Recognize an output's taxon on a classification or matched source."""
    head, _, field = semantic_path.partition(".")
    noun = head.split("@", 1)[0]
    if noun == "crossmatch":
        if field == "transient.classification.best.taxon":
            return True
        field = field.removeprefix("classification.") if field.startswith("classification.") else ""
    elif noun != "classification":
        return False
    return re.fullmatch(r"(?:assessment|contest)\.[^.]+\.taxon", field) is not None


def quantity_namespace_version(
    semantic_path: str, *, fink_possible: bool = True, lasair_lsst_possible: bool = True,
    classification_membership: bool = False, antares_lsst_possible: bool = True,
    antares_possible: bool = True, summary_membership: bool = False,
    rubin_possible: bool = True, fink_lsst_possible: bool = True,
) -> int:
    """Version that assigns meaning to a previously generic semantic path.

    This guards historical intent only; completed record fields are never moved.
    """
    head, dot, tail = semantic_path.partition(".")
    canonical = head.split("@", 1)[0] + dot + tail
    if _catalogue_label_rename(semantic_path):
        return 29
    noun, _, qualifiers = head.partition("@")
    producer, _, channel = qualifiers.partition(":")
    if noun in {"measurement", "summary"}:
        if tail == "science_image" or tail.startswith("science_image."):
            return RUBIN_FORCED_IMAGE_VERSION
        if (producer == "lsst" or producer in {"", "*", "dsl"} and rubin_possible) and (
            re.fullmatch(r"forced_photometry(?:\.[^.]+(?:\.psf)?)?", tail)
            or re.match(r"^forced_photometry\.[^.]+\.psf\.(?:flux|flags)(?:\.|$)", tail)
        ):
            return RUBIN_FORCED_IMAGE_VERSION
    if noun == "crossmatch" and channel in {"", "*", "fink"}:
        if producer == "legacy_survey_dr8" and tail in {"redshift.photometric", "redshift.photometric.error"}:
            return FINK_RUBIN_PHOTOZ_VERSION
        if (fink_lsst_possible and producer in {"", "*", "dsl"}
                and tail in {"redshift", "redshift.error"}):
            return FINK_RUBIN_PHOTOZ_VERSION
    rename = _output_rename(semantic_path)
    if rename is not None and rename[1] in {
        PACKET_CATALOGUE_DISTANCE_VERSION, LASAIR_SHERLOCK_MATCH_VERSION, FINK_RUBIN_PHOTOZ_VERSION,
    }:
        return rename[1]
    if canonical == "crossmatch.transient.classification.best.taxon":
        return LASAIR_SHERLOCK_MATCH_VERSION
    if noun == "crossmatch" and (
        producer == "panstarrs_dr1" and channel in {"fink", "antares"}
        or producer == "mangrove" and channel in {"", "*", "fink"}
        and tail.startswith("distance.estimate.cosmological.")
    ):
        return PACKET_CATALOGUE_DISTANCE_VERSION
    if antares_lsst_possible:
        if rename is not None and rename[1] == ANTARES_LOCUS_FEATURE_VERSION:
            return ANTARES_LOCUS_FEATURE_VERSION
        if noun == "summary" and (
            producer == "antares" and channel in ("", "*", "antares")
            and (not tail or tail == "photometry" or tail.startswith("photometry."))
            or producer in ("", "*", "dsl") and channel in ("", "*", "antares")
            and summary_membership and not tail
        ):
            return ANTARES_LOCUS_FEATURE_VERSION
    if antares_possible and (
        noun == "summary" and (channel == "antares" or channel in ("", "*") and producer in ("", "*", "dsl"))
        and (tail in {"alert_count", "flags.is_anomalous", "flags.anomaly_mask_passed"}
             or re.match(r"^photometry\.[^.]+\.feature(?:\.|$)", tail))
        or noun == "classification" and producer == "isolation_forest" and channel in ("", "antares")
    ):
        return ANTARES_LOCUS_FEATURE_VERSION
    if (noun == "classification" and channel in ("", "*", "lasair") and lasair_lsst_possible
        and (producer == "r0b_lvra" or producer in ("", "*", "dsl")
             and (not tail and classification_membership
                  or tail in {"contest", "contest.real", "contest.real.bogus", "contest.real.bogus.score"}))):
        return 30
    if (noun == "crossmatch" and (channel == "fink" or channel in ("", "*") and fink_possible)
        and (producer in ("", "*", "dsl") or producer in _FINK_CATALOGUE_LABEL_PRODUCERS)
        and tail in {"classification.assessment", "classification.assessment.catalogue",
                     "classification.assessment.catalogue.class", "classification.assessment.catalogue.taxon"}):
        return 29
    if re.match(r"^(?:classification|crossmatch\.classification)\.contest\.[^.]+\.taxon(?:\.|$)", canonical):
        return 28
    if output_taxon_path(canonical):
        return 27
    if (re.match(r"^summary\.(?:feature|photometry\.[^.]+\.feature)(?:\.|$)", canonical)
        or re.match(r"^classification\.contest(?:\.|$)", canonical)
        or re.match(r"^crossmatch\.transient(?:\.|$)", canonical)):
        return 25
    if re.search(r"(?:^|\.)(?:photometry\.unbanded|distance\.estimate\.cosmological)(?:\.|$)", canonical):
        return 23
    if re.match(r"^crossmatch\.(?:kinematics|morphology)(?:\.|$)", canonical):
        return 23
    return 1


# Historical source-output spellings. Extend this table when a rename lands;
# all path consumers below share it. An ending underscore denotes a prefix
# family; an exact suffix may name a whole output or just one measure kind.
_OUTPUT_RENAMES = (
    ("gaia_dr3", "antares", "gaia_dsc_", "dsc_", 17),
    ("gaia_dr3_variability", "antares", "gaia_variability", "catalogue", 18),
)

_FINK_CATALOGUE_LABEL_PRODUCERS = frozenset({
    "3hsp", "4lac", "gaia_dr3_variability", "gcvs", "milliquas", "simbad", "spicy", "tns", "vsx",
})


def _catalogue_label_rename(semantic_path: str) -> str | None:
    """Retire source-level best and Fink's former Gaia variability label path."""
    head, _, tail = semantic_path.partition(".")
    noun, _, qualifiers = head.partition("@")
    if noun != "crossmatch":
        return None
    old = "classification.best"
    if tail == old or tail.startswith(old + "."):
        return head + ".classification.assessment.catalogue" + tail[len(old):]
    producer, _, channel = qualifiers.partition(":")
    old = "classification.assessment.variability"
    if (channel in ("", "*", "fink") and (
        producer == "gaia_dr3_variability" and (tail == old or tail.startswith(old + "."))
        or producer in ("", "*", "dsl") and tail == old + ".class"
    )):
        return head + ".classification.assessment.catalogue" + tail[len(old):]
    return None

# Version-26 relocations change assertion owners as well as relative paths.
# Keep this in the existing path owner so DSL, stored views and IR share the
# same refusal; it never rewrites historical records.
_CLASSIFICATION_RELOCATIONS = (
    ('classification', 'fink', 'assessment.rf_snia_vs_nonia', 'classification@random_forest_snia:fink.contest.SNIa.nonIa'),
    ('classification', 'fink', 'assessment.sn_vs_all', 'classification@snn:fink.contest.supernova.all'),
    ('classification', 'fink', 'assessment.snn_snia_vs_nonia', 'classification@snn:fink.contest.SNIa.nonIa'),
    ('classification', 'fink', 'assessment.kn_vs_nonkn', 'classification@kilonova:fink.contest.kilonova.nonKilonova'),
    ('classification', 'fink', 'assessment.microlensing', 'classification@microlensing:fink.assessment.microlensing'),
    ('classification', 'fink', 'assessment.slsn', 'classification@superluminous:fink.assessment.SLSN'),
    ('classification', 'fink', 'assessment.anomaly', 'classification@anomaly_detection:fink.assessment.anomaly'),
    ('classification', 'fink', 'assessment.early_snia', 'classification@random_forest_snia:fink.contest.SNIa.nonIa'),
    ('classification', 'fink', 'assessment.snn_sn_vs_others', 'classification@snn:fink.contest.supernova.others'),
    ('classification', 'fink', 'assessment.cats.score', 'classification@cats:fink.assessment.{output}.probability'),
    ('classification', 'fink', 'assessment.cats', 'classification@cats:fink.assessment.{output}'),
    ('classification', 'sextractor', 'assessment.star_galaxy', 'classification@sextractor:fink.contest.star.galaxy'),
    ('crossmatch', 'panstarrs', 'classification.assessment.star_galaxy', 'crossmatch@panstarrs_dr1:fink.classification.contest.star.galaxy'),
    ('classification', 'fink', 'assessment.transient.value', 'summary@ztf:fink.feature.is_transient'),
    ('classification', 'fink', 'assessment.elephant.hostless_science_score', 'summary@lsst:fink.feature.clf_elephant_kstest_science'),
    ('classification', 'fink', 'assessment.elephant.hostless_template_score', 'summary@lsst:fink.feature.clf_elephant_kstest_template'),
    *(( 'classification', 'fink', 'assessment.blazar_extreme_state_' + part + '.value',
        'summary@ztf:fink.feature.blazar_stats_' + part)
      for part in ('cdf_quantile', 'instantness_low', 'robustness_low', 'instantness_high', 'robustness_high')),
)


ANTARES_LOCUS_FEATURE_VERSION = 33
PACKET_CATALOGUE_DISTANCE_VERSION = 34
LASAIR_SHERLOCK_MATCH_VERSION = 35
ALERCE_CATSHTM_CATALOGUE_VERSION = 36
RUBIN_FORCED_IMAGE_VERSION = 39
FINK_RUBIN_PHOTOZ_VERSION = 42
_ALERCE_CATALOGUE_RENAMES = {"wise": "wise_allsky", "decals": "decals_dr5", "ukidss": "ukidss_dr10"}
# Retired shared photometry leaves had a single mapped source: ANTARES/LSST.
_ANTARES_PHOTOMETRY_RENAMES = {
    "flux.anderson_darling_normal": "anderson_darling_normal_flux",
    "flux.chi2": "chi2_flux",
    "flux.coefficient_of_variation": "mean_variance_flux",
    "flux.cusum": "cusum_flux",
    "flux.eta_e": "eta_e_flux",
    "flux.excess_kurtosis": "kurtosis_flux",
    "mag.anderson_darling_normal": "anderson_darling_normal_magn",
    "mag.beyond_1_std": "beyond_1_std_magn",
    "mag.beyond_2_std": "beyond_2_std_magn",
    "mag.chi2": "chi2_magn",
    "mag.cusum": "cusum_magn",
    "mag.duration": "duration_magn",
    "mag.eta_e": "eta_e_magn",
    "mag.excess_kurtosis": "kurtosis_magn",
    "mag.half_amplitude": "amplitude_magn",
    "mag.linear_fit_reduced_chi2": "linear_fit_reduced_chi2_magn",
    "mag.linear_fit_slope": "linear_fit_slope_magn",
    "mag.maximum_deviation_from_median": "percent_amplitude_magn",
    "mag.maximum_slope": "maximum_slope_magn",
    "mag.mean": "mean_magn",
    "mag.median_absolute_deviation": "median_absolute_deviation_magn",
}


def _output_rename(semantic_path: str, workflow_version: int | None = None):
    if workflow_version is None or workflow_version < 29:
        if replacement := _catalogue_label_rename(semantic_path):
            return replacement, 29
    head, dot, tail = semantic_path.partition(".")
    noun, at, qualifier = head.partition("@")
    producer, colon, channel = qualifier.partition(":")
    producer = producer if at and producer not in {"dsl", "*"} else None
    channel = channel if colon else None
    if (noun == "crossmatch" and producer == "legacy_survey_dr8" and channel in (None, "*", "fink")
            and tail in {"redshift", "redshift.error"}
            and (workflow_version is None or workflow_version < FINK_RUBIN_PHOTOZ_VERSION)):
        return head + ".redshift.photometric" + tail.removeprefix("redshift"), FINK_RUBIN_PHOTOZ_VERSION
    if (producer == "lsst" and noun == "summary"
        and re.match(r"^forced_photometry\.[^.]+\.psf\.flux\.mean(?:\.|$)", tail)
        and (workflow_version is None or workflow_version < RUBIN_FORCED_IMAGE_VERSION)):
        return head + ".science_image." + tail, RUBIN_FORCED_IMAGE_VERSION
    if (noun == "crossmatch" and channel in (None, "*", "alerce")
        and producer in _ALERCE_CATALOGUE_RENAMES
        and (workflow_version is None or workflow_version < ALERCE_CATSHTM_CATALOGUE_VERSION)):
        replacement = "crossmatch@" + _ALERCE_CATALOGUE_RENAMES[producer]
        return replacement + (":" + channel if channel else "") + dot + tail, ALERCE_CATSHTM_CATALOGUE_VERSION
    if (noun == "crossmatch" and channel in (None, "*", "lasair")
        and (workflow_version is None or workflow_version < LASAIR_SHERLOCK_MATCH_VERSION)):
        old = "classification.assessment.sherlock"
        if tail == old or tail.startswith(old + "."):
            suffix = tail[len(old):]
            if suffix == ".score":
                suffix = ".method"
            return head + ".transient.classification.best" + suffix, LASAIR_SHERLOCK_MATCH_VERSION
    if noun == "crossmatch" and (workflow_version is None or workflow_version < PACKET_CATALOGUE_DISTANCE_VERSION):
        if producer == "panstarrs":
            replacement = "crossmatch@panstarrs_dr1" + (":" + channel if channel else "")
            old = "classification.assessment.star_galaxy"
            if tail == old or tail.startswith(old + "."):
                tail = "classification.contest.star.galaxy" + tail[len(old):]
            return replacement + ("." + tail if tail else ""), PACKET_CATALOGUE_DISTANCE_VERSION
        if producer in (None, "mangrove") and channel in (None, "*", "fink"):
            replacement = {
                "luminosity_distance": "luminosity",
                "separation.total": "angular_diameter" if producer == "mangrove" else None,
            }.get(tail)
            if replacement:
                return "crossmatch@mangrove:fink.distance.estimate.cosmological." + replacement, PACKET_CATALOGUE_DISTANCE_VERSION
    if (
        noun == "summary" and channel in (None, "*", "antares")
        and producer in (None, "antares", "lsst")
        and (workflow_version is None or workflow_version < ANTARES_LOCUS_FEATURE_VERSION)
    ):
        container, _, suffix = tail.partition(".")
        band, _, leaf = suffix.partition(".")
        if container == "photometry" and band and (name := _ANTARES_PHOTOMETRY_RENAMES.get(leaf)):
            return f"summary@lsst:antares.photometry.{band}.feature.{name}", ANTARES_LOCUS_FEATURE_VERSION
    if channel in (None, 'fink') and (workflow_version is None or workflow_version < 26):
        for family, owner, old, new in _CLASSIFICATION_RELOCATIONS:
            if noun == family and producer in (None, owner) and (tail == old or tail.startswith(old + '.')):
                return new + tail[len(old):], 26
        if noun == 'classification' and producer in (None, 'fink'):
            # These were containers in one composite assertion; they are now
            # several separately qualified outputs, not a retained fused row.
            for old, new in [('assessment.elephant', 'summary@lsst:fink.feature'),
                             ('assessment.transient', 'summary@ztf:fink.feature.is_transient')]:
                if tail == old:
                    return new, 26
    if noun != "crossmatch" or not dot:
        return None
    if (producer == "allwise" and channel in (None, "antares")
        and (workflow_version is None or workflow_version < 19)):
        match = re.fullmatch(r"photometry\.(W[1-4]|\{(?:band|filter)\})\.mag(\.error)?", tail, flags=re.IGNORECASE)
        if match:
            band = match[1] if match[1].startswith("{") else match[1].upper()
            return head + ".photometry." + band + ".psf.mag" + (match[2] or ""), 19
    prefix = "classification.assessment."
    if not tail.startswith(prefix):
        return None
    output = tail[len(prefix):]
    for owner, broker, old, new, version in _OUTPUT_RENAMES:
        if (producer not in (None, owner) or channel not in (None, broker)
            or workflow_version is not None and workflow_version >= version):
            continue
        matches = (output.startswith(old) if old.endswith("_") else
                   output == old or output.startswith(old + "."))
        if matches:
            return head + "." + prefix + new + output[len(old):], version
    return None


def renamed_output_path(semantic_path: str) -> str | None:
    """Return the current spelling of a retired, selector-scoped output path."""
    renamed = _output_rename(semantic_path)
    return renamed[0] if renamed is not None else None


def reject_renamed_output_path(semantic_path: str, *, workflow_version: int | None = None) -> None:
    """Explain retired names before wildcard validation can accept them."""
    renamed = _output_rename(semantic_path, workflow_version)
    if renamed is not None:
        replacement, version = renamed
        if version == LASAIR_SHERLOCK_MATCH_VERSION and semantic_path.endswith(".sherlock.method"):
            raise ValueError(
                f"semantic output {semantic_path!r} was retired in version {version}; "
                "the raw Sherlock search name has no DSL field; recompile from its DSL text"
            )
        raise ValueError(f"semantic output {semantic_path!r} was renamed to {replacement!r} in version {version}; recompile from its DSL text")


@dataclass
class _Node:
    name: str
    dynamic: bool = False
    children: list["_Node"] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    parents: list[str] = field(default_factory=list)
    abstract: bool = False
    is_array: bool = False
    items: "_Node | None" = None
    domains: dict[str, tuple[str, ...]] = field(default_factory=dict)
    producer_domains: dict[str, tuple[str, ...]] = field(default_factory=dict)
    unit: str | None = None

    @property
    def parameter(self) -> str | None:
        return self.name[1:-1] if self.name.startswith("{") and self.name.endswith("}") else None


class _FieldNode(_Node):
    """A bracket declaration denotes a scalar value, even with metadata children."""


SUMMARY_FEATURE_CONTAINER = re.compile(r"(?:feature|(?:photometry|color)\.[^.]+\.feature)\Z")


def is_summary_feature_path(path: str) -> bool:
    return bool(SUMMARY_FEATURE_CONTAINER.fullmatch(path)
                or SUMMARY_FEATURE_CONTAINER.fullmatch(path.rpartition(".")[0]))


class SemanticPathModel:
    """Structural path model composed from the ordered ontology notation."""

    def __init__(self, roots: dict[str, _Node], record_types: frozenset[str]):
        self.roots = roots
        # Membership is independent of field composition. Validate even unused
        # families so malformed declarations cannot silently alter DSL nouns.
        for name in roots:
            self._ancestors(name)
        self.record_types = frozenset(
            name for name in roots
            if name in record_types or any(self.is_a(name, family) for family in record_types)
        )
        self.abstract_record_types = frozenset(
            name for name in self.record_types if roots[name].abstract
        )
        self.concrete_record_types = self.record_types - self.abstract_record_types

    def _ancestors(self, name: str, seen: frozenset[str] = frozenset()) -> frozenset[str]:
        if name in seen:
            raise ValueError(f"cyclic container $is relationship at {name!r}")
        if name not in self.roots:
            raise ValueError(f"unknown container $is parent {name!r}")
        result: set[str] = set()
        for parent in self.roots[name].parents:
            result.add(parent)
            result.update(self._ancestors(parent, seen | {name}))
        return frozenset(result)

    def is_a(self, name: str, family: str) -> bool:
        """Test declared transitive membership, without adding path segments."""
        return name in self.roots and (name == family or family in self._ancestors(name))

    def descendants(self, family: str) -> tuple[str, ...]:
        """Concrete Portfolio nouns admitted through a named family."""
        return tuple(sorted(
            name for name in self.concrete_record_types
            if name != family and self.is_a(name, family)
        ))

    @classmethod
    def from_ontology(cls, path: str | Path | None = None, *, content: bytes | None = None) -> "SemanticPathModel":
        source = Path(path) if path is not None else ONTOLOGY_PATH
        roots: dict[str, _Node] = {}
        stack: list[tuple[int, _Node]] = []
        record_types: set[str] = set()
        domain_owner: tuple[int, _Node, str] | None = None

        # A content-keyed caller can parse exactly the bytes it fingerprinted.
        text = source.read_text(encoding="utf-8") if content is None else content.decode("utf-8")
        for source_line in text.splitlines():
            line = source_line.split("#", 1)[0].rstrip()
            if not line:
                continue
            indent = len(line) - len(line.lstrip())
            if domain_owner is not None:
                domain_indent, owner, domain_kind = domain_owner
                declared = getattr(owner, domain_kind)
                if indent > domain_indent:
                    match = _DOMAIN.fullmatch(line)
                    if match is None:
                        raise ValueError("parameter domains require keyed identifier lists")
                    values = tuple(value.strip() for value in match.group(2).split(",")) if match.group(2).strip() else ()
                    if ((not values and domain_kind == "domains") or len(values) != len(set(values))
                        or any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", value) for value in values)
                        or match.group(1) in declared):
                        raise ValueError("parameter domains must be nonempty, unique identifier lists")
                    declared[match.group(1)] = values
                    continue
                if not declared:
                    raise ValueError("parameter domains must declare at least one key")
                domain_owner = None
            while stack and stack[-1][0] >= indent:
                stack.pop()
            record_reference = _RECORD_REFERENCE.match(line)
            if record_reference and stack and stack[0][1].name == "portfolio":
                record_types.add(record_reference.group(1))
            declaration = _DECLARATION.match(line)
            if declaration:
                indent = len(declaration.group("indent"))
                name = declaration.group("name")
                node_type = _FieldNode if declaration.group("open") == "[" else _Node
                node = node_type(name, dynamic="{" in name)
                if stack:
                    stack[-1][1].children.append(node)
                elif indent == 0:
                    # Reusable quantities (distance, redshift) are scalar roots
                    # with metadata children. Edge attributes are not roots.
                    roots[name] = node
                stack.append((indent, node))
                continue
            if stack and line.strip() == "type: array":
                stack[-1][1].is_array = True
            if stack and line.strip().startswith("unit:"):
                stack[-1][1].unit = line.partition(":")[2].strip().strip("'\"")
            if stack and line.strip() == "items:":
                node = _Node("")
                stack[-1][1].items = node
                stack.append((indent, node))
                continue
            if stack and line.strip() in {"domains:", "producer_domains:"}:
                if stack[-1][1].parameter is None:
                    raise ValueError("domains belong to an ontology path parameter")
                kind = line.strip()[:-1]
                if kind == "producer_domains" and stack[-1][1].parameter != "band":
                    raise ValueError("producer_domains belong to a band parameter")
                domain_owner = (indent, stack[-1][1], kind)
                continue
            reference = _REFERENCE.match(line)
            if reference and stack:
                stack[-1][1].references.append(reference.group(1))
            family = _FAMILY.match(line)
            if family and len(stack) == 1:
                stack[0][1].parents.append(family.group(1))
            if line.strip() == "abstract: true" and len(stack) == 1:
                stack[0][1].abstract = True

        if domain_owner is not None and not getattr(domain_owner[1], domain_owner[2]):
            raise ValueError("parameter domains must declare at least one key")
        return cls(roots, frozenset(record_types))

    def _children(self, node: _Node, seen: frozenset[str] = frozenset()) -> list[_Node]:
        children = list(node.children)
        if node.items is not None:
            # Array elements do not introduce an 'items' semantic path segment.
            children.extend(self._children(node.items, seen))
        for reference in node.references:
            if reference in seen:
                continue
            target_name = reference
            if reference.startswith("_") and reference not in self.roots:
                target_name = reference[1:]
            target = self.roots.get(target_name)
            if target is None:
                continue
            if reference.startswith("_"):
                children.extend(self._children(target, seen | {reference}))
            else:
                children.append(target)
        return children

    def canonical_path(self, semantic_path: str) -> str:
        """Canonicalize fixed keys while preserving parameter values and slugs.

        Fixed children take precedence over dynamic children, as in path lookup.
        Unknown suffixes stay untouched for the ordinary path validator to reject.
        """
        head, *components = semantic_path.split(".")
        noun, at, qualifier = head.partition("@")
        roots = [node for name, node in self.roots.items() if name.casefold() == noun.casefold()]
        if not roots:
            return semantic_path
        result = [roots[0].name + (at + qualifier if at else "")]
        nodes = roots
        for index, component in enumerate(components):
            children = [child for node in nodes for child in self._children(node)]
            fixed = [child for child in children if not child.dynamic and child.name.casefold() == component.casefold()]
            names = {child.name for child in fixed}
            if len(names) > 1:
                raise ValueError(f"ambiguous fixed ontology key {component!r}")
            nodes = fixed or [child for child in children if child.dynamic]
            if not nodes:
                result.extend(components[index:])
                break
            # A placeholder names an ontology parameter, rather than its value.
            if fixed:
                component = next(iter(names))
            elif component.startswith("{"):
                placeholders = {node.name for node in nodes if node.name.casefold() == component.casefold()}
                if len(placeholders) == 1:
                    component = next(iter(placeholders))
            result.append(component)
        return ".".join(result)

    def _path_nodes(self, semantic_path: str) -> tuple[_Node, ...]:
        if (renamed_quantity_path(semantic_path) or renamed_output_path(semantic_path)
            or retired_quantity_path(semantic_path)):
            return ()
        head, *components = semantic_path.split(".")
        if "@" in head:
            parts = head.split("@")
            if (len(parts) != 2 or not 1 <= len(parts[1].split(":")) <= 2
                or not all(parts[1].split(":"))):
                return ()
        root = self.roots.get(head.split("@", 1)[0])
        if root is None:
            return ()
        nodes = [root]
        for component in components:
            children = [child for node in nodes for child in self._children(node)]
            nodes = ([child for child in children if child.name == component]
                     or [child for child in children if child.dynamic])
        return tuple(nodes)

    def array_boundaries(self, semantic_path: str) -> tuple[str, ...]:
        """Return declared array prefixes, preserving the caller's qualifiers."""
        components = semantic_path.split(".")
        result = []
        for index in range(1, len(components) + 1):
            prefix = ".".join(components[:index])
            if any(node.is_array for node in self._path_nodes(prefix)):
                result.append(prefix)
        return tuple(result)

    def field_unit(self, semantic_path: str) -> str | None:
        """Resolve one declared scalar unit, including reusable quantity references."""
        def units(node, seen):
            if node.unit is not None:
                return {node.unit}
            result = set()
            for name in node.references:
                target = name if name in self.roots else name.removeprefix("_")
                if target in self.roots and target not in seen:
                    result.update(units(self.roots[target], seen | {target}))
            return result

        if not self.is_scalar_path(semantic_path):
            return None
        path = semantic_path
        while "." in path:
            declared = {unit for node in self._path_nodes(path) for unit in units(node, set())}
            if declared:
                return next(iter(declared)) if len(declared) == 1 else None
            path = path.rsplit(".", 1)[0]
        return None

    def parameter_scopes(self, semantic_path: str) -> tuple[tuple[str, str], ...]:
        """Keep each parameter attached to its path, rather than a global name."""
        result = []
        components = semantic_path.split(".")
        for index in range(1, len(components) + 1):
            prefix = ".".join(components[:index])
            for node in self._path_nodes(prefix):
                if node.parameter is not None and (prefix, node.parameter) not in result:
                    result.append((prefix, node.parameter))
        return tuple(result)

    def parameter_domain(self, parameter_path: str, origin: str, *, producer: str | None = None) -> tuple[str, ...] | None:
        key, attribute = (origin, "domains") if producer is None else (producer, "producer_domains")
        domains = {getattr(node, attribute)[key] for node in self._path_nodes(parameter_path)
                   if key in getattr(node, attribute)}
        if len(domains) > 1:
            raise ValueError(f"ambiguous parameter domain at {parameter_path!r}")
        return next(iter(domains), None)

    def is_scalar_path(self, semantic_path: str) -> bool:
        return any(isinstance(node, _FieldNode) and not node.is_array
                   for node in self._path_nodes(semantic_path))

    def parameter_origins(self, parameter_path: str) -> tuple[str, ...]:
        return tuple(sorted({origin for node in self._path_nodes(parameter_path)
                             for origin in node.domains}))

    def validate_fixed_bands(self, semantic_path: str, origins: tuple[str, ...] = ()) -> None:
        """Check fixed filter values against the applicable authored domains."""
        bands = tuple(dict.fromkeys(
            prefix.rsplit(".", 1)[-1] for prefix, parameter in self.parameter_scopes(semantic_path)
            if parameter == "band" and not prefix.rsplit(".", 1)[-1].startswith("{")
        ))
        if not bands:
            return
        head = semantic_path.partition(".")[0]
        noun, _, qualifier = head.partition("@")
        producer = qualifier.partition(":")[0]
        parameter_path = "photometry.{band}"
        if noun == "crossmatch":
            if not producer:
                return
            domains = (self.parameter_domain(parameter_path, "", producer=producer),)
            scope = producer
        else:
            if producer in self.parameter_origins(parameter_path):
                origins = (producer,)
            domains = tuple(self.parameter_domain(parameter_path, origin) for origin in origins)
            scope = ", ".join(origins)
        if not domains or any(domain is None for domain in domains):
            return
        declared = tuple(dict.fromkeys(band for domain in domains for band in domain))
        for band in bands:
            if band not in declared:
                allowed = ", ".join(declared) or "none"
                raise ValueError(f"band {band!r} is outside the declared domain for {scope} "
                                 f"in {semantic_path!r} (declared bands: {allowed})")

    def is_valid_element_path(self, collection_path: str, relative_path: str) -> bool:
        """Validate against declared items, never another Portfolio record."""
        if (retired_quantity_path(collection_path + "." + relative_path)
            or renamed_quantity_path(collection_path + "." + relative_path)
            or renamed_output_path(collection_path + "." + relative_path)
            or not relative_path or "@" in relative_path
            or relative_path.split(".", 1)[0] in self.record_types):
            return False
        nodes = [node.items for node in self._path_nodes(collection_path)
                 if node.is_array and node.items is not None]
        for component in relative_path.split("."):
            children = [child for node in nodes for child in self._children(node)]
            nodes = ([child for child in children if child.name == component]
                     or [child for child in children if child.dynamic])
        return bool(nodes)

    def is_valid(self, semantic_path: str) -> bool:
        """Return whether *semantic_path* can be composed from the ontology."""
        if (renamed_quantity_path(semantic_path) or renamed_output_path(semantic_path)
            or retired_quantity_path(semantic_path)):
            return False
        head, separator, tail = semantic_path.partition(".")
        record_type, at, provider = head.partition("@")
        provider_parts = provider.split(":")
        if (
            head.count("@") != 1
            or not at
            or len(provider_parts) not in (1, 2)
            or not all(provider_parts)
            or record_type not in self.concrete_record_types
            or not tail
        ):
            return False
        nodes = self._children(self.roots[record_type])
        for component in tail.split("."):
            matches = ([node for node in nodes if not node.dynamic and node.name == component]
                       or [node for node in nodes if node.dynamic])
            if not matches:
                return False
            nodes = [child for match in matches for child in self._children(match)]
        return True
