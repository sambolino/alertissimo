# NLP dataset sync to DSL v50

The training corpus teaches the full v50 form. It spells out each fetch before
a condition on broker records, uses derive for local computation, and places
the product fetches for a match in the appropriate population. The prompt and
Ollama Modelfile carry the same instructions. Broker-native queries and topics
are outside the generation scope.

This audit compares the template source from `feature/nlp` at `8f41b611`
with its v50 version after bringing in `main` at `dab631b3`. The old and
new programs below are grouped by source template. Each parameterized family
shows the actual DSL template with schematic `<id>`, `<ra>`, `<dec>`,
and `<radius>` slots. The concrete survey, broker, product, and recency
limit are shown for each changed family. The slots expand over the original
ID and coordinate lists. Each distinct program is planned offline before
paraphrases are emitted.

The previous JSONL held 13,400 rows and 134
distinct programs. Against v50, its distinct programs gave
41 runnable results, 76 parse
errors, 10 semantic errors, and
7 planning or capability
deferrals. The new JSONL has 17,600 rows and 176 distinct
programs at seed 42. One-off programs pass the public validator and planner.
Batch programs pass the public validator for the batch runner, and their
poll plans are checked without calling providers. The freeze test compares
the checked-in JSONL with the generated rows.

```bash
PYTHONPATH=. python examples/prepare_finetune_dataset.py
```

## Parameterized families

V numbers follow the previous order of `_variants()`. V10 (ALeRCE ZTF
latest cone), V11 (Lasair Rubin latest cone), V12 (two-survey latest cone),
and V18 (explicit time ordering after latest) already validate and are
retained. The two dropped families are included below.

### V01 ANTARES ZTF light curve

The same broker and product use the current `fetch` verb.

Request

> Retrieve the light curve for ZTF object ZTF18acurdih through Antares.

Previous program (parse error)

```text
object <id> from ztf via antares
with lightcurve via antares
```

V50 program

```text
object <id> from ztf via antares
fetch lightcurve via antares
```

### V02 ALeRCE ZTF light curve

The same broker and product use the current `fetch` verb.

Request

> Retrieve the light curve for ZTF object ZTF18acurdih through Alerce.

Previous program (parse error)

```text
object <id> from ztf via alerce
with lightcurve via alerce
```

V50 program

```text
object <id> from ztf via alerce
fetch lightcurve via alerce
```

### V03 Fink ZTF light curve

The same broker and product use the current `fetch` verb.

Request

> Retrieve the light curve for ZTF object ZTF18acurdih through Fink.

Previous program (parse error)

```text
object <id> from ztf via fink
with lightcurve via fink
```

V50 program

```text
object <id> from ztf via fink
fetch lightcurve via fink
```

### V04 Lasair ZTF light curve

The same broker and product use the current `fetch` verb.

Request

> Retrieve the light curve for ZTF object ZTF18acurdih through Lasair.

Previous program (parse error)

```text
object <id> from ztf via lasair
with lightcurve via lasair
```

V50 program

```text
object <id> from ztf via lasair
fetch lightcurve via lasair
```

### V05 Fink Rubin light curve

The same broker and product use the current `fetch` verb.

Request

> Retrieve the light curve for LSST object 313936986529333309 through Fink.

Previous program (parse error)

```text
object <id> from lsst via fink
with lightcurve via fink
```

V50 program

```text
object <id> from lsst via fink
fetch lightcurve via fink
```

### V06 ALeRCE Rubin light curve

The same broker and product use the current `fetch` verb.

Request

> Retrieve the light curve for LSST object 313936986529333309 through Alerce.

Previous program (parse error)

```text
object <id> from lsst via alerce
with lightcurve via alerce
```

V50 program

```text
object <id> from lsst via alerce
fetch lightcurve via alerce
```

### V07 Lasair Rubin light curve

The same broker and product use the current `fetch` verb.

Request

> Retrieve the light curve for LSST object 313936986529333309 through Lasair.

Previous program (parse error)

```text
object <id> from lsst via lasair
with lightcurve via lasair
```

V50 program

```text
object <id> from lsst via lasair
fetch lightcurve via lasair
```

### V08 Fink ZTF classification

The same broker and product use the current `fetch` verb.

Request

> Retrieve its classification for ZTF object ZTF18acurdih through Fink.

Previous program (parse error)

```text
object <id> from ztf via fink
with classification via fink
```

V50 program

```text
object <id> from ztf via fink
fetch classification via fink
```

### V09 ANTARES Gaia and light curve

The deployed ANTARES recipe names Gaia DR3 as `gaia_dr3`. The request and paraphrases name DR3 and both products use `fetch`.

Request

> Find ZTF object ZTF18acurdih through Antares and return its Gaia crossmatch and light curve.

Revised request

> Find ZTF object ZTF18acurdih through Antares and return its Gaia DR3 crossmatch and light curve.

