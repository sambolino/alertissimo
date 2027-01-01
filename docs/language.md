# Language reference

An Alertissimo program is a short text that says which objects to look at, what to fetch about them from which brokers, which conditions they must meet and what to do with the result. This page describes every clause of the language at version 50. The formal grammar is [`alertissimo/dsl/grammar.lark`](../alertissimo/dsl/grammar.lark); the chapters linked from each section give the details and worked examples.

Every program on this page is checked against the current code when the documentation is built.

The examples are written in full. When a condition reads a product, such as a light curve or a classification, a `fetch` line before it says where that product comes from. Alertissimo can fetch a missing product by itself (section 4), but the full form shows the reader where each value comes from, and its meaning does not depend on that convenience.

The scientific choices behind the clauses, such as how a broker's label is read as a class, what `first` counts, or how a position is tested against a sky map, are listed with their reasons in the [register of scientific decisions](science_decisions.md).

## 1. The shape of a program

The first line selects candidates. Each further clause goes on its own line:

```dsl
objects from ztf via alerce
inside (210.910674, 54.31165, 10arcsec)
fetch lightcurve via fink
filter count(lightcurve@ztf:fink.points where photometry.g.psf.mag < 19) >= 5
```

Keywords are case-insensitive and are written in lowercase. Indentation has no meaning. A condition can continue over several lines inside parentheses. A `#` starts a comment that runs to the end of the line, except inside a quoted string.

Alertissimo builds the initial population from the first line and its search constraints, then applies each selection and retrieval in the order written. `order by` orders the final result, and the delivery clauses (`monitor`, `export`, `notify`) act on it.

A program can also continue an earlier result. Such a *fragment* has no first line and may contain only `filter`, `fetch`, `derive`, `confirm`, `match`, `order by`, `monitor`, `export` and `notify`; it works on the objects the previous program returned:

```text
filter measurement@ztf:fink.quality.real_bogus >= 0.8
```

## 2. Selecting candidates

| Form | Meaning |
|---|---|
| `objects from <survey>[, <survey>] [via <broker>[, <broker>]]` | Search. The clauses that follow narrow it. |
| `object <id> from <survey> [via …]` | Look up one object by its survey ID. |
| `objects <id>, <id> from <survey> [via …]` | Look up several objects. |
| `alert <id>` and `alerts <id>, <id>` | Look up alerts by alert ID. Only Fink on Rubin offers this. |
| `event <id> from lvk via gcn` | Look up one gravitational-wave event by its GraceDB superevent ID (section 8). |
| `events from lvk via gcn` | Search for gravitational-wave events. The clauses that follow narrow it (section 8). |

