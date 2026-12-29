# Language reference

An Alertissimo program is a short text that says which objects to look at, what to fetch about them from which brokers, which conditions they must meet and what to do with the result. This page describes every clause of the language at version 47. The formal grammar is [`alertissimo/dsl/grammar.lark`](../alertissimo/dsl/grammar.lark); the chapters linked from each section give the details and worked examples.

Every program on this page is checked against the current code when the documentation is built.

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

The surveys are `ztf` and `lsst` (Rubin). The brokers are `alerce`, `antares`, `fink` and `lasair`; `via` names the ones to ask. A program that leaves the choice open where several brokers could answer is refused as ambiguous. Each object keeps its survey identity: a ZTF object and its Rubin counterpart are two objects, which `match` can link.

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr from ztf via alerce, lasair
```

## 3. Space and time

**`inside (<ra>, <dec>, <radius>)`** searches a circle. Right ascension and declination are ICRS degrees. The radius takes a unit: `arcsec`, `arcmin` or `deg`. Each object found gets its distance from the centre, per broker, at `summary@alertissimo:<broker>.separation.total` ([Distance from the cone centre](cone_distance.md)).

**`within`** selects by detection time:

- `within 7d`: at least one valid detection in the last seven days. Durations take `s`, `min`, `h`, `d` or `w`.
- `within <start>, <end>`: at least one valid detection between two times, given as ISO 8601 times with a time zone (`2026-12-01T00:00:00Z`) or as MJD values. The pair may also be written in square brackets with quoted times.
- `first within …` and `last within …`: the first or the last detection falls in the window.

```dsl
objects from ztf via alerce
inside (120, -6, 5arcsec)
first within 2026-12-01T00:00:00Z, 2026-12-10T00:00:00Z
```

**`latest <N>`** keeps the N objects with the most recent activity at that point in the program.

Each broker and survey admits only the temporal forms it can prove; where it can't, the program is refused instead of guessed. The [discovery reference](discovery_integration.md#eight-providersurvey-support-matrix) lists which pairs admit which forms, and [Light, time and completeness](diversity/measurement.md) explains why.

## 4. Conditions: `where` and `filter`

**`where`** attaches to the search, `latest`, `confirm` or `fetch` on the same line or the next line. Alertissimo fetches missing broker material needed by a condition when a route can supply it. A condition on an Alertissimo-derived product requires its preceding `derive` clause.

**`filter`** selects from the objects at that point in the program. `latest 10 where P` selects the ten newest objects satisfying P. `latest 10` followed by `filter P` can leave fewer.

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

An unqualified path combines records from every producer and broker in scope. With `with lightcurve via alerce, lasair`, `count(lightcurve.points where …)` counts the points of both light curves, and a detection delivered by both brokers is counted twice; `lightcurve@*:alerce.points` restricts the count to ALeRCE.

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

`derive lightcurve` uses `photometry_v1` by default. It computes rates, colours and SNR on the composite curve. Use `derive lightcurve using composite` for the merged and unit-normalized points. Available broker light curves are reused, and `derive` retrieves the required light curves when they have not already been fetched. An explicit `fetch lightcurve via <broker>` selects a single broker's curve as input. Use `within` on the derivation to limit its input points to a closed interval.

```dsl
objects ZTF26aaonmha from ztf via alerce, fink
derive lightcurve using composite within 7d
filter any lightcurve@composite:alertissimo.points.photometry.g.psf.mag < 19mag
```

The composite treats detections with the same survey, band and epoch within one second as duplicates across brokers. The order of `via` chooses the primary values. Later brokers fill gaps. Each point gives its survey and primary broker in `provenance.origin` and `provenance.broker`. When later brokers supply missing values, `provenance.filled_from` lists those brokers in `via` order. Flux in nJy and AB magnitude are related by m = 31.4 − 2.5 log₁₀(f / nJy). Magnitude error is 1.0857 times flux error divided by positive flux. Nonpositive flux has unknown magnitude. Converted fields are marked in point provenance.

A Rubin forced point below 5σ supplies a derived upper limit with flux 5 times the reported flux error and the corresponding AB magnitude. The measured forced flux stays available on the point. A detection takes precedence over a coincident forced point. Broker records retain their original values.

Derived records use `<product>@<method>:alertissimo`. Use `@*:alertissimo` to select local products by channel. The nearest-time colour forms are `derive color-magnitude <colour> vs <field>` and `derive color-color <colour> vs <colour>`, optionally followed by `within`. Local classifier syntax is `derive classification using <method>`. Validation refuses an unregistered method.

## 6. Agreement between brokers: `confirm` and `match`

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

**`match [from <survey> [via <broker>]] on position inside <radius>`** finds each object's counterpart in the other survey and links the pair:

```dsl
objects ZTF26aaonmha, ZTF26abbrrpr from ztf via lasair
match from lsst via lasair on position inside 1arcsec
```

## 7. Output: `order by`, `export` and `notify`

**`order by <path> [asc|desc][, …]`** orders the result as it is shown and exported. It doesn't select: `latest N` still chooses by recency.

**`export as <format> [to "<path>"]`** writes the result to a file: `json`, `jsonl`, `csv`, `ecsv` or `watchlist-csv`. **`notify email to me`** or **`notify email to "<address>"`** sends the result by email. Both are described in [Monitoring, native queries and delivery](monitoring.md#5-export).

```dsl
objects from ztf via alerce
inside (210.910674, 54.31165, 600arcsec)
order by summary@alertissimo:alerce.separation.total
export as ecsv to "m101.ecsv"
```

## 8. Monitoring

**`monitor batch <duration>`** repeats a program every period, at least `15min`, and reports objects with new data. **`monitor live`** reads a Lasair topic as messages arrive. Under `monitor`, `latest` and fixed `first` or `last` windows are refused. [Monitoring, native queries and delivery](monitoring.md) covers both, together with how quickly new data reaches each broker.

```dsl
objects ZTF23aaklqou, ZTF26aaonmha from ztf via alerce
monitor batch 1h
notify email to me
```

## 9. Outside the beta language

Some forms are parsed but refused, so that a program asking for them fails clearly instead of being read differently:

<!-- dsl-check: expect-error "ranked by is not part of the beta DSL" -->
```dsl
objects from ztf via alerce
inside (120, -6, 5arcsec)
ranked by classification@headline:alerce.best.probability desc
```

- `ranked by`, a custom score ranking; derive a product with `using` and sort with `order by` instead.
- `match … within <duration>`, matching in time, and matching across messengers.
- Named element bindings, general arithmetic and nested aggregates in conditions.
- `min` and `max`, which are reserved for arithmetic. A program using them is refused with the equivalent quantified form: `min(x) < c` is `any x < c`, and `min(x) > c` is `every x > c`.

<!-- dsl-check: expect-error "min/max are retired" -->
```dsl
objects ZTF23aaklqou from ztf via fink
fetch lightcurve via fink
filter min(lightcurve@ztf:fink.points.photometry.g.psf.mag) < 16mag
```

## 10. Versions

Every compiled program records the language version it was written for; the current version is 47. When a version renames a record path, programs and saved workflows that use the old path are refused with a message to recompile, so an old program never runs silently with a different meaning. Each change is described in the [architecture notes](../ARCHITECTURE.md), under the version that introduced it. Version 42 moved Fink's Legacy Survey DR8 redshift on Rubin to `crossmatch@legacy_survey_dr8:fink.redshift.photometric`. Version 43 added units in comparisons (section 4) and renamed no path, so programs written for version 42 keep their meaning. Version 44 added the value quantifiers `any` and `every`, extended the implicit `any` from records to the elements of a record, allowed a count to combine products, added the channel-only qualifier `@*:<channel>`, removed `min` and `max`, and renamed the band parameter from `{filter}` to `{band}`. Programs that use `min`, `max` or `{filter}` are refused with a message giving the new form; Version 46 stores conditions on the steps that use them and represents `latest` as a step. Loading a saved workflow upgrades compatible intent to this representation.

Version 47 replaces `with` with `fetch` for broker retrieval and `derive` for local computation. Saved workflows that use the previous derived-product names or operations require recompilation.