Previous program (parse error)

```text
object <id> from ztf via antares
with crossmatch from gaia via antares
with lightcurve via antares
```

V50 program

```text
object <id> from ztf via antares
fetch crossmatch from gaia_dr3 via antares
fetch lightcurve via antares
```

### V13 Fink and Lasair light curves after a Fink cone

The same broker and product use the current `fetch` verb.

Request

> Search Fink for ZTF objects within 5arcsec of RA 124.88 degrees and Dec -6.0205 degrees, then return their light curves from Fink and Lasair.

Previous program (parse error)

```text
objects from ztf via fink
inside (<ra>, <dec>, <radius>)
with lightcurve via fink
with lightcurve via lasair
```

V50 program

```text
objects from ztf via fink
inside (<ra>, <dec>, <radius>)
fetch lightcurve via fink
fetch lightcurve via lasair
```

### V14 Fink ZTF temporal latest

Dropped. The v50 Fink/ZTF routes require an eligible class or anomaly predicate. Adding either to a request for the newest objects in general would change its selection.

Request

> Find the latest 10 ZTF objects reported through Fink during the last 7 days.

Previous program (planning or capability deferral)

```text
objects from ztf via fink
within 7d
latest 10
```

This template has no v50 replacement.

### V15 Fink cone and real-bogus quality

The retired `detection` noun becomes `measurement`. The filter uses any qualifying measurement after an explicit fetch. The paraphrases now describe selecting objects and consistently use an inclusive threshold of 0.8.

Request

> Find ZTF objects from Fink within 5arcsec of RA 124.88 and Dec -6.0205 and keep only detections with real-bogus score at least 0.8.

Revised request

> Find ZTF objects from Fink within 5arcsec of RA 124.88 and Dec -6.0205 and keep objects with at least one detection whose real-bogus score is at least 0.8.

Previous program (semantic error)

```text
objects from ztf via fink
inside (<ra>, <dec>, <radius>)
filter detection@ztf:fink.quality.real_bogus >= 0.8
```

V50 program

```text
objects from ztf via fink
inside (<ra>, <dec>, <radius>)
fetch measurement via fink
filter any measurement@ztf:fink.quality.real_bogus >= 0.8
```

### V16 ALeRCE class and probability

Fetch classifications before testing the existing ALeRCE class and probability paths. The original ALeRCE record qualifier is preserved.

Request

> Find ALeRCE ZTF objects classified as SN with probability at least 0.5.

Previous program (runnable)

```text
objects from ztf via alerce
where classification@alerce.best.class = "SN" AND classification@alerce.best.probability >= 0.5
```

V50 program

```text
objects from ztf via alerce
fetch classification via alerce
filter classification@alerce.best.class = "SN" and classification@alerce.best.probability >= 0.5
```

### V17 ALeRCE ZTF–Rubin position pairs

Give each survey its own named population with the same cone, then form pairs within one arcsecond in the named match.

Request

> Find LSST and ZTF objects through ALeRCE within 5arcsec of RA 124.88, Dec -6.0205, retaining only positional matches within 1 arcsecond.

Previous program (runnable)

```text
objects from lsst, ztf via alerce
inside (<ra>, <dec>, <radius>)
match on position inside 1arcsec
```

V50 program

```text
objects from ztf via alerce as optical
inside (<ra>, <dec>, <radius>)
objects from lsst via alerce as rubin
inside (<ra>, <dec>, <radius>)
match optical, rubin where optical inside 1arcsec of rubin
```

### V19 Fink class existence and quorum

Dropped. Fink/ZTF has no discovery recipe for a generic test that any class is present. Bare confirmation counted existence and could not establish agreement on a class. A particular discovery class or a shared scientific predicate would change the request.

Request

> Find ZTF objects from Fink whose classification is confirmed by both Fink and Lasair.

Previous program (planning or capability deferral)

```text
objects from ztf via fink
where exists classification.best.class
confirm by 2 via fink, lasair
```

This template has no v50 replacement.

### V20 Fink ZTF lookup with ALeRCE and ANTARES products

The same broker and product use the current `fetch` verb.

Request

> Look up ZTF object ZTF18acurdih on Fink and retrieve light curve from Alerce and crossmatch from Antares.

Previous program (parse error)

```text
object <id> from ztf via fink
with lightcurve via alerce
with crossmatch via antares
```

V50 program

```text
object <id> from ztf via fink
fetch lightcurve via alerce
fetch crossmatch via antares
```

### V21 ALeRCE ZTF lookup with Fink and ALeRCE products

The same broker and product use the current `fetch` verb.

Request

> Look up ZTF object ZTF18acurdih on Alerce and retrieve light curve from Fink and classification from Alerce.

Previous program (parse error)

```text
object <id> from ztf via alerce
with lightcurve via fink
with classification via alerce
```

V50 program