The surveys are `ztf` and `lsst` (Rubin). The brokers are `alerce`, `antares`, `fink` and `lasair`; `via` names the ones to ask. Gravitational-wave events come from `lvk`, the LIGO, Virgo and KAGRA detectors, through `gcn`, which reads their public alerts from GraceDB. A program that leaves the choice open where several brokers could answer is refused as ambiguous. Each object keeps its survey identity: a ZTF object and its Rubin counterpart are two objects, which `match` can link.

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr from ztf via alerce, lasair
```

A first line may end with `as <name>`. The name lets a later `match` refer to that population, and a program may then select several populations, each with its own first line (section 7).

A search can also ask for objects of a certain class, for example the newest supernovae. Reading the classification of every object would be slow, so Alertissimo passes the class to a broker's own search, but only where that search selects on the same classification that Alertissimo reads for the broker. It then reads each object it finds and keeps only those that meet the condition, so the broker's search affects which objects are found, not which ones are kept. ALeRCE and Lasair offer such a search on both surveys; Fink and ANTARES do not, and the [classification policy](classification_headline_policy.md) explains why for each. A broker on the first line that cannot run the search is left out of it. The result then carries a note giving the reason, for example "fink/lsst: no search by Fink's classification; …; objects found through alerce, lasair". Such a broker still takes part in `confirm` (section 6).

```dsl
objects from lsst via alerce, fink, lasair
fetch classification where classification.best.taxon = "supernova"
latest 100
```

## 3. Space and time

**`inside (<ra>, <dec>, <radius>)`** searches a circle. Right ascension and declination are ICRS degrees. The radius takes a unit: `arcsec`, `arcmin` or `deg`. Each object found gets its distance from the centre, per broker, at `summary@alertissimo:<broker>.separation.total` ([Distance from the cone centre](cone_distance.md)).

**`within`** selects by detection time:

- `within 7d`: at least one valid detection in the last seven days. Durations take `s`, `min`, `h`, `d` or `w`.
- `within <start>, <end>`: at least one valid detection between two times, given as ISO 8601 times with a time zone (`2026-12-01T00:00:00Z`) or as MJD values. The pair may also be written in square brackets with quoted times.
- `first within …` and `last within …`: the first or the last detection falls in the window.

A window whose start is after its end is refused with "the window starts after it ends".

```dsl
objects from ztf via alerce
inside (120, -6, 5arcsec)
first within 2026-12-01T00:00:00Z, 2026-12-10T00:00:00Z
```

**`latest <N>`** keeps the N objects with the most recent activity at that point in the program. Because clauses apply in the order written, its place matters. In the program at the end of section 2 the class condition comes first, so `latest 100` keeps the 100 newest supernovae. With `latest 100` written above the class condition, the program would take the 100 newest objects of any kind and keep the supernovae among them, often only a few.

Each broker and survey admits only the temporal forms it can prove; where it can't, the program is refused instead of guessed. The [discovery reference](discovery_integration.md#eight-providersurvey-support-matrix) lists which pairs admit which forms, and [Light, time and completeness](diversity/measurement.md) explains why.

## 4. Conditions: `where` and `filter`

**`where`** attaches to the clause it follows, on the same line or the next: the search, `latest`, `fetch` or `confirm`. **`filter`** is a stage of its own and selects from the objects at that point in the program. `latest 10 where P` selects the ten newest objects satisfying P, while `latest 10` followed by `filter P` can leave fewer.

A condition may test any product that a broker in scope delivers. When no earlier line fetched that product, Alertissimo fetches it for the objects it tests, counts those calls against the program's budget and records them in the receipt, so the program below means the same without its `fetch` line. The examples on this page keep the `fetch` line. A condition on a product that Alertissimo derives itself needs its `derive` line before it (section 5).

```dsl
objects from ztf via alerce
fetch classification
latest 10 where classification@headline:alerce.best.taxon = "supernova"
```

Conditions compare record paths with `=`, `!=`, `<`, `<=`, `>`, `>=`, test presence with `exists <path>` or `<path> exists`, and combine with `and`, `or`, `not` and parentheses. The logic has three values: a condition on data a broker didn't deliver is *unknown*, never false, and `not` of unknown is still unknown. A program keeps only the objects for which the condition is true.

**Record paths** name the noun, its producer and channel, and the field: `classification@lc_classifier:alerce.best.taxon`, `crossmatch@gaia_dr3:antares.astrometric_solution.parallax`, `summary@ztf:alerce.time.first_mjd`. `classification@headline:<broker>` is each broker's normalized headline classification. A path may be qualified partly: `crossmatch.redshift` covers every crossmatch record that has a redshift, `crossmatch@gaia_dr3.photometry.G.mag` one producer through any broker, and `crossmatch@*:fink.separation.total` every producer delivered through Fink. The [glossary](diversity/glossary.md) explains the notation, and the three diversity chapters show what each broker delivers: [crossmatches](diversity/crossmatch.md), [classifications](diversity/classification.md), [measurements and light curves](diversity/measurement.md).

A path in `where`, `filter` or `order by` must be one that a broker in scope delivers for the program's survey. The ontology declares more fields than any single broker fills: ALeRCE's ZTF summary carries the mean and median g-band PSF magnitude, for example, but no single value at `photometry.g.psf.mag`. A condition on such a path would be unknown for every object, so the program is refused when it is checked:

<!-- dsl-check: expect-error "is not delivered by the brokers in scope" -->
```dsl
objects ZTF23aaklqou from ztf via alerce
filter summary@ztf:alerce.photometry.g.psf.mag < 19
```

Records that Alertissimo derives count as delivered when the program produces them: the distance from the cone centre in a program with `inside`, and light-curve products computed by `derive`.

**Units.** A number in a comparison may carry a unit, written directly after it without a space: `2arcsec`, `30d`, `19mag`. Alertissimo converts the number with Astropy to the unit the ontology declares for the field and compares in that unit; the comparison operator stays as written. A number without a unit is read in the field's declared unit. The accepted units are:

| Quantity | Units |
|---|---|
| angle | `deg`, `arcmin`, `arcsec`, `mas` |
| duration | `s`, `min`, `h`, `d` |
| flux density | `nJy`, `uJy`, `mJy`, `Jy` |
| magnitude | `mag` |
| distance | `pc`, `kpc`, `Mpc` |
| velocity | `km/s` |
| wavelength | `Angstrom`, `nm`, `um` |
| energy | `eV`, `keV` |
| frequency | `Hz`, `MHz`, `GHz` |
| proper motion | `mas/yr` |

```dsl
objects ZTF23aaklqou, ZTF26aaonmha from ztf via alerce
fetch crossmatch via alerce
filter crossmatch.separation.total < 2arcsec and summary.time.timespan_days > 30d
```

A magnitude compared with a flux-density field is read as an AB magnitude. Rubin light curves carry PSF flux in nJy, and 19 mag AB corresponds to 10^((31.4 − 19)/2.5) ≈ 91,201 nJy. Since the operator is kept, a brighter flux is a larger number: the program below keeps the object if at least one g-band point is brighter than 19 mag.

```dsl
object 170587117485817955 from lsst via fink
fetch lightcurve via fink
filter any lightcurve@lsst:fink.points.photometry.g.psf.flux > 19mag
```

A unit that cannot be converted to the field's unit is refused: a magnitude against an angle, any unit on a field with no declared unit (such as a redshift) or on a `count`, a flux density against a catalogue magnitude, and a duration against an epoch such as `first_mjd`.

<!-- dsl-check: expect-error "are not convertible" -->
```dsl
objects ZTF23aaklqou from ztf via alerce
fetch crossmatch via alerce
filter crossmatch.separation.total < 19mag
```

The compiled workflow keeps both the converted number, which planning and evaluation use, and the literal as written, which appears in the workflow receipt.

**Arithmetic in conditions.** Either side of a comparison can use numeric literals and field references with `+`, `-` (or `−`), `*`, `/` and parentheses. Multiplication and division bind before addition and subtraction. Operators of equal precedence group left to right. Put spaces around subtraction next to a field name, since field names can contain hyphens. A native feature name containing a slash, such as ALeRCE’s `Power_rate_1/2`, uses its DSL spelling `Power_rate_1_2`.

```dsl
objects ZTF23aaklqou from ztf via alerce
filter summary.photometry.g.psf.mag.mean - summary.photometry.r.psf.mag.mean > 0.5mag
```

Subtracting two MJD epochs gives a duration. Subtracting a duration from an epoch gives an epoch. Alertissimo aligns Rubin and ZTF epochs to UTC for the subtraction. In this pair match (section 7) the left epoch can be at most two days later than the right:

```dsl
object ZTF18acurdih from ztf via fink as optical
fetch measurement
object 313936986529333309 from lsst via fink as rubin
fetch measurement
match first optical.measurement as a, any rubin.measurement as b where a.time.mjd - b.time.mjd <= 2d
```

Addition, subtraction and comparison convert compatible units. A bare number in these operations takes the other operand's unit. Multiplication and division combine units and treat bare numbers as dimensionless. In arithmetic, magnitude and flux density are different quantities. An unavailable operand or a field that evaluates to zero in the denominator makes the expression unknown. A zero literal in the denominator is refused at validation. Alertissimo evaluates the expression locally, and natural-language translation copies the user's arithmetic into DSL for Alertissimo to evaluate.

**Several values.** A path can reach more than one value. An object has several crossmatch records, measurements and classifications, and a light curve has many points. A path denotes every value it reaches, whether the values come from several records, from the elements of one record, or from both, and a condition on it is quantified:

- `any <path> <op> <value>` holds when at least one value satisfies the comparison. A comparison written without a quantifier means the same.
- `every <path> <op> <value>` holds when every value satisfies it.
- `count(<collection> where <condition>) <op> <N>` compares the number of elements that satisfy the condition.
- `any <collection>: (<condition>)` and `every <collection>: (<condition>)` apply several conditions to the same element. The paths inside the parentheses start from the element.

When the values are known to be absent, as for the g-band detections of an object detected only in r, `any` and `every` are both unknown: an empty set qualifies for neither. `count` gives 0, so `count(…) = 0` states absence.

```dsl
objects ZTF23aaklqou from ztf via alerce
fetch lightcurve via alerce
filter any lightcurve@ztf:alerce.points: (photometry.g.psf.mag < 16mag and quality.real_bogus > 0.9)
```

`any … < 16mag and any … > 0.9` written as two separate comparisons could be satisfied by two different points; the parentheses require one point to satisfy both.

An unqualified path combines records from every producer and broker in scope. With `fetch lightcurve via alerce, lasair`, `count(lightcurve.points where …)` counts the points of both light curves, and a detection delivered by both brokers is counted twice; `lightcurve@*:alerce.points` restricts the count to ALeRCE.

`for any` and `for every` bind a parameter. `{band}` ranges over the survey's bands (ZTF g, r, i; Rubin u, g, r, i, z, y) or over a list given with `in [ … ]`, and `{output}` over a classifier's outputs:

```dsl
objects ZTF23aaklqou from ztf via fink
fetch lightcurve via fink
filter for every {band} in [g, r]: (any lightcurve@ztf:fink.points.photometry.{band}.psf.mag < 16mag)
```

This keeps the object if, in each of g and r, at least one point is brighter than 16 mag. Fink's ZTF histories are not proven complete, so an object whose points seen so far are all fainter than 16 is unknown rather than dropped: one bright point proves `any`, but proving that no point is bright needs the complete history.

An element takes part in a condition on a field only when the branch holding that field exists. A ZTF non-detection carries a limiting magnitude (`photometry.g.limit.mag`) and no PSF measurement, so it takes no part in conditions on `photometry.g.psf.mag`, and `every …psf.mag < 19mag` is a statement about detections. An element whose branch exists but whose value is missing makes the condition unknown. Non-detections carry information of their own: a limiting magnitude L means the source was fainter than L that night, so a non-detection with L of 19 or more contradicts "always brighter than 19". To include them, state it:

```dsl
objects ZTF23aaklqou from ztf via alerce
fetch lightcurve via alerce
filter every lightcurve@ztf:alerce.points.photometry.g.psf.mag < 19mag and not any lightcurve@ztf:alerce.points: (photometry.g.upper_limit = true and photometry.g.limit.mag >= 19mag)
```

[Collection expressions](dsl_collections.md) gives the full rules, including completeness and how unknown values combine.

**Broker queries.** `where native "<text>"` passes a Lasair SQL condition or an ANTARES Elasticsearch query through unchanged, and `where topic "<name>"` reads a saved Lasair filter's stream. After a retrieval, `where native via <broker> "<text>"` tests the working set through that broker, just as a following `filter native` does. See [Monitoring, native queries and delivery](monitoring.md).

## 5. Products and computation

```text
fetch <product>[.<component>] [from <producer>] [via <broker>[, <broker>]] [where <condition>]
```

`fetch` retrieves products such as `summary`, `measurement`, `lightcurve`, `classification`, `crossmatch` and `data_product`. Use `from` to name a producer and `via` to choose brokers. A component after a dot requires that part of the product, for example `fetch lightcurve.forced_photometry_points via alerce`. An inline `where` scopes unqualified paths to the requested product.

A single `via <broker>` fetches the product from that broker regardless of which broker found the object. A list such as `via alerce, fink` chooses among the brokers named on the first line.

```dsl
objects ZTF23aaklqou from ztf via alerce
fetch lightcurve via fink where count(points) >= 10
```

`derive` computes a product from broker data inside Alertissimo. `derive lightcurve` uses the method `photometry_v1` by default, which adds rates, colours and signal-to-noise ratios to the points. `derive lightcurve using composite` merges the light curves of all brokers in scope into one curve with common units. `derive` reuses the light curves already fetched and fetches the ones it still needs. Listing the brokers in a `fetch lightcurve` line before it decides which curves are merged, and `within` on the derivation limits the input to the points in that window.

```dsl
objects ZTF26aaonmha from ztf via alerce, fink
fetch lightcurve via alerce, fink
derive lightcurve using composite within 7d
filter any lightcurve@composite:alertissimo.points.photometry.g.psf.mag < 19mag
```

The composite follows these rules:

- Two points from different brokers are the same detection when their survey and band agree and their times differ by at most one second. Points from different surveys are never merged.
- The order of the brokers in `via` decides whose values a merged point keeps; a later broker only fills values the earlier ones lack. Each point names its survey and its primary broker in `provenance.origin` and `provenance.broker`, and `provenance.filled_from` lists the brokers that filled values, in `via` order.
- Every point carries both flux and magnitude. Flux density in nJy and AB magnitude are related by m = 31.4 − 2.5 log₁₀(f / nJy), and the magnitude error is 1.0857 times the flux error divided by the flux. A point with zero or negative flux has no magnitude. Values computed this way are marked in the point's provenance.
- Rubin sends forced photometry at the object's position instead of upper limits. In the composite, a Rubin forced point with signal-to-noise below 5 becomes an upper limit with flux 5 times its flux error and the corresponding magnitude, and its measured flux stays on the point. The 5σ level matches the depth at which Rubin detects sources and the limiting magnitude ZTF reports, so a Rubin limit means the same as a ZTF one. A detection takes precedence over a forced point from the same visit.
- The broker records themselves are not changed; the composite is a separate record.

Derived records are named `<product>@<method>:alertissimo`, such as `lightcurve@composite:alertissimo`, and `@*:alertissimo` selects every derived record. Colours at the nearest time in two bands are derived with `derive color-magnitude <colour> vs <field>` and `derive color-color <colour> vs <colour>`, optionally followed by `within`. A local classifier is applied with `derive classification using <method>`; a method that is not registered is refused.

## 6. Agreement between brokers: `confirm`

**`confirm by <N> [via <voice>, …]`** keeps an object only if at least N voices support the `where` condition. A voice is a broker or a classifier at a broker (`lc_classifier_bhrf_forced_phot:alerce`). Without `via`, the brokers on the first line are the voices. Each voice must establish the whole condition from its own data, whatever the condition is about: a classification, a measurement or both. A voice without the data needed casts no vote. Voices are counted as written; Alertissimo does not test whether two classifiers are methodologically independent. [Classification diversity](diversity/classification.md) explains how classifications from different brokers are compared.

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr from ztf via alerce, fink, lasair
fetch classification via alerce, fink, lasair
confirm by 2 where classification.best.taxon = "supernova"
```

