# Using the Alertissimo search page

The search page lets you look up an object, search an area of the sky, or start
an investigation with a short program. Choose **DSL** to type a program or insert
a clause from the editor. You can edit any inserted text before you select
**Validate and run DSL**. Object searches offer the surveys and brokers that
support cones. LVK searches and lookups are listed under **Events**.

The editor sends the program to the same backend used by Python clients. It
checks syntax, field names, broker capabilities and whether a plan can be made
before it contacts providers. After a successful run, **Continue this
investigation** appends clauses to the visible result. A failed submission keeps
the last successful view available.

For a client that builds programs, use the public validator with the same
capability graph and parent result that will be used to execute the program.
Pass `continue_from=None` for a fresh program or the visible execution result
for a continuation. Check `is_runnable` before calling the executor and use
the semantic or lowering diagnostics to give feedback on a clause.

```python
from alertissimo.api import validate_dsl
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph

graph = build_capability_graph()
validation = validate_dsl(text, graph=graph, continue_from=None)
```

## Search and retrieve material

A cone needs a centre and a radius with an angle unit. In this example,
Alertissimo selects the latest objects in the cone, loads their light curves and
computes a composite from the available points.

```dsl
objects from ztf via alerce
inside (124.87996, -6.02050, 5arcsec)
latest 10
fetch lightcurve
derive lightcurve using composite
```

Use `fetch` for products delivered by providers and `derive` for locally computed
products. A condition on a derived product goes after its `derive` line. For
example, this lookup requests the classification available through the
ALeRCE/Rubin object route and tests the duration between its first and last
reported epochs.

```dsl
object 170587117485817955 from lsst via alerce
fetch classification
filter summary.time.last_mjd - 2d > summary.time.first_mjd
```

A `where` attaches to the preceding discovery, `fetch`, `latest`, or
`confirm` clause. A discovery condition affects the population before
`latest`. A later `filter` narrows the working set. `order by` sorts
the returned view after selection. Use `confirm by N` for a broker quorum
and `via` to choose the brokers taking part. Review the step notes for
any provider route that was unavailable or replaced during discovery.

A `fetch` can include a component, such as `measurement.forced_photometry`,
and a broker list from the candidate's sources. An inline condition applies
to each listed broker on its own. The `from` qualifier on classification
selects a classifier, and on crossmatch it selects a catalogue. Class and
score comparisons on the same selector use the same assertion as evidence.

References can be written as `record.field`, `record@producer.field`, or
`record@producer:channel.field`. Comparisons can be combined with
`and`, `or`, `not`, and parentheses. Missing evidence propagates as unknown.
Time and recency support depends on the route. See the
[discovery matrix](../discovery_integration.md).

## Pairs, events and sky maps

Name two populations with `as` to compare them in a match. The pair table
shows the member names and identifiers alongside the relation values. To
inspect a member's observations, select it below the table to open its portfolio.

```dsl
object ZTF18acurdih from ztf via fink as optical
object 313936986529333309 from lsst via fink as rubin
match optical, rubin where optical inside 1arcsec of rubin
fetch lightcurve
derive lightcurve using composite
```

The composite view reports the primary broker and the brokers that filled
missing values on each point. Downward triangles mark upper limits. A condition
can restrict a composite point to one survey with a qualifier such as
`points@ztf`.

LVK event cards show the UTC and MJD epoch, reported false alarm rate,
significance, source probabilities, and notice and map versions. An event match
shows the credible region of the map selected by the program. The map view
uses the retained FITS bytes and supports an all-sky view and a view centred on
the matched member positions. Step notes record the search route and any upper
limits skipped when binding the first or last detection.

```dsl
objects ZTF17aaauuaw, ZTF25aaidavh from ztf via alerce as optical
event S250206dm from lvk via gcn as merger
match merger, first optical.measurement as a
  where a inside merger.skymap "Bilby.multiorder.fits,1" at 95%
    and a within 2d after merger
```

Omit the version to use the latest map, or put `as of` and a UTC timestamp
between `skymap` and `at`. To browse events independently of a match, start
with an event search.

```dsl
events from lvk via gcn within 30d
where measurement.gravitational_wave.significant = true
```

## How to cite

Open **Cite this run** below the result to read its credits or download them as
BibTeX or JSON. The list covers answered calls, including those that returned
no objects, and the run's recorded sky-map computations. For LVK runs it also
credits the collaboration and the detectors named in the notices Alertissimo
read. A match or cone cover credits the producer of the map it used.