```text
object <id> from ztf via alerce
fetch lightcurve via fink
fetch classification via alerce
```

### V22 ALeRCE Rubin lookup with Fink and ANTARES products

The same broker and product use the current `fetch` verb.

Request

> Look up LSST object 313936986529333309 on Alerce and retrieve light curve from Fink and crossmatch from Antares.

Previous program (parse error)

```text
object <id> from lsst via alerce
with lightcurve via fink
with crossmatch via antares
```

V50 program

```text
object <id> from lsst via alerce
fetch lightcurve via fink
fetch crossmatch via antares
```

### V23 Lasair Rubin lookup with Fink and Lasair products

The same broker and product use the current `fetch` verb.

Request

> Look up LSST object 313936986529333309 on Lasair and retrieve light curve from Fink and classification from Lasair.

Previous program (parse error)

```text
object <id> from lsst via lasair
with lightcurve via fink
with classification via lasair
```

V50 program

```text
object <id> from lsst via lasair
fetch lightcurve via fink
fetch classification via lasair
```

## Families present only in the archived JSONL

The archived corpus predates the v42 generator source at the branch tip. It
has 25 distinct programs in five additional cone families, with one program
for each of the five coordinates. Three families still have faithful v50
forms and are restored to the generator. The two Fink deferrals below account
for the other ten programs.

### A01 Lasair Rubin cone with ascending display order

Restored verbatim from the archived corpus. The latest step selects ten objects, and ordering changes their display order.

Previous program (runnable)

```text
objects from lsst via lasair
inside (<ra>, <dec>, <radius>)
latest 10
order by summary.time.last_mjd asc
```

V50 program

```text
objects from lsst via lasair
inside (<ra>, <dec>, <radius>)
latest 10
order by summary.time.last_mjd asc
```

### A02 ALeRCE ZTF cone requiring classification

Restored with a classification fetch before testing presence of a best class.

Previous program (runnable)

```text
objects from ztf via alerce
inside (<ra>, <dec>, <radius>)
where exists classification.best.class
```

V50 program

```text
objects from ztf via alerce
inside (<ra>, <dec>, <radius>)
fetch classification via alerce
filter classification.best.class exists
```

### A03 ALeRCE ZTF cone with a 30-day window

Restored verbatim. The detection window and recency limit plan together on this ALeRCE route.

Previous program (runnable)

```text
objects from ztf via alerce
inside (<ra>, <dec>, <radius>)
within 30d
latest 5
```

V50 program

```text
objects from ztf via alerce
inside (<ra>, <dec>, <radius>)
within 30d
latest 5
```

### A04 Fink ZTF cone filtering summary magnitudes

Dropped. Fink/ZTF does not deliver an r-band mean PSF magnitude on its summary. The current `summary@ztf:fink.photometry.r.psf.mag.mean` spelling also fails capability validation. A cut on a point would answer a different question.

Previous program (semantic error)

```text
objects from ztf via fink
inside (<ra>, <dec>, <radius>)
filter summary@ztf:fink.photometry.r.mag.mean > 18
```

This archived template has no v50 replacement.

### A05 Fink ZTF cone with a seven-day window

Dropped. The Fink/ZTF cone recipe has no translation for the combined cone and time-window inputs, so it cannot prove the requested temporal latest set.

Previous program (planning or capability deferral)

```text
objects from ztf via fink
inside (<ra>, <dec>, <radius>)
within 7d
latest 10
```

This archived template has no v50 replacement.

## Curated showcases and freeze examples

S numbers follow `_SHOWCASE_EXAMPLES`. S01 (lookup), S16 and S17 (multi-broker
cones), and S20 (multi-key ordering) are valid in their existing form.

F numbers follow `_FROZEN_EXAMPLES`. F05 (relative first-detection cone),
F15 (ordering by derived cone-centre separation), F16 (hourly known-object
monitor), F18 (ECSV and email), and F19 (watchlist export) are valid in their
existing form. F06 is listed because its English request changed.

The separate execution showcase still excludes its four deliberately
deferred programs. They exercise unanchored temporal matching, an unsupported
counterpart source, Fink/ZTF measurement positions where object positions are
required, and a Fink/ZTF taxon discovery that the class index cannot prove.

### S02

The light-curve retrieval uses `fetch`.

Request

> Look up ZTF18abbuksn on ALeRCE as a ZTF object and retrieve its ALeRCE light curve.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with lightcurve via alerce
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch lightcurve via alerce
```

### S03

The measurement retrieval uses `fetch`.

Request

> Retrieve ALeRCE measurements for ZTF object ZTF18abbuksn after looking it up on ALeRCE.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with measurement via alerce
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch measurement via alerce
```

### S04

The required forced-photometry component stays on the light-curve fetch.

Request