Without a `where` condition, `confirm` asks about existence: a voice supports an object when its broker has a record of that exact object.

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr from ztf via alerce, fink, lasair
confirm by 3
```

Every broker receives the full ZTF and Rubin alert streams, so a vote on existence mostly shows that a broker has ingested the object and can serve it. To ask whether brokers agree on what an object is, give the condition, as in the first example.

## 7. Pairs: `match`

Some questions are about two things together: the same star seen by ZTF and by Rubin, or an optical transient and the gravitational-wave event it may belong to. `match` builds such pairs and keeps those whose members meet a condition. The result is a list of pairs, and each member keeps its own identity, survey and records.

The shortest form finds each object's counterpart in the other survey within a radius:

```dsl
objects ZTF26aaonmha, ZTF26abbrrpr from ztf via lasair
match from lsst via lasair on position inside 1arcsec
```

The general form names the populations with `as` and states the condition in `match <name>, <name> where <condition>`. In the condition, a path starts with the name of the member it reads, as in `optical.summary.position.ra`. Inside a population's own block, before the `match`, paths read that population without a name. This program pairs a ZTF object with a Rubin object within one arcsecond:

```dsl
object ZTF18acurdih from ztf via fink as optical
object 313936986529333309 from lsst via fink as rubin
match optical, rubin where optical inside 1arcsec of rubin
```

A member can also be one measurement of a population, bound to a name of its own: `first optical.measurement as a`, `last optical.measurement as a`, `any optical.measurement as a` or `every optical.measurement as a`. `first` and `last` choose among the detections, as the broker reports them. ZTF light curves carry upper limits from the nights before an object was first detected, and an upper limit is not a detection. The rows `first` counts are the same rows a broker's own first-detection time counts, such as ALeRCE's `firstmjd` or Lasair's `jdmin`, so what counts as a detection is the broker's definition. When `first` or `last` passes over upper limits, the result says so in a note, for example "first counts detections as alerce reports them; 172 upper limits skipped". `any` and `every` range over all measurements, and a measurement takes part in a condition only where it has the field the condition reads (section 4).

Time relations compare two bound measurements, or a measurement and an event: `a within 7d before b`, `a within 7d after b`, `a within 7d of b`, `a before b` and `a after b`. The anchor may also be `now` or an absolute time. This program keeps the pair if the first ZTF detection lies within one arcsecond of the first Rubin detection and at most 30 days before it:

```dsl
object ZTF18acurdih from ztf via fink as optical
fetch measurement
object 313936986529333309 from lsst via fink as rubin
fetch measurement
match first optical.measurement as a, first rubin.measurement as b where a inside 1arcsec of b and a within 30d before b
```

A population may also be left open, such as `objects from lsst via lasair as rubin` with no identifiers and no cone. Alertissimo then searches it in a cone around each object of the other member, and the `match` step owns those calls and their receipts.

A `fetch` after the `match` retrieves the product for both members, each through its own broker. A composite light curve of a pair (section 5) keeps the survey of every point, and a condition on a band must say which survey it means, because ZTF and Rubin bands are not the same: `points@ztf` or `points@lsst`, with a broker added as in `points@lsst:fink`. A condition on time alone can use both surveys together.

```dsl
object ZTF18acurdih from ztf via fink as optical
object 313936986529333309 from lsst via fink as rubin
match first optical.measurement as detection, rubin where detection inside 1arcsec of rubin
fetch lightcurve
derive lightcurve using composite
filter lightcurve@composite:alertissimo.points@ztf.photometry.g.psf.mag < 19mag
```

## 8. Gravitational-wave events and sky maps

When the LIGO, Virgo and KAGRA detectors register a likely merger of neutron stars or black holes, the LVK collaboration sends a public alert within minutes and revises it as its analyses progress. Each alert describes a *superevent*, named like `S230529ay`, with its time, its false alarm rate, the probabilities of its source classes and a sky map: a probability distribution over the sky saying where the source probably is. Alertissimo reads these alerts from GraceDB, LVK's public event database, without credentials.

An event is looked up by its superevent ID, and events are searched with `within` and `where`:

```dsl
events from lvk via gcn within 2023-05-20T00:00:00Z, 2023-06-05T00:00:00Z
where measurement.gravitational_wave.significant = true
fetch classification
```

An event's records follow the same nouns as an object's. `measurement@lvk:gcn` holds the event time and the alert's statistics: `gravitational_wave.far` (the false alarm rate, in Hz), `gravitational_wave.significant`, the pipeline, the instruments and the notice type. `classification@lvk:gcn` holds the source probabilities `assessment.bns`, `assessment.nsbh`, `assessment.bbh` and `assessment.terrestrial`, and the properties `assessment.hasns`, `assessment.hasremnant`, `assessment.hasmassgap` and `assessment.hasssm`, each with a `probability`. `data_product@lvk:gcn` holds each version of the sky map with its file name, checksum and the time of the notice that carried it.

```dsl
event S230529ay from lvk via gcn
fetch classification
filter classification@lvk:gcn.assessment.nsbh.probability > 0.5
```

The `fetch` lines reuse the lookup or search call that delivered the event's records. A retracted event is left out, with a note such as "S251017di: retracted".

**Matching optical objects with an event.** The sky map divides the sky into tiles, each with its probability. The 90% credible region is the smallest set of tiles that together hold 90% of the probability, and a position's credible level is the probability held by the smallest such region that contains it. A position at level 0.3 lies well inside the 95% region; one at 0.97 lies outside it. `inside merger.skymap at 90%` holds for a position inside the 90% credible region. Alertissimo computes credible levels itself, from the map bytes kept with the notice, so the result does not depend on a broker's own sky-map handling.

The event is a population like any other: name it with `as` and match it with the optical objects. The program below uses public ZTF data for GW230529, a merger that ZTF observed with its public survey from 10 hours after the event:

```dsl
objects ZTF18aaeuutz, ZTF23aajgzkt from ztf via alerce as optical
event S230529ay from lvk via gcn as merger
fetch data_product
match merger, first optical.measurement as a
  where a inside merger.skymap "Bilby.multiorder.fits,0" at 95%
    and a within 2d after merger
