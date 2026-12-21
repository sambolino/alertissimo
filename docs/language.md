# Language reference

An Alertissimo program is a short text that says which objects to look at, what to fetch about them from which brokers, which conditions they must meet and what to do with the result. This page describes every clause of the language at version 43. The formal grammar is [`alertissimo/dsl/grammar.lark`](../alertissimo/dsl/grammar.lark); the chapters linked from each section give the details and worked examples.

Every program on this page is checked against the current code when the documentation is built.

## 1. The shape of a program

The first line selects candidates. Each further clause goes on its own line:

```dsl
objects from ztf via alerce
inside (210.910674, 54.31165, 10arcsec)
with lightcurve via fink
filter count(lightcurve@ztf:fink.points where photometry.g.psf.mag < 19) >= 5
```

Keywords are case-insensitive and are written in lowercase. Indentation has no meaning. A condition can continue over several lines inside parentheses. A `#` starts a comment that runs to the end of the line, except inside a quoted string.

The clauses don't run in the order they are written. Alertissimo builds the initial population from the first line, `inside`, `within` and `where`; then applies `confirm`; then `latest`. It then fetches the products named by `with` and applies `filter` to them. `order by` orders the final result, and the delivery clauses (`monitor`, `export`, `notify`) act on it.

A program can also continue an earlier result. Such a *fragment* has no first line and may contain only `filter`, `with`, `confirm`, `match`, `order by`, `monitor`, `export` and `notify`; it works on the objects the previous program returned:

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

**`latest <N>`** keeps the N objects with the most recent activity, after the other conditions on the initial population.

Each broker and survey admits only the temporal forms it can prove; where it can't, the program is refused instead of guessed. The [discovery reference](discovery_integration.md#eight-providersurvey-support-matrix) lists which pairs admit which forms, and [Light, time and completeness](diversity/measurement.md) explains why.

## 4. Conditions: `where` and `filter`

**`where`** is the condition for the initial population. Alertissimo fetches whatever evidence the condition needs, from the brokers it names, and evaluates it before `confirm` and `latest`.

**`filter`** is evaluated after the products named by `with` have been fetched. It removes objects and never adds new ones in their place: with `latest 10`, a `where` keeps looking until it has ten objects that pass, while a `filter` can leave fewer.

```dsl
objects from ztf via alerce
latest 10
where classification@headline:alerce.best.taxon = "supernova"
```

Conditions compare record paths with `=`, `!=`, `<`, `<=`, `>`, `>=`, test presence with `exists <path>` or `<path> exists`, and combine with `and`, `or`, `not` and parentheses. The logic has three values: a condition on data a broker didn't deliver is *unknown*, never false, and `not` of unknown is still unknown. A program keeps only the objects for which the condition is true.

**Record paths** name the noun, its producer and channel, and the field: `classification@lc_classifier:alerce.best.taxon`, `crossmatch@gaia_dr3:antares.astrometric_solution.parallax`, `summary@ztf:alerce.time.first_mjd`. `classification@headline:<broker>` is each broker's normalized headline classification. The [glossary](diversity/glossary.md) explains the notation, and the three diversity chapters show what each broker delivers: [crossmatches](diversity/crossmatch.md), [classifications](diversity/classification.md), [measurements and light curves](diversity/measurement.md).

A path in `where`, `filter` or `order by` must be one that a broker in scope delivers for the program's survey. The ontology declares more fields than any single broker fills: ALeRCE's ZTF summary carries the mean and median g-band PSF magnitude, for example, but no single value at `photometry.g.psf.mag`. A condition on such a path would be unknown for every object, so the program is refused when it is checked:

<!-- dsl-check: expect-error "is not delivered by the brokers in scope" -->
```dsl
objects ZTF23aaklqou from ztf via alerce
filter summary@ztf:alerce.photometry.g.psf.mag < 19
```