> Retrieve the ALeRCE light curve for ZTF18abbuksn, requiring its forced-photometry points, from an ALeRCE ZTF lookup.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with lightcurve.forced_photometry_points via alerce
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch lightcurve.forced_photometry_points via alerce
```

### S05

The summary fetch now precedes the detection-count condition.

Request

> Look up ZTF18abbuksn on ALeRCE as a ZTF object and keep it only if at least one detection is reported.

Previous program (runnable)

```text
objects ZTF18abbuksn from ztf via alerce
filter summary.detection_count >= 1
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch summary via alerce
filter summary.detection_count >= 1
```

### S06

The light-curve fetch stays ahead of the count of points.

Request

> Get the ALeRCE light curve for ZTF18abbuksn from ALeRCE ZTF and require at least one point in that curve.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with lightcurve via alerce
filter count(lightcurve@ztf:alerce.points) >= 1
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch lightcurve via alerce
filter count(lightcurve@ztf:alerce.points) >= 1
```

### S07

The light curve is fetched on its own line. A following filter names the same forced-photometry branch explicitly.

Request

> Look up ALeRCE ZTF object ZTF18abbuksn and request an ALeRCE light curve whose forced-photometry points exist.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with lightcurve via alerce where forced_photometry_points exists
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch lightcurve via alerce
filter lightcurve@ztf:alerce.forced_photometry_points exists
```

### S08

The light-curve fetch precedes both counts. The MJD boundary, upper-limit values, and Boolean conjunction stay the same.

Request

> For ZTF18abbuksn on ALeRCE ZTF, get its ALeRCE light curve and require at least one g-band upper limit before MJD 60000.5 and one g-band non-limit point at or after that time.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with lightcurve via alerce
filter (count(lightcurve@ztf:alerce.points where photometry.g.upper_limit = true and time.mjd < 60000.5) >= 1
and count(lightcurve@ztf:alerce.points where photometry.g.upper_limit = false and time.mjd >= 60000.5) >= 1)
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch lightcurve via alerce
filter (count(lightcurve@ztf:alerce.points where photometry.g.upper_limit = true and time.mjd < 60000.5) >= 1
and count(lightcurve@ztf:alerce.points where photometry.g.upper_limit = false and time.mjd >= 60000.5) >= 1)
```

### S09

The band binder is now `{band}`. Both the magnitude and the upper-limit test use the same bound band.

Request

> Look up ZTF20aaaaaaa and ZTF20bbbbbbb on ALeRCE ZTF and get their Fink light curves. Keep objects with at least five non-upper-limit measurements with a PSF magnitude in each of g and r.

Previous program (parse error)

```text
objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce
with lightcurve via fink
filter for every {filter} in [g, r]: (count(lightcurve@ztf:fink.points where photometry.{filter}.psf.mag exists and photometry.{filter}.upper_limit = false) >= 5)
```

V50 program

```text
objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce
fetch lightcurve via fink
filter for every {band} in [g, r]: (count(lightcurve@ztf:fink.points where photometry.{band}.psf.mag exists and photometry.{band}.upper_limit = false) >= 5)
```

### S10

The light-curve fetch stays ahead of the count of points.

Request

> Look up ZTF20aaaaaaa and ZTF20bbbbbbb on ALeRCE ZTF. Retrieve their Fink light curves and keep only objects whose Fink light curve has at least ten points.

Previous program (parse error)

```text
objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce
with lightcurve via fink
filter count(lightcurve@ztf:fink.points) >= 10
```

V50 program

```text
objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce
fetch lightcurve via fink
filter count(lightcurve@ztf:fink.points) >= 10
```

### S11

V44 retired `min` in conditions and renamed the band binder. Testing whether any g- or r-band PSF magnitude is below 19 expresses the bright-point witness directly. Missing PSF branches and empty domains follow the v50 quantifier rules.

Request

> Look up ZTF20aaaaaaa and ZTF20bbbbbbb on ALeRCE ZTF, with Fink light curves. Keep an object if its minimum PSF magnitude is below 19 in either g or r.

Previous program (parse error)

```text
objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce
with lightcurve via fink
filter for any {filter} in [g, r]: (min(lightcurve@ztf:fink.points.photometry.{filter}.psf.mag) < 19)
```

V50 program

```text
objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce
fetch lightcurve via fink
filter for any {band} in [g, r]: (any lightcurve@ztf:fink.points.photometry.{band}.psf.mag < 19)
```

### S12

The light-curve fetch precedes the two alternative counts.

Request

> Look up ZTF20aaaaaaa and ZTF20bbbbbbb on ALeRCE ZTF with Fink light curves. Keep objects with at least five points with a PSF magnitude in g, or at least five with a PSF magnitude in r.

Previous program (parse error)

```text
objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce
with lightcurve via fink
filter count(lightcurve@ztf:fink.points where photometry.g.psf.mag exists) >= 5 or count(lightcurve@ztf:fink.points where photometry.r.psf.mag exists) >= 5
```

