"""Build a validated English NLP -> DSL fine-tuning set offline.

The generator is deliberately independent of Ollama/OpenAI.  DSL candidates are
constructed from registered broker/survey/product combinations, then accepted only
when the grammar, semantic validator, capability graph, and planner all agree
that the result is executable as a one-off query or a batch poll.  The emitted JSONL contains no AST or registry
metadata: only a user request and its canonical DSL answer.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import cache
import json
from pathlib import Path
import random
import re
from typing import Callable

from alertissimo.api import _monitor_window, validate_dsl
from alertissimo.data_layer.runtime.capability_graph import CapabilityGraph, build_capability_graph
from alertissimo.dsl.surface import SurfaceScript
from alertissimo.orchestration.ir import ExportStep, MonitorStep, NotifyStep
from alertissimo.orchestration.planner import PlanningError, plan_workflow


HERE = Path(__file__).resolve().parent
DEFAULT_OUTPUT = HERE.parent / "dataset" / "nlp_finetune_train.jsonl"


@dataclass(frozen=True)
class Variant:
    """One DSL family with a natural-language renderer."""

    build_dsl: Callable[[str, tuple[float, float, str]], str]
    request: Callable[[str, tuple[float, float, str]], str]
    origin: str
    broker: str
    products: tuple[str, ...]
    ids: tuple[str, ...]
    needs_coordinates: bool = False


ZTFS = (
    "ZTF18acurdih",
    "ZTF18abbuksn",
    "ZTF19aabcedf",
    "ZTF20aafqubg",
    "ZTF20acpwljl",
    "ZTF21abfmbix",
    "ZTF22abcdefg",
)
LSSTS = (
    "313936986529333309",
    "170587117485817955",
    "313761042336317573",
    "170587117485817955",
)
COORDINATES = (
    (124.87996, -6.02050, "5arcsec"),
    (210.25, -12.5, "2arcsec"),
    (15.75, 22.1, "30arcsec"),
    (305.58223, -18.79092, "1arcsec"),
    (150.12452, 0.87758, "300arcsec"),
)


def _object_lightcurve(origin: str, broker: str, product: str = "lightcurve") -> Variant:
    def dsl(identifier: str, _coord: tuple[float, float, str]) -> str:
        return f"object {identifier} from {origin} via {broker}\nfetch {product} via {broker}"

    def request(identifier: str, _coord: tuple[float, float, str]) -> str:
        article = "the " if product == "lightcurve" else "its "
        noun = "light curve" if product == "lightcurve" else product
        return f"Retrieve {article}{noun} for {origin.upper()} object {identifier} through {broker.title()}."

    ids = LSSTS if origin == "lsst" else ZTFS
    return Variant(dsl, request, origin, broker, (product,), ids)


def _object_crossmatch_lightcurve() -> Variant:
    def dsl(identifier: str, _coord: tuple[float, float, str]) -> str:
        return (
            f"object {identifier} from ztf via antares\n"
            "fetch crossmatch from gaia_dr3 via antares\n"
            "fetch lightcurve via antares"
        )

    def request(identifier: str, _coord: tuple[float, float, str]) -> str:
        return f"Find ZTF object {identifier} through Antares and return its Gaia DR3 crossmatch and light curve."

    return Variant(dsl, request, "ztf", "antares", ("crossmatch", "lightcurve"), ZTFS)


def _cone_latest(
    origin: str, broker: str, latest: int, *, within: str | None = None, oldest_first: bool = False,
) -> Variant:
    def dsl(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        lines = [f"objects from {origin} via {broker}", f"inside ({ra:g}, {dec:g}, {radius})"]
        if within is not None:
            lines.append(f"within {within}")
        lines.append(f"latest {latest}")
        if oldest_first:
            lines.append("order by summary.time.last_mjd asc")
        return "\n".join(lines)

    def request(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        request = (f"Find the latest {latest} {origin.upper()} objects through {broker.title()} "
                   f"within {radius} of RA {ra:g} degrees and Dec {dec:g} degrees")
        if within is not None:
            request += f" with a detection in the last {within}"
        request += "."
        if oldest_first:
            request += " Sort the selected objects by last observation, earliest first."
        return request

    ids = LSSTS if origin == "lsst" else ZTFS
    return Variant(dsl, request, origin, broker, (), ids, needs_coordinates=True)


def _cone_with_classification() -> Variant:
    def dsl(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        return (
            f"objects from ztf via alerce\ninside ({ra:g}, {dec:g}, {radius})\n"
            "fetch classification via alerce\nfilter classification.best.class exists"
        )

    def request(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        return (f"Find ZTF objects on ALeRCE within {radius} of RA {ra:g}, Dec {dec:g}. "
                "Fetch their classifications and keep objects with a reported best class.")

    return Variant(dsl, request, "ztf", "alerce", ("classification",), ZTFS, needs_coordinates=True)


def _cone_lightcurves() -> Variant:
    def dsl(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        return (
            f"objects from ztf via fink\ninside ({ra:g}, {dec:g}, {radius})\n"
            "fetch lightcurve via fink\nfetch lightcurve via lasair"
        )

    def request(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        return f"Search Fink for ZTF objects within {radius} of RA {ra:g} degrees and Dec {dec:g} degrees, then return their light curves from Fink and Lasair."

    return Variant(dsl, request, "ztf", "fink", ("lightcurve",), ZTFS, needs_coordinates=True)


def _filter_quality() -> Variant:
    def dsl(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        return (
            f"objects from ztf via fink\ninside ({ra:g}, {dec:g}, {radius})\n"
            "fetch measurement via fink\n"
            "filter any measurement@ztf:fink.quality.real_bogus >= 0.8"
        )

    def request(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        return (
            f"Find ZTF objects from Fink within {radius} of RA {ra:g} and Dec {dec:g} "
            "and keep objects with at least one detection whose real-bogus score is at least 0.8."
        )

    return Variant(dsl, request, "ztf", "fink", (), ZTFS, needs_coordinates=True)


def _where_classification() -> Variant:
    def dsl(_identifier: str, _coord: tuple[float, float, str]) -> str:
        return (
            "objects from ztf via alerce\n"
            "fetch classification via alerce\n"
            'filter classification@alerce.best.class = "SN" and '
            "classification@alerce.best.probability >= 0.5"
        )

    def request(_identifier: str, _coord: tuple[float, float, str]) -> str:
        return "Find ALeRCE ZTF objects classified as SN with probability at least 0.5."

    return Variant(dsl, request, "ztf", "alerce", (), ZTFS)


def _match_position() -> Variant:
    def dsl(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        return (
            f"objects from ztf via alerce as optical\ninside ({ra:g}, {dec:g}, {radius})\n"
            f"objects from lsst via alerce as rubin\ninside ({ra:g}, {dec:g}, {radius})\n"
            "match optical, rubin where optical inside 1arcsec of rubin"
        )

    def request(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        return (
            f"Find LSST and ZTF objects through ALeRCE within {radius} of RA {ra:g}, "
            "Dec {dec:g}, retaining only positional matches within 1 arcsecond."
        ).format(ra=ra, dec=dec)

    return Variant(dsl, request, "ztf", "alerce", (), ZTFS, needs_coordinates=True)


def _order_latest() -> Variant:
    def dsl(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        return (
            f"objects from ztf via alerce\ninside ({ra:g}, {dec:g}, {radius})\n"
            "latest 10\norder by summary.time.last_mjd desc"
        )

    def request(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        return (
            f"Return the 10 most recent ALeRCE ZTF objects within {radius} of "
            f"RA {ra:g} and Dec {dec:g}, ordered by latest observation first."
        )

    return Variant(dsl, request, "ztf", "alerce", (), ZTFS, needs_coordinates=True)


def _object_product_combo(
    origin: str,
    broker: str,
    requirements: tuple[tuple[str, str], ...],
) -> Variant:
    def dsl(identifier: str, _coord: tuple[float, float, str]) -> str:
        lines = [f"object {identifier} from {origin} via {broker}"]
        lines.extend(f"fetch {product} via {provider}" for product, provider in requirements)
        return "\n".join(lines)

    def request(identifier: str, _coord: tuple[float, float, str]) -> str:
        products = " and ".join(
            f"{product.replace('lightcurve', 'light curve')} from {provider.title()}"
            for product, provider in requirements
        )
        return f"Look up {origin.upper()} object {identifier} on {broker.title()} and retrieve {products}."

    ids = LSSTS if origin == "lsst" else ZTFS
    return Variant(dsl, request, origin, broker, (), ids)


def _multisurvey_cone() -> Variant:
    def dsl(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        return f"objects from lsst, ztf via alerce\ninside ({ra:g}, {dec:g}, {radius})\nlatest 5"

    def request(_identifier: str, coord: tuple[float, float, str]) -> str:
        ra, dec, radius = coord
        return f"Through ALeRCE, find the latest 5 objects from LSST or ZTF within {radius} of RA {ra:g} degrees and Dec {dec:g} degrees."

    return Variant(dsl, request, "ztf", "alerce", (), ZTFS, needs_coordinates=True)


def _variants() -> tuple[Variant, ...]:
    return (
        _object_lightcurve("ztf", "antares"),
        _object_lightcurve("ztf", "alerce"),
        _object_lightcurve("ztf", "fink"),
        _object_lightcurve("ztf", "lasair"),
        _object_lightcurve("lsst", "fink"),
        _object_lightcurve("lsst", "alerce"),
        _object_lightcurve("lsst", "lasair"),
        _object_lightcurve("ztf", "fink", "classification"),
        _object_crossmatch_lightcurve(),
        _cone_latest("ztf", "alerce", 3),
        _cone_latest("lsst", "lasair", 5),
        _multisurvey_cone(),
        _cone_lightcurves(),
        _filter_quality(),
        _where_classification(),
        _match_position(),
        _order_latest(),
        _object_product_combo("ztf", "fink", (("lightcurve", "alerce"), ("crossmatch", "antares"))),
        _object_product_combo("ztf", "alerce", (("lightcurve", "fink"), ("classification", "alerce"))),
        _object_product_combo("lsst", "alerce", (("lightcurve", "fink"), ("crossmatch", "antares"))),
        _object_product_combo("lsst", "lasair", (("lightcurve", "fink"), ("classification", "lasair"))),
        # Families present in the checked-in v42 corpus but absent from its generator.
        _cone_latest("lsst", "lasair", 10, oldest_first=True),
        _cone_with_classification(),
        _cone_latest("ztf", "alerce", 5, within="30d"),
    )


def _record_exists(graph: CapabilityGraph, variant: Variant) -> bool:
    return all(
        graph.query_records(
            broker=variant.broker,
            origin=variant.origin,
            semantic_record_noun=product,
        )
        for product in variant.products
    )


def _formulations(dsl: str, canonical: str, *, curated: bool) -> tuple[str, ...]:
    """Return about 100 English phrasings for one canonical DSL.

    The inner sentences are hand-written semantic paraphrases.  The outer
    request frames add natural, low-information context that occurs in real
    chat requests while preserving every astronomy argument.  This gives the
    model much more linguistic coverage without inventing a second DSL target.
    """

    def expand(base: tuple[str, ...]) -> tuple[str, ...]:
        frames = (
            "Astronomy request: {sentence}",
            "Please handle this request: {sentence}",
            "For my analysis, {sentence}",
            "As a follow-up task, {sentence}",
            "I am investigating a transient: {sentence}",
            "For the current observation, {sentence}",
            "In this search, {sentence}",
            "For this catalog query, {sentence}",
            "In the current workflow, {sentence}",
            "The requested operation is: {sentence}",
        )
        unique_base = tuple(dict.fromkeys(base))
        if len(unique_base) == 1:
            sentence = unique_base[0].rstrip(".!?")
            sentence = sentence[:1].lower() + sentence[1:]
            suffixes = (
                "", " for this investigation", " for the current search",
                " from the broker data", " with the requested constraints",
                " as a catalog query", " for follow-up analysis",
                " using the available alert records", " for this transient search",
                " while preserving the stated limits",
            )
            unique_base = tuple(f"{sentence}{suffix}." for suffix in suffixes)
        expanded = tuple(
            frame.format(sentence=sentence)
            for frame in frames
            for sentence in unique_base
        )
        # Keep the first 100 deterministic examples for every DSL group.  The
        # generator later performs a final (request, DSL) deduplication too.
        return tuple(dict.fromkeys(expanded))[:100]

    if curated:
        return expand((canonical,))

    first, *clauses = dsl.splitlines()
    if "\nfilter any measurement@ztf:fink.quality.real_bogus" in dsl:
        match = re.search(
            r"inside \(([^,]+), ([^,]+), ([^)]+)\)", dsl
        )
        assert match is not None
        ra, dec, radius = match.groups()
        return expand((
            f"Find Fink ZTF objects in a {radius} cone at ({ra}, {dec}) with any detection having real-bogus >= 0.8.",
            f"Keep ZTF objects from Fink within {radius} of RA {ra}, Dec {dec} if at least one detection has a real-bogus score of 0.8 or more.",
            f"Search Fink for ZTF sources within {radius} of ({ra}, {dec}) and keep each source with a detection rated at least 0.8 real-bogus.",
            f"Query Fink in the {radius} cone at RA {ra}, Dec {dec}, selecting ZTF objects with one or more real-bogus scores of at least 0.8.",
            f"Return ZTF objects via Fink in the search cone ({ra}, {dec}, {radius}) whenever any detection reaches the 0.8 real-bogus threshold.",
            f"Use Fink to list ZTF objects within {radius} of ({ra}, {dec}) for which at least one detection has real-bogus >= 0.8.",
            f"Find ZTF candidates through Fink at RA {ra}, Dec {dec}, within {radius}, with a detection scoring at least 0.8 real-bogus.",
            f"Keep Fink ZTF objects in the {radius} cone around ({ra}, {dec}) that have any detection scoring 0.8 or higher.",
            f"Look up ZTF objects via Fink around ({ra}, {dec}) in a {radius} cone and require one detection with real-bogus of at least 0.8.",
            f"Show ZTF sources from Fink within {radius} of RA {ra}, Dec {dec}, keeping sources with a real-bogus score of 0.8 or more on at least one detection.",
        ))
    if "classification@alerce.best.class" in dsl:
        return expand((
            "Find ZTF objects from ALeRCE classified as SN with probability at least 0.5.",
            "Return ALeRCE ZTF sources whose best class is SN and whose confidence is 0.5 or higher.",
            "Search ALeRCE for ZTF objects with an SN classification supported by at least fifty percent probability.",
            "List ZTF candidates from ALeRCE when the predicted class is SN and the probability is >= 0.5.",
            "Using ALeRCE, find ZTF sources labeled SN with best-class probability no lower than 0.5.",
            "Give me ALeRCE ZTF objects identified as supernovae with classification confidence of one half or more.",
            "Query ALeRCE for ZTF objects where the best classification is SN and its probability reaches 0.5.",
            "Select ZTF objects from ALeRCE whose top classification is SN at confidence 0.5 or above.",
            "I need the ALeRCE ZTF candidates classified as SN with a best-probability threshold of 0.5.",
            "Show ZTF sources from ALeRCE for which the best class equals SN and the probability is at least 0.5.",
        ))
    if "\nmatch optical, rubin where optical inside 1arcsec of rubin" in dsl:
        match = re.search(
            r"inside \(([^,]+), ([^,]+), ([^)]+)\)", dsl
        )
        assert match is not None
        ra, dec, radius = match.groups()
        return expand((
            f"Find positional matches between LSST and ZTF through ALeRCE within {radius} of ({ra}, {dec}), using a 1arcsec match radius.",
            f"Search ALeRCE around RA {ra}, Dec {dec} within {radius} for LSST-ZTF pairs separated by at most 1 arcsecond.",
            f"Return LSST and ZTF objects from ALeRCE in the {radius} cone at ({ra}, {dec}) that match within 1arcsec.",
            f"Use ALeRCE to cross-match LSST with ZTF near ({ra}, {dec}), searching {radius} and allowing 1 arcsec positional separation.",
            f"Find linked LSST/ZTF sources via ALeRCE around RA {ra} and Dec {dec}, within {radius}, with a 1 arcsec position match.",
            f"Query the {radius} region centered at ({ra}, {dec}) for ALeRCE positional matches between LSST and ZTF inside 1arcsec.",
            f"List ALeRCE LSST-ZTF associations near ({ra}, {dec}) in a {radius} cone, keeping pairs within one arcsecond.",
            f"Look for LSST and ZTF counterparts through ALeRCE within {radius} of RA {ra}, Dec {dec}, matched at 1arcsec.",
            f"Find objects from both LSST and ZTF in ALeRCE near ({ra}, {dec}) and retain only 1 arcsec positional matches.",
            f"Search ALeRCE for LSST/ZTF position matches in a {radius} area at RA {ra}, Dec {dec}, with separation under 1arcsec.",
        ))
    if "order by summary.time.last_mjd desc" in dsl:
        match = re.search(
            r"inside \(([^,]+), ([^,]+), ([^)]+)\)", dsl
        )
        assert match is not None
        ra, dec, radius = match.groups()
        return expand((
            f"Return the 10 newest ALeRCE ZTF objects within {radius} of RA {ra}, Dec {dec}, ordered by latest observation first.",
            f"Search ALeRCE for ZTF objects around ({ra}, {dec}) within {radius} and sort the latest ten by descending last-observation time.",
            f"List ten recent ZTF sources from ALeRCE in the {radius} cone at ({ra}, {dec}), newest first.",
            f"Use ALeRCE to find the latest 10 ZTF objects near RA {ra}, Dec {dec}, limited to {radius} and ordered by last MJD descending.",
            f"Get the ten most recently observed ALeRCE ZTF objects within {radius} of ({ra}, {dec}).",
            f"Query the {radius} sky region centered at RA {ra}, Dec {dec} for ten ZTF objects, sorting by most recent observation.",
            f"Return up to 10 ZTF candidates through ALeRCE in a {radius} cone at ({ra}, {dec}), with newest records first.",
            f"Find the latest ten ALeRCE ZTF sources no farther than {radius} from ({ra}, {dec}) and order them by last observation descending.",
            f"Show ten ZTF objects from ALeRCE near RA {ra}, Dec {dec}, within {radius}, ranked from newest to oldest.",
            f"For the ALeRCE search centered on ({ra}, {dec}) with radius {radius}, return the ten most recent ZTF objects first.",
        ))
    if first.startswith("object "):
        _, identifier, _, origin, _, broker = first.split()
        if clauses == ["fetch crossmatch from gaia_dr3 via antares", "fetch lightcurve via antares"]:
            return expand((
                f"Find {origin.upper()} object {identifier} through {broker.title()} and return its Gaia DR3 match and light curve.",
                f"Look up {identifier} from {origin.upper()} using {broker.title()}, including the Gaia DR3 crossmatch and light curve.",
                f"For {origin.upper()} source {identifier}, get the Gaia DR3 crossmatch and the light curve via {broker.title()}.",
                f"Use {broker.title()} to retrieve {origin.upper()} object {identifier} with its Gaia DR3 counterpart and light curve.",
                f"Return the Gaia DR3 counterpart and light curve for {origin.upper()} object {identifier}, using {broker.title()}.",
                f"For {origin.upper()} object {identifier}, obtain the Gaia DR3 crossmatch plus light curve with {broker.title()}.",
                f"I need the Gaia DR3 match and light curve for {origin.upper()} source {identifier} from {broker.title()}.",
                f"Fetch {origin.upper()} object {identifier} via {broker.title()} and include Gaia DR3 matching and light-curve data.",
                f"Can {broker.title()} return the Gaia DR3 counterpart and light curve associated with {origin.upper()} object {identifier}?",
                f"Retrieve both Gaia DR3 matching information and the light curve for {identifier} through {broker.title()}.",
            ))
        if clauses == [f"fetch classification via {broker}"]:
            return expand((
                f"Find {origin.upper()} object {identifier} in {broker.title()} and return its classification.",
                f"Retrieve the classification of {origin.upper()} source {identifier} through {broker.title()}.",
                f"Using {broker.title()}, look up {identifier} from {origin.upper()} and get its class.",
                f"Return the {broker.title()} classification for {origin.upper()} object {identifier}.",
                f"What classification does {broker.title()} provide for {origin.upper()} object {identifier}?",
                f"Get the class assigned by {broker.title()} to {origin.upper()} object {identifier}.",
                f"For {identifier} from {origin.upper()}, retrieve the classification supplied by {broker.title()}.",
                f"Look up the {broker.title()} class for {origin.upper()} source {identifier}.",
                f"Please return {origin.upper()} object {identifier}'s classification from {broker.title()}.",
                f"Which classification does {broker.title()} report for {identifier}?",
            ))
        if clauses != [f"fetch lightcurve via {broker}"]:
            return expand((canonical,))
        return expand((
            f"Get the light curve for {origin.upper()} object {identifier} from {broker.title()}.",
            f"Retrieve {origin.upper()} source {identifier}'s light curve through {broker.title()}.",
            f"Using {broker.title()}, return the light curve of {origin.upper()} object {identifier}.",
            f"Look up {identifier} in {broker.title()} and provide its {origin.upper()} light curve.",
            f"Please fetch {origin.upper()} object {identifier}'s light curve from {broker.title()}.",
            f"From {broker.title()}, obtain the time-series light curve of {origin.upper()} source {identifier}.",
            f"I need the {origin.upper()} light curve associated with {identifier}; use {broker.title()}.",
            f"Can you return the light curve for {origin.upper()} object {identifier} via {broker.title()}?",
            f"Query {broker.title()} for the light curve belonging to {origin.upper()} object {identifier}.",
            f"Provide all available light-curve data for {identifier} from {broker.title()}.",
        ))

    if any(clause.startswith(("within ", "order by ", "filter ")) for clause in clauses):
        return expand((canonical,))

    match = re.search(r"objects from (.+?) via (\w+)\ninside \(([^,]+), ([^,]+), ([^)]+)\)", dsl)
    if match:
        origins, broker, ra, dec, radius = match.groups()
        origin_words = " and ".join(item.upper() for item in origins.split(", "))
        limit = re.search(r"(?m)^latest (\d+)$", dsl)
        number = limit.group(1) if limit else None
        latest = f"the latest {number} " if number else ""
        products = " Return their light curves from Fink and Lasair." if "fetch lightcurve" in dsl else ""
        return expand((
            f"Find {latest}{origin_words} objects through {broker.title()} within {radius} of RA {ra} degrees and Dec {dec} degrees.{products}",
            f"Search {broker.title()} for {latest}{origin_words} sources around ({ra}, {dec}) with a {radius} radius.{products}",
            f"Return {latest}{origin_words} objects from {broker.title()} inside a {radius} cone centered at RA {ra}, Dec {dec}.{products}",
            f"Using {broker.title()}, list {latest}{origin_words} objects no farther than {radius} from RA {ra} degrees and Dec {dec} degrees.{products}",
            f"Give me {latest}{origin_words} sources from {broker.title()} near ({ra}, {dec}), within {radius}.{products}",
            f"Query {broker.title()} for {latest}{origin_words} objects centered on RA {ra}, Dec {dec}, with a {radius} search radius.{products}",
            f"Find {latest}{origin_words} sources in a {radius} cone at ({ra}, {dec}) using {broker.title()}.{products}",
            f"Return {latest}{origin_words} objects near RA {ra} degrees and Dec {dec} degrees, no more than {radius} away, via {broker.title()}.{products}",
            f"Use {broker.title()} to search a {radius} region around ({ra}, {dec}) for {latest}{origin_words} objects.{products}",
            f"I need {latest}{origin_words} objects from {broker.title()} within {radius} of the sky position RA {ra}, Dec {dec}.{products}",
        ))
    return expand((canonical,))



# Runnable DSL showcase programs, paired with their scientific requests.
_SHOWCASE_OBJECT = 'objects ZTF18abbuksn from ztf via alerce'
_ALERCE_CURVE = 'fetch lightcurve via alerce'
_SHOWCASE_PAIR = 'objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce'
_FINK_CURVE = 'fetch lightcurve via fink'
_DERIVED_CURVE = 'derive lightcurve using photometry_v1'
_SHOWCASE_CONE = 'inside (120, -6, 5arcsec)'

_SHOWCASE_EXAMPLES = (
    (
        'Look up ZTF18abbuksn on ALeRCE as a ZTF object.',
        "\n".join((
            _SHOWCASE_OBJECT,
        )),
    ),
    (
        'Look up ZTF18abbuksn on ALeRCE as a ZTF object and retrieve its ALeRCE light curve.',
        "\n".join((
            _SHOWCASE_OBJECT,
            _ALERCE_CURVE,
        )),
    ),
    (
        'Retrieve ALeRCE measurements for ZTF object ZTF18abbuksn after looking it up on ALeRCE.',
        "\n".join((
            _SHOWCASE_OBJECT,
            'fetch measurement via alerce',
        )),
    ),
    (
        'Retrieve the ALeRCE light curve for ZTF18abbuksn, requiring its forced-photometry points, from an ALeRCE ZTF lookup.',
        "\n".join((
            _SHOWCASE_OBJECT,
            'fetch lightcurve.forced_photometry_points via alerce',
        )),
    ),
    (
        'Look up ZTF18abbuksn on ALeRCE as a ZTF object and keep it only if at least one detection is reported.',
        "\n".join((
            _SHOWCASE_OBJECT,
            'fetch summary via alerce',
            'filter summary.detection_count >= 1',
        )),
    ),
    (
        'Get the ALeRCE light curve for ZTF18abbuksn from ALeRCE ZTF and require at least one point in that curve.',
        "\n".join((
            _SHOWCASE_OBJECT,
            _ALERCE_CURVE,
            'filter count(lightcurve@ztf:alerce.points) >= 1',
        )),
    ),
    (
        'Look up ALeRCE ZTF object ZTF18abbuksn and request an ALeRCE light curve whose forced-photometry points exist.',
        "\n".join((
            _SHOWCASE_OBJECT,
            _ALERCE_CURVE,
            'filter lightcurve@ztf:alerce.forced_photometry_points exists',
        )),
    ),
    (
        'For ZTF18abbuksn on ALeRCE ZTF, get its ALeRCE light curve and require at least one g-band upper limit before MJD 60000.5 and one g-band non-limit point at or after that time.',
        "\n".join((
            _SHOWCASE_OBJECT,
            _ALERCE_CURVE,
            'filter (count(lightcurve@ztf:alerce.points where photometry.g.upper_limit = true and time.mjd < 60000.5) >= 1',
            'and count(lightcurve@ztf:alerce.points where photometry.g.upper_limit = false and time.mjd >= 60000.5) >= 1)',
        )),
    ),
    (
        'Look up ZTF20aaaaaaa and ZTF20bbbbbbb on ALeRCE ZTF and get their Fink light curves. Keep objects with at least five non-upper-limit measurements with a PSF magnitude in each of g and r.',
        "\n".join((
            _SHOWCASE_PAIR,
            _FINK_CURVE,
            'filter for every {band} in [g, r]: (count(lightcurve@ztf:fink.points where photometry.{band}.psf.mag exists and photometry.{band}.upper_limit = false) >= 5)',
        )),
    ),
    (
        'Look up ZTF20aaaaaaa and ZTF20bbbbbbb on ALeRCE ZTF. Retrieve their Fink light curves and keep only objects whose Fink light curve has at least ten points.',
        "\n".join((
            _SHOWCASE_PAIR,
            _FINK_CURVE,
            'filter count(lightcurve@ztf:fink.points) >= 10',
        )),
    ),
    (
        'Look up ZTF20aaaaaaa and ZTF20bbbbbbb on ALeRCE ZTF, with Fink light curves. Keep an object if its minimum PSF magnitude is below 19 in either g or r.',
        "\n".join((
            _SHOWCASE_PAIR,
            _FINK_CURVE,
            'filter for any {band} in [g, r]: (any lightcurve@ztf:fink.points.photometry.{band}.psf.mag < 19)',
        )),
    ),
    (
        'Look up ZTF20aaaaaaa and ZTF20bbbbbbb on ALeRCE ZTF with Fink light curves. Keep objects with at least five points with a PSF magnitude in g, or at least five with a PSF magnitude in r.',
        "\n".join((
            _SHOWCASE_PAIR,
            _FINK_CURVE,
            'filter count(lightcurve@ztf:fink.points where photometry.g.psf.mag exists) >= 5 or count(lightcurve@ztf:fink.points where photometry.r.psf.mag exists) >= 5',
        )),
    ),
    (
        'Find ZTF18abbuksn on ALeRCE ZTF, retrieve its ALeRCE light curve and derive the photometry_v1 light-curve products from it.',
        "\n".join((
            _SHOWCASE_OBJECT,
            _ALERCE_CURVE,
            _DERIVED_CURVE,
        )),
    ),
    (
        'Find ZTF18abbuksn on ALeRCE ZTF, get its ALeRCE light curve and derive photometry_v1 products. Keep it if at least one derived g-band magnitude rate is negative.',
        "\n".join((
            _SHOWCASE_OBJECT,
            _ALERCE_CURVE,
            _DERIVED_CURVE,
            'filter count(lightcurve@photometry_v1:alertissimo.magnitude_rate_points where photometry.g.mag.rate < 0) >= 1',
        )),
    ),
    (
        'For ZTF18abbuksn on ALeRCE ZTF get the ALeRCE light curve, run photometry_v1 and require at least one derived magnitude-rate point marked as coming from an upper limit.',
        "\n".join((
            _SHOWCASE_OBJECT,
            _ALERCE_CURVE,
            _DERIVED_CURVE,
            'filter count(lightcurve@photometry_v1:alertissimo.magnitude_rate_points where from_upper_limit = true) >= 1',
        )),
    ),
    (
        'Search Fink and ALeRCE for ZTF objects within 5 arcsec of RA 120 degrees and Dec -6 degrees.',
        "\n".join((
            'objects from ztf via fink, alerce',
            _SHOWCASE_CONE,
        )),
    ),
    (
        'Search Fink and ALeRCE for both Rubin and ZTF objects within 5 arcsec of RA 120 degrees and Dec -6 degrees.',
        "\n".join((
            'objects from lsst, ztf via fink, alerce',
            _SHOWCASE_CONE,
        )),
    ),
    (
        'Find ZTF objects via Fink and ALeRCE within 5 arcsec of RA 120 degrees, Dec -6 degrees, with a supernova best taxon confirmed by both discovery brokers.',
        "\n".join((
            'objects from ztf via fink, alerce',
            _SHOWCASE_CONE,
            'fetch classification via fink, alerce',
            'confirm by 2 where classification.best.taxon = "supernova"',
        )),
    ),
    (
        'Via ALeRCE, find the latest ZTF object within 1 arcsec of RA 124.87996115142856 degrees and Dec -6.0205001 degrees. If both Fink and Lasair know it, retrieve its Fink light curve.',
        "\n".join((
            'objects from ztf via alerce',
            'inside (124.87996115142856, -6.0205001, 1arcsec)',
            'latest 1',
            'confirm by 2 via fink, lasair',
            _FINK_CURVE,
        )),
    ),
    (
        'Look up ZTF20bbbbbbb and ZTF20aaaaaaa through ALeRCE ZTF. Sort by detection count ascending, then most recent observation MJD descending for ties.',
        "\n".join((
            'objects ZTF20bbbbbbb, ZTF20aaaaaaa from ztf via alerce',
            'order by summary.detection_count asc, summary.time.last_mjd desc',
        )),
    ),
    (
        'Look up ZTF18acurdih through ALeRCE, then find its ALeRCE Rubin counterparts within 1 arcsec.',
        "\n".join((
            'object ZTF18acurdih from ztf via alerce as optical',
            'objects from lsst via alerce as rubin',
            'match optical, rubin where optical inside 1arcsec of rubin',
        )),
    ),
    (
        'Look up ZTF20aafqubg through ANTARES ZTF. Get Gaia DR3 and AllWISE crossmatches and require Gaia G magnitude below 30 and AllWISE W1 PSF magnitude below 30.',
        "\n".join((
            'objects ZTF20aafqubg from ztf via antares',
            'fetch crossmatch from gaia_dr3 via antares',
            'fetch crossmatch from allwise via antares',
            'filter crossmatch@gaia_dr3:antares.photometry.G.mag < 30 AND crossmatch@allwise:antares.photometry.W1.psf.mag < 30',
        )),
    ),
)



_FROZEN_EXAMPLES = (
    (
        'Search ALeRCE ZTF within 5 arcsec of RA 120 and Dec -6 for objects first detected between MJD 58000 and 59000.',
        f'objects from ztf via alerce\n{_SHOWCASE_CONE}\nfirst within 2017-09-04T00:00:00Z, 2020-05-31T00:00:00Z',
    ),
    (
        'Find ZTF18abbuksn on ALeRCE ZTF and retrieve the ALeRCE light-curve classification. '
        'Keep it when any output has a supernova taxon and rank 2.',
        f'{_SHOWCASE_OBJECT}\nfetch classification from lc_classifier via alerce\n'
        'filter for any {output}: (classification@lc_classifier:alerce.assessment.{output}.taxon = "supernova" '
        'and classification@lc_classifier:alerce.assessment.{output}.rank = 2)',
    ),
    (
        'Look up ZTF20aaaaaaa and ZTF20bbbbbbb on ALeRCE ZTF, then keep objects whose Fink light curve '
        'has a maximum g-band PSF magnitude below 21.',
        f'{_SHOWCASE_PAIR}\n{_FINK_CURVE}\n'
        'filter every lightcurve@ztf:fink.points.photometry.g.psf.mag < 21',
    ),
    (
        'Get the Rubin image stamps for Fink object 170587117485817955 through Fink.',
        'object 170587117485817955 from lsst via fink\nfetch data_product via fink',
    ),
    (
        'Search ALeRCE ZTF within 5 arcsec of RA 120 and Dec -6 degrees for objects first detected in the past 10 days.',
        f'objects from ztf via alerce\n{_SHOWCASE_CONE}\nfirst within 10d',
    ),
    (
        'Look up ZTF20aaaaaaa through Fink ZTF and require existence votes from ALeRCE and its forced-photometry BHRF classifier.',
        'object ZTF20aaaaaaa from ztf via fink\n'
        'confirm by 2 via alerce, lc_classifier_bhrf_forced_phot:alerce',
    ),
    (
        'Find ZTF18abbuksn on ALeRCE ZTF and select it if the ALeRCE light-curve classifier best taxon is a supernova.',
        f'{_SHOWCASE_OBJECT}\n'
        'fetch classification from lc_classifier via alerce\n'
        'filter classification@lc_classifier:alerce.best.taxon = "supernova"',
    ),
    (
        'Get the Fink CATS classification for Rubin object 170587117485817955 on Fink. Require its SN_like output to map to a supernova taxon.',
        'object 170587117485817955 from lsst via fink\n'
        'fetch classification from cats via fink\n'
        'filter classification@cats:fink.assessment.SN_like.taxon = "supernova"',
    ),
    (
        'Get the Fink SNN classifications for ZTF21abfmbix from Fink ZTF and keep it if any paired SNN contest has an SN Ia positive-class taxon and probability at least 0.8.',
        'object ZTF21abfmbix from ztf via fink\nfetch classification from snn via fink\n'
        'filter for any {positive}, {reference}: (classification@snn:fink.contest.{positive}.taxon = "snia" '
        'and classification@snn:fink.contest.{positive}.{reference}.probability >= 0.8)',
    ),
    (
        'Retrieve the SNN classification of ZTF21abfmbix via Fink ZTF and require that every published SNN contest has a probability above 0.5.',
        'object ZTF21abfmbix from ztf via fink\nfetch classification from snn via fink\n'
        'filter for every {positive}, {reference}: '
        '(classification@snn:fink.contest.{positive}.{reference}.probability > 0.5)',
    ),
    (
        'Look up ZTF21abfmbix through Fink ZTF and retrieve the Fink SNN classification. Require at least 0.9 probability for SNIa versus nonIa.',
        'object ZTF21abfmbix from ztf via fink\nfetch classification from snn via fink\n'
        'filter classification@snn:fink.contest.SNIa.nonIa.probability >= 0.9',
    ),
    (
        'Look up ZTF18abbuksn through ALeRCE ZTF, retrieve its ALeRCE g-band MedianBRP summary feature and keep values at least zero.',
        f'{_SHOWCASE_OBJECT}\nfetch summary.photometry.g.feature.MedianBRP via alerce\n'
        'filter summary.photometry.g.feature.MedianBRP >= 0',
    ),
    (
        'Find ZTF18abbuksn in ALeRCE ZTF if its ALeRCE summary feature Timespan is above 900.',
        f'{_SHOWCASE_OBJECT}\nfetch summary.feature.Timespan via alerce\n'
        'filter summary@ztf:alerce.feature.Timespan > 900',
    ),
    (
        'Look up ZTF18abbuksn on ALeRCE ZTF with its ALeRCE image stamps.',
        f'{_SHOWCASE_OBJECT}\nfetch data_product via alerce',
    ),
    (
        'Find ZTF objects on ALeRCE within 5 arcsec of RA 120 and Dec -6 degrees, sorting closest to the cone centre first.',
        f'objects from ztf via alerce\n{_SHOWCASE_CONE}\n'
        'order by summary@alertissimo:alerce.separation.total asc',
    ),
    (
        'Check ALeRCE ZTF every hour for new detections of ZTF18abbuksn and email my address when any arrive.',
        f'{_SHOWCASE_OBJECT}\nmonitor batch 1h\nnotify email to me',
    ),
    (
        'Check Fink ZTF daily for newly reported objects with the anomaly flag set and append the results to fink-anomalies.jsonl.',
        'objects from ztf via fink\n'
        'fetch classification from anomaly_detection via fink\n'
        'filter classification@anomaly_detection:fink.assessment.anomaly.flag = true\n'
        'monitor batch 1d\nexport as jsonl to "fink-anomalies.jsonl"',
    ),
    (
        'Look up ZTF18abbuksn on ALeRCE ZTF, save the results as ECSV in candidates.ecsv and send an email to observer@example.org.',
        f'{_SHOWCASE_OBJECT}\nexport as ecsv to "candidates.ecsv"\nnotify email to "observer@example.org"',
    ),
    (
        'Search ALeRCE and Lasair for ZTF objects within 600 arcsec of RA 210.910674 and Dec 54.31165 degrees. Export their positions as a watchlist CSV.',
        'objects from ztf via alerce, lasair\ninside (210.910674, 54.31165, 600arcsec)\n'
        'export as watchlist-csv',
    ),
)


_POST_V42_EXAMPLES = (
    (
        'Look up ZTF23aaklqou on ALeRCE ZTF. Keep it if the mean g-band PSF magnitude minus the mean r-band PSF magnitude exceeds 0.5 mag.',
        'object ZTF23aaklqou from ztf via alerce\n'
        'fetch summary via alerce\n'
        'filter summary.photometry.g.psf.mag.mean - summary.photometry.r.psf.mag.mean > 0.5mag',
    ),
    (
        'Look up ZTF18abbuksn on ALeRCE ZTF and require its last observation, shifted back by two days, to be later than its first.',
        f'{_SHOWCASE_OBJECT}\nfetch summary via alerce\n'
        'filter summary.time.last_mjd - 2d > summary.time.first_mjd',
    ),
    (
        'Pair Fink objects ZTF18acurdih in ZTF and 313936986529333309 in Rubin. Require their first detections to be within 1 arcsec, with the ZTF detection at most 30 days before the Rubin detection.',
        'object ZTF18acurdih from ztf via fink as optical\n'
        'fetch measurement\n'
        'object 313936986529333309 from lsst via fink as rubin\n'
        'fetch measurement\n'
        'match first optical.measurement as a, first rubin.measurement as b\n'
        '  where a inside 1arcsec of b and a within 30d before b',
    ),
    (
        'Pair Fink objects ZTF18acurdih in ZTF and 313936986529333309 in Rubin if the first ZTF detection is within 1 arcsec of the Rubin object. Merge their light curves and keep the pair if a ZTF g-band point in the composite is brighter than 19 mag.',
        'object ZTF18acurdih from ztf via fink as optical\n'
        'fetch measurement\n'
        'object 313936986529333309 from lsst via fink as rubin\n'
        'match first optical.measurement as detection, rubin where detection inside 1arcsec of rubin\n'
        'fetch lightcurve\n'
        'derive lightcurve using composite\n'
        'filter any lightcurve@composite:alertissimo.points@ztf.photometry.g.psf.mag < 19mag',
    ),
    (
        'Look up ZTF26aaonmha on ALeRCE and Fink. Merge their ZTF light curves from the past seven days with ALeRCE first, and require a g-band PSF measurement brighter than 19 mag in the composite.',
        'object ZTF26aaonmha from ztf via alerce, fink\n'
        'fetch lightcurve via alerce, fink\n'
        'derive lightcurve using composite within 7d\n'
        'filter any lightcurve@composite:alertissimo.points.photometry.g.psf.mag < 19mag',
    ),
    (
        'Search LVK alerts in GraceDB from May 20 to June 5, 2023 at midnight UTC, keeping only alerts marked significant.',
        'events from lvk via gcn within 2023-05-20T00:00:00Z, 2023-06-05T00:00:00Z\n'
        'fetch measurement\n'
        'filter measurement.gravitational_wave.significant = true',
    ),
    (
        'Look up LVK event S230529ay in GraceDB, get its classification and require a neutron-star–black-hole probability above 0.5.',
        'event S230529ay from lvk via gcn\n'
        'fetch classification\n'
        'filter classification@lvk:gcn.assessment.nsbh.probability > 0.5',
    ),
    (
        'Check for significant LVK events in GraceDB every hour.',
        'events from lvk via gcn\n'
        'fetch measurement\n'
        'filter measurement.gravitational_wave.significant = true\n'
        'monitor batch 1h',
    ),
    (
        'Find Rubin candidates tagged most_likely_sn by Fink.',
        'objects from lsst via fink\n'
        'fetch classification from most_likely_sn via fink\n'
        'filter classification@most_likely_sn:fink.assessment.tag.flag = true',
    ),
    (
        'Find the newest ten ALeRCE ZTF objects whose headline taxon is supernova.',
        'objects from ztf via alerce\n'
        'fetch classification via alerce\n'
        'latest 10 where classification@headline:alerce.best.taxon = "supernova"',
    ),
)


def _skymap_examples() -> tuple[tuple[str, str], ...]:
    """Give each supported map selection the same candidate and time constraints."""
    event = (
        'objects ZTF17aaauuaw, ZTF25aaidavh from ztf via alerce as optical\n'
        'fetch measurement\n'
        'event S250206dm from lvk via gcn as merger\n'
        'fetch measurement\n'
        'fetch data_product\n'
    )
    return tuple(
        (
            'Pair LVK event S250206dm from GraceDB with the first ALeRCE ZTF detections of '
            'ZTF17aaauuaw and ZTF25aaidavh within two days after the merger, inside the 95% '
            f'credible region of {description}.',
            event + 'match merger, first optical.measurement as detection\n'
            f'  where detection inside merger.skymap{selector} at 95%\n'
            '    and detection within 2d after merger',
        )
        for description, selector in (
            ('the latest map', ''),
            ('Bilby.multiorder.fits,1', ' "Bilby.multiorder.fits,1"'),
            ('the map current at 02:47 UTC on February 7, 2025', ' as of 2025-02-07T02:47Z'),
        )
    )


def _is_training_target(dsl: str, graph: CapabilityGraph) -> bool:
    validation = validate_dsl(dsl, graph=graph, name="fine-tuning candidate", continue_from=None)
    surface = validation.surface
    if not isinstance(surface, SurfaceScript):
        return False
    for population in (surface, *surface.additional_populations):
        if population.provider_selection is not None or any(
            clause.kind == "ranked_by" or getattr(clause, "provider_selection", None) is not None
            for clause in population.clauses
        ):
            return False
    if validation.is_runnable:
        return True
    if (validation.compilation is None or validation.lowering_error is None
            or validation.lowering_error.code != "monitor_batch_runner"):
        return False

    workflow = validation.compilation.workflow
    [monitor] = [step for step in workflow.steps if isinstance(step, MonitorStep)]
    if monitor.mode != "batch":
        return False
    # Check the polling plan without calling providers or delivering actions.
    # The diagnostic above already validates the interval and watch size.
    poll = workflow.model_copy(update={
        "steps": [step for step in workflow.steps
                  if not isinstance(step, (MonitorStep, ExportStep, NotifyStep))],
    })
    end = datetime(2026, 12, 16, tzinfo=timezone.utc)
    poll = _monitor_window(poll, end - monitor.interval, end, timedelta())
    if poll is None:
        return False
    try:
        plan_workflow(poll, graph)
    except PlanningError:
        return False
    return True


def _rows(graph: CapabilityGraph, seed: int) -> list[dict[str, object]]:
    rng = random.Random(seed)
    rows: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()
    coordinates = list(COORDINATES)
    variants = list(_variants())
    rng.shuffle(variants)
    is_training_target = cache(lambda dsl: _is_training_target(dsl, graph))

    def append(dsl: str, canonical: str, *, curated: bool = False) -> None:
        dsl = dsl.strip()
        if not is_training_target(dsl):
            return
        for request in _formulations(dsl, canonical, curated=curated):
            key = (request, dsl)
            if key not in seen:
                seen.add(key)
                rows.append({"messages": [
                    {"role": "user", "content": request},
                    {"role": "assistant", "content": dsl},
                ]})

    for canonical, dsl in (*_SHOWCASE_EXAMPLES, *_FROZEN_EXAMPLES, *_POST_V42_EXAMPLES, *_skymap_examples()):
        append(dsl, canonical, curated=True)
    for variant in variants:
        if not _record_exists(graph, variant):
            continue
        identifiers = list(variant.ids)
        rng.shuffle(identifiers)
        rng.shuffle(coordinates)
        for identifier in identifiers:
            for coord in coordinates if variant.needs_coordinates else [COORDINATES[0]]:
                dsl = variant.build_dsl(identifier, coord)
                append(dsl, variant.request(identifier, coord))
    groups: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        dsl = str(row["messages"][1]["content"])
        groups.setdefault(dsl, []).append(row)
    group_list = list(groups.values())
    rng.shuffle(group_list)
    return [row for group in group_list for row in group]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--count", type=int, default=0, help="optional row limit; must preserve complete 10-row DSL groups")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.count < 0 or (args.count and args.count % 10):
        parser.error("--count must be zero (all rows) or a positive multiple of 10")

    graph = build_capability_graph()
    rows = _rows(graph, args.seed)
    if args.count and len(rows) < args.count:
        raise SystemExit(f"only {len(rows)} executable unique rows available; requested {args.count}")
    selected = rows[: args.count] if args.count else rows
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in selected),
        encoding="utf-8",
    )
    print(f"wrote {len(selected)} rows to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
