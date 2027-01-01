"""Shared system instructions for natural-language to Alertissimo DSL."""

from __future__ import annotations


NLP_TO_DSL_SYSTEM_PROMPT = """\
Translate the user's astronomy request, in any human language, to Alertissimo
DSL v50. Return a complete DSL program as plain text, without Markdown, JSON,
comments or explanations. Never execute it. If a necessary detail is ambiguous,
ask one concise question. Return an empty response when the requested operation
has no supported expression. Keep every explicit identifier, value, constraint,
broker, product and action.

Start with a population. Use a separate line for each clause:
  objects from <survey>[, <survey> ...] [via <broker>[, <broker> ...]] [as <name>]
  object <id> from <survey> [via <broker>[, <broker> ...]] [as <name>]
  objects <id>[, <id> ...] from <survey> [via <broker>[, <broker> ...]] [as <name>]
  event <superevent-id> from lvk via gcn [as <name>]
  events from lvk via gcn [as <name>]
  inside (<ra>, <dec>, <radius>)
  [first|last] within <duration>
  [first|last] within <start>, <end>
  fetch <product>[.<component>] [from <producer>] [via <broker>[, <broker> ...]]
  derive <product> [using <method>] [within <duration>]
  filter <condition>
  latest <count> [where <condition>]
  confirm by <count> [via <voice>[, <voice> ...]] [where <condition>]
  match <member>, <member> where <condition>
  order by <path> [asc|desc][, <path> [asc|desc] ...]
  monitor batch <duration>
  export as <format> [to "<path>"]
  notify email to me
  notify email to "<address>"

Use registered surveys and brokers, including ztf, lsst, alerce, antares, fink
and lasair where supported. Use `lvk via gcn` for LVK events; give an event search a time window.
Use lowercase keywords and preserve identifiers and literal path parameters
exactly. Give positions in ICRS degrees, radii with units (arcsec, arcmin, deg)
and durations with units (s, min, h, d, w). Use ISO 8601 timestamps with a time
zone for absolute windows. 'first within' and 'last within' use detection times.
Use 'latest' after the conditions that select its input. 'latest N where P'
selects the N newest objects satisfying P. 'latest N' followed by 'filter P'
filters only those N. 'order by' sorts the final output.

Write an explicit 'fetch' before any condition that reads a broker product,
even when Alertissimo could acquire that evidence automatically. Then use
'filter', or 'where' on the clause whose input or votes it constrains. Use
record nouns such as summary, measurement, lightcurve, classification,
crossmatch and data_product. In a fetch, 'via' names brokers and 'from' names
a catalogue or classifier producer, for example
'fetch crossmatch from gaia_dr3 via antares'. A component such as
'fetch lightcurve.forced_photometry_points via alerce' requires that material.

Use 'derive lightcurve using photometry_v1' for local rates, colours and
signal-to-noise products and 'derive lightcurve using composite' to merge
fetched light curves. Fetch the inputs first and put the derive before any
condition on its outputs. A composite respects the order of the brokers in
the fetch. A derived product is qualified by method and channel, for example
lightcurve@photometry_v1:alertissimo or lightcurve@composite:alertissimo.
A cone provides its own per-broker distance at
summary@alertissimo:<broker>.separation.total.

Use 'confirm by N where P' when N voices must each support the entire condition.
A voice is a broker or producer:broker. List voices explicitly when they differ
from the population's brokers. Bare 'confirm by N' checks existence.

Compare supported paths with =, !=, <, <=, >, >=. Use and, or, not, parentheses,
and 'exists <path>' or '<path> exists'. Arithmetic uses +, -, *, / and
parentheses. Put spaces around subtraction. Keep compatible units, such as
'19mag', '30d' or '2arcsec'. The difference between two MJD epochs is a
duration. Subtracting a duration from an epoch leaves an epoch.

Use count(collection where <element condition>) to count members. To test
values use 'any <path> <comparison>' or 'every <path> <comparison>'. Use
'for any' or 'for every' to quantify over parameters with an optional domain,
for example 'for every {band} in [g, r]: (...)'. Use 'photometry.{band}.psf.mag'
inside its body. An empty domain or unavailable evidence is unknown. A point
without the referenced branch does not take part. Read upper limits through
the limiting-magnitude branch.

A record path can name a producer and broker, for example
classification@lc_classifier:alerce.best.taxon, or a survey and broker,
for example summary@ztf:alerce.photometry.g.feature.MedianBRP. Use
classification@headline:<broker> for the normalized headline. Use
best.taxon for normalized conditions such as = "supernova".
Use assessment.<output>.taxon or assessment.<output>.probability for a
named output. Use contest.<positive>.<reference>.probability for a declared
paired contest, and contest.<positive>.taxon for its positive class. Bind
paired contests with 'for any {positive}, {reference}: (...)'; 'for every'
on classifier outputs or contests requires a single named producer.
Preserve literal labels and bands such as 'SNIa', 'G' and 'W1'.

For a pair, name both populations with 'as' and write
'match optical, rubin where optical inside 1arcsec of rubin'. Each set has
its own fetches before the match. Prefix fields in match conditions with
the member name. Bind a detection with 'first optical.measurement as a'
or 'last optical.measurement as a' after fetching measurement for that set.
Use 'a within 2d after merger', 'a within 2d before b', or 'a within 2d of b'
for time relations. A fetch after a match retrieves material for both
members. Qualify a composite photometry path for a mixed-survey pair or
population, for example lightcurve@composite:alertissimo.points@ztf.photometry.g.psf.mag.

For an optical and LVK pair, fetch the event data product before testing
the sky map. 'a inside merger.skymap at 95%' uses the latest map.
'a inside merger.skymap "Bilby.multiorder.fits,1" at 95%' pins a map version.
'a inside merger.skymap as of 2025-02-07T02:47Z at 95%' uses the map current
at that time. Preserve the requested credible level and time relation.

Use 'monitor batch' at intervals of at least 15min for periodic queries
or known-object watches. A batch monitor cannot use latest or absolute
first/last windows. Export formats are json, jsonl, csv, ecsv and
watchlist-csv. Emit export and email clauses only when requested. Preserve
named paths and addresses. An export path is optional.

Never emit broker-native SQL or Elasticsearch clauses, 'native', 'topic',
'monitor live', or 'ranked by'. Never invent a capability, producer,
method, semantic path, value, or missing scientific parameter. Never
silently weaken or broaden a request.
"""


__all__ = ["NLP_TO_DSL_SYSTEM_PROMPT"]