V50 program

```text
objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce
fetch lightcurve via fink
filter count(lightcurve@ztf:fink.points where photometry.g.psf.mag exists) >= 5 or count(lightcurve@ztf:fink.points where photometry.r.psf.mag exists) >= 5
```

### S13

The broker curve is fetched and `photometry_v1` runs on a separate `derive` line.

Request

> Find ZTF18abbuksn on ALeRCE ZTF, retrieve its ALeRCE light curve and derive the photometry_v1 light-curve products from it.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with lightcurve via alerce
with lightcurve using photometry_v1
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch lightcurve via alerce
derive lightcurve using photometry_v1
```

### S14

The broker curve is fetched before derivation. The rate path is qualified by method `photometry_v1` and channel `alertissimo`.

Request

> Find ZTF18abbuksn on ALeRCE ZTF, get its ALeRCE light curve and derive photometry_v1 products. Keep it if at least one derived g-band magnitude rate is negative.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with lightcurve via alerce
with lightcurve using photometry_v1
filter count(lightcurve@alertissimo:alerce.magnitude_rate_points where photometry.g.mag.rate < 0) >= 1
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch lightcurve via alerce
derive lightcurve using photometry_v1
filter count(lightcurve@photometry_v1:alertissimo.magnitude_rate_points where photometry.g.mag.rate < 0) >= 1
```

### S15

The same derived-product qualification applies to `from_upper_limit`. The offline showcase fixture gives unknown because it cannot prove a complete mixed history.

Request

> For ZTF18abbuksn on ALeRCE ZTF get the ALeRCE light curve, run photometry_v1 and require at least one derived magnitude-rate point marked as coming from an upper limit.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with lightcurve via alerce
with lightcurve using photometry_v1
filter count(lightcurve@alertissimo:alerce.magnitude_rate_points where from_upper_limit = true) >= 1
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch lightcurve via alerce
derive lightcurve using photometry_v1
filter count(lightcurve@photometry_v1:alertissimo.magnitude_rate_points where from_upper_limit = true) >= 1
```

### S18

The request asks both voices to support a supernova taxon. The fetch supplies both classifiers and the condition belongs on `confirm`. The old search condition followed by bare `confirm` tested a taxon on the population and quorum on existence.

Request

> Find ZTF objects via Fink and ALeRCE within 5 arcsec of RA 120 degrees, Dec -6 degrees, with a supernova best taxon confirmed by both discovery brokers.

Previous program (runnable)

```text
objects from ztf via fink, alerce
inside (120, -6, 5arcsec)
where classification.best.taxon = "supernova"
confirm by 2
```

V50 program

```text
objects from ztf via fink, alerce
inside (120, -6, 5arcsec)
fetch classification via fink, alerce
confirm by 2 where classification.best.taxon = "supernova"
```

### S19

The light-curve retrieval uses `fetch`. The English now explicitly selects the newest object first, checks its existence quorum, and then asks for the light curve.

Request

> Via ALeRCE, find the latest ZTF object within 1 arcsec of RA 124.87996115142856 degrees and Dec -6.0205001 degrees confirmed by both Fink and Lasair, and retrieve its Fink light curve.

Revised request

> Via ALeRCE, find the latest ZTF object within 1 arcsec of RA 124.87996115142856 degrees and Dec -6.0205001 degrees. If both Fink and Lasair know it, retrieve its Fink light curve.

Previous program (parse error)

```text
objects from ztf via alerce
inside (124.87996115142856, -6.0205001, 1arcsec)
latest 1
confirm by 2 via fink, lasair
with lightcurve via fink
```

V50 program

```text
objects from ztf via alerce
inside (124.87996115142856, -6.0205001, 1arcsec)
latest 1
confirm by 2 via fink, lasair
fetch lightcurve via fink
```

### S21

The named optical set contains a ZTF identifier in the form used by real requests. The open Rubin set is searched by the same one-arcsecond position relation. The earlier numbers came from the offline showcase executor.

Request

> Look up ZTF objects 123456789123456789 and 123456789123456790 through ALeRCE, then match to Rubin counterparts on ALeRCE within 1 arcsec.

Revised request

> Look up ZTF18acurdih through ALeRCE, then find its ALeRCE Rubin counterparts within 1 arcsec.

Previous program (runnable)

```text
objects 123456789123456789, 123456789123456790 from ztf via alerce
match from lsst via alerce on position inside 1arcsec
```

V50 program

```text
object ZTF18acurdih from ztf via alerce as optical
objects from lsst via alerce as rubin
match optical, rubin where optical inside 1arcsec of rubin
```

### S22

Fetch both catalogue products before applying the same G and W1 magnitude conditions. The catalogue names and band case are retained.

Request

> Look up ZTF20aafqubg through ANTARES ZTF. Get Gaia DR3 and AllWISE crossmatches and require Gaia G magnitude below 30 and AllWISE W1 PSF magnitude below 30.

Previous program (parse error)

```text
objects ZTF20aafqubg from ztf via antares
with crossmatch from gaia_dr3 via antares
with crossmatch from allwise via antares
filter crossmatch@gaia_dr3:antares.photometry.G.mag < 30 AND crossmatch@allwise:antares.photometry.W1.psf.mag < 30
```

V50 program

```text
objects ZTF20aafqubg from ztf via antares
fetch crossmatch from gaia_dr3 via antares
fetch crossmatch from allwise via antares
filter crossmatch@gaia_dr3:antares.photometry.G.mag < 30 AND crossmatch@allwise:antares.photometry.W1.psf.mag < 30
```

### F01

The old bare numeric bounds pass through to ISO parsing in this cone recipe, which refuses them. The replacement uses the UTC instants corresponding to the same two MJD bounds.

Request

> Search ALeRCE ZTF within 5 arcsec of RA 120 and Dec -6 for objects first detected between MJD 58000 and 59000.

Previous program (planning or capability deferral)

```text
objects from ztf via alerce
inside (120, -6, 5arcsec)
first within 58000, 59000
```

V50 program

```text
objects from ztf via alerce
inside (120, -6, 5arcsec)
first within 2017-09-04T00:00:00Z, 2020-05-31T00:00:00Z
```

### F02

Fetch the named ALeRCE light-curve classifier before scanning outputs for the taxon and rank.

Request

> Find ZTF18abbuksn on ALeRCE ZTF and retrieve the ALeRCE light-curve classification. Keep it when any output has a supernova taxon and rank 2.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with classification from lc_classifier via alerce
filter for any {output}: (classification@lc_classifier:alerce.assessment.{output}.taxon = "supernova" and classification@lc_classifier:alerce.assessment.{output}.rank = 2)
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch classification from lc_classifier via alerce
filter for any {output}: (classification@lc_classifier:alerce.assessment.{output}.taxon = "supernova" and classification@lc_classifier:alerce.assessment.{output}.rank = 2)
```

