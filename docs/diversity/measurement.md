# Light, time and completeness

*How brokers measure and report transients differently.*

A transient is, above all, a change in brightness. Every broker records that change, but not in the same units, not from the same images, not over the same stretch of history and not with the same supporting detail. This document shows those differences concretely, and why it is worth having all of them. It follows the running examples of the series, the bright supernova SN 2023ixf on ZTF and the faint Rubin transient AT 2026qhm, and the [documentation sets](index.md#documentation-sets): one set of objects per survey, including three transients seen by both. Terms are defined in the [glossary](glossary.md#light-and-measurement).

## 1. Photometry: measuring light

**Photometry** is measuring how much light comes from a source. Two scales are in use:

- A **flux** is the amount of light itself. Rubin reports fluxes in **nanojanskys** (nJy), a unit of brightness per unit of frequency; a bigger number means brighter, and twice the flux means twice the light.
- A **magnitude** is a logarithmic scale inherited from ancient star catalogues: *smaller* numbers are *brighter*, and every 5 magnitudes is a factor of 100 in flux. ZTF reports magnitudes.

The two convert exactly: 3631 Jy is magnitude 0, so a flux *f* in nanojanskys is the magnitude 31.4 − 2.5 log₁₀ *f*. AT 2026qhm's first Rubin detection, 2665 nJy in the g band, is magnitude 22.8; SN 2023ixf's brightest ZTF detection in the g band was magnitude 12.0, about 20,000 times brighter.

**What is being measured matters as much as the unit.** Surveys find transients by **difference imaging**: they subtract a deep reference image of the same field from each new image, so only what changed remains. A measurement on the *difference image* says how much the source changed since the reference; a measurement on the *science image* (the new image itself) includes everything at that spot, such as the light of a host galaxy. Both are useful, and they are not interchangeable.

There are also different ways to measure:

- **PSF photometry** fits the shape a point of light makes in that image (its point-spread function, PSF). It is the standard for transients.
- **Aperture photometry** adds up the light inside a circle. ZTF alerts carry both.
- **Forced photometry** measures at a fixed position whether or not anything was detected there. Where nothing is there, the answer can be zero or even *negative*: a measurement is a number with noise, and noise goes both ways. A negative flux is not an error; it is what an honest measurement of "nothing" looks like.
- An **upper limit** is what ZTF reports when it looked and saw nothing: "fainter than magnitude 20.3". Rubin alerts don't carry upper limits; forced photometry plays that role.

For SN 2023ixf the brokers deliver ZTF magnitudes; for AT 2026qhm, Rubin fluxes:

| | SN 2023ixf (ZTF) | AT 2026qhm (Rubin) |
|---|---|---|
| Scale | magnitudes | fluxes in nJy |
| Detections | PSF and aperture magnitudes on the difference image | PSF and aperture fluxes on the difference image |
| Where nothing was detected | upper limits (limiting magnitudes) | forced photometry, which can be negative |
| Bands | g, r, i | u, g, r, i, z, y |

Rubin exposes the forced difference-image flux at `forced_photometry.<band>.psf.flux` and the forced visit-image flux at `science_image.forced_photometry.<band>.psf.flux`. The same distinction applies to their uncertainties. A visit-image measurement can include light from the host galaxy. [Rubin PPDB schema](https://sdm-schemas.lsst.io/ppdb.html)

**One supernova, two surveys.** SN 2026gzf was observed by both. Matching the ZTF set against Rubin by position finds its Rubin counterpart:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna from ztf via lasair
match from lsst via lasair on position inside 1arcsec
```

Two matches: SN 2026gzf (`ZTF26aaonmha` with Rubin's `314003014107006318`) and AT 2026pab (`ZTF26abbrrpr` with `170503521580875964`). SN 2023ixf and 3C 273 have no Rubin counterpart and are dropped. Each object keeps its own survey identity; the pair is linked, not merged.

At its brightest, SN 2026gzf was r = 16.98 in ZTF on 5 April 2026, and 571,275 nJy in Rubin's r band the next night, which is magnitude 17.01. The same supernova, in two units, from two telescopes, agrees to a few hundredths of a magnitude. The bands are not identical, so a small difference is expected; Alertissimo keeps both as delivered and never converts one into the other.

**Measuring "nothing".** Rubin's forced photometry on the difference image can be negative:

```dsl
objects 170587117485817955, 170032917163016282, 314003014107006318, 170503521580875964 from lsst via lasair
with lightcurve via lasair
filter count(measurement@lsst:lasair where forced_photometry.z.psf.flux < 0) >= 1
```

Keeps AT 2026qhm and SN 2026gzf. For AT 2026qhm, one z-band forced measurement on 9 July 2026 is −2172 ± 549 nJy, consistent with nothing there. The other two are **unknown**, not dropped. A count can show that at least one measurement qualifies, but it can't show that none does, because a broker's history is not known to be complete. Chapter 6 comes back to completeness.

**Looking and seeing nothing.** On ZTF, an upper limit records how faint a source could have been and still been missed:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via lasair
with lightcurve via lasair
filter count(measurement@ztf:lasair where photometry.r.upper_limit = true and photometry.r.limit.mag > 20.5) >= 1
```

Keeps SN 2023ixf and AT 2026ekf's ZTF counterpart, where ZTF looked in the r band and saw nothing down to fainter than magnitude 20.5. For SN 2023ixf the earliest limit is from 21 April 2023, four weeks before the first detection. The other three are unknown, for the reason above.

> **For astronomers**
> ZTF magnitudes are `magpsf` (PSF-fit on the difference image), `magap` and `magapbig` (aperture), with `diffmaglim` for non-detections; Alertissimo maps them to `photometry.<band>.psf.mag`, `.aperture.mag`, `.aperture.large.mag` and `.limit.mag`, with `photometry.<band>.upper_limit` true on limits. Rubin `psfFlux` and `apFlux` (DiaSource, difference image, nJy) map to `photometry.<band>.psf.flux` and `.aperture.flux`. Magnitudes are AB in both surveys: m = 31.4 − 2.5 log₁₀(f / nJy). The difference-image sign is kept: ZTF's `isdiffpos` is `image_metrics.is_positive`; Rubin fluxes are signed. Alertissimo never converts between magnitude and flux, and never recomputes a limit. Rubin's science-image fluxes have a known mapping problem; see [chapter 8](#8-what-is-not-there-and-why).

## 2. Bands

A **band** (or filter) is the range of colours a measurement covers. Surveys and catalogues name their bands differently, and the same letter doesn't always mean the same filter: ZTF's g is not exactly Rubin's g, and neither is exactly SDSS's.

Alertissimo keeps every band's native name and declares which names each source can use:

- **Survey bands:** ZTF uses g, r and i; Rubin uses u, g, r, i, z and y.
- **Catalogue bands:** each catalogue has its own list. Gaia's are G, BP, RP and Grvs; WISE's are W1 to W4; 2MASS's are J, H and K.
- **Case matters:** Gaia's `G` and a survey's `g` are different bands, so Alertissimo never folds case.
- **A broker's internal code becomes the band name:** ZTF's filter IDs 1, 2 and 3 become g, r and i.
- **Without an established band:** when a broker sends a measurement whose band isn't established, such as Lasair's `unk`, it goes to `photometry.unbanded`, never to a band called "unk".

Because bands are declared, a question about "every band" of a source has a definite meaning: it covers exactly the bands that source declares.

> **For astronomers**
> Band domains are declared in `alertissimo/data_layer/semantic_model/ontology.yaml` under `<photometry>.<{filter}>`: `domains` per survey and `producer_domains` per catalogue producer (for example `gaia_dr3: [G, BP, RP, Grvs]`, `allwise: [W1, W2, W3, W4]`, `twomass_psc: [J, H, K]`, `gsc: [U, B, V, R, I, J, H, K, Jpg, Fpg, Npg]`). A producer with an empty domain carries no banded photometry. `for every {filter}` iterates the declared domain of the named producer, so the question it answers is explicit. Unbanded values keep their native label in `photometry.unbanded.band_label`.

## 3. Time

Astronomers count days with the **Modified Julian Date** (MJD): days since midnight on 17 November 1858, with fractions for the time of day. MJD 60083.323 is 19 May 2023 at 07:45, when ZTF first detected SN 2023ixf. Some brokers report the plain Julian Date instead, which is MJD + 2,400,000.5.

Clocks differ too. ZTF times are in **UTC**, civil time, which occasionally inserts a leap second to keep in step with the Earth's rotation. Rubin times are in **TAI**, atomic time, which never does. Since 2017 TAI has run 37 seconds ahead of UTC. For a transient that changes over hours, 37 seconds rarely matters. For a fast flare, or for ordering observations from two surveys, it does.

**Alertissimo never rewrites a delivered time.** A ZTF time stays UTC and a Rubin time stays TAI, labelled as such. When a program compares times, for example `within 7d`, the comparison converts its *bounds* to each survey's clock, not the data.

**Temporal selection** has four forms, and each pair admits the forms it can prove:

- `within 7d` or `within ["start", "end"]`: at least one valid detection in that window.
- `first within …` and `last within …`: the first or the last detection falls in the window.
- `latest N`: the N objects with the most recent activity.

Proving these needs history. "The first detection was in May" is only true if the broker's record of earlier detections is complete. Alertissimo admits a temporal form on a pair only where it can establish that, and otherwise rejects the program instead of guessing. The [discovery reference](../discovery_integration.md#eight-providersurvey-support-matrix) lists which pairs admit which forms, and why.

**When did it start?** The answer depends on who was looking. SN 2026gzf exploded on 21 March 2026, when the X-ray satellite Einstein Probe caught its shock breakout as EP 260321a. Ask each survey's set which objects were first detected before 21 March (MJD 61120):

```dsl
objects 170587117485817955, 170032917163016282, 314003014107006318, 170503521580875964 from lsst via alerce
with lightcurve via alerce
filter summary@lsst:alerce.time.first_mjd < 61120
```

On Rubin this keeps SN 2026gzf and AT 2026ekf, and drops AT 2026qhm and AT 2026pab. The same question on ZTF:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
with lightcurve via alerce
filter summary@ztf:alerce.time.first_mjd < 61120
```

On ZTF it keeps SN 2023ixf, 3C 273 and AT 2026ekf, and drops SN 2026gzf and AT 2026pab.

So the same supernova is "older than the explosion" in one survey and not in the other. ZTF first detected SN 2026gzf on 22 March, the night after the explosion. Rubin, which goes much deeper, has a detection at its position on 18 January, two months earlier. That is consistent with the pre-explosion activity its discoverers report, though one faint detection is not proof of it. Neither answer is wrong: each says what that survey saw. A question about "when it started" is a question about a survey's history, and Alertissimo keeps the two histories apart.

> **For astronomers**
> ZTF `jd` (UTC) maps to `time.mjd` as JD − 2400000.5; Rubin `midpointMjdTai` maps to `time.mjd` unchanged (TAI), and Rubin's `timeProcessedMjdTai` to `time.processed_mjd`. Summary first and last times keep each broker's clock (UTC for ZTF, TAI for Rubin). Time windows take timezone-aware ISO 8601 bounds, as in `within ["2026-06-01T00:00:00Z", "2026-07-01T00:00:00Z"]`; a bare date is rejected. `within` means at least one valid ordinary detection in the closed interval ending at the execution's pinned reference time. It is not first or last detection, interval overlap, processing time, or a count of limits. The contracts are in [Temporal meaning and completeness](../discovery_integration.md#temporal-meaning-and-completeness).

## 4. Summaries and features

Besides single measurements, brokers describe the object as a whole.

- A **summary** holds simple statistics: the position averaged over all detections, the number of detections, and the first and last detection times. Rubin adds per-band flux statistics computed by the survey itself.
- **Features** are numbers computed from the light curve to describe its shape: how fast it rose, how much it varies, whether it repeats with a period, its colour. Classifiers are built on features, and astronomers search with them.

Brokers compute different features with different software. ALeRCE and ANTARES deliver around a hundred feature names each; Fink delivers a handful and Lasair none through the routes Alertissimo uses:

<!-- generated:feature-families -->
| Pair | Scope | Feature names | Declared version |
|---|---|---|---|
| ALeRCE ZTF | `color.{filter1-filter2}.feature` | 17 | `27.5.7a32.dev1` |
| ALeRCE ZTF | `feature` | 20 | `27.5.7a32.dev1` |
| ALeRCE ZTF | `photometry.{filter}.feature` | 86 | `27.5.7a32.dev1` |
| ALeRCE LSST | `color.{filter1-filter2}.feature` | 1 | `27.9.0` |
| ALeRCE LSST | `feature` | 59 | `27.9.0` |
| ALeRCE LSST | `photometry.{filter}.feature` | 81 | `27.9.0` |
| Fink ZTF | `feature` | 6 | |
| Fink LSST | `feature` | 2 | |
| ANTARES ZTF | `photometry.{filter}.feature` | 78 | |
| ANTARES LSST | `photometry.{filter}.feature` | 61 | |

ALeRCE's names come from its feature extractor and are listed per declared version in `feature_names.yaml`; the other pairs' names are fixed in their mappings. A per-band scope counts each name once, whichever bands carry it.
<!-- /generated:feature-families -->

**Feature names are the brokers' own.** ALeRCE calls one feature `SPM_beta`, ANTARES has `bazin_fit_amplitude`, and Alertissimo doesn't rename them, because a translated name would suggest an equivalence nobody has checked. The only change is punctuation: a path can't contain `/`, so ALeRCE's `Power_rate_1/2` becomes `Power_rate_1_2`, and Alertissimo suggests the spelling if you type the native one.

**Only one version is queryable.** ALeRCE recomputes features with new software releases and may return several versions for one object. Mixing versions would compare numbers computed differently, so each pair declares one extractor version, and features from any other version are kept in the receipt but not offered as paths.

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
with summary.feature via alerce
filter summary@ztf:alerce.feature.Timespan > 900
```

Keeps SN 2023ixf, whose features span 993 days of ZTF data. Drops SN 2026gzf (64 days), AT 2026pab (35) and AT 2026ekf (13). 3C 273 is **unknown**: with only four ZTF detections, ALeRCE has computed no features for it, and a missing feature is never taken as a small one.

> **For astronomers**
> ALeRCE features come from its feature step (`query_features`), filtered to the declared version on every payload (`row_filter`): ZTF `27.5.7a32.dev1`, Rubin `27.9.0`. Paths are `summary@<survey>:alerce.feature.<name>` (object-level, `fid` 0), `.photometry.<band>.feature.<name>` and `.color.<b1-b2>.feature.<name>`; ALeRCE's `get_summary` request (DSL version 37) asks for them. ANTARES's are the `malanchev_features_v1` light-curve features on locus properties, per band. Fink/ZTF's six are blazar statistics and `is_transient`; Fink/Rubin's two are ELEPHANT KS-test scores. Rubin summaries also carry the survey's DiaObject statistics (`photometry.<band>.psf.flux.mean`, `.sigma`, `.maximum_slope` in nJy and nJy/day, TAI). Names keep their case; `/` becomes `_`.

## 5. Alert-level detail

Each alert carries more than a brightness. The extra detail helps decide whether a detection is real and what it might be:

- **Real/bogus scores:** a machine-learned estimate that the detection is a real astrophysical source, not an artefact of the subtraction. ZTF provides two (a random forest and a deep-learning model). Rubin provides a reliability score.
- **Image diagnostics:** the shape and sharpness of the source, its signal-to-noise ratio and bad-pixel counts. Rubin adds flags for saturated pixels, cosmic rays, satellite streaks and trailed (moving) sources.
- **The reference image:** what was already at this spot before the transient, such as the nearest source in the reference and its brightness. For SN 2023ixf, ZTF finds a source about 4″ away in its reference images, part of M101.
- **Solar-system matches:** whether a known asteroid was close by, the commonest impostor among new points of light.

Brokers pass on very different amounts of this detail. The table counts the distinct measurement fields each pair can fill, by family:

<!-- generated:measurement-matrix -->
| Family | ALeRCE ZTF | ALeRCE LSST | Fink ZTF | Fink LSST | Lasair ZTF | Lasair LSST | ANTARES ZTF | ANTARES LSST |
|---|---|---|---|---|---|---|---|---|
| Photometry (detections and limits) | 12 | 14 | 12 | 14 | 5 | 14 | 12 | 15 |
| Difference-image forced photometry | 7 | 3 |  | 3 |  | 3 |  |  |
| Science-image forced photometry |  | 6 |  | 6 |  | 6 |  | 5 |
| Calibration | 5 |  | 10 |  | 1 |  | 9 |  |
| Image diagnostics | 1 | 58 | 16 | 60 | 1 | 60 | 16 | 50 |
| Real/bogus and quality | 6 | 2 | 4 | 3 | 1 | 2 | 4 | 3 |
| Reference image | 8 | 2 | 10 | 4 | 2 | 2 | 10 | 2 |
| Solar-system match |  | 1 | 6 | 37 | 2 | 1 | 3 | 1 |
| Position | 4 | 9 | 5 | 11 | 2 | 9 | 5 | 9 |
| Time | 2 | 3 | 2 | 4 | 2 | 3 | 2 | 2 |
| Identity | 3 | 4 | 3 | 5 | 2 | 4 | 3 | 5 |
| Provenance | 8 | 1 | 11 | 5 |  |  | 7 | 1 |
| Other |  |  | 1 |  |  |  |  |  |

Each cell counts the distinct measurement paths a pair's mappings can fill, with the survey's band names folded together (so `photometry.g.psf.mag` and `photometry.r.psf.mag` count once). A count says what can arrive, not what every alert carries.
<!-- /generated:measurement-matrix -->

On ZTF, Fink and ANTARES pass on most of the alert packet; ALeRCE and Lasair pass on the essentials. On Rubin the alert packet itself is much richer, and every broker carries most of it, while Fink/Rubin adds 37 solar-system fields.

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via fink
with lightcurve via fink
filter count(measurement@ztf:fink where quality.real_bogus < 0.5) >= 1
```

Keeps SN 2023ixf: one of its alerts has a deep-learning real/bogus score of 0.46, while most score above 0.9. A single low score among many high ones is a reason to look at that alert, not to doubt the object. Three others are unknown, as for every count, and 3C 273 isn't in the result at all: Fink has no record of it.

> **For astronomers**
> ZTF `rb` (random forest, version string such as `t17_f5_c3`) maps to `quality.rf_real_bogus` and `drb` to `quality.real_bogus`, each with `.version`. Rubin `reliability` maps to `quality.reliability`. ZTF `distnr`, `magnr` and `sharpnr` describe the nearest reference-image source (`reference_image.nearest_source.*`); ALeRCE's `mean_distnr` feature for SN 2023ixf is 4.20 pixels (ZTF's 1.01″ pixels). ZTF `ssdistnr`, `ssmagnr` and `ssnamenr` map under `solar_system` on Fink, Lasair and ANTARES. Rubin pixel flags, dipole, trail and shape moments map under `image_metrics`. The table is generated by `scripts/diversity_tables.py` from each pair's `mappings.yaml`.

## 6. Discovery and completeness

Finding objects is a different job from describing one. Every pair can be searched, but in different ways: by position (a **cone**, a circle on the sky), by class, by time window or, on Fink, by anomaly. The important question is not only *what* a search returns but whether it returned *everything*.

Here is one cone search, 10″ around SN 2023ixf, sent to each broker:

| Broker | Objects found |
|---|---|
| ALeRCE | 2: ZTF23aaklqou (SN 2023ixf, 0.07″ away) and ZTF18aaksqum (8.2″ away) |
| ANTARES | 2: the same two |
| Lasair | 1: ZTF23aaklqou |
| Fink | 1: ZTF23aaklqou, with a warning that the result may be incomplete |

```dsl
objects from ztf via alerce
inside (210.910674, 54.31165, 10arcsec)
```

Two objects for ALeRCE. The second, ZTF18aaksqum, is an older ZTF object 8″ from the supernova. Why Lasair and Fink don't return it isn't established; both answered without an error.

A cone of radius 5″ around the quasar 3C 273 shows bigger differences, on both surveys:

| Broker | ZTF | Rubin |
|---|---|---|
| ALeRCE | 3: ZTF20aaywnna (3C 273) and two older ZTF objects, ZTF18acvgvir and ZTF19aailyqo | failed: Alertissimo asked for more rows per page than ALeRCE's Rubin service allows |
| Lasair | the same 3 | nothing |
| ANTARES | 2: ZTF20aaywnna and ZTF18acvgvir | 2 results, both ANTARES loci with ZTF object IDs and no Rubin identity |
| Fink | nothing, with the incompleteness warning | nothing, with the incompleteness warning |

Fink returning nothing for one of the best-known objects in the sky is exactly what the warning is for: an empty answer from Fink's cone search is not evidence of absence. The two Rubin failures are Alertissimo's, and are described in [chapter 8](#8-what-is-not-there-and-why).

**Why the warning on Fink?** Fink's cone search reads a limited number of alert rows from each fixed patch of sky before it applies the circle. In a crowded patch, rows can be cut before your object is reached, and the response doesn't say so. Alertissimo sends the largest limit Fink allows on ZTF, and still marks every Fink cone result as possibly incomplete. On Rubin the limit is lower and can't be raised, and live checks found objects missing even below it. That is why time windows and `latest` aren't offered on Fink cones.

**Alertissimo fails rather than truncates.** When a response reaches a broker's row limit, the result might be cut, and an empty or short answer would look like a real one. Alertissimo treats that as a failure with a reason, not as a complete answer. "Nothing found" is reported only when the search was complete.

**More brokers, more complete.** Searching several brokers at once covers each one's gaps, and you can then ask any broker about every object found:

```dsl
objects from ztf via alerce, lasair, fink
inside (210.910674, 54.31165, 10arcsec)
```

Two objects: ALeRCE's second one is added to what Lasair and Fink found, and each object's portfolio records which brokers reported it.

> **For astronomers**
> Fink/ZTF cones cap alert rows per fixed HEALPix pixel (`nside` = 128) before grouping and spatial filtering; Alertissimo sends `n` = 10000 and attaches `provider_truncation_possible:`. Fink/Rubin caps at 100 rows per `nside` = 1024 pixel, and live checks on 3 December 2026 found unexplained omissions below that cap. Splitting a cone doesn't subdivide the pixels. Fink class discovery counts alert rows (default `n` = 100) and fails at the limit; the anomaly route fails at `n` = 1000. Lasair's upstream cone helper can hide a database error as an empty response, which no client can detect. Coverage per pair and form: [Discovery support](../discovery_integration.md#eight-providersurvey-support-matrix); dated evidence: [production cone comparisons](../provider_field_coverage.md#production-cone-comparisons-3-december-2026). The 3C 273 cones are from the 12 December 2026 capture: [`2026-12-12-measurement.json`](evidence/2026-12-12-measurement.json), under `quasar_3c273`.

## 7. Why several brokers are better than one

**Different histories.** All four brokers receive the same ZTF alerts, but they don't keep the same history. For SN 2023ixf:

| Broker | Detections | Upper limits | Detection span |
|---|---|---|---|
| ALeRCE | 109 (87 g, 22 r) | 183 | 19 May 2023 to 5 February 2026 |
| Lasair | 109, the same | 183, the same | the same |
| ANTARES | 109, the same | 182 | the same |
| Fink | 80 (62 g, 18 r), all among the 109 | 176 | the same |

Fink's 29 missing detections all date from 11 February 2024 onwards, but it still has others from that period, up to the last one. The reason for the gaps isn't established. Asking several brokers shows them at once; asking only Fink would hide them.

The same happens on Rubin. For AT 2026ekf, seen by both surveys:

| Broker | Rubin detections | ZTF detections (ZTF26aahjpbx) |
|---|---|---|
| ALeRCE | 91 (37 g, 21 r, 33 i), from 19 February 2026 | 28, from 23 February 2026 |
| Lasair | 91, the same | 28, the same |
| Fink | 63 | 9 |

```dsl
objects 170587117485817955, 170032917163016282, 314003014107006318, 170503521580875964 from lsst via alerce, fink, lasair
with lightcurve via alerce, fink, lasair
```

Four portfolios, one per Rubin object, each with three brokers' measurements in their own channels.

```dsl
objects ZTF23aaklqou from ztf via alerce, fink, lasair
with lightcurve via alerce, fink, lasair
```

One portfolio for SN 2023ixf, with each broker's measurements in its own channel. Nothing is merged, so the same observation reported by three brokers appears three times, each with its source.

**The same alert, different snapshots.** On Rubin the alert packet carries the history, so for a young object the brokers agree: ALeRCE, Fink and Lasair hold the same 16 detections of AT 2026qhm, in g, r, i and z. Their forced photometry differs slightly: Fink has three fewer z-band forced measurements, all from 9 July 2026, including the negative one. The reason isn't established.

**Different detail.** Fink and ANTARES pass on the ZTF image diagnostics; ALeRCE and Lasair pass on less (chapter 5). ALeRCE and ANTARES compute features; the others mostly don't (chapter 4). Lasair can be searched with SQL-style conditions on its summaries.

> **For astronomers**
> Counts are distinct (time, band) pairs from the 9 December 2026 captures, normalised with the current mappings. The two extra ALeRCE records are repeated rows for two r-band times. Lasair's extra records come from its two routes (`object` and `lightcurves`), and Fink's from its two requests (with and without `withupperlim`); each is kept with its own receipt. ANTARES lacks the single i-band limit. Rubin forced points: 27 distinct (time, band) values on ALeRCE and Lasair, 24 on Fink (missing z at MJD 61230.42161, 61230.42206 and 61230.42253, TAI). Evidence: [`2026-12-10-measurement.json`](evidence/2026-12-10-measurement.json). AT 2026ekf's counts, and every result over the documentation sets in this document, are from the 12 December 2026 capture, replayed with the current mappings: [`2026-12-12-measurement.json`](evidence/2026-12-12-measurement.json), with per-object tallies of detections, limits and negative forced fluxes by band, and [the capture summary](evidence/2026-12-12-capture-summary.md).

## 8. What is not there, and why

**Defects found while writing this document,** all to be fixed in follow-up work:

> **Limitation**
> **Lasair/ZTF's object summary covers only the last 30 days.** Lasair's `jdmin`, `jdmax` and `ncand` describe the history carried by the latest alert, which reaches back 30 days, not the object's whole history. For SN 2023ixf the summary says 13 detections, the first on 9 January 2026, while Lasair's own light curve has 109 distinct detections, from 19 May 2023. Lasair reports the true discovery date in another field, and Alertissimo keeps that too, but the summary's detection count and first time are wrong for any object whose detections span more than 30 days. Summary conditions and `first within` on Lasair/ZTF are affected.

Compare the same question asked of ALeRCE and of Lasair:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
with lightcurve via alerce
filter summary@ztf:alerce.detection_count > 20
```

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via lasair
with lightcurve via lasair
filter summary@ztf:lasair.detection_count > 20
```

ALeRCE keeps SN 2023ixf (111 detections), SN 2026gzf (39) and AT 2026ekf (28). Lasair today keeps only AT 2026ekf, the one object whose detections all fall within 30 days: its summary says 13 for SN 2023ixf and 14 for SN 2026gzf. The first detection times are off in the same way, for SN 2026gzf (25 April instead of 22 March) as much as for 3C 273 (April 2022 instead of spring 2020). The same window decides time selection:

```dsl
objects from ztf via lasair
inside (210.910674, 54.31165, 10arcsec)
first within ["2023-05-01T00:00:00Z", "2023-06-01T00:00:00Z"]
```

Today this returns nothing, although SN 2023ixf was discovered in that window.

**Rubin forced flux by image.** At MJD 61230.41793 TAI, the AT 2026qhm r-band Fink capture gives 2695.3 nJy on the difference image at the DiaObject position and 5706.1 nJy on the visit image at the DiaSource position. The same forced-source row also gives 5581.4 nJy on the visit image at the DiaObject position. Alertissimo v39 keeps the visit and difference fluxes on separate paths and preserves the source row for each. DiaObject science-image weighted means and their uncertainties use `summary@lsst:<broker>.science_image.forced_photometry.<band>.psf.flux.mean` and its `.error` leaf.

> **Limitation**
> **Two Rubin cone searches fail.** ALeRCE's Rubin cone search asks for 1000 rows per page, and ALeRCE's Rubin service accepts at most 200, so it fails every time. ANTARES's Rubin cone search returns every ANTARES locus in the circle, and Alertissimo labels loci that have no Rubin identity, such as ZTF-only ones, as Rubin objects without an object ID. Near 3C 273 it returned two such loci.

**Not mapped yet.** Some delivered values aren't mapped, each with a recorded reason. On Fink/Rubin's statistics route, for example, legacy forced-photometry means, rounded astrometry and the rolling 12-month source count stay in the receipt. Every unmapped field is listed in its pair's ledger.

**Band names in fixed paths aren't checked yet.** A path that names a band directly, such as `photometry.y.psf.mag` on a ZTF object, is accepted even though ZTF has no y band; the condition is then unknown, never true. Quantifiers such as `for every {filter}` do use the declared bands.

**Not computed by Alertissimo.** Alertissimo doesn't convert magnitudes and fluxes, correct for extinction, recompute limits, merge light curves or fit models. Those are scientific choices, and the data you get back is the brokers' own, ready for them.

> **For astronomers**
> Lasair/ZTF: for SN 2023ixf, `objectData.jdmin` = JD 2461049.9927 (MJD 61049.49271) and `ncand` = 13 match exactly the 13 detections within 30 days before the last detection (MJD 61076.49521); `discMjd` = 60083.32300 and `count_all_candidates` = 111 match the full history. The mappings list `jdmin` before `discMjd` for `summary.time.first_mjd`, and `ncand` before `count_all_candidates` for `detection_count`; Lasair's SQL route (`query#jdmin`, `query#ncand`) has only the windowed columns. Rubin: `DiaForcedSource.psfFlux` maps to `forced_photometry.<band>.psf.flux`. `DiaSource.scienceFlux` and the delivered `DiaForcedSource.scienceFlux` map under `science_image`. The `forced_PsfFlux_flag*` fields describe the visit-image measurement and follow it. Legacy Fink and Lasair `fpFluxMean` aggregates stay in the receipt until their image and unit are established. [Rubin PPDB schema](https://sdm-schemas.lsst.io/ppdb.html) Ledgers: each pair's `unmapped_fields.yaml`. Rubin cones: ALeRCE's request takes the execution policy's `default_auto_page_size` (1000), and ALeRCE/Rubin's `query_objects` declares no `auto_page_size_max`, so the service answers 422 (`page_size` ≤ 200). ANTARES's Rubin cone returned loci ANT2020fcb44 and ANT2020h7ata as `summary@lsst:antares` with an ANTARES locus ID and position but no `identity.object_id`.