```

ZTF18aaeuutz was first detected 10 hours after the merger, at credible level 0.846, and the pair is kept. ZTF23aajgzkt lies inside the region too, at 0.878, but was first detected 20 days before the merger, and is dropped. Both objects have upper limits before their first detection, which `first` passes over, as section 7 describes.

**Which map.** An event usually has several maps: a rapid one from BAYESTAR within minutes, then refined ones from Bilby. Without a file name, `merger.skymap` is the latest map. A quoted name with its version, `"Bilby.multiorder.fits,1"`, pins one map, and `as of <time>` takes the map that was current at that time, which is how a search can be repeated as it would have run on the night. The choice can change the result. For S250206dm, ZTF17aaauuaw was first detected 1.4 days after the merger, at credible level 0.905 in the Bilby map ZTF used, and at 0.962 in the later offline map, so this program keeps it:

```dsl
objects ZTF17aaauuaw, ZTF25aaidavh from ztf via alerce as optical
event S250206dm from lvk via gcn as merger
fetch data_product
match merger, first optical.measurement as a
  where a inside merger.skymap "Bilby.multiorder.fits,1" at 95%
    and a within 2d after merger
```

With `merger.skymap at 95%`, the latest map, it keeps neither object. The second object, ZTF25aaidavh, lies outside both regions. The receipt records the version and checksum of the map each match used.

**Searching for counterparts.** When the optical population is open, Alertissimo searches for objects in the region:

```dsl
event S230529ay from lvk via gcn as merger
fetch data_product
objects from ztf via alerce as optical
match merger, first optical.measurement as a
  where a inside merger.skymap at 90% and a within 2d after merger