### F03

V44 retired `max` for this condition. `every` expresses the claimed bound on all g-band PSF magnitudes. Under v50 completeness rules, an incomplete history can leave `every` unknown.

Request

> Look up ZTF20aaaaaaa and ZTF20bbbbbbb on ALeRCE ZTF, then keep objects whose Fink light curve has a maximum g-band PSF magnitude below 21.

Previous program (parse error)

```text
objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce
with lightcurve via fink
filter max(lightcurve@ztf:fink.points.photometry.g.psf.mag) < 21
```

V50 program

```text
objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce
fetch lightcurve via fink
filter every lightcurve@ztf:fink.points.photometry.g.psf.mag < 21
```

### F04

Fetch the Fink image data product with the current retrieval verb.

Request

> Get the Rubin image stamps for Fink object 170587117485817955 through Fink.

Previous program (parse error)

```text
object 170587117485817955 from lsst via fink
with data_product via fink
```

V50 program

```text
object 170587117485817955 from lsst via fink
fetch data_product via fink
```

### F06

The DSL already runs. The request now asks for the existence votes the bare quorum actually counts. An agreement condition requires a stated predicate.

Request

> Look up ZTF20aaaaaaa through Fink ZTF and require agreement from the ALeRCE headline and its forced-photometry BHRF classifier.

Revised request

> Look up ZTF20aaaaaaa through Fink ZTF and require existence votes from ALeRCE and its forced-photometry BHRF classifier.

Previous program (runnable)

```text
object ZTF20aaaaaaa from ztf via fink
confirm by 2 via alerce, lc_classifier_bhrf_forced_phot:alerce
```

V50 program

```text
object ZTF20aaaaaaa from ztf via fink
confirm by 2 via alerce, lc_classifier_bhrf_forced_phot:alerce
```

### F07

Fetch the named classifier before reading its own best taxon.

Request

