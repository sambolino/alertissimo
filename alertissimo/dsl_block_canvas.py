"""Small local Streamlit component for the syntax-highlighted DSL block editor."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Mapping, Sequence

import streamlit.components.v1 as components


_CANVAS = components.declare_component(
    "alertissimo_dsl_block_canvas",
    path=str(Path(__file__).parent / "components" / "dsl_block_canvas"),
)

_SEARCH = "objects from ztf via alerce"
_CONE = _SEARCH + "\ninside (150.124522, 0.877582, 300arcsec)"
_LOOKUP = "object ZTF18acurdih from ztf via fink"
_PAIR = (_LOOKUP + " as optical\n"
         "object 313936986529333309 from lsst via fink as rubin")
_PAIR_MATCH = _PAIR + "\nmatch optical, rubin where optical inside 1arcsec of rubin"
_EVENT_PAIR = ("objects ZTF17aaauuaw, ZTF25aaidavh from ztf via alerce as optical\n"
               "event S250206dm from lvk via gcn as merger")
_SUMMARY_FILTER = "summary.time.last_mjd > 60000"
_CONFIRM = _CONE + '\nwhere classification.best.taxon = "snia"'


# "before" and "after" supply the surrounding workflow for offline admission
# tests. Only the selected template is inserted in the editor.
INSERTION_TEMPLATES = [
    dict(group="Objects", label="Object search", text="objects from {origin} via {broker}",
         example=dict(origin="ztf", broker="alerce"), after="inside (150.124522, 0.877582, 300arcsec)"),
    dict(group="Objects", label="Object lookup", text="object {object_id} from {origin} via {broker}",
         example=dict(object_id="ZTF18acurdih", origin="ztf", broker="fink")),
    dict(group="Objects", label="Named object lookup", text="object {object_id} from {origin} via {broker} as {name}",
         example=dict(object_id="ZTF18acurdih", origin="ztf", broker="fink", name="optical"),
         after="object 313936986529333309 from lsst via fink as rubin\n"
               "match optical, rubin where optical inside 1arcsec of rubin"),
    dict(group="Events", label="LVK event search", text="events from lvk via gcn within {window}",
         example=dict(window="30d")),
    dict(group="Events", label="LVK event lookup", text="event {event_id} from lvk via gcn",
         example=dict(event_id="S250206dm")),
    dict(group="Events", label="Named LVK event lookup", text="event {event_id} from lvk via gcn as {name}",
         example=dict(event_id="S250206dm", name="merger"), before=_EVENT_PAIR.splitlines()[0],
         after="match merger, first optical.measurement as a where a inside merger.skymap at 95%"),
    dict(group="Selection", label="Inside cone", text="inside ({ra}, {dec}, {radius})",
         example=dict(ra="150.124522", dec="0.877582", radius="300arcsec"), before=_SEARCH),
    dict(group="Selection", label="Time window", text="within {window}",
         example=dict(window="7d"), before=_SEARCH),
    dict(group="Selection", label="Latest", text="latest {count}", example=dict(count="10"), before=_CONE),
    dict(group="Selection", label="Where", text="where {condition}", example=dict(condition=_SUMMARY_FILTER),
         before=_CONE, keywords=("and", "or", "not", "exists", "true", "false")),
    dict(group="Selection", label="Filter", text="filter {condition}", example=dict(condition=_SUMMARY_FILTER),
         before=_LOOKUP, continuation=True),
    dict(group="Selection", label="Arithmetic filter", text="filter {field} - {duration} > {other_field}",
         example=dict(field="summary.time.last_mjd", duration="2d", other_field="summary.time.first_mjd"),
         before=_LOOKUP, continuation=True),
    dict(group="Selection", label="Survey-qualified points",
         text="filter {curve}.points@{survey}.photometry.{band}.psf.mag < {limit}",
         example=dict(curve="lightcurve@composite:alertissimo", survey="ztf", band="g", limit="19mag"),
         before=_PAIR_MATCH + "\nfetch lightcurve\nderive lightcurve using composite"),
    dict(group="Selection", label="Confirm by", text="confirm by {count} via {broker}", example=dict(count="1", broker="alerce"), before=_CONFIRM),
    dict(group="Selection", label="Confirm with condition", text="confirm by {count} via {broker} where {condition}",
         example=dict(count="1", broker="alerce", condition='classification.best.taxon = "snia"'), before=_CONE),
    dict(group="Material", label="Fetch", text="fetch {product} via {broker}",
         example=dict(product="lightcurve", broker="fink"), before=_LOOKUP, continuation=True),
    dict(group="Material", label="Derive", text="derive {product} using {method}",
         example=dict(product="lightcurve", method="composite"), before=_LOOKUP, continuation=True),
    dict(group="Matches", label="Match positions", text="match {left}, {right} where {left} inside {radius} of {right}",
         example=dict(left="optical", right="rubin", radius="1arcsec"), before=_PAIR),
    dict(group="Matches", label="Match detection times",
         text="match {left_end} {left}.measurement as {a}, {right_end} {right}.measurement as {b}\n"
              "  where {a} within {window} {direction} {b}",
         example=dict(left_end="first", left="optical", a="a", right_end="last", right="rubin", b="b",
                      window="2d", direction="after"),
         before=_PAIR.replace("as optical\n", "as optical\nfetch measurement\n") + "\nfetch measurement",
         keywords=("first", "last", "after", "before", "any", "every")),
    dict(group="Matches", label="Match latest sky map",
         text="match {event}, {end} {objects}.measurement as {point}\n"
              "  where {point} inside {event}.skymap at {level}",
         example=dict(event="merger", end="first", objects="optical", point="a", level="90%"), before=_EVENT_PAIR),
    dict(group="Matches", label="Match pinned sky map",
         text='match {event}, {end} {objects}.measurement as {point}\n'
              '  where {point} inside {event}.skymap "{version}" at {level}',
         example=dict(event="merger", end="first", objects="optical", point="a",
                      version="Bilby.multiorder.fits,1", level="90%"), before=_EVENT_PAIR),
    dict(group="Matches", label="Match sky map as of a time",
         text="match {event}, {end} {objects}.measurement as {point}\n"
              "  where {point} inside {event}.skymap as of {time} at {level}",
         example=dict(event="merger", end="first", objects="optical", point="a",
                      time="2025-02-07T02:47Z", level="90%"), before=_EVENT_PAIR),
    dict(group="Display", label="Order by", text="order by {field} {direction}",
         example=dict(field="summary.time.last_mjd", direction="desc"), before=_LOOKUP,
         keywords=("asc", "desc"), continuation=True),
]


def _keyword_list():
    return sorted({
        word for template in INSERTION_TEMPLATES
        for word in (*re.findall(r"\b[a-z]+\b", re.sub(r"\{[^}]+\}", "", template["text"])),
                     *template.get("keywords", ()))
    })


def render_dsl_block_canvas(
    *,
    key: str,
    dsl_text: str,
    origins: Sequence[str],
    brokers_by_origin: Mapping[str, Sequence[str]],
    products: Sequence[str],
    brokers: Sequence[str],
    mode: str = "workflow",
) -> dict[str, Any] | None:
    """Render the block editor in full-workflow or local-filter mode."""
    if mode not in {"workflow", "filter"}:
        raise ValueError("mode must be 'workflow' or 'filter'")
    value = _CANVAS(
        dsl_text=dsl_text,
        origins=list(origins),
        brokers_by_origin={name: list(values) for name, values in brokers_by_origin.items()},
        products=list(products),
        brokers=list(brokers),
        templates=[{key: item[key] for key in ("label", "group", "text", "example")}
                   for item in INSERTION_TEMPLATES if mode == "workflow" or item.get("continuation")],
        keywords=_keyword_list(),
        mode=mode,
        default=None,
        key=key,
    )
    return value if isinstance(value, dict) else None