```

It chooses the route per broker, and the result names it in a note. A broker that declares a search by sky map receives the map; at present that is Fink on Rubin. Otherwise Alertissimo covers the region with the broker's cone searches, as long as at most 50 cones of the broker's largest radius suffice. For S250206dm, Fink's 5° cones cover the 90% region of the later Bilby maps with 23 and 38 cones, and the early maps, between 1,543 and 2,138 square degrees, would need 57 to 90. Where no cover fits, Alertissimo asks for the objects detected in the time window and tests their credible levels itself. GW230529's region covers more than 24,000 square degrees, so its search takes that route.

Alertissimo can only find counterparts that reach the public brokers. The two candidates ZTF published for S250206dm were found in targeted exposures, and on 31 December 2026 none of ALeRCE, Fink and Lasair held them. Nor did they hold ZTF23aamnpce, the candidate ZTF published for GW230529, although ZTF observed part of that event's region with its public survey. Distance, the third dimension of LVK sky maps, is not used. `monitor batch` repeats an event search on a schedule; `monitor live` on events needs GCN's streaming service and is refused.

## 9. Output: `order by`, `export` and `notify`

**`order by <path> [asc|desc][, …]`** orders the result as it is shown and exported. It doesn't select: `latest N` still chooses by recency.

**`export as <format> [to "<path>"]`** writes the result to a file: `json`, `jsonl`, `csv`, `ecsv` or `watchlist-csv`. **`notify email to me`** or **`notify email to "<address>"`** sends the result by email. Both are described in [Monitoring, native queries and delivery](monitoring.md#5-export).

```dsl
objects from ztf via alerce
inside (210.910674, 54.31165, 600arcsec)
order by summary@alertissimo:alerce.separation.total
export as ecsv to "m101.ecsv"
```

## 10. Monitoring

**`monitor batch <duration>`** repeats a program every period, at least `15min`, and reports objects with new data; on an event search it reports new events and new notices. **`monitor live`** reads a Lasair topic as messages arrive. Under `monitor`, `latest` and fixed `first` or `last` windows are refused. [Monitoring, native queries and delivery](monitoring.md) covers both, together with how quickly new data reaches each broker.

```dsl
objects ZTF23aaklqou, ZTF26aaonmha from ztf via alerce
monitor batch 1h
notify email to me
```

## 11. Outside the beta language

Some forms are parsed but refused, so that a program asking for them fails clearly instead of being read differently:

<!-- dsl-check: expect-error "ranked by is not part of the beta DSL" -->
```dsl
objects from ztf via alerce
inside (120, -6, 5arcsec)
ranked by classification@headline:alerce.best.probability desc
```

- `ranked by`, a custom score ranking; derive a product with `using` and sort with `order by` instead.
- A time condition on the short form of `match`, as in `match from lsst via lasair within 2d`. Time relations are written in the named form (section 7).
- Nested aggregates and arithmetic functions such as `abs` and `log` in conditions.
- Distance, the third dimension of an LVK sky map, and sky regions other than circles and LVK maps, such as polygons or user-supplied MOC maps.
- `monitor live` on gravitational-wave events, which needs credentials for GCN's streaming service.
- The old aggregate forms `min` and `max`. A program using them is refused with the equivalent quantified form: `min(x) < c` is `any x < c`, and `min(x) > c` is `every x > c`.

<!-- dsl-check: expect-error "min/max are retired" -->
```dsl
objects ZTF23aaklqou from ztf via fink
fetch lightcurve via fink
filter min(lightcurve@ztf:fink.points.photometry.g.psf.mag) < 16mag
```

## 12. Versions

Every compiled program records the language version it was written for; the current version is 50. When a version changes the meaning of a clause or renames a record path, programs and saved workflows that depend on the old meaning are refused with a message to recompile, so an old program never runs silently with a different meaning. A saved workflow whose meaning is unchanged is upgraded when it is loaded, and continuing an older run then works in the current version. Each change is described in the [architecture notes](../ARCHITECTURE.md), under the version that introduced it. The recent versions:

- Version 42 moved Fink's Legacy Survey DR8 redshift on Rubin to `crossmatch@legacy_survey_dr8:fink.redshift.photometric`.
- Version 43 added units in comparisons (section 4) and renamed no path.
- Version 44 added the value quantifiers `any` and `every`, extended the implicit `any` from records to the elements of a record, allowed a count to combine products, added the channel-only qualifier `@*:<channel>`, removed `min` and `max`, and renamed the band parameter from `{filter}` to `{band}`. Programs that use `min`, `max` or `{filter}` are refused with a message giving the new form.
- Version 45 attached each `where` to the clause it follows and made `filter` a stage of its own (section 4).
- Version 46 stores each condition on the step that uses it and represents `latest` as a step of its own. Since then a condition fetches the products it tests.
- Version 47 replaced `with` by `fetch` for products from brokers and `derive` for products Alertissimo computes, added the composite light curve, and named derived products `<product>@<method>:alertissimo` (section 5). Saved workflows that use earlier derived-product names or operations must be recompiled.
- Version 48 added named populations with `as`, pairs built by `match <name>, <name> where …`, bindings of measurements with `first`, `last`, `any` and `every`, time relations with `before`, `after` and `of`, and survey-qualified points in composite light curves (section 7).
- Version 49 added arithmetic in comparisons (section 4).
- Version 50 added gravitational-wave events from LVK, with `event` and `events`, and matching with their sky maps, with `inside <name>.skymap at <level>%` (section 8). Within version 50, `first` and `last` were corrected to choose among detections only (section 7). Before the correction they could choose an upper limit, which has no position, so a saved run from versions 48 to 50 that binds `first` or `last` to measurements is refused with a message to recompile.