> Find ZTF18abbuksn on ALeRCE ZTF and select it if the ALeRCE light-curve classifier best taxon is a supernova.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with classification from lc_classifier via alerce
filter classification@lc_classifier:alerce.best.taxon = "supernova"
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch classification from lc_classifier via alerce
filter classification@lc_classifier:alerce.best.taxon = "supernova"
```

### F08

Fetch CATS explicitly. The named `SN_like` output and its taxon path remain valid.

Request

> Get the Fink CATS classification for Rubin object 170587117485817955 on Fink. Require its SN_like output to map to a supernova taxon.

Previous program (parse error)

```text
object 170587117485817955 from lsst via fink
with classification from cats via fink
filter classification@cats:fink.assessment.SN_like.taxon = "supernova"
```

V50 program

```text
object 170587117485817955 from lsst via fink
fetch classification from cats via fink
filter classification@cats:fink.assessment.SN_like.taxon = "supernova"
```

### F09

Fetch SNN before quantifying over its paired contests, preserving the positive-class taxon and probability tests.

Request

> Get the Fink SNN classifications for ZTF21abfmbix from Fink ZTF and keep it if any paired SNN contest has an SN Ia positive-class taxon and probability at least 0.8.

Previous program (parse error)

```text
object ZTF21abfmbix from ztf via fink
with classification from snn via fink
filter for any {positive}, {reference}: (classification@snn:fink.contest.{positive}.taxon = "snia" and classification@snn:fink.contest.{positive}.{reference}.probability >= 0.8)
```

V50 program

```text
object ZTF21abfmbix from ztf via fink
fetch classification from snn via fink
filter for any {positive}, {reference}: (classification@snn:fink.contest.{positive}.taxon = "snia" and classification@snn:fink.contest.{positive}.{reference}.probability >= 0.8)
```

### F10

Fetch SNN before quantifying over every contest from the single named producer.

Request

> Retrieve the SNN classification of ZTF21abfmbix via Fink ZTF and require that every published SNN contest has a probability above 0.5.

Previous program (parse error)

```text
object ZTF21abfmbix from ztf via fink
with classification from snn via fink
filter for every {positive}, {reference}: (classification@snn:fink.contest.{positive}.{reference}.probability > 0.5)
```

V50 program

```text
object ZTF21abfmbix from ztf via fink
fetch classification from snn via fink
filter for every {positive}, {reference}: (classification@snn:fink.contest.{positive}.{reference}.probability > 0.5)
```

### F11

Fetch SNN before testing the exact `SNIa.nonIa` contest and threshold.

Request

> Look up ZTF21abfmbix through Fink ZTF and retrieve the Fink SNN classification. Require at least 0.9 probability for SNIa versus nonIa.

Previous program (parse error)

```text
object ZTF21abfmbix from ztf via fink
with classification from snn via fink
filter classification@snn:fink.contest.SNIa.nonIa.probability >= 0.9
```

V50 program

```text
object ZTF21abfmbix from ztf via fink
fetch classification from snn via fink
filter classification@snn:fink.contest.SNIa.nonIa.probability >= 0.9
```

### F12

The required `MedianBRP` component stays on the ALeRCE summary fetch.

Request

> Look up ZTF18abbuksn through ALeRCE ZTF, retrieve its ALeRCE g-band MedianBRP summary feature and keep values at least zero.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with summary.photometry.g.feature.MedianBRP via alerce
filter summary.photometry.g.feature.MedianBRP >= 0
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch summary.photometry.g.feature.MedianBRP via alerce
filter summary.photometry.g.feature.MedianBRP >= 0
```

### F13

Request the `Timespan` summary component explicitly, then filter on the same ALeRCE field.

Request

> Find ZTF18abbuksn in ALeRCE ZTF if its ALeRCE summary feature Timespan is above 900.

Previous program (runnable)

```text
objects ZTF18abbuksn from ztf via alerce
where summary@ztf:alerce.feature.Timespan > 900
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch summary.feature.Timespan via alerce
filter summary@ztf:alerce.feature.Timespan > 900
```

### F14

Use `fetch` for the ALeRCE image product.

Request

> Look up ZTF18abbuksn on ALeRCE ZTF with its ALeRCE image stamps.

Previous program (parse error)

```text
objects ZTF18abbuksn from ztf via alerce
with data_product via alerce
```

V50 program

```text
objects ZTF18abbuksn from ztf via alerce
fetch data_product via alerce
```

### F17

Fetch the anomaly producer before testing its flag. The full form still plans the Fink anomaly route for the daily batch window and retains the JSONL destination.

Request

> Check Fink ZTF daily for newly reported objects with the anomaly flag set and append the results to fink-anomalies.jsonl.

Previous program (batch runner)

```text
objects from ztf via fink
where classification@anomaly_detection:fink.assessment.anomaly.flag = true
monitor batch 1d
export as jsonl to "fink-anomalies.jsonl"
```

V50 program

```text
objects from ztf via fink
fetch classification from anomaly_detection via fink
filter classification@anomaly_detection:fink.assessment.anomaly.flag = true
monitor batch 1d
export as jsonl to "fink-anomalies.jsonl"
```

## New v50 examples

The additions cover unit-aware arithmetic, named temporal and positional
pairs, the composite, LVK lookups and searches, and all three modes of sky-map
selection. They also include explicit full-form examples for named Fink tags
and headline selection before latest.

### N01

> Look up ZTF23aaklqou on ALeRCE ZTF. Keep it if the mean g-band PSF magnitude minus the mean r-band PSF magnitude exceeds 0.5 mag.

```text
object ZTF23aaklqou from ztf via alerce
fetch summary via alerce
filter summary.photometry.g.psf.mag.mean - summary.photometry.r.psf.mag.mean > 0.5mag
```