Records that Alertissimo derives count as delivered when the program produces them: the distance from the cone centre in a program with `inside`, and light-curve products derived with `using`.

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
with crossmatch via alerce
filter crossmatch.separation.total < 2arcsec and summary.time.timespan_days > 30d
```

A magnitude compared with a flux-density field is read as an AB magnitude. Rubin light curves carry PSF flux in nJy, and 19 mag AB corresponds to 10^((31.4 − 19)/2.5) ≈ 91,201 nJy. Since the operator is kept, a brighter flux is a larger number: the program below keeps the object if its brightest g-band point is brighter than 19 mag.

```dsl
object 170587117485817955 from lsst via fink
with lightcurve via fink
filter max(lightcurve@lsst:fink.points.photometry.g.psf.flux) > 19mag
```

A unit that cannot be converted to the field's unit is refused: a magnitude against an angle, any unit on a field with no declared unit (such as a redshift) or on a `count`, a flux density against a catalogue magnitude, and a duration against an epoch such as `first_mjd`.

<!-- dsl-check: expect-error "are not convertible" -->
```dsl
objects ZTF23aaklqou from ztf via alerce
with crossmatch via alerce
filter crossmatch.separation.total < 19mag
```

The compiled workflow keeps both the converted number, which planning and evaluation use, and the literal as written, which appears in the workflow receipt.

**Collections** such as light-curve points and classifier outputs take `count`, `min`, `max`, and the quantifiers `for any` and `for every`:

```dsl
objects ZTF23aaklqou from ztf via fink
with lightcurve via fink
filter for every {filter} in [g, r]: (min(lightcurve@ztf:fink.points.photometry.{filter}.psf.mag) < 16)
```

[Collection expressions](dsl_collections.md) gives the full rules.

**Broker queries.** `where native "<text>"` passes a Lasair SQL condition or an ANTARES Elasticsearch query through unchanged, and `where topic "<name>"` reads a saved Lasair filter's stream. Both are described in [Monitoring, native queries and delivery](monitoring.md).

## 5. Products: `with`

```text
with <product>[.<component>] [from <producer>] [via <broker>[, <broker>]] [using <method>] [where <condition>]
```

The products are `summary`, `measurement`, `lightcurve`, `classification`, `crossmatch` and `data_product` (images). `from` names a classifier or catalogue (`with classification from snn via fink`, `with crossmatch from gaia_dr3 via antares`). A component after a dot requires that part of the product, for example `with lightcurve.forced_photometry_points via alerce`.

A single `via <broker>` fetches the product from that broker, whichever broker found the object. A list, `via alerce, fink`, chooses among the brokers named on the first line.

`using photometry_v1` derives a light curve in Alertissimo from the broker light curves available; the result is `lightcurve@alertissimo:<broker>`. An inline `where` tests the product's own fields:

```dsl
objects ZTF23aaklqou from ztf via alerce
with lightcurve via fink where count(points) >= 10
```

## 6. Agreement between brokers: `confirm` and `match`

**`confirm by <N> [via <voice>, …]`** keeps an object only if at least N voices support the `where` condition. A voice is a broker or a classifier at a broker (`lc_classifier_bhrf_forced_phot:alerce`). Without `via`, the brokers on the first line are the voices. Each voice must establish the whole condition from its own data, whatever the condition is about: a classification, a measurement or both. A voice without the data needed casts no vote. Voices are counted as written; Alertissimo does not test whether two classifiers are methodologically independent. [Classification diversity](diversity/classification.md) explains how classifications from different brokers are compared.

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr from ztf via alerce, fink, lasair
where classification.best.taxon = "supernova"
confirm by 2
```

Without a `where` condition, `confirm` asks about existence: a voice supports an object when its broker has a record of that exact object. `filter`, `match` and an earlier `confirm` end the reach of a `where` condition, so a `confirm` written after any of them is also an existence confirmation.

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

## 10. Versions

Every compiled program records the language version it was written for; the current version is 43. When a version renames a record path, programs and saved workflows that use the old path are refused with a message to recompile, so an old program never runs silently with a different meaning. Each change is described in the [architecture notes](../ARCHITECTURE.md), under the version that introduced it. Version 42 moved Fink's Legacy Survey DR8 redshift on Rubin to `crossmatch@legacy_survey_dr8:fink.redshift.photometric`. Version 43 added units in comparisons (section 4) and renamed no path, so programs written for version 42 keep their meaning; saved workflows keep the version they were compiled with.