### N02

> Look up ZTF18abbuksn on ALeRCE ZTF and require its last observation, shifted back by two days, to be later than its first.

```text
objects ZTF18abbuksn from ztf via alerce
fetch summary via alerce
filter summary.time.last_mjd - 2d > summary.time.first_mjd
```

### N03

> Pair Fink objects ZTF18acurdih in ZTF and 313936986529333309 in Rubin. Require their first detections to be within 1 arcsec, with the ZTF detection at most 30 days before the Rubin detection.

```text
object ZTF18acurdih from ztf via fink as optical
fetch measurement
object 313936986529333309 from lsst via fink as rubin
fetch measurement
match first optical.measurement as a, first rubin.measurement as b
  where a inside 1arcsec of b and a within 30d before b
```

### N04

> Pair Fink objects ZTF18acurdih in ZTF and 313936986529333309 in Rubin if the first ZTF detection is within 1 arcsec of the Rubin object. Merge their light curves and keep the pair if a ZTF g-band point in the composite is brighter than 19 mag.

```text
object ZTF18acurdih from ztf via fink as optical
fetch measurement
object 313936986529333309 from lsst via fink as rubin
match first optical.measurement as detection, rubin where detection inside 1arcsec of rubin
fetch lightcurve
derive lightcurve using composite
filter any lightcurve@composite:alertissimo.points@ztf.photometry.g.psf.mag < 19mag
```

### N05

> Look up ZTF26aaonmha on ALeRCE and Fink. Merge their ZTF light curves from the past seven days with ALeRCE first, and require a g-band PSF measurement brighter than 19 mag in the composite.

```text
object ZTF26aaonmha from ztf via alerce, fink
fetch lightcurve via alerce, fink
derive lightcurve using composite within 7d
filter any lightcurve@composite:alertissimo.points.photometry.g.psf.mag < 19mag
```

### N06

> Search LVK alerts in GraceDB from May 20 to June 5, 2023 at midnight UTC, keeping only alerts marked significant.

```text
events from lvk via gcn within 2023-05-20T00:00:00Z, 2023-06-05T00:00:00Z
fetch measurement
filter measurement.gravitational_wave.significant = true
```

### N07

> Look up LVK event S230529ay in GraceDB, get its classification and require a neutron-star–black-hole probability above 0.5.

```text
event S230529ay from lvk via gcn
fetch classification
filter classification@lvk:gcn.assessment.nsbh.probability > 0.5
```

### N08

> Check for significant LVK events in GraceDB every hour.

```text
events from lvk via gcn
fetch measurement
filter measurement.gravitational_wave.significant = true
monitor batch 1h
```

### N09

> Find Rubin candidates tagged most_likely_sn by Fink.

```text
objects from lsst via fink
fetch classification from most_likely_sn via fink
filter classification@most_likely_sn:fink.assessment.tag.flag = true
```

### N10

> Find the newest ten ALeRCE ZTF objects whose headline taxon is supernova.

```text
objects from ztf via alerce
fetch classification via alerce
latest 10 where classification@headline:alerce.best.taxon = "supernova"
```

### N11

> Pair LVK event S250206dm from GraceDB with the first ALeRCE ZTF detections of ZTF17aaauuaw and ZTF25aaidavh within two days after the merger, inside the 95% credible region of the latest map.

```text
objects ZTF17aaauuaw, ZTF25aaidavh from ztf via alerce as optical
fetch measurement
event S250206dm from lvk via gcn as merger
fetch measurement
fetch data_product
match merger, first optical.measurement as detection
  where detection inside merger.skymap at 95%
    and detection within 2d after merger
```

### N12

> Pair LVK event S250206dm from GraceDB with the first ALeRCE ZTF detections of ZTF17aaauuaw and ZTF25aaidavh within two days after the merger, inside the 95% credible region of Bilby.multiorder.fits,1.

```text
objects ZTF17aaauuaw, ZTF25aaidavh from ztf via alerce as optical
fetch measurement
event S250206dm from lvk via gcn as merger
fetch measurement
fetch data_product
match merger, first optical.measurement as detection
  where detection inside merger.skymap "Bilby.multiorder.fits,1" at 95%
    and detection within 2d after merger
```

### N13

> Pair LVK event S250206dm from GraceDB with the first ALeRCE ZTF detections of ZTF17aaauuaw and ZTF25aaidavh within two days after the merger, inside the 95% credible region of the map current at 02:47 UTC on February 7, 2025.

```text
objects ZTF17aaauuaw, ZTF25aaidavh from ztf via alerce as optical
fetch measurement
event S250206dm from lvk via gcn as merger
fetch measurement
fetch data_product
match merger, first optical.measurement as detection
  where detection inside merger.skymap as of 2025-02-07T02:47Z at 95%
    and detection within 2d after merger
```
