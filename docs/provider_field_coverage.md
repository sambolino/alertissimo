# Provider field coverage

## ZTF packet PS1 and Fink Mangrove distances (version 34)

The ZTF pipeline uses Pan-STARRS DR1 for the ranked alert packet source fields.
Fink/ZTF and ANTARES/ZTF now emit `crossmatch@panstarrs_dr1` on their respective
channels. For PS1 source 111471938187377161, the DR1 position reproduces fourteen
packet separations within 0.00000052 arcsec. The DR2 position differs by
0.136–0.138 arcsec. See the [ZTF pipeline specification](https://irsa.ipac.caltech.edu/data/ZTF/docs/ztf_pipelines_deliverables.pdf)
and [MAST Pan-STARRS API](https://catalogs.mast.stsci.edu/docs/panstarrs.html).

On both Fink surveys, Mangrove `lum_dist` and `ang_dist` are the matched
galaxy's luminosity and angular-diameter distances. Both use Mpc and map under
`crossmatch@mangrove:fink.distance.estimate.cosmological`. The projected Rubin
fixture gives 204.03029 and 186.54881 Mpc, consistent with distance duality at
the independently reported transient redshift of 0.04616. Native missing and
invalid values stay unknown. The former `separation.total` path on this
producer is retired. The mapped value belongs to the matched galaxy and
carries no event-to-galaxy offset.

Fresh DSL diagnostics name the replacement paths. Stored workflows using the
old paths or qualifiers require recompilation from their DSL text.

Contract for [implementation item 3](next_functional_work.md#3-catalogue-crossmatches-and-field-coverage).
Maximize broker diversity: catalogues, associations, distances, redshifts, matched-
source classifications, photometry and context. Map every scientifically
established field possible and correct existing mappings, without manufacturing
candidate-classifier parity.

## Fink coverage closeout

On ZTF `latests`, `anomaly`, and `sso`, Gaia DR3 parallax and standard error
are in mas and require a valid DR3 designation from the same alert row.
The `latests` RRLyr capture preserves a signed parallax of −0.1754 mas and
error of 0.1018 mas. A true zero parallax with a designation is retained,
and a default zero error stays unknown. The ZTF SSO route omits TNS records
derived only from the wire string `"nan"`.

On Rubin `objects` and `conesearch`, `scienceFluxMean` and
`scienceFluxMeanErr` represent the DiaObject weighted mean of science-image
forced PSF photometry and its standard error in nJy. They map under
`summary@lsst:fink.science_image.forced_photometry`. The legacy `fpFluxMean`
family stays raw pending verification of image and unit.
The difference-image statistics remain under `photometry`. On `sources` and
`conesearch`, `templateMjdMin` and `templateMjdMax` carry the earliest and
latest times of coadd input exposures covering that DiaSource centroid. They
map to `measurement@lsst:fink.reference_image.time.first_mjd` and `.last_mjd`
in the delivered TAI MJD. See the [Rubin weighted-flux calculation](https://pipelines.lsst.io/api/lsst.meas.base.WeightedMeanDiaTotFlux.html)
and [Rubin v11.2 DiaSource schema](https://github.com/lsst/alert_packet/blob/eb8d19e65416c3fb378f00d350f388fe8cb2df42/python/lsst/alert/packet/schema/11/2/lsst.v11_2.diaSource.avsc).

Both ledgers use the reviewed reasons. There are 79 retained ZTF entries and
9 retained Rubin entries, including one cone-centre offset per survey.
REGALADE, MILLIQUAS redshift and the Rubin diffraction-spike flag await
positive captures. Fink/ZTF counterpart positioning remains deferred.
This coverage uses DSL v34.

## Existing owners and accounting

All eight provider/survey directories already have `mappings.yaml` and
`unmapped_fields.yaml`. Use
[`tools/audit_payload_mapping_coverage.py`](../tools/audit_payload_mapping_coverage.py),
captures, fixture reports and authoritative-payload regressions. Extend these
rather than add an audit system or runtime registry.

Zero unaccounted leaves is not zero mapping debt. The rich ANTARES/ZTF composite
checked at main `b7f9905` (7 November 2026) has 90 mapped, 812 intentionally unmapped,
712 delegated/structural and zero unaccounted leaf references. These are
fixture-specific accounting categories, not observation counts or all-service
coverage. Revisit intentional debt for the new scientific-coverage objective.

The same capture has 316 authoritative Alerts versus a 280-row secondary client
lightcurve. Preserve the existing authoritative observation route instead of
mapping duplicate representations as additional observations.

## ANTARES locus statistics (version 33, 8 December 2026)

Both pairs expose reviewed ANTARES light-curve features on object lookup, locus
lookup, search and cone responses. There are 156 ZTF paths and 129 LSST paths,
including 47 relocated LSST paths. A wire property such as
`feature_bins_window1.0_offset0.0_eta_e_magn_g` maps to
`summary@ztf:antares.photometry.g.feature.bins_window1_0_offset0_0_eta_e_magn`.
The semantic name omits the wire prefix and band suffix, replaces punctuation
with underscores, and preserves case. Each mapping records the exact wire key,
definition and native units.

Features and statistics describe one locus snapshot. Each record retains its
execution and locus identity, including when the same object appears on several
loci or two lookups deliver different feature values for one locus. Statistics
requiring survey and object attribution stay raw on mixed or ambiguous loci.
The feature extractor is `lc_feature_extractor`, with its deployed version
unestablished. LSST's two native Stetson K flux fields stay raw pending a
flux-error weighting check. The existing LSST flux χ² values keep their native
scale under the new feature paths.

`summary@<survey>:antares.alert_count` counts alerts in the snapshot.
`detection_count` counts its magnitude-bearing detections. Separate LSST
diaObject history rows still give each snapshot's native source count.
`time.first_mjd` and `time.last_mjd` preserve the locus's reported MJD in its
native clock, UTC for ZTF and TAI for LSST. Discovery `first`, `last` and
`latest` continue to use their detection-history contracts. The brightest
alert magnitude stays specialist detail in the raw receipt.

ZTF supplies `classification@isolation_forest:antares.assessment.anomaly.score`
on the native dimensionless scale, with larger scores indicating greater
anomalousness. The summary carries the independent `flags.is_anomalous` and
`flags.anomaly_mask_passed` when ANTARES supplies a recognized verdict or mask.
A failed mask can accompany a native score.

The four-reason review covered 745 ZTF and 404 LSST old-reason locus entries.
After mapping, 81 ZTF and 48 LSST entries stay in the locus ledgers under the
reviewed reasons. Alert-level ledger entries are outside this locus pass.

DSL v33 retires the 21 bespoke photometry leaves behind the relocated LSST
features. For example, replace `summary@antares.photometry.i.mag.half_amplitude`
with `summary@lsst:antares.photometry.i.feature.amplitude_magn`. Recompile
affected older workflows from their DSL text.

## ANTARES alert packets (8 December 2026)

The reviewed `locus_alerts` entries add 44 ZTF and nine LSST fields. ZTF
image diagnostics, reference-stack epochs and calibration values describe the
supplying alert. Reference-stack epochs use MJD. Rubin science-image forced
PSF means and standard errors stay in nJy on their DiaObject snapshots, and the
Rubin target name stays on the alert measurement.

ZTF's native SExtractor score uses
`classification@sextractor:antares.contest.star.galaxy.score`. A
`--derived_from-->` edge identifies the measurement from the same alert row.
The PS1 rank-1 source and Gaia DR1 unrestricted nearest neighbour are separate
alert-scoped crossmatch records, using `panstarrs_dr1` and `gaia_dr1` respectively.
The Pan-STARRS release is unpinned. Its morphology score describes the matched
source. MPC distance, name and magnitude stay on the ZTF measurement, with
native `-999` and `"null"` sentinels treated as unknown.

The remaining 35 ZTF and 11 LSST alert entries carry the reviewed ledger
reasons. PS1 ranks 2 and 3, the bright Gaia neighbour and candidate-local
detection history stay available in the raw alert.

## ANTARES catalogue closeout (version 24, 6 December 2026)

Baseline: main `5c93bb4`, merged #422. This is the final ANTARES catalogue
closeout; no classification remodel, feature interpretation or new pair starts.

- Retire `separation.from_search_center` from the ontology. NED `Distance_arcmin`
  is a search-context quantity, not a transient association offset; retain it as
  specialist detail in the raw receipt. The same retired leaf had Fink/ZTF and
  Fink/LSST cone mappings from `v:separation_degree`; these query-centre offsets
  move to their existing ledgers too. Nothing is redirected to `separation.total`.
- Reclassify 2MASS `pts_key` and Gaia variability `solid` as bookkeeping. Public
  source identities and raw values remain unchanged; no integer precision is
  reconstructed for the floating solution identifier.
- Map GSC `decProperMotion` and `decProperMotionErr` unchanged, in mas/yr, to
  `astrometric_solution.proper_motion.dec` and `.dec.error` on both ANTARES pairs.
  Signed motions, zero values and unknowns are preserved. No positions are
  propagated to another epoch.
- Leave all NED alias columns unestablished pending a live known-galaxy capture;
  `Redshift_1` remains the sole mapped redshift input, without a second-alias or
  uncertainty fallback.

### GSC 2.4 convention check

The catalogue owner's [GSC 2.4.0 VOTable field metadata](https://gsss.stsci.edu/webservices/vo/CatalogSearch.aspx?CATALOG=GSC240&RA=120&DEC=-6&SR=0&FORMAT=VOTABLE)
was read with a zero-radius request on 6 December 2026. This is schema evidence,
not a new scientific sample or live nonempty acceptance run. Its identifiers
`decpm`/`decpmErr` name the Dec proper motion/error and specify `mas/yr`,
consistent with the [legacy export fields](https://gsss.stsci.edu/catalogs/gsc/gsc2/gsc23/gsc23_release_notes.htm)
`DecProperMotion`/`DecProperMotionErr` captured by ANTARES.

| Imported field(s) | GSC 2.4 metadata wording and units | Closeout disposition |
|---|---|---|
| `decProperMotion`, `decProperMotionErr` | `DEC proper motion`, `DEC pm error`; mas/yr | Map to the existing Dec motion and error leaves |
| `raProperMotion`, `raProperMotionErr` | `RA proper motion`, `RA pm error`; mas/yr | Unestablished meaning: the cosine convention is not stated; do not assume μ_α* or apply a cosine |
| `semiMajorAxis` | `GSC2 obj size`; pixel | Unestablished angular scale; keep raw, with no guessed pixel-to-angle conversion |
| `positionangle` | `GSC2 obj positionangle`; deg | Unestablished zero direction/orientation; degrees alone do not establish East of North |
| `eccentricity` | `GSC2 obj eccentricity` | Specialist detail; no defining axis formula or new eccentricity leaf is adopted |

These GSC decisions add two raw fields per pair: **31 mapped and 30 ledgered**
of 61; all six captured sources keep their other fields and identities. NED now
has **28 mapped raw fields, 32 semantic keys and 108 ledger entries** of 136.
All removed fields remain in raw payloads. Fixtures are unchanged.

Version 24 refuses intent naming the retired leaf, across predicates, required
components, aggregate elements and retained analysis operands, with
**recompile from its DSL text**. Fresh DSL cannot use it either. Unaffected
version-23 workflows load and continue at version 23; completed historical
receipts keep their original fields without migration.

## ANTARES NED depth (version 23, 6 December 2026)

Baseline: main `0a71644`, after merged #421. This completes the approved ANTARES
catalogue sequence with pass 1c's NED subset, tightened by the version-24 closeout above. The fixtures contain one LSST NED
row and no ZTF NED row; no ZTF payload or route is invented. Existing retrieval,
assertion identity, source type and `Redshift_1` ownership are unchanged.

| Pair | Mapped raw fields | Semantic keys | Ledger fields | Unaccounted |
|---|---:|---:|---:|---:|
| ANTARES/LSST | 5 → 28 | 5 → 32 | 131 → 108 | 0 |

Each mapping description cites NED's own [search-result guide](https://ned.ipac.caltech.edu/help/objresult_help.html)
and [named-object page](https://ned.ipac.caltech.edu/byname). The latter declares
Mpc distances, pc/arcsec angular scales, mag distance moduli and km/s velocities.
The reviewed destinations below are relative to `crossmatch@ned:antares`.

| Raw field(s) | Destination(s) | Units and realization |
|---|---|---|
| `Object_Name`, `RA_deg`, `DEC_deg` | `identity.object_id`, `position.ra`, `position.dec` | Exact source name; degrees, unchanged |
| `Redshift_1` | `redshift` | Existing dimensionless mapping retained; no alias fallback |
| `Type` | `classification.assessment.catalogue.class` | Native source code; no source `best`, taxon or transient vote |
| `Distance_arcmin` | ledger | Search-centre offset in arcmin; specialist detail, not a transient association separation |
| `angular_size_distance`, `co_moving_radial_distance`, `co_moving_tangential_distance`, `luminosity_distance` | `distance.estimate.cosmological.{angular_diameter,comoving_radial,comoving_transverse,luminosity}` | Mpc, unchanged; shared `.unit` only when a distance is known |
| `cosmology_corrected_scale_pc_arcsec` | `distance.estimate.cosmological.scale` | pc/arcsec; conditional `.scale.unit = pc_per_arcsec` |
| `hubble_flow_distance_3k_cmb` | `distance.estimate.hubble_flow` | CMB frame, Mpc; conditional `.unit` |
| `hubble_flow_distance_scale_3k_cmb_pc_arcsec` | `distance.estimate.hubble_flow.scale` | CMB frame, pc/arcsec; conditional `.scale.unit` |
| `distance_moduli_3k_cmb`, `unc_distance_moduli_3k_cmb` | `distance.estimate.hubble_flow.modulus`, `.modulus.error` | CMB frame, mag |
| `heliocentric_velocity`, `unc_heliocentric_velocity` | `kinematics.radial_velocity`, `.error` | Heliocentric km/s, unchanged; not derived from redshift |
| `gal_extinc_U/B/V/R/I/J/H/K/L` | `photometry.{U,B,V,R,I,J,H,K,L}.extinction` | Foreground Galactic extinction, mag; no correction applied to other values |
| `gal_extinc_E_B_minus_V` | `color.B-V.reddening` | Foreground Galactic reddening, mag |
| `magnitude` | `photometry.unbanded.mag` | Existing `to_float`, skipping null/empty; no band or magnitude system guessed |
| `morph_type` | `morphology.type` | Native text/code |

The captured source `APMUKS(BJ) B041005.43-463005.8` has RA/Dec
`62.90301/-46.37392` degrees, raw search-centre distance zero (ledgered), native type `G`,
and unbanded magnitude `"19.27"` → `19.27`. Extinctions U/B/V/R/I/J/H/K/L are
`0.071/0.056/0.043/0.035/0.025/0.012/0.008/0.005/0.002` mag, and E(B−V) is
`0.013` mag. Delivered redshift, velocities, distances, scales and morphology
are null. Tests preserve these unknowns and never attach a distance unit to a
null distance. Non-null unit/frame checks use explicitly synthetic routing
probes; they are not live nonempty distance or velocity evidence. No cosmology,
velocity, distance or uncertainty is calculated. The ontology's nested
`cosmology` parameters have generic definitions and no assumed/mapped constants.

The NED producer domain is `[U, B, V, R, I, J, H, K, L]`, independent of the
candidate survey and row contents. `photometry.unbanded` is a fixed container,
never a filter value or a member of any producer domain. Thus a quantifier over
NED magnitudes remains unknown even though the unbanded magnitude is known.

The 108 ledger entries each carry one reviewed reason: 75 specialist details,
4 bookkeeping fields, 16 unestablished meanings and 13 redundant fields. Other
velocity/Hubble-flow frames, ages, lookback time, volume and surface-brightness
dimming stay raw. `diam_maj/min` stay unestablished because the imported table's
angular units are unresolved. `redshift_2`, `redshift_unc` and numbered aliases
are not paired by spelling. `Redshift_1` stays mapped pending a known-galaxy
capture that identifies the imported aliases and their uncertainty ownership.

Version 23 reserves `photometry.unbanded`, `distance.estimate.cosmological`,
`crossmatch.kinematics` and `crossmatch.morphology` as fixed containers where
older ontology wildcards could denote scalars or parameters. Fixed children
win over wildcard children in validation as in canonicalization. Historical
workflows referencing these namespaces require **recompile from its DSL text**;
unaffected version-22 intent loads/continues unchanged. New continuation clauses
using these namespaces upgrade a safe prefix to 23. Completed receipts are never
rewritten. This is additive field depth, not a new selection rule, recipe or
edge design. **ANTARES catalogue implementation ends here; stop for review before
the classification remodel or another pair's inventory.**

## ANTARES MILLIQUAS depth (6 December 2026)

Baseline: main `ab9c736`, after merged #420. This implements pass 1c's seven
accepted MILLIQUAS fields on ANTARES/LSST: the existing source name, coordinates,
native type and redshift, plus blue/red optical magnitudes. The fixtures contain
three LSST rows and no ZTF rows; no ZTF payload or retrieval route is invented.
The ANTARES release remains unpinned, so its producer stays `milliquas`.

| Pair | Mapped raw fields / semantic keys | Ledger fields | Unaccounted fields |
|---|---:|---:|---:|
| ANTARES/LSST | 5 → 7 | 13 → 11 | 0 |

Each mapping description cites the [author's ReadMe](https://www.quasars.org/Milliquas-ReadMe.txt)
and the [historical author ReadMe at CDS](https://cdsarc.cds.unistra.fr/viz-bin/ReadMe/VII/283?format=html&tex=true).
The current v8 documentation is a source for field definitions, not evidence that
the ANTARES capture is v8. `bmag` and `rmag` map without conversion to
`crossmatch@milliquas:antares.photometry.B.mag` and `.R.mag`. B/R mean native
blue/red channels, not universal Johnson B/Cousins R. The raw `comment` value
`jG` records SERC J/Bj and R photometry with Gaia astrometry. No magnitude system,
uncertainty, limit flag or colour is inferred. The producer's declared domain is
`[B, R]`, independent of the candidate survey and supplied values.

The captured B/R pairs are `(18.68, 17.9)`, `(20.58, 20.05)` and `(21.7, 21.09)` mag.
The existing `z` values remain `0.1`, `1.7` and null, with no spectroscopic method
inferred. Source names and J2000 coordinates remain exact. Native type strings
`q` and `X` stay in `classification.assessment.catalogue.class`; source `best`
stays empty, with no taxon, headline or default-confirm vote.

All 18 raw fields have one reviewed disposition. `b`, `cite`, `comment`, `lobe1`,
`lobe2`, `r`, `rname`, `xname` and `zcite` are specialist details kept raw and mapped
on request. `sid` is bookkeeping. `qpct` remains unestablished meaning: historical
versions use different targets for candidate and already-classified objects, and
the fixture release is unpinned. It is never divided by 100 into a generic
classification probability. Raw codes, annotations and association names remain
available in the captured receipts.

This is additive field depth: no path rename, changed unit, workflow shape or
operation is introduced, and `dsl_version` stays 22. Existing mappings and
transforms retain their values; only the two magnitude paths and the reviewed
producer-domain entry are added. Offline regressions check all three rows, exact
field accounting, plausible units/ranges, null/zero handling and three-valued
quantifiers. Literal-band and quantified DSL queries use a recorded locus with
its own captured catalogue rows, make one ID lookup, preserve candidate identity,
and replay/continue from the same receipt without calls. This is offline evidence,
not a live acceptance or completeness claim.

## Literal parameter spelling (version 22, 6 December 2026)

Baseline: main `ef593bf`, after merged #418. Expressions preserve literal band,
output and other `{...}` values. Fixed keys canonicalize to their ontology spelling,
including scoped and collection-element references. Producer/channel qualifiers
canonicalize to lowercase slugs; their record identities stay unchanged.
Thus `crossmatch@gaia_dr3:antares.photometry.G.mag` and
`crossmatch@allwise:antares.photometry.W1.psf.mag` match their native fields without
a quantifier workaround. Explicit band restrictions still select a subset; Gaia
`in [G, BP, RP]` deliberately excludes the bright-star-only Grvs band.

The same PR corrects the approved second source of case folding: normalization
now preserves `{output}` case, retaining punctuation sanitization. ALeRCE's captured
SNIa row becomes `assessment.SNIa.{class,probability,rank}`, and SN Ia becomes
`SN_Ia`; Fink's already-lowercase outputs keep their fields and values. A producer's
vocabulary can supply a unique "did you mean …?" warning for case-only mistakes.
This never aliases the name: a new query with lowercase `snia` remains unknown.
No native values, producer/channel slugs, YAML declarations or receipt fields change.

Version 22 refuses historical workflows with literal band/output path components,
or possibly folded lowercase values of other path parameters, with "recompile from
its DSL text". Fixed-key intent and unfolded placeholders retain their version;
completed historical record receipts are not rewritten. A fresh continuation that
adds a literal parameter uses version 22 while retaining its completed prefix.
The old prefix is checked before any version upgrade, so a stale in-memory workflow
cannot use a new clause to bypass recompilation. Result-view references share the
same canonicalization; execution does not sort. The 26th showcase program executes
Gaia G and AllWISE W1 literals against an explicitly offline fixture composition.

### Focused verification

The sandbox used its virtualenv Python with the following exact selections and
flags. Counts are per batch and overlap; no full CI or release-package check was
run here. Live provider coverage is not inferred from these offline checks.


```bash
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -x --tb=short -p no:warnings \
  tests/test_dsl_expressions.py tests/test_dsl_showcase.py \
  tests/test_antares_registry_architecture.py tests/test_workflow_language_version.py \
  tests/test_semantic_paths.py tests/test_alerce_classification_mappings.py \
  tests/test_alerce_ztf_authoritative_payloads.py tests/test_alerce_lsst_authoritative_payloads.py \
  tests/test_fink_ztf_authoritative_payloads.py tests/test_portfolio_serialization.py
# 610 passed in 31.31s
```


```bash
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -x --tb=short -p no:warnings \
  tests/test_dsl_lowering.py tests/test_dsl_formal_grammar.py \
  tests/test_dsl_predicate_preservation.py tests/test_dsl_collection_syntax.py \
  tests/test_dsl_required_components.py tests/test_dsl_result_ordering.py \
  tests/test_orchestration_collection_predicates.py tests/test_orchestration_collection_evaluation.py \
  tests/test_dsl_fragments.py tests/test_api_continuation.py \
  tests/test_dsl_alerce_classification.py tests/test_dsl_multi_broker_classification.py \
  tests/test_fink_lsst_authoritative_payloads.py
# 382 passed in 23.55s
```


```bash
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -x --tb=short -p no:warnings \
  tests/test_workflow_language_version.py tests/test_dsl_fragments.py \
  tests/test_dsl_expressions.py tests/test_semantic_paths.py \
  tests/test_dsl_result_ordering.py
# 371 passed in 4.80s
```


```bash
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -x --tb=short -p no:warnings \
  tests/test_classification_native_taxon.py tests/test_classification_headline_policy.py \
  tests/test_classification_headline_integration.py tests/test_semantic_record_builder.py \
  tests/test_dsl_alerce_lsst_temporal.py tests/test_dsl_confirm.py \
  tests/test_dsl_confirm_latest.py tests/test_dsl_counterpart_match.py \
  tests/test_dsl_initial_classification_evidence.py tests/test_dsl_multi_broker_cone_evidence.py \
  tests/test_dsl_initial_evidence.py
# 479 passed in 36.71s
```


```bash
PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -x --tb=short -p no:warnings \
  tests/test_dsl_latest_walk.py tests/test_dsl_measurement_retrieval.py \
  tests/test_dsl_photometry.py tests/test_dsl_source_lists.py \
  tests/test_orchestration_evidence_budget.py tests/test_orchestration_ir_models.py
# 229 passed in 28.68s
```

## ANTARES GSC depth (version 21, 6 December 2026)

Baseline: main `31efd0f`, after merged #417. This fifth reviewed catalogue PR
implements GSC source context on both ANTARES pairs, following pass 1c and the
maintainer's position-angle and identity adjustments. It changes no endpoint,
recipe, candidate identity, headline rule or association edge. The native
`bright_guide_star_cat` catalogue retains producer `gsc`; the exact ANTARES release
has not been independently identified, so no release-qualified name is invented.

### Public identity check, completed before adoption

The recursive check of every frozen ANTARES JSON file finds six catalogue rows,
with six distinct, nonblank `hstID` strings and no collisions:

| Pair | Public `hstID` | Former internal `gscID2` |
|---|---|---:|
| ZTF | NCMN000020 | 20 |
| LSST | S2JD003906 | 3906 |
| LSST | S2JC006941 | 6941 |
| LSST | S2JD000920 | 920 |
| LSST | S2HI010122 | 10122 |
| LSST | S2HJ012647 | 12647 |

This establishes fixture safety, not catalogue-wide uniqueness. `hstID` is the
public HST-operations name in the catalogue export. It is preserved exactly,
without reconstruction or fallback to `gscID2` when missing or null. The internal
key becomes bookkeeping debt, not an additional semantic identity.

### Reviewed fields and source conventions

Each mapping description cites the primary
[STScI GSC export notes](https://gsss.stsci.edu/catalogs/gsc/gsc2/gsc23/gsc23_release_notes.htm)
and [catalogue authors' paper](https://doi.org/10.1088/0004-6256/136/2/735).
The paths below are relative to `crossmatch@gsc:antares`, on both pairs.

| Raw fields | Semantic paths | Unit / transform |
|---|---|---|
| `hstID` | `identity.object_id` | native string; identity |
| `RightAsc_deg`, `Declination_deg` | `position.ra`, `position.dec` | degrees; preserve ANTARES import helpers |
| `PositionEpoch` | `astrometric_solution.epoch` | native year; identity, no inferred time scale |
| `decProperMotion`, `decProperMotionErr` | `astrometric_solution.proper_motion.dec`, `.dec.error` | mas/yr; identity, added by the version-24 closeout |
| `BMag`, `FpgMag`, `HMag`, `IMag`, `JMag`, `JpgMag`, `KMag`, `NpgMag`, `RMag`, `UMag`, `VMag` | `photometry.<native band>.mag` | mag; identity |
| Corresponding eleven `*MagErr` fields | `photometry.<native band>.mag.error` | mag; identity |
| `classification` | `classification.assessment.catalogue.class` | native integer code; identity |
| `multipleFlag`, `variableFlag` | `classification.assessment.multiple.flag`, `.variable.flag` | native flags; identity |

The imported degree helpers agree with conversion of native `RightAsc` and
`Declination` radians within 1e-9 degree on all six rows (maximum discrepancy
6.08e-11 degree). Their existing values are retained, without a second conversion.
The natural plate bands Fpg/Jpg/Npg are preserved, without an AB/Johnson conversion.
The declared producer domain is `[U, B, V, R, I, J, H, K, Jpg, Fpg, Npg]`, independent
of candidate survey and delivered values. J/H/K are unfilled placeholders in the
checked export documentation and null in every reviewed row; they stay unknown.
An unrestricted numerical `for every {filter}` and its negation both remain
unknown on these rows. Explicit `[Fpg, Jpg]` examples use the existing quantifier
form; version 22 also preserves literal band spelling such as `photometry.Fpg.mag`.

Native morphology codes include zero (star) on ZTF and three (non-star) on LSST.
Zero stays an integer, and native flags stay flags, not probabilities or counts.
These describe the catalogue source: `classification.best` remains empty, with
no taxon derivation, transient headline or default-confirmation vote.

### Ledger and compatibility

Each pair now maps 31 of the 61 raw fields to 31 semantic keys, up from three fields.
The remaining 30 fields have one reason each: 17 specialist details, five
redundancies, four unestablished meanings and four bookkeeping fields. The shape
angle from pass 1c's proposal, `positionangle`, stays ledgered
because the checked STScI field 50 gives degrees but does not establish East of
North. No conversion is guessed. Pixel-valued size lacks an established scale;
position errors and the RA proper-motion convention retain their reviewed ledger
dispositions. The Dec motion/error are mapped after the 2.4 metadata check above.
The rich ZTF composite is now 226 mapped, 676 ledgered, 712
structural and zero unaccounted leaves. Capture bytes are unchanged.

Version 21 marks the GSC identity change from internal numeric `gscID2` to public
string `hstID`. A historical workflow referencing an affected crossmatch identity
(including an unqualified producer/channel that could select GSC) is refused with
"recompile from its DSL text". Predicate, component, aggregate-element and retained
analysis operands are checked by the existing load validator. Unrelated version-20
intent still loads without upgrading. A version-20 runtime refuses version 21.
Completed record receipts keep their original fields and numeric IDs; no migration
or rewrite is performed. No ontology leaves, persisted fields or IR operations
are added; only the existing producer-domain declaration is extended.

Fixture regressions compare all 31 native values on all six rows, positions and
units/ranges, missing IDs, zero codes, placeholder unknowns and complete field
accounting. Public offline queries on both surveys make one ID lookup and reuse
the stored catalogue material for replay and continuation, preserving candidate
survey/object identity. Those query fixtures explicitly combine a frozen lookup
with a frozen GSC row; they are not new live captures or completeness claims.
Verification used the sandbox virtualenv's Python with `PYTHONPATH=.` and
`PYTHONDONTWRITEBYTECODE=1`. These focused selections passed (counts are per
batch, with the version file deliberately rechecked after extending its tests):

```bash
python -m pytest -q -x --tb=short -p no:warnings \
  tests/test_antares_registry_architecture.py \
  tests/test_antares_ztf_authoritative_payloads.py \
  tests/test_antares_lsst_authoritative_payloads.py \
  tests/test_antares_ztf_classification_context.py \
  tests/test_mapping_schema.py tests/test_workflow_language_version.py \
  tests/test_app_classification_comparison.py \
  tests/test_orchestration_collection_evaluation.py \
  tests/test_portfolio_serialization.py
# 698 passed

python -m pytest -q -x --tb=short -p no:warnings \
  tests/test_classification_native_taxon.py tests/test_dsl_alerce_lsst_temporal.py \
  tests/test_dsl_confirm.py tests/test_dsl_confirm_latest.py \
  tests/test_dsl_counterpart_match.py \
  tests/test_dsl_initial_classification_evidence.py tests/test_dsl_initial_evidence.py \
  tests/test_dsl_latest_walk.py tests/test_dsl_measurement_retrieval.py \
  tests/test_dsl_photometry.py tests/test_dsl_source_lists.py \
  tests/test_orchestration_evidence_budget.py tests/test_orchestration_ir_models.py
# 428 passed

python -m pytest -q -x --tb=short -p no:warnings \
  tests/test_dsl_lowering.py tests/test_dsl_formal_grammar.py \
  tests/test_dsl_fragments.py tests/test_dsl_predicate_preservation.py \
  tests/test_dsl_result_ordering.py tests/test_dsl_collection_syntax.py \
  tests/test_orchestration_collection_predicates.py tests/test_semantic_paths.py \
  tests/test_dsl_crossmatch_catalogues.py tests/test_dsl_crossmatch_recipes.py \
  tests/test_api_continuation.py tests/test_workflow_language_version.py
# 550 passed
```

`PYTHONPATH=. python -m alertissimo.data_layer.runtime.mapping_schema --all`
also passed for all eight pairs. Parsed before/after comparisons preserve every
unrelated mapping, transform, payload declaration and ledger entry. Full CI and
the release-package check were not run in the sandbox; both remain local/CI checks.

## ANTARES 2MASS PSC depth (version 20, 6 December 2026)

Baseline: main `dac612d`, after merged #416. This fourth approved catalogue PR
implements pass 1c's 2MASS PSC subset on ANTARES/ZTF. The reviewed captures contain
one ZTF row and no LSST row; LSST has no declared 2MASS payload, and this PR adds
none. AllWISE receives the separately approved aperture-limit flag on both pairs.
Endpoints, recipes, candidate identity, headline selection and association edges
are unchanged.

| Catalogue / pair | Previously mapped raw fields | Reviewed mapped raw fields | Semantic keys | Ledger fields |
|---|---:|---:|---:|---:|
| 2MASS PSC / ZTF | 9 | 28 | 30 | 39 |
| AllWISE / ZTF | 44 | 48 | 62 | 251 |
| AllWISE / LSST | 44 | 48 | 62 | 251 |

All 67 observed 2MASS fields have one disposition. The 39 ledgered fields have
the reviewed reason each, after the closeout: 22 specialist details, eleven bookkeeping
and six redundancies. Component `*_cmsig` uncertainties
are ledgered as redundant with the chosen combined total `*_msigcom`; their raw
values are retained. The rich ZTF composite now has 198 mapped, 704 ledgered,
712 structural and zero unaccounted leaves. No capture JSON is edited.

### Reviewed source quantities

Each 2MASS mapping cites the catalogue's own
[All-Sky PSC column descriptions](https://irsa.ipac.caltech.edu/data/2MASS/docs/releases/allsky/doc/sec2_2a.html)
and states its source-specific convention immediately above the key. The reviewed
inventory remains pass 1c; no additional specialist fields are promoted.

- Native designation, ICRS equatorial and galactic coordinates remain exact.
  The designation's trailing padding is preserved; no identity is reconstructed
  from positions. Imported `decl` is the catalogue `dec` alias.
- J/H/K primary/default magnitudes remain generic `.mag`; K denotes the native
  K_s passband under the approved domain token. Standard curve-of-growth-corrected
  4-arcsec aperture magnitudes and errors use the separate `.aperture.mag` paths.
  Read_2 profile-fit reduced goodness-of-fit values use `.psf.reduced_chi2`.
- Primary `.mag.error` now uses `*_msigcom`, the combined total uncertainty,
  rather than the component measurement uncertainty. The frozen J, H and K
  component values are approximately 0.020, 0.019 and 0.018 mag; their totals are
  approximately 0.023, 0.021 and 0.020 mag. Tests compare the full native numbers.
- The existing same-row uncertainty guard uses `ph_qual`: F means the numeric
  error is a flag, U a brightness limit, and X no valid brightness estimate.
  Those errors become unknown without changing either magnitude or raw value.
  A/B/C/D/E errors are preserved, with no quality threshold invented. Missing
  guard data is unknown. There is no new error-flag leaf or numeric clipping rule.
- `string_character` maps primary U to `upper_limit: true`, A/B/C/D/E/F to false,
  and X, missing or unrecognized codes to unknown. U includes inconsistent
  deblends where flux was detected; it is not a claim that no flux exists.
- The new generic `astrometric_solution.error_ellipse` contains arcsec
  `semi_major_axis` and `semi_minor_axis`, and `position_angle` in degrees East
  of North. Mapping descriptions identify the native one-sigma ellipse.
- Native source JD is converted to `provenance.time.mjd` by subtracting
  2400000.5. The documented epoch accuracy is about 30 seconds; no time-scale
  conversion or candidate discovery-time interpretation is inferred.
- Duplicate-source, extended-source-contamination and minor-planet-association
  codes remain native flags in their named assessment outputs. Source `best`
  stays empty; none supplies a transient headline or default confirmation vote.

The producer domain is `[J, H, K]`, independent of candidate survey and observed
data. Public offline queries use `{filter}` with that explicit restriction,
deliberately selecting those bands. Version 22 also admits exact-case literals.
They execute
one ID lookup, reuse its catalogue material and replay/continue without calls.

### AllWISE aperture upper limits and sigra review

`photometry.{filter}.upper_limit` is clarified to describe the band's primary
measurement. The new generic `photometry.{filter}.aperture.upper_limit` describes
the aperture measurement independently. On both ANTARES pairs, AllWISE maps it
from `w?flg` bit 32, documented as the standard-aperture 95% brightness upper-limit
flag in the [AllWISE supplement](https://irsa.ipac.caltech.edu/data/WISE/docs/release/AllWISE/expsup/sec2_1a.html).
Bit 8 alone does not assert this new flag. The existing uncertainty guard still
suppresses aperture errors for bits 8 or 32. Primary and aperture magnitudes
remain available, and tests explicitly cover disagreeing limit states.

The minimal declaration is `bit_test: {mask: 32}` on a transform specification,
optionally with `skip_null`. A positive integer mask tests whether any masked
bit is set. Zero input is false; missing, negative, Boolean, string and fractional
inputs remain unknown without coercion. The loader rejects malformed masks and
combination with another value-transform type; this is not a transform pipeline.

AllWISE `sigra` remains ledgered on both pairs. II.1.a gives arcsec and a
coordinate-uncertainty description; its exact wording and link are recorded in
each ledger entry. The checked II.1.e, II.5 and V.3.b.ii sections do not explicitly
settle the required on-sky/great-circle σ(α cos δ) convention. No projection or
`position.ra.error` value is guessed. Existing `sigdec` scaling is unchanged.

### Compatibility and verification

There are no renamed 2MASS mapping keys. Instead, the meaning correction on
`photometry.J/H/K.mag.error` changes its source from component to total
uncertainty. Version 20 refuses affected older ANTARES/ZTF workflow references
with **recompile from its DSL text**, including predicates, components, count
conditions and retained analysis operands. Other producers and unaffected older
fields retain their version. LSST-only material does not acquire a ZTF-specific
refusal. Completed historical record fields and their old numeric errors are
serialized unchanged. A version-19 runtime refuses a version-20 run.

New leaves are the three generic error-ellipse quantities and the independent
aperture upper-limit Boolean. The new bit test and existing character transform
and uncertainty guard stay in their current shared mapping owners.

Sandbox batches used `PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -x --tb=short -p no:warnings`:

- **644 passed:** `tests/test_antares_registry_architecture.py`,
  `tests/test_antares_ztf_authoritative_payloads.py`, `tests/test_antares_lsst_authoritative_payloads.py`,
  `tests/test_mapping_schema.py`, `tests/test_semantic_record_builder.py`,
  `tests/test_workflow_language_version.py`, `tests/test_antares_ztf_classification_context.py`.
- After refining the historical ZTF scope, **482 passed:** `tests/test_workflow_language_version.py`,
  `tests/test_dsl_lowering.py`, `tests/test_dsl_formal_grammar.py`, `tests/test_dsl_fragments.py`,
  `tests/test_dsl_predicate_preservation.py`, `tests/test_dsl_result_ordering.py`,
  `tests/test_dsl_collection_syntax.py`, `tests/test_orchestration_collection_predicates.py`,
  `tests/test_orchestration_collection_evaluation.py`, `tests/test_semantic_paths.py`,
  `tests/test_portfolio_serialization.py`.
- **531 passed:** `tests/test_classification_native_taxon.py`, `tests/test_dsl_alerce_lsst_temporal.py`,
  `tests/test_dsl_confirm.py`, `tests/test_dsl_confirm_latest.py`, `tests/test_dsl_counterpart_match.py`,
  `tests/test_dsl_initial_classification_evidence.py`, `tests/test_dsl_initial_evidence.py`,
  `tests/test_dsl_latest_walk.py`, `tests/test_dsl_measurement_retrieval.py`, `tests/test_dsl_photometry.py`,
  `tests/test_dsl_source_lists.py`, `tests/test_orchestration_evidence_budget.py`,
  `tests/test_orchestration_ir_models.py`, `tests/test_dsl_crossmatch_catalogues.py`,
  `tests/test_dsl_crossmatch_recipes.py`, `tests/test_api_continuation.py`.

The final historical-number assertion passed `tests/test_portfolio_serialization.py`
again (**5 tests**). These batches overlap. The mapping validator
`PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python -m alertissimo.data_layer.runtime.mapping_schema --all`
passed all eight pairs. A parsed scope comparison confirms unchanged unrelated
mappings, transforms, payload declarations and ledger entries. No live acceptance,
full CI or release-package run is claimed here; those checks remain in the local
handoff. GSC follows separately, with its required identity-collision check.

## ANTARES AllWISE depth (version 19, 5 December 2026)

Baseline: main `3a461fe`, after merged #415. This third approved catalogue PR
implements pass 1c's AllWISE subset on both ANTARES pairs. It also includes the
maintainer's two deltas: accepted Bailer-Jones upper bounds and a named validation
error for a new DSL quantifier over an explicitly empty producer band domain.
No endpoint, recipe, association edge or source-best selection is added.

| Catalogue / pair | Previous mapped raw fields | Reviewed mapped raw fields | Semantic keys | Ledger fields |
|---|---:|---:|---:|---:|
| AllWISE / ZTF | 11 | 44 | 58 | 255 |
| AllWISE / LSST | 11 | 44 | 58 | 255 |
| Bailer-Jones / ZTF | 8 | 10 | 12 | 0 |

All 299 observed AllWISE fields have one disposition. The 255 ledgered fields
retain pass 1c's single reason: 241 specialist details, nine bookkeeping fields,
five redundancies. Non-standard/elliptical apertures, apparent-motion diagnostics,
coverage, background, repeatability and secondary associations remain raw. The
rich ZTF composite now has 175 mapped, 727 ledgered, 712 structural and zero
unaccounted leaves. Capture JSON bytes are unchanged.

### Reviewed values and units

Every mapping has a field description and the
[AllWISE Explanatory Supplement II.1.a](https://irsa.ipac.caltech.edu/data/WISE/docs/release/AllWISE/expsup/sec2_1a.html)
immediately above its key; transform notes cite the source-specific conventions.
The pass-1c report remains the field-by-field accepted subset.

- Source ID, equatorial/galactic/ecliptic coordinates and native extended-source
  and active-deblending flags stay on the matched source record. Imported `decl`
  is the catalogue `dec` alias. `sigdec` converts arcsec to deg with the existing
  scale transform; unestablished tangent-plane interpretation of `sigra` stays
  ledgered rather than acquiring a guessed RA correction.
- W1/W2/W3/W4 `w*mpro` and `w*sigmpro` use `psf.mag` and `.error`.
  The native profile-fit magnitude, including a reported brightness upper limit,
  is preserved. Reduced fit χ² uses the new generic `psf.reduced_chi2` leaf.
  Native SNR remains `psf.snr`.
- The standard curve-of-growth-corrected aperture uses existing `aperture.mag`
  and `.error`. Its documented radius is 8.25 arcsec in W1–W3 and 16.5 arcsec
  in W4; no new radius leaf is introduced.
- Instrumental `w*flux`/`w*sigflux` use `flux.native[.error]`, with unit `dn`
  and method `profile_fit`. Signed fluxes remain signed; no calibration to nJy
  is inferred. Both constants use `skip_null`, so null or absent flux does not
  assert unit/method metadata. Zero remains a value.
- Native `var_flg` characters use the new generic per-band `variability.flag`.
  They remain flags, never probabilities or a selected source classification.
  `ph_qual` supplies per-band `upper_limit`; the source's `classification.best`
  stays empty and none of this supplies a transient headline.

Only two new ontology leaves are needed: `photometry.{filter}.psf.reduced_chi2`
(dimensionless reduced fit χ²) and `photometry.{filter}.variability.flag` (a native
per-band variability flag). Their descriptions define generic concepts. Native
instrumental flux, ecliptic coordinates, aperture magnitudes and their metadata
already have approved homes.

### Character transform and uncertainty guard

`string_character` has a zero-based non-negative integer `index`; Boolean,
negative or fractional indexes are rejected. It returns the native character,
optionally applying the existing scalar `map`/`default`. Missing, non-string and
short input is unknown even if a non-null default exists. No transform pipeline
is introduced. For AllWISE `ph_qual`, U maps to true; A/B/C/Z map to false;
X and unrecognized/missing characters remain unknown. Z is a measured flux whose
uncertainty could not be measured, so it never becomes an upper-limit vote.

The approved `uncertainty_guard` belongs on transform specifications only for
semantic paths ending in `.error`. It reads a `field` from the same payload row,
optionally extracts character `index`, and declares exactly one of
`invalid_values` or `invalid_bits`. The loader checks that the guard field is
mapped or ledgered in that same payload. Missing guard data suppresses the error.
It only suppresses: neither the error value nor any other scientific value is
substituted or derived, and the raw payload is unchanged.

| Guarded uncertainty | Source flag | Suppress for | Source meaning |
|---|---|---|---|
| `psf.mag.error` | Band character of `ph_qual` | U, X, Z | Brightness limit; no profile-fit measurement; unmeasurable flux uncertainty |
| `flux.native.error` | Band character of `ph_qual` | X, Z | No profile-fit measurement; unmeasurable flux uncertainty |
| `aperture.mag.error` | `w*flg` | Bits 8 or 32 (`40`) | All pixels unusable or negative aperture flux; 95% brightness upper limit |

Both aperture bits are confirmed in the supplement. Contamination/saturation
bits alone do not suppress an error. The frozen U rows' imported error of zero
becomes unknown, while their magnitudes and upper-limit flags remain available.
An unflagged zero is preserved; the guard is not an invented numeric threshold.

### Bailer-Jones upper bounds and bands

The maintainer accepted `b_rgeo2` and `b_rpgeo2` as `.geometric.upper` and
`.photogeometric.upper`, based on the [CDS I/352 ReadMe](https://cdsarc.cds.unistra.fr/viz-bin/ReadMe/I/352?format=html&tex=true):
`b_rgeo`/`B_rgeo` and `b_rpgeo`/`B_rpgeo` differ only by case and describe
16th/84th posterior percentiles. The frozen row satisfies lower < median < upper
for both estimates: 1852.37036 < 1937.23474 < 2055.1958 pc and
1809.71582 < 1897.83618 < 1987.95471 pc. Tests guard both orderings. Bounds stay
asymmetric; no symmetric sigma or inverse-parallax estimate is derived. A known
bound still declares pc if its median is missing. LSST receives no new distance
payload or route.

AllWISE declares `[W1, W2, W3, W4]` independently of candidate survey and delivered
values. New DSL quantifiers over `gaia_dr3_variability: []` or
`bailer_jones_edr3: []` fail validation with **`<producer> declares no photometric bands`**,
including explicit restrictions. Older saved predicates still load and replay to
unknown; they never acquire survey-band fallback or vacuous truth.

Version 22 preserves literal band spelling: `photometry.W1.psf.mag` and
`photometry.G.mag` address the native fields. Explicit restrictions remain useful
when deliberately selecting several bands:

```text
with crossmatch from allwise via antares
filter for every {filter} in [W1, W2]: (
    crossmatch@allwise:antares.photometry.{filter}.psf.mag exists
)
```

The former concrete-band lowercasing limitation is resolved by the separate
version-22 compiler correction; no quantifier workaround is required.

### Renames and compatibility

On each ANTARES pair, exactly eight existing keys move; source values are
unchanged except for the explicitly guarded unavailable uncertainties:

| Old relative path | New relative path |
|---|---|
| `photometry.W1.mag[.error]` | `photometry.W1.psf.mag[.error]` |
| `photometry.W2.mag[.error]` | `photometry.W2.psf.mag[.error]` |
| `photometry.W3.mag[.error]` | `photometry.W3.psf.mag[.error]` |
| `photometry.W4.mag[.error]` | `photometry.W4.psf.mag[.error]` |

Version 19 explains the retired AllWISE paths with **renamed to …** and requires
**recompile from its DSL text** for affected historical references. Other
producers' generic magnitudes remain valid. Unrelated version-18 workflows load
and continue with their original version. Historical record fields and completed
receipts are never renamed. Version-19 runs are refused by a version-18 runtime.

### Focused verification

The sandbox used `PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -x --tb=short -p no:warnings`:

- **631 passed:** `tests/test_antares_registry_architecture.py`,
  `tests/test_antares_ztf_classification_context.py`, `tests/test_workflow_language_version.py`,
  `tests/test_orchestration_collection_evaluation.py`, `tests/test_antares_ztf_authoritative_payloads.py`,
  `tests/test_antares_lsst_authoritative_payloads.py`, `tests/test_mapping_schema.py`,
  `tests/test_semantic_record_builder.py`.
- **278 passed:** `tests/test_dsl_lowering.py`, `tests/test_dsl_formal_grammar.py`,
  `tests/test_dsl_fragments.py`, `tests/test_dsl_predicate_preservation.py`,
  `tests/test_dsl_result_ordering.py`, `tests/test_dsl_collection_syntax.py`,
  `tests/test_orchestration_collection_predicates.py`, `tests/test_semantic_paths.py`,
  `tests/test_portfolio_serialization.py`.
- **531 passed:** `tests/test_classification_native_taxon.py`, `tests/test_dsl_alerce_lsst_temporal.py`,
  `tests/test_dsl_confirm.py`, `tests/test_dsl_confirm_latest.py`, `tests/test_dsl_counterpart_match.py`,
  `tests/test_dsl_initial_classification_evidence.py`, `tests/test_dsl_initial_evidence.py`,
  `tests/test_dsl_latest_walk.py`, `tests/test_dsl_measurement_retrieval.py`, `tests/test_dsl_photometry.py`,
  `tests/test_dsl_source_lists.py`, `tests/test_orchestration_evidence_budget.py`,
  `tests/test_orchestration_ir_models.py`, `tests/test_dsl_crossmatch_catalogues.py`,
  `tests/test_dsl_crossmatch_recipes.py`, `tests/test_api_continuation.py`.

After adding explicit foreign-producer/retired-path cases and the historical
AllWISE receipt assertion, the same invocation with `tests/test_semantic_paths.py`
and `tests/test_portfolio_serialization.py` passed **88 tests** (overlapping the
preceding batches). `PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python -m alertissimo.data_layer.runtime.mapping_schema --all`
passed for all eight pairs. A parsed before/after scope check confirmed that
unrelated mappings, transforms, payload declarations and ledger entries are unchanged.

The fixture tests cover all five AllWISE rows (one ZTF, four LSST), units and
plausible magnitude ranges, signed/null flux, guard codes, same-row ownership,
both distance orderings, one-call public queries, receipt-only replay and
continuation. Full CI and the release-package check are left to the local
handoff. No live association acceptance is claimed. 2MASS PSC follows separately.

## ANTARES Gaia variability and Bailer-Jones distances (version 18, 5 December 2026)

Baseline: main `a4322a0`, after merged #414. This is the second approved
ANTARES catalogue slice from pass 1c. Gaia DR3 variability is reviewed on both
pairs; Bailer-Jones EDR3 distances use the existing ZTF payload only. LSST has no
reviewed distance fixture or declared payload, so no LSST distance route is added.
No endpoint, recipe, source-best policy or association edge changes.

| Catalogue / pair | Previously mapped raw fields | Reviewed mapped raw fields | Semantic keys | Ledger fields |
|---|---:|---:|---:|---:|
| Gaia DR3 variability / ZTF | 5 | 5 | 5 | 1 |
| Gaia DR3 variability / LSST | 5 | 5 | 5 | 1 |
| Bailer-Jones EDR3 distances / ZTF | 3 | 8 | 10 | 2 |

### Field contract and evidence

Every reviewed mapping has its catalogue documentation and source-specific
description immediately above the key. Gaia variability uses the
[ESA classifier-result data model](https://gea.esac.esa.int/archive/documentation/GDR3/Gaia_archive/chap_datamodel/sec_dm_variability_tables/ssec_dm_vari_classifier_result.html)
and [Gaia source coordinates](https://gea.esac.esa.int/archive/documentation/GDR3/Gaia_archive/chap_datamodel/sec_dm_main_source_catalogue/ssec_dm_gaia_source.html).
Bailer-Jones uses the [author's catalogue description](https://bailer-jones.www3.mpia.de/gedr3_distances.html)
and [author-distributed CDS ReadMe](https://cdsarc.cds.unistra.fr/viz-bin/ReadMe/I/352?format=html&tex=true).
The pass-1c samples and field definitions remain the reviewed inventory; this
slice does not reinterpret the unresolved aliases.

| Producer | Native field | Relative semantic path | Unit / transform |
|---|---|---|---|
| `gaia_dr3_variability` | `source` | `identity.object_id` | Exact native integer |
| `gaia_dr3_variability` | `ra_icrs`, `de_icrs` | `position.ra`, `position.dec` | deg, unchanged |
| `gaia_dr3_variability` | `class` | `classification.assessment.catalogue.class` | Native label, unchanged |
| `gaia_dr3_variability` | `classifier` | `classification.assessment.catalogue.method` | Native string, unchanged |
| `bailer_jones_edr3` | `source` | `identity.object_id` | Exact native integer |
| `bailer_jones_edr3` | `ra_icrs`, `de_icrs` | `position.ra`, `position.dec` | deg, unchanged |
| `bailer_jones_edr3` | `flag` | `distance.flag` | Full ABBCC string, including leading zeros |
| `bailer_jones_edr3` | `rgeo`, `b_rgeo` | `distance.estimate.geometric`, `.geometric.lower` | pc, unchanged |
| `bailer_jones_edr3` | `rpgeo`, `b_rpgeo` | `distance.estimate.photogeometric`, `.photogeometric.lower` | pc, unchanged |
| `bailer_jones_edr3` | `rgeo`, `rpgeo` | Per-estimate `.unit` | Constant `pc`, `skip_null: true` |

The three frozen variability rows retain RS/AGN and the exact native classifier
string `nTransits:5+`. No probability is delivered or manufactured. Embedded
`classification.best` stays empty and these labels never become transient
headlines. `solid` is ledgered as **bookkeeping** after the closeout: its floating
representation is not a verified recoverable integer identifier.

The Bailer-Jones fixture retains geometric median 1937.23474 pc and lower bound
1852.37036 pc, and photogeometric median 1897.83618 pc and lower bound
1809.71582 pc. Lower bounds are the 16th posterior percentiles, not symmetric
errors. Version 18 kept `b_rgeo2` and `b_rpgeo2` as **unestablished meaning** pending
review of the author's case-only upper-bound names; the maintainer's accepted
version-19 assignment and ordering evidence are recorded above. At version 18 no upper bound,
selected distance or inverse-parallax estimate is inferred. The rich ZTF
composite now accounts for 140 mapped, 762 ledgered, 712 structural and zero
unaccounted leaves. Frozen capture bytes are unchanged.

### Names, domains and compatibility

On both ANTARES pairs, these are the only existing mapping-key renames:

| Old relative path | New relative path |
|---|---|
| `classification.assessment.gaia_variability.class` | `classification.assessment.catalogue.class` |
| `classification.assessment.gaia_variability.method` | `classification.assessment.catalogue.method` |

Values, integer identities and source provenance remain unchanged. Version 18
requires **recompile from its DSL text** only for affected older workflow
references. Unrelated version-17 workflows load and continue without a version
upgrade; completed historical receipts are never rewritten. A version-17 runtime
refuses version-18 runs.

The existing semantic-path owner now explains retired output names with
**renamed to …**, before ontology wildcard matching: Gaia source `gaia_dsc_*`
becomes `dsc_*`, and Gaia variability `gaia_variability` becomes `catalogue`.
Rules are producer/channel scoped; the same words in literal values or other
producers' output names are unaffected. Later output renames extend this owner
rather than adding compiler-specific cases.

Both reviewed producers declare an empty photometric band domain. They never
inherit candidate-survey bands. Gaia source remains `[G, BP, RP, Grvs]`; ordinary
all-band photometry conditions should explicitly use **`in [G, BP, RP]`**, because
**Grvs exists only for bright stars**. See the [quantifier example](dsl_collections.md#scope-and-domains).

All six Gaia native-flux unit constants already had `skip_null: true` on #414.
The added tests check null, missing and zero fluxes on every G/BP/RP band on both
pairs: null/missing fluxes assert neither unit nor method, while zero is a valid
value with its metadata. No transform change was needed for this guard.

Offline tests cover exact normalized fixture values, ledger accounting, public
queries with stored material, replay, continuation and selective recompilation.
No live catalogue or association acceptance is claimed. The separate version-19
AllWISE follow-up, including its transforms and uncertainty guard, is recorded above.

### Focused verification

Against baseline `a4322a0`, the sandbox ran the following three batches with
`PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -x --tb=short -p no:warnings`:

- **309 passed:** `tests/test_antares_ztf_classification_context.py`,
  `tests/test_semantic_paths.py`, `tests/test_workflow_language_version.py`,
  `tests/test_dsl_result_ordering.py`, `tests/test_dsl_predicate_preservation.py`,
  `tests/test_dsl_collection_syntax.py`.
- **314 passed:** `tests/test_antares_registry_architecture.py`,
  `tests/test_antares_ztf_authoritative_payloads.py`,
  `tests/test_antares_lsst_authoritative_payloads.py`, `tests/test_mapping_schema.py`,
  `tests/test_portfolio_serialization.py`, `tests/test_app_classification_comparison.py`.
- **495 passed:** `tests/test_classification_native_taxon.py`,
  `tests/test_dsl_alerce_lsst_temporal.py`, `tests/test_dsl_confirm.py`,
  `tests/test_dsl_confirm_latest.py`, `tests/test_dsl_counterpart_match.py`,
  `tests/test_dsl_initial_classification_evidence.py`, `tests/test_dsl_initial_evidence.py`,
  `tests/test_dsl_latest_walk.py`, `tests/test_dsl_measurement_retrieval.py`,
  `tests/test_dsl_photometry.py`, `tests/test_dsl_source_lists.py`,
  `tests/test_orchestration_evidence_budget.py`, `tests/test_orchestration_ir_models.py`,
  `tests/test_dsl_fragments.py`, `tests/test_dsl_multi_broker_classification.py`,
  `tests/test_orchestration_collection_predicates.py`, `tests/test_api_continuation.py`.

After extending the historical-receipt and explicit-empty-domain assertions,
the same invocation with `tests/test_portfolio_serialization.py` and
`tests/test_semantic_paths.py::test_gaia_domains_use_declared_native_bands_and_generic_new_quantity_descriptions`
passed **6 tests**. This follow-up overlaps the preceding batches.
`PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 python -m alertissimo.data_layer.runtime.mapping_schema --all`
also passed all eight pairs. Full CI and the release-package check were not run
in the sandbox; the local handoff includes them.

## ANTARES Gaia DR3 source depth (version 17, 5 December 2026)

Baseline: main `b3ad995` after #413. This is the first approved catalogue PR:
Gaia DR3 source on both ANTARES pairs, using pass 1c with the maintainer's
photometric-excess-factor adjustment and the version-16 quantity naming rule.
Gaia variability, Bailer-Jones and all other catalogues keep their declarations.
No endpoint, recipe, retrieval, source-selection policy or association edge is added.
The underlying source contract is the [ESA Gaia DR3 gaia_source data model](https://gea.esac.esa.int/archive/documentation/GDR3/Gaia_archive/chap_datamodel/sec_dm_main_source_catalogue/ssec_dm_gaia_source.html).
Each Gaia mapping has its field-specific source URL and description immediately
above the key; transforms retain source-specific notes. Ontology descriptions are
concept definitions, with no catalogue algorithms or posterior percentiles.

| Pair | Previous mapped raw fields | Reviewed mapped raw fields | Semantic keys | Remaining Gaia ledger fields |
|---|---:|---:|---:|---:|
| ANTARES/ZTF | 17 | 62 | 74 | 90 |
| ANTARES/LSST | 28 | 62 | 74 | 90 |

The 152 observed Gaia fields have one disposition each. The extra approved
`phot_bp_rp_excess_factor` maps to `quality.flux_excess_factor`, a dimensionless
photometric consistency ratio; its mapping documents the native (BP+RP)/G
interpretation. All other ledger reasons come from pass 1c. Unrelated catalogue
ledger entries and mappings are unchanged. The rich ZTF composite now has 135
mapped, 767 intentionally unmapped, 712 delegated/structural and zero
unaccounted leaves; the earlier dated audit above remains historical evidence.

### Units and source-only interpretation

- Both `position.ra.error` and `position.dec.error` use the existing `scale`
  transform with factor `1/3600000`, converting mas to deg. The RA quantity is
  σ(α cos δ); no second cosine correction is applied. Parallaxes and proper
  motions retain mas and mas/yr, including negative parallaxes. Epoch remains
  the native Julian year in TCB.
- G/BP/RP fluxes and their uncertainties live at
  `photometry.<band>.flux.native[.error]`, with declared unit
  `electron_per_second` and method `catalogue_mean`. No calibration is inferred.
  Grvs magnitudes and their published uncertainty retain the native band name.
- GSP-Phot effective temperature, logarithmic surface gravity, metallicity,
  extinction and reddening use quantity leaves with lower/upper/method children.
  Source descriptions record Aeneas best-library BP/RP estimates and the
  16th/84th posterior bounds. They are not symmetric errors.
  `distance.estimate.gspphot` and its bounds carry per-estimate unit `pc`.
  Missing native values do not create a unit or method assertion.
- DSC-Combmod output prefixes are `dsc_galaxy`, `dsc_quasar`, `dsc_star`.
  Raw probabilities and source identity remain exact; embedded source
  `classification.best` stays empty. Neither these outputs nor quality flags
  supply the transient's headline, taxon, or default confirmation vote.
- Astrometric quality and ecliptic position use the accepted general leaves.
  Gaia's barycentric radial velocities, scan/correlation diagnostics and other
  specialist quantities remain raw with their single reviewed ledger reason.

### Producer bands and version compatibility

The existing ontology filter declaration now accepts the approved
`producer_domains` map alongside survey `domains`. Only `gaia_dr3` is declared
in this PR, with `[G, BP, RP, Grvs]`, including pass 1b's reviewed Grvs extension.
Catalogue filter quantifiers use the referenced crossmatch producer in both
validation and evaluation, independently of populated data and candidate survey.
Missing producers/declarations require explicit qualification or a later declared
domain; mixed incompatible domains cannot be unioned. Explicit empty lists never
fall back to survey bands and retain unknown quantified results. Native products
keep their candidate-survey domains. An explicit `[G, BP, RP]` restriction is
needed for an all-band magnitude condition when Grvs is unavailable.

New workflows use version 17. Older workflows referencing the renamed ANTARES
Gaia DSC outputs or generic G/BP/RP fluxes, the corrected Gaia angular errors,
or catalogue filter quantifiers fail with **recompile from its DSL text**.
Unrelated older workflows retain their version and continuation behavior.
Historical completed receipts and fixture capture bytes are never rewritten.
Only these existing ANTARES Gaia paths move in this PR:

| Old relative path | New relative path |
|---|---|
| `classification.assessment.gaia_dsc_galaxy.probability` | `classification.assessment.dsc_galaxy.probability` |
| `classification.assessment.gaia_dsc_quasar.probability` | `classification.assessment.dsc_quasar.probability` |
| `classification.assessment.gaia_dsc_star.probability` | `classification.assessment.dsc_star.probability` |
| `photometry.G.flux` | `photometry.G.flux.native` |
| `photometry.G.flux.error` | `photometry.G.flux.native.error` |
| `photometry.BP.flux` | `photometry.BP.flux.native` |
| `photometry.BP.flux.error` | `photometry.BP.flux.native.error` |
| `photometry.RP.flux` | `photometry.RP.flux.native` |
| `photometry.RP.flux.error` | `photometry.RP.flux.native.error` |

The flux keys previously existed on LSST; ZTF receives the same correct native
shape as additions. Gaia-variability `catalogue` naming is reserved for the next PR.

### Offline evidence

Six frozen Gaia rows (one ZTF, five LSST) exercise exact integer identity, angular
errors, signed parallaxes, native fluxes, magnitudes, astrometric diagnostics and
available posterior values/bounds. LSST-null astrophysical parameters remain
unknown. Synthetic boundary cases check percent-to-fraction scaling, missing
flux metadata and unknown flag codes; they are not live science measurements.
Public offline queries for each survey perform one ID lookup, reuse its Gaia
material, replay without calls and continue without additional calls. A missing
Grvs value remains a declared-domain member and gives unknown to an unrestricted
all-band condition. No live association or acceptance claim is made.

Focused sandbox commands used `PYTHONPATH=.` with
`s1-venv/bin/python -m pytest -q -x --tb=short -p no:warnings`:

- Source/schema/compatibility (586 passed): `tests/test_antares_registry_architecture.py`,
  `tests/test_antares_ztf_authoritative_payloads.py`, `tests/test_antares_lsst_authoritative_payloads.py`,
  `tests/test_antares_ztf_classification_context.py`, `tests/test_semantic_paths.py`,
  `tests/test_workflow_language_version.py`, `tests/test_orchestration_collection_evaluation.py`,
  `tests/test_dsl_collection_syntax.py`, `tests/test_collection_metadata.py`,
  `tests/test_mapping_schema.py`, `tests/test_portfolio_serialization.py`.
- Adjacent execution (572 passed): `tests/test_dsl_source_lists.py`, `tests/test_dsl_confirm.py`,
  `tests/test_dsl_confirm_latest.py`, `tests/test_dsl_initial_evidence.py`,
  `tests/test_dsl_initial_classification_evidence.py`, `tests/test_dsl_latest_walk.py`,
  `tests/test_dsl_alerce_lsst_temporal.py`, `tests/test_dsl_counterpart_match.py`,
  `tests/test_dsl_measurement_retrieval.py`, `tests/test_dsl_photometry.py`,
  `tests/test_classification_native_taxon.py`, `tests/test_orchestration_evidence_budget.py`,
  `tests/test_orchestration_ir_models.py`, `tests/test_dsl_showcase.py`,
  `tests/test_dsl_crossmatch_catalogues.py`, `tests/test_orchestration_collection_admission.py`.
- Collection/unit follow-up (112 passed): the six
  `tests/test_antares_registry_architecture.py::test_frozen_gaia_quantities_keep_their_scientific_units_and_source_scope`
  cases, `tests/test_orchestration_collection_predicates.py`,
  `tests/test_collection_detection_completeness.py`, `tests/test_collection_mixed_detection_completeness.py`.
  After the final guard adjustment, `tests/test_workflow_language_version.py` and
  `tests/test_orchestration_ir_models.py` passed again (163 tests).

These batches overlap; the counts are not a unique-test total. In addition,
`PYTHONPATH=. python -m alertissimo.data_layer.runtime.mapping_schema --all`
passed for all eight pairs. Full CI and the release-package check were not run
in the sandbox; they remain in the local handoff commands.

The version-18 variability/distance follow-up is recorded above.

## Quantity naming consistency (version 16, 5 December 2026)

This phase-4 prerequisite changes names only, before the reviewed ANTARES
catalogue additions. A quantity is a scalar leaf with metadata children; its own
value has no `.value` wrapper. Errors and units are children, not suffixes.
`_classification_core.value` remains a distinct measure kind beside class,
score and probability. Mean uncertainty (`flux.error.mean`) and uncertainty of
the mean (`flux.mean.error`) remain distinct statistics.

The ontology also moves the unused radio/high-energy, image/trail, spectral and
survey-selection error/unit/value declarations under their quantities, so the
rule holds for the entire ontology. This adds no provider data or scientific
interpretation. Existing descriptions and units move with their declarations;
ICRS/epoch, σ(α cos δ) and μ_α* descriptions are clarified, and the stray
magnitude-unit backtick is removed. The Gaia mas-to-degree correction is reserved
for the Gaia catalogue PR: this prerequisite intentionally preserves every
existing number and transform, including that known defect.

### Compatibility and receipts

New workflows use version 16. Serialized predicates (including element-relative
collection paths), required components and named analysis operands that use a
retired path fail with **recompile from its DSL text**. Retired spellings cannot
fall through an ontology `{field}` wildcard. Older workflows that do not touch
these paths retain their original version and load unchanged. Old presence tests
on the collapsed containers also require recompilation: for example,
`exists crossmatch.redshift` formerly accepted a record with only
`redshift.error`, whereas the new scalar path tests the redshift value itself.
Unchanged metadata references such as `redshift.error` and `distance.unit` do not
require recompilation. Classification measure-kind `.value` references remain
valid, including outputs named `distance` or `redshift`.

Result-view ordering remains presentation intent, outside WorkflowIR; a saved
view using a retired path gets the same recompilation remedy. Historical
normalized records, completed execution receipts and frozen captures are not
rewritten or migrated. Rename the source DSL and recompile for new execution.

### Counts and offline value equivalence

Baseline: main `9f2efe1d0fee1dea1f6ff78e25afff5c4a1fe053` (after #412).
A before/after offline comparison normalized the same 27 frozen payload cases,
covering all eight pairs and 6,088 records. It compared every field and nested
array-point value after replacing only the declared semantic keys, ignoring
random internal record IDs. Record types, counts and all values were identical
(including zeros, nulls, vectors and non-finite-value representations).
ANTARES catalogue/alert material was composed from the recorded fixtures as in
its authoritative tests; the NGC 4526 capture supplies catsHTM redshift evidence.
This is fixture evidence, not a live upstream claim.

The entire parsed mapping documents are also identical after renaming keys in
`mappings` and `transforms`: no raw reference, transform specification, payload
selection, endpoint or source changes. The totals below count unique mapping keys;
17 associated transform keys move too and are not additional scientific fields.

| Pair | Mapping keys moved | Transform keys moved | Payload cases | Records compared |
|---|---:|---:|---:|---:|
| alerce/lsst | 14 | 1 | 4 | 61 |
| alerce/ztf | 9 | 1 | 6 | 2,721 |
| antares/lsst | 26 | 0 | 1 | 55 |
| antares/ztf | 5 | 0 | 1 | 324 |
| fink/lsst | 34 | 0 | 3 | 213 |
| fink/ztf | 5 | 5 | 5 | 2,685 |
| lasair/lsst | 36 | 5 | 3 | 13 |
| lasair/ztf | 6 | 5 | 4 | 16 |
| **Total** | **135** | **17** | **27** | **6,088** |

Python audit: the one scientific producer containing a renamed literal was
`orchestration/derivation/derive.py`, which now emits
`photometry.<band>.mag.rate.error` with the same computed uncertainty. The
semantic-path owner and WorkflowIR/result-view validators contain the explicit
historical-name rejection logic. No other Python scientific path consumer needed
a rename. Existing showcase programs contain none of these retired paths.

### Focused sandbox verification

Tests were run in owner-sized batches with `PYTHONPATH=.` and the existing
`s1-venv/bin/python -m pytest -q -x --tb=short -p no:warnings` interpreter.
Every file listed below passed; these are focused selections, not a full CI run.
An obsolete feature-vector assertion found during the provider run was corrected
and rechecked. The final provider batch passed 154 tests, the affected DSL/IR
batch 482, and the showcase/registry batch 60. Compatibility, result-view,
serialization and derivation checks were rechecked after the final guard changes
(166 tests), with an additional version-15 continuation case. Full CI and the
release-package check were deliberately not run in the sandbox.

- Ontology/mapping owners: `test_semantic_paths.py`, `test_semantic_record_builder.py`,
  `test_workflow_language_version.py`, `test_mapping_schema.py`,
  `test_semantic_model_validation.py`, `test_photometry_mapping_migration.py`.
- Frozen providers: `test_alerce_lsst_authoritative_payloads.py`,
  `test_alerce_ztf_authoritative_payloads.py`, `test_antares_lsst_authoritative_payloads.py`,
  `test_antares_ztf_authoritative_payloads.py`, `test_fink_lsst_authoritative_payloads.py`,
  `test_fink_ztf_authoritative_payloads.py`, `test_lasair_lsst_live_capture.py`,
  `test_lasair_ztf_authoritative_payloads.py`, `test_lasair_payload_example.py`.
- Material/view owners: `test_intrinsic_array_collector.py`,
  `test_portfolio_serialization.py`, `test_dsl_result_ordering.py`,
  `test_dsl_photometry.py`, `test_orchestration_derivation.py`.
- Affected DSL/IR: `test_dsl_crossmatch_catalogues.py`, `test_dsl_source_lists.py`,
  `test_dsl_latest_walk.py`, `test_dsl_alerce_lsst_temporal.py`,
  `test_dsl_counterpart_match.py`, `test_dsl_measurement_retrieval.py`,
  `test_classification_native_taxon.py`, `test_dsl_initial_evidence.py`,
  `test_dsl_initial_classification_evidence.py`, `test_dsl_confirm.py`,
  `test_dsl_confirm_latest.py`, `test_orchestration_evidence_budget.py`,
  `test_orchestration_ir_models.py`.
- Showcase/registry guards: `test_dsl_showcase.py`, `test_alerce_registry_architecture.py`,
  `test_antares_registry_architecture.py`, `test_fink_registry_architecture.py`,
  `test_lasair_registry_architecture.py`.

All filenames are under `tests/`. In addition,
`PYTHONPATH=. python -m alertissimo.data_layer.runtime.mapping_schema --all`
passed for all eight declarations. The before/after proof above is an independent
normalization comparison, separate from pytest assertions.

### Complete mapping-key moves by pair

Each row is the full old and new key in that pair's existing `mappings.yaml`.
Raw provider field names such as `ra_error` remain unchanged on the right-hand
side of mappings. Native catalogue renames from the reviewed inventory are
reserved for their individual catalogue PRs.

#### alerce/lsst — 14 keys

| Old key | New key |
|---|---|
| `crossmatch@ned:alerce.redshift.value` | `crossmatch@ned:alerce.redshift` |
| `summary@lsst:alerce.position.ra_error` | `summary@lsst:alerce.position.ra.error` |
| `summary@lsst:alerce.position.dec_error` | `summary@lsst:alerce.position.dec.error` |
| `measurement@lsst:alerce.position.ra_error` | `measurement@lsst:alerce.position.ra.error` |
| `measurement@lsst:alerce.position.dec_error` | `measurement@lsst:alerce.position.dec.error` |
| `measurement@lsst:alerce.position.image_x_error` | `measurement@lsst:alerce.position.image_x.error` |
| `measurement@lsst:alerce.position.image_y_error` | `measurement@lsst:alerce.position.image_y.error` |
| `measurement@lsst:alerce.image_metrics.dipole.flux_difference_error` | `measurement@lsst:alerce.image_metrics.dipole.flux_difference.error` |
| `measurement@lsst:alerce.image_metrics.dipole.mean_flux_error` | `measurement@lsst:alerce.image_metrics.dipole.mean_flux.error` |
| `measurement@lsst:alerce.image_metrics.trail.angle_error` | `measurement@lsst:alerce.image_metrics.trail.angle.error` |
| `measurement@lsst:alerce.image_metrics.trail.length_error` | `measurement@lsst:alerce.image_metrics.trail.length.error` |
| `measurement@lsst:alerce.image_metrics.trail.flux_error` | `measurement@lsst:alerce.image_metrics.trail.flux.error` |
| `measurement@lsst:alerce.image_metrics.trail.ra_error` | `measurement@lsst:alerce.image_metrics.trail.ra.error` |
| `measurement@lsst:alerce.image_metrics.trail.dec_error` | `measurement@lsst:alerce.image_metrics.trail.dec.error` |

#### alerce/ztf — 9 keys

| Old key | New key |
|---|---|
| `crossmatch@ned:alerce.redshift.value` | `crossmatch@ned:alerce.redshift` |
| `measurement@ztf:alerce.photometry.{filter}.psf.mag.corrected.extended_component_error` | `measurement@ztf:alerce.photometry.{filter}.psf.mag.corrected.extended_component.error` |
| `measurement@ztf:alerce.forced_photometry.{filter}.mag.corrected.extended_component_error` | `measurement@ztf:alerce.forced_photometry.{filter}.mag.corrected.extended_component.error` |
| `summary@ztf:alerce.position.ra_error` | `summary@ztf:alerce.position.ra.error` |
| `summary@ztf:alerce.position.dec_error` | `summary@ztf:alerce.position.dec.error` |
| `measurement@ztf:alerce.position.ra_error` | `measurement@ztf:alerce.position.ra.error` |
| `measurement@ztf:alerce.position.dec_error` | `measurement@ztf:alerce.position.dec.error` |
| `lightcurve@ztf:alerce.points.photometry.{filter}.psf.mag.corrected.extended_component_error` | `lightcurve@ztf:alerce.points.photometry.{filter}.psf.mag.corrected.extended_component.error` |
| `lightcurve@ztf:alerce.forced_photometry_points.forced_photometry.{filter}.mag.corrected.extended_component_error` | `lightcurve@ztf:alerce.forced_photometry_points.forced_photometry.{filter}.mag.corrected.extended_component.error` |

#### antares/lsst — 26 keys

| Old key | New key |
|---|---|
| `measurement@lsst:antares.position.ra_error` | `measurement@lsst:antares.position.ra.error` |
| `measurement@lsst:antares.position.dec_error` | `measurement@lsst:antares.position.dec.error` |
| `measurement@lsst:antares.position.image_x_error` | `measurement@lsst:antares.position.image_x.error` |
| `measurement@lsst:antares.position.image_y_error` | `measurement@lsst:antares.position.image_y.error` |
| `measurement@lsst:antares.image_metrics.trail.angle_error` | `measurement@lsst:antares.image_metrics.trail.angle.error` |
| `measurement@lsst:antares.image_metrics.trail.length_error` | `measurement@lsst:antares.image_metrics.trail.length.error` |
| `measurement@lsst:antares.image_metrics.trail.flux_error` | `measurement@lsst:antares.image_metrics.trail.flux.error` |
| `crossmatch@gaia_dr3:antares.astrometric_solution.parallax_error` | `crossmatch@gaia_dr3:antares.astrometric_solution.parallax.error` |
| `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion_ra` | `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion.ra` |
| `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion_dec` | `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion.dec` |
| `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion_ra_error` | `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion.ra.error` |
| `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion_dec_error` | `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion.dec.error` |
| `summary@lsst:antares.position.ra_error` | `summary@lsst:antares.position.ra.error` |
| `summary@lsst:antares.position.dec_error` | `summary@lsst:antares.position.dec.error` |
| `summary@lsst:antares.photometry.g.psf.flux.error_mean` | `summary@lsst:antares.photometry.g.psf.flux.error.mean` |
| `summary@lsst:antares.photometry.g.psf.flux.mean_error` | `summary@lsst:antares.photometry.g.psf.flux.mean.error` |
| `summary@lsst:antares.photometry.i.psf.flux.error_mean` | `summary@lsst:antares.photometry.i.psf.flux.error.mean` |
| `summary@lsst:antares.photometry.i.psf.flux.mean_error` | `summary@lsst:antares.photometry.i.psf.flux.mean.error` |
| `summary@lsst:antares.photometry.r.psf.flux.error_mean` | `summary@lsst:antares.photometry.r.psf.flux.error.mean` |
| `summary@lsst:antares.photometry.r.psf.flux.mean_error` | `summary@lsst:antares.photometry.r.psf.flux.mean.error` |
| `summary@lsst:antares.photometry.z.psf.flux.error_mean` | `summary@lsst:antares.photometry.z.psf.flux.error.mean` |
| `summary@lsst:antares.photometry.z.psf.flux.mean_error` | `summary@lsst:antares.photometry.z.psf.flux.mean.error` |
| `crossmatch@gaia_dr3:antares.position.ra_error` | `crossmatch@gaia_dr3:antares.position.ra.error` |
| `crossmatch@gaia_dr3:antares.position.dec_error` | `crossmatch@gaia_dr3:antares.position.dec.error` |
| `crossmatch@milliquas:antares.redshift.value` | `crossmatch@milliquas:antares.redshift` |
| `crossmatch@ned:antares.redshift.value` | `crossmatch@ned:antares.redshift` |

#### antares/ztf — 5 keys

| Old key | New key |
|---|---|
| `crossmatch@gaia_dr3:antares.astrometric_solution.parallax_error` | `crossmatch@gaia_dr3:antares.astrometric_solution.parallax.error` |
| `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion_ra` | `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion.ra` |
| `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion_dec` | `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion.dec` |
| `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion_ra_error` | `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion.ra.error` |
| `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion_dec_error` | `crossmatch@gaia_dr3:antares.astrometric_solution.proper_motion.dec.error` |

#### fink/lsst — 34 keys

| Old key | New key |
|---|---|
| `summary@lsst:fink.position.ra_error` | `summary@lsst:fink.position.ra.error` |
| `summary@lsst:fink.position.dec_error` | `summary@lsst:fink.position.dec.error` |
| `summary@lsst:fink.photometry.u.psf.flux.error_mean` | `summary@lsst:fink.photometry.u.psf.flux.error.mean` |
| `summary@lsst:fink.photometry.u.psf.flux.mean_error` | `summary@lsst:fink.photometry.u.psf.flux.mean.error` |
| `summary@lsst:fink.forced_photometry.u.psf.flux.mean_error` | `summary@lsst:fink.forced_photometry.u.psf.flux.mean.error` |
| `summary@lsst:fink.photometry.g.psf.flux.error_mean` | `summary@lsst:fink.photometry.g.psf.flux.error.mean` |
| `summary@lsst:fink.photometry.g.psf.flux.mean_error` | `summary@lsst:fink.photometry.g.psf.flux.mean.error` |
| `summary@lsst:fink.forced_photometry.g.psf.flux.mean_error` | `summary@lsst:fink.forced_photometry.g.psf.flux.mean.error` |
| `summary@lsst:fink.photometry.r.psf.flux.error_mean` | `summary@lsst:fink.photometry.r.psf.flux.error.mean` |
| `summary@lsst:fink.photometry.r.psf.flux.mean_error` | `summary@lsst:fink.photometry.r.psf.flux.mean.error` |
| `summary@lsst:fink.forced_photometry.r.psf.flux.mean_error` | `summary@lsst:fink.forced_photometry.r.psf.flux.mean.error` |
| `summary@lsst:fink.photometry.i.psf.flux.error_mean` | `summary@lsst:fink.photometry.i.psf.flux.error.mean` |
| `summary@lsst:fink.photometry.i.psf.flux.mean_error` | `summary@lsst:fink.photometry.i.psf.flux.mean.error` |
| `summary@lsst:fink.forced_photometry.i.psf.flux.mean_error` | `summary@lsst:fink.forced_photometry.i.psf.flux.mean.error` |
| `summary@lsst:fink.photometry.z.psf.flux.error_mean` | `summary@lsst:fink.photometry.z.psf.flux.error.mean` |
| `summary@lsst:fink.photometry.z.psf.flux.mean_error` | `summary@lsst:fink.photometry.z.psf.flux.mean.error` |
| `summary@lsst:fink.forced_photometry.z.psf.flux.mean_error` | `summary@lsst:fink.forced_photometry.z.psf.flux.mean.error` |
| `summary@lsst:fink.photometry.y.psf.flux.error_mean` | `summary@lsst:fink.photometry.y.psf.flux.error.mean` |
| `summary@lsst:fink.photometry.y.psf.flux.mean_error` | `summary@lsst:fink.photometry.y.psf.flux.mean.error` |
| `summary@lsst:fink.forced_photometry.y.psf.flux.mean_error` | `summary@lsst:fink.forced_photometry.y.psf.flux.mean.error` |
| `measurement@lsst:fink.position.ra_error` | `measurement@lsst:fink.position.ra.error` |
| `measurement@lsst:fink.position.dec_error` | `measurement@lsst:fink.position.dec.error` |
| `measurement@lsst:fink.image_metrics.dipole.flux_difference_error` | `measurement@lsst:fink.image_metrics.dipole.flux_difference.error` |
| `measurement@lsst:fink.image_metrics.dipole.mean_flux_error` | `measurement@lsst:fink.image_metrics.dipole.mean_flux.error` |
| `measurement@lsst:fink.image_metrics.trail.angle_error` | `measurement@lsst:fink.image_metrics.trail.angle.error` |
| `measurement@lsst:fink.image_metrics.trail.dec_error` | `measurement@lsst:fink.image_metrics.trail.dec.error` |
| `measurement@lsst:fink.image_metrics.trail.flux_error` | `measurement@lsst:fink.image_metrics.trail.flux.error` |
| `measurement@lsst:fink.image_metrics.trail.length_error` | `measurement@lsst:fink.image_metrics.trail.length.error` |
| `measurement@lsst:fink.image_metrics.trail.ra_error` | `measurement@lsst:fink.image_metrics.trail.ra.error` |
| `crossmatch@gaia_dr3:fink.astrometric_solution.parallax_error` | `crossmatch@gaia_dr3:fink.astrometric_solution.parallax.error` |
| `crossmatch@tns:fink.redshift.value` | `crossmatch@tns:fink.redshift` |
| `crossmatch@legacy_survey_dr8:fink.redshift.value` | `crossmatch@legacy_survey_dr8:fink.redshift` |
| `measurement@lsst:fink.position.image_x_error` | `measurement@lsst:fink.position.image_x.error` |
| `measurement@lsst:fink.position.image_y_error` | `measurement@lsst:fink.position.image_y.error` |

#### fink/ztf — 5 keys

| Old key | New key |
|---|---|
| `lightcurve@fink.magnitude_rate_points.photometry.{filter}.mag.rate_error` | `lightcurve@fink.magnitude_rate_points.photometry.{filter}.mag.rate.error` |
| `lightcurve@fink.feature_vector_points.g.value` | `lightcurve@fink.feature_vector_points.g` |
| `lightcurve@fink.feature_vector_points.r.value` | `lightcurve@fink.feature_vector_points.r` |
| `lightcurve@fink.color_points.color.g-r.rate_error` | `lightcurve@fink.color_points.color.g-r.rate.error` |
| `lightcurve@fast_transient_rate:fink.magnitude_rate_points.photometry.{filter}.mag.rate_error` | `lightcurve@fast_transient_rate:fink.magnitude_rate_points.photometry.{filter}.mag.rate.error` |

#### lasair/lsst — 36 keys

| Old key | New key |
|---|---|
| `summary@lsst:lasair.position.ra_error` | `summary@lsst:lasair.position.ra.error` |
| `summary@lsst:lasair.position.dec_error` | `summary@lsst:lasair.position.dec.error` |
| `summary@lsst:lasair.photometry.u.psf.flux.error_mean` | `summary@lsst:lasair.photometry.u.psf.flux.error.mean` |
| `summary@lsst:lasair.photometry.u.psf.flux.mean_error` | `summary@lsst:lasair.photometry.u.psf.flux.mean.error` |
| `summary@lsst:lasair.forced_photometry.u.psf.flux.mean_error` | `summary@lsst:lasair.forced_photometry.u.psf.flux.mean.error` |
| `summary@lsst:lasair.photometry.g.psf.flux.error_mean` | `summary@lsst:lasair.photometry.g.psf.flux.error.mean` |
| `summary@lsst:lasair.photometry.g.psf.flux.mean_error` | `summary@lsst:lasair.photometry.g.psf.flux.mean.error` |
| `summary@lsst:lasair.forced_photometry.g.psf.flux.mean_error` | `summary@lsst:lasair.forced_photometry.g.psf.flux.mean.error` |
| `summary@lsst:lasair.photometry.r.psf.flux.error_mean` | `summary@lsst:lasair.photometry.r.psf.flux.error.mean` |
| `summary@lsst:lasair.photometry.r.psf.flux.mean_error` | `summary@lsst:lasair.photometry.r.psf.flux.mean.error` |
| `summary@lsst:lasair.forced_photometry.r.psf.flux.mean_error` | `summary@lsst:lasair.forced_photometry.r.psf.flux.mean.error` |
| `summary@lsst:lasair.photometry.i.psf.flux.error_mean` | `summary@lsst:lasair.photometry.i.psf.flux.error.mean` |
| `summary@lsst:lasair.photometry.i.psf.flux.mean_error` | `summary@lsst:lasair.photometry.i.psf.flux.mean.error` |
| `summary@lsst:lasair.forced_photometry.i.psf.flux.mean_error` | `summary@lsst:lasair.forced_photometry.i.psf.flux.mean.error` |
| `summary@lsst:lasair.photometry.z.psf.flux.error_mean` | `summary@lsst:lasair.photometry.z.psf.flux.error.mean` |
| `summary@lsst:lasair.photometry.z.psf.flux.mean_error` | `summary@lsst:lasair.photometry.z.psf.flux.mean.error` |
| `summary@lsst:lasair.forced_photometry.z.psf.flux.mean_error` | `summary@lsst:lasair.forced_photometry.z.psf.flux.mean.error` |
| `summary@lsst:lasair.photometry.y.psf.flux.error_mean` | `summary@lsst:lasair.photometry.y.psf.flux.error.mean` |
| `summary@lsst:lasair.photometry.y.psf.flux.mean_error` | `summary@lsst:lasair.photometry.y.psf.flux.mean.error` |
| `summary@lsst:lasair.forced_photometry.y.psf.flux.mean_error` | `summary@lsst:lasair.forced_photometry.y.psf.flux.mean.error` |
| `measurement@lsst:lasair.position.ra_error` | `measurement@lsst:lasair.position.ra.error` |
| `measurement@lsst:lasair.position.dec_error` | `measurement@lsst:lasair.position.dec.error` |
| `measurement@lsst:lasair.position.image_x_error` | `measurement@lsst:lasair.position.image_x.error` |
| `measurement@lsst:lasair.position.image_y_error` | `measurement@lsst:lasair.position.image_y.error` |
| `measurement@lsst:lasair.image_metrics.dipole.flux_difference_error` | `measurement@lsst:lasair.image_metrics.dipole.flux_difference.error` |
| `measurement@lsst:lasair.image_metrics.dipole.mean_flux_error` | `measurement@lsst:lasair.image_metrics.dipole.mean_flux.error` |
| `measurement@lsst:lasair.image_metrics.trail.angle_error` | `measurement@lsst:lasair.image_metrics.trail.angle.error` |
| `measurement@lsst:lasair.image_metrics.trail.length_error` | `measurement@lsst:lasair.image_metrics.trail.length.error` |
| `measurement@lsst:lasair.image_metrics.trail.flux_error` | `measurement@lsst:lasair.image_metrics.trail.flux.error` |
| `measurement@lsst:lasair.image_metrics.trail.ra_error` | `measurement@lsst:lasair.image_metrics.trail.ra.error` |
| `measurement@lsst:lasair.image_metrics.trail.dec_error` | `measurement@lsst:lasair.image_metrics.trail.dec.error` |
| `crossmatch@{producer}:lasair.redshift.value` | `crossmatch@{producer}:lasair.redshift` |
| `crossmatch@{producer}:lasair.distance.estimate.best.value` | `crossmatch@{producer}:lasair.distance.estimate.best` |
| `crossmatch@{producer}:lasair.distance.estimate.redshift.value` | `crossmatch@{producer}:lasair.distance.estimate.redshift` |
| `crossmatch@{producer}:lasair.distance.estimate.photometric_redshift.value` | `crossmatch@{producer}:lasair.distance.estimate.photometric_redshift` |
| `crossmatch@{producer}:lasair.distance.estimate.direct.value` | `crossmatch@{producer}:lasair.distance.estimate.direct` |

#### lasair/ztf — 6 keys

| Old key | New key |
|---|---|
| `crossmatch@{producer}:lasair.redshift.value` | `crossmatch@{producer}:lasair.redshift` |
| `crossmatch@{producer}:lasair.distance.estimate.best.value` | `crossmatch@{producer}:lasair.distance.estimate.best` |
| `crossmatch@{producer}:lasair.distance.estimate.redshift.value` | `crossmatch@{producer}:lasair.distance.estimate.redshift` |
| `crossmatch@{producer}:lasair.distance.estimate.photometric_redshift.value` | `crossmatch@{producer}:lasair.distance.estimate.photometric_redshift` |
| `crossmatch@{producer}:lasair.distance.estimate.direct.value` | `crossmatch@{producer}:lasair.distance.estimate.direct` |
| `crossmatch@tns:lasair.redshift.value` | `crossmatch@tns:lasair.redshift` |

## Per-field transform options

`mappings.yaml` attaches transform options to an exact semantic-path/raw-reference
pair. Existing options are `type`, `map`, `default`, `factor`, `skip_null`,
`skip_empty`, `object_key` and `note`. `requires: [candid]` additionally maps that
field only when every listed raw field is present and non-null in the **same
payload row**, before applying the value transform. False, zero and empty strings
are present values. This option never drops the row or other mapped fields.

The list must be non-empty and duplicate-free. Names are row-relative raw paths,
inventoried under that payload in mappings or `unmapped_fields.yaml`; nested raw
paths use the existing dot notation. Payload-qualified names, unknown fields,
values, comparisons, negation and Boolean expressions are rejected. Unknown
option names remain errors. In item 7 this guard is used only for Lasair/ZTF's
detection-only fields, including copied PSF magnitudes on rich-format limit rows.

## Required audit trail

For every audited field, retain:

| Information | Required content |
|---|---|
| Native source | Broker/survey, endpoint, branch and exact field reference |
| Ownership | Candidate, observation, matched source, host or processing metadata; relevant identities |
| Meaning | Definition, units, time/coordinate convention, null/sentinel behaviour |
| Existing mapping | Destination/transform or absence |
| Disposition | Preserve, correct, add, resolve uncertain meaning, provenance or justified exclusion |
| Evidence | Capture/schema/primary definition and regression/example |

Account for every audited field. Do not claim all native catalogues from a single
capture, or count a generic debt reason as completion. Discuss genuinely missing
scientific concepts instead of forcing them into misleading fields or a blind
extra-field dump. Keep processing/transport metadata in appropriate provenance.

Preserve catalogue/source identity, match multiplicity/rank, scope and uncertainty.
Do not promote catalogue classifications to transient classifications. Distinguish
angular separation, pixel distance and physical distance; preserve the existing
Fink/ZTF pixel-distance correction. A cone radius is not an implicit association
radius. Similar timestamps/positions do not prove duplicate record identity.

## Phase 2 item 10: names, assertion coverage and routes

The agreed census against `7642542` (#401) is the input; these are the item-10
changes against `b1b460a` (#402), dated 2 December 2026. Offline captures and
controlled execution tests establish binding, normalization and replay, not new
live acceptance or exhaustive catalogue coverage.

Catalogue qualifiers include the release when established. Living databases
retain bare family names; composite Sherlock catalogue names remain composite.
Native labels remain in mapping descriptions/value maps. No compatibility aliases
hide a rename. DSL version 14 refuses older workflows that reference a changed
qualifier with "recompile from its DSL text"; unaffected older workflows load.

| Old qualifier | Canonical qualifier | Pairs |
|---|---|---|
| `gaia` | `gaia_dr3` | ANTARES both, Fink/LSST, Lasair both |
| `gaia_variability` | `gaia_dr3_variability` | ANTARES both, Fink/ZTF |
| `bailer_jones` | `bailer_jones_edr3` | ANTARES/ZTF |
| `panstarrs` | `panstarrs_dr1` | Lasair both |
| `twomass` | `twomass_psc` | ANTARES/ZTF, Lasair both |
| `legacydr8` | `legacy_survey_dr8` | Fink/LSST |
| `desi_legacy_survey` | `legacy_survey_dr10` / `desi` | Lasair both: native DR10 / bare DESI labels |
| `sdss` | `sdss_dr12` / `sdss` | Lasair both: native DR12 / bare SDSS labels; old combined scope requires recompilation |
| `milliquas` | `milliquas_v8` | Lasair both; ANTARES/LSST remains `milliquas` |

Fink's [science-module documentation](https://doc.ztf.fink-broker.org/broker/science_modules/)
identifies `gaiaClass` as Gaia DR3 variability classes. Fink/ZTF `gaia_dr1` and
`gaia_dr3` remain distinct. The reviewed [ZTF alert schema](https://zwickytransientfacility.github.io/ztf-avro-alert/schema.html)
and Fink documentation call the alert fields PS1. Version 34 establishes the
ZTF packet release as DR1 on Fink and ANTARES. AllWISE remains `allwise`, and
ANTARES/LSST's MILLIQUAS release remains unestablished.

| Pair | Admitted targeted route and assertion-level changes |
|---|---|
| ALeRCE/ZTF | `catshtm_crossmatch` at each candidate's own summary position. See the 30 mapped catalogues below. |
| ALeRCE/LSST | The same survey-independent positional service, with separate candidate/survey ownership. |
| Fink/ZTF | Existing `objects` ID lookup, now also mapping `d:x3hsp` / `d:x4lac`. Other endpoint-only mappings are not automatically promised by this recipe. |
| Fink/LSST | Existing `sources` lookup; `f:xm_milliquas_type` now maps to `crossmatch@milliquas:fink.classification.assessment.catalogue.class`. |
| Lasair/ZTF | One composed recipe: batched `objects` for TNS context and `sherlock_objects(lite=false)` for full Sherlock assertions. |
| Lasair/LSST | One composed recipe with singular `object` and `sherlock_object(lite=false)` requests per ID. The Rubin Sherlock form requires one integer `objectId`. |
| ANTARES/ZTF | Existing `get_by_ztf_object_id`; canonical releases above, assertion scope retained. |
| ANTARES/LSST | Existing `get_by_lsst_dia_object_id`; canonical releases above, survey-specific material retained. |

Lasair's full-versus-lite and object captures under `tests/fixtures/lasair/*/capture_*`
establish that object context and the full Sherlock association list complement
one another. The explicit recipe removes route ambiguity while preserving TNS.
A declared finite native-label value map proves catalogue eligibility; an unknown
dynamic producer still cannot prove a requested catalogue. The weekly classifier
audit also probes full Sherlock material and reports new `catalogue_table_name`
labels for mapping review, separately from classifier additions.

Fink's upstream [`objects` API](https://github.com/astrolabsoftware/fink-object-api/blob/1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c/apps/routes/v1/ztf/objects/api.py),
[`extract_object_data`](https://github.com/astrolabsoftware/fink-object-api/blob/1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c/apps/routes/v1/ztf/objects/utils.py)
and [decoder](https://github.com/astrolabsoftware/fink-object-api/blob/1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c/apps/utils/decoding.py)
show an ID-targeted main-table scan with all columns by default. The decoder does
not remove `d:x3hsp` or `d:x4lac`. They use the existing matched-identifier mappings
and sentinel policy. A fixture's missing column did not establish an upstream
limitation. Controlled tests cover populated and sentinel values; no new nonempty
live match is claimed.

### Sherlock catalogue names from the December 12 ZTF set

The [12 December extract](diversity/evidence/2026-12-12-crossmatch.json) records
these exact labels and matched-source IDs. The broker keeps its original label
in `provenance.producer.name`. The source views establish the following
producer qualifiers.

| Native label | Qualifier | Evidence and limits |
|---|---|---|
| `NED` | `ned` | Sherlock's NED stream imports the same NASA/IPAC NED service credited for the existing family. The separate NED-D views retain `ned_d`. |
| `2MASS XSC` | `twomass_xsc` | Sherlock's extended-source galaxy view is `tcs_view_galaxy_2mass_xsc_final`. |
| `Gaia DR2` | `gaia_dr2` | The native label identifies DR2. DR3 has its own qualifier. |
| `GSC v2.3` | `gsc_v2_3` | Sherlock's Guide Star Catalogue views and native label establish v2.3. ANTARES uses `gsc` with an unverified release. |
| `Million Quasars (MILLIQUAS) Catalog v5.2` | `milliquas_v5_2` | The native release matches [VizieR VII/280](https://cdsarc.cds.unistra.fr/viz-bin/ReadMe/VII/280). |
| `2MASS/PS1` | `2mass_ps1` | Composite view. Component releases and the source of individual fields are unverified. |
| `NED/SDSS/PS1` | `ned_sdss_ps1` | Composite view. Component releases and the source of individual fields are unverified. |
| `NED/SDSS/MILLIQUAS/GAIA` | `ned_sdss_milliquas_gaia` | Composite view. Component releases and the source of individual fields are unverified. |
| `NED/SDSS/MILLIQUAS/GSC/GAIA` | `ned_sdss_milliquas_gsc_gaia` | Composite view. Component releases and the source of individual fields are unverified. |

The [Sherlock search configuration](https://github.com/thespacedoctor/sherlock/blob/37ef9298925bc42680116984aeee6acd95f0fe52/sherlock/advanced_settings.yaml)
identifies the NED stream, NED-D, 2MASS XSC and GSC views. The
[NED importer](https://github.com/thespacedoctor/sherlock/blob/37ef9298925bc42680116984aeee6acd95f0fe52/sherlock/imports/ned.py)
identifies the upstream service for the stream. Composite names establish catalogue
membership at the view level. Each composite yields one match record per broker
row and the row's fields stay on that record.

The successful archived Rubin responses use already covered names such as
`DESI`. The 12 December Rubin set returned HTTP 400 at capture time. The new
labels use the same Sherlock mapping on Rubin and are exercised offline against
its object and Sherlock response shapes.

### ANTARES locus catalogue matches from the December documentation set

The survey object-ID lookups preserve the ANTARES catalogue-match response in
their receipts. The existing SDK property groups come from the same response.
The native locus `catalogs` list can differ from the match rows, so the receipt's
rows determine what is available for normalization and replay. See the
[13 December captures](../tests/fixtures/antares/catalogue_matches_20261213.json).

| ANTARES label | Producer | Positive capture | Reviewed fields |
|---|---|---|---|
| `RC3` | `rc3` | SN 2023ixf, ZTF | PGC name, matched position and separation. [RC3](https://heasarc.gsfc.nasa.gov/W3Browse/all/rc3.html) |
| `tns_public_objects` | `tns` | SN 2023ixf and other ZTF and Rubin loci | TNS name, matched position, separation and discovery magnitude with its native filter label when present. [TNS](https://www.wis-tns.org/content/faq) |
| `sdss_gals` | `sdss_gals` | AT 2026ekf, ZTF and Rubin | SDSS ObjID, matched position, separation and Petrosian `ugriz` magnitudes and errors. [SDSS photometry](https://www.sdss4.org/dr12/imaging/understanding-the-imaging-data/) |
| `sdss_stars` | `sdss_stars` | SN 2026gzf, ZTF and Rubin | SDSS ObjID, matched position, separation and Petrosian `ugriz` magnitudes and errors. [SDSS photometry](https://www.sdss4.org/dr12/imaging/understanding-the-imaging-data/) |
| `2mass_xsc` | `twomass_xsc` | 3C 273 on ZTF and AT 2026pab on ZTF and Rubin | Designation, matched position, separation, fiducial elliptical-aperture and extrapolated total Vega `J`, `H` and `K` magnitudes and errors. [2MASS XSC photometry](https://irsa.ipac.caltech.edu/data/2MASS/docs/releases/allsky/doc/sec4_5.html) |
| `xmm3_dr8` | `xmm_dr8` | 3C 273, ZTF | One source name across seven matched detections, each retaining its own detection ID, position and separation. [3XMM-DR8](https://cdsarc.cds.unistra.fr/viz-bin/ReadMe/IX/55) |
| `galex` | Pending a positive match row | The 3C 273 locus lists GALEX. Its match response contains no GALEX row. | The catalogue roster stays in the receipt. |

The native `meta.separation` is in arcseconds and can differ from an angular
distance recomputed from the current locus coordinates. For example, the
3C 273 2MASS row has a reported 1.418″ separation and a 2.053″ offset from
the current locus position. The two SDSS views have unestablished releases.
The TNS associations describe positional matches, including the TNS row
near 3C 273. They do not supply a candidate classification. The remaining
properties of the reviewed rows, including X-ray photometry and diagnostics,
are accounted for in the per-survey ledgers. A Chandra detection also appears
in the 3C 273 response and stays in the receipt.

### ALeRCE catsHTM associations

`with crossmatch via alerce` uses one `catshtm_crossmatch` call **per candidate**
at `candidate.summary.position.ra/dec`, through the position owner also used by
external counterpart matching. The recipe radius is **10 arcsec**. This requests
the nearest source per catalogue within that radius; users filter the recorded
`separation.total`. It establishes no unrelated scientific threshold. Cone and
ID discovery follow the same rule; the discovery cone centre is never substituted.
Missing summary position produces no call and an explicit unknown warning.
Stored receipt order preserves ownership even for equal positions and empty
responses. Replay uses receipts only; continuation never retries completed calls.

| Native catsHTM name | Semantic catalogue |
|---|---|
| `2MASS`, `2MASSxsc` | `twomass_psc`, `twomass_xsc` |
| `GAIA/DR1`, `GAIA/DR2` | `gaia_dr1`, `gaia_dr2` |
| `SDSS/DR10` | `sdss_dr10` |
| `NEDz`, `AAVSO_VSX` | `ned`, `vsx` |
| `UCAC4`, `HSCv2`, `ROSATfsc` | `ucac4`, `hsc_v2`, `rosat_fsc` |
| `FIRST`, `NVSS` | `first`, `nvss` |
| `WISE`, `unWISE`, `DECaLS`, `UKIDSS`, `APASS` | `wise_allsky`, `unwise`, `decals_dr5`, `ukidss_dr10`, `apass` |
| `GALEX`, `SkyMapper` | `galex_dr6plus7`, `skymapper` |
| `XMM` | `xmm_dr7` |
| `CRTS_per_var`, `Cosmos`, `IPHAS` | `crts_periodic_variables`, `cosmos`, `iphas_dr2` |
| `IRACgc`, `SAGE`, `PTFpc` | `spitzer_irac_gc`, `spitzer_sage`, `ptf_photometric_catalogue` |
| `SpecSDSS`, `VISTAviking` | `sdss_dr14_spectroscopic`, `vista_viking` |
| `VSTatlas`, `VSTkids` | `vst_atlas_dr3`, `vst_kids_dr3` |

The three captures in `tests/fixtures/alerce/catshtm` retain the maintainer's raw
service responses. The first used 10 arcsec; the redshift diagnostics used 30
arcsec, so those captures do not assert that every row lies within the recipe's
10 arcsec. Tests never present the controlled routing fixtures as new live calls.
Each mapped catalogue keeps its reported `distance` as separation in arcsec.
Only reported IDs are mapped: no object ID is manufactured for WISE, Gaia or
other catalogues without one. Units are declared in the mapping/ontology, not
copied from arbitrary broker strings; WISE's `ErrDec` unit typo `arcse` is recorded.

The [13 December footprint probes](../tests/fixtures/alerce/catshtm/footprint_probes_20261213.json)
used a 60″ radius. Ten catalogues returned one row each, with positions and
separations that passed the 0.01″ receipt-centre geometry check. The returned
rows carried no catalogue object IDs. AKARI and SWIRE returned empty responses
and remain unmapped. The fixture records each request, footprint source and
response. [catsHTM catalogue credits](https://webhome.weizmann.ac.il/home/eofek/matlab/doc/catsHTMcredit_Content.html)

Version 36 adds matched-source positions and reviewed photometry, astrometry,
and catalogue classification outputs on both surveys. The three old producer names
`wise`, `decals` and `ukidss` require recompilation. Named requests translate
the new producer names to the same upstream catalogue tokens. A match retains
`search_radius` only when the receipt establishes the effective radius.

The WISE All-Sky release matches the catsHTM NGC 4526 position, W1–W4 magnitudes
and W1 epoch. In the [exact DR5 Tractor brick](https://portal.nersc.gov/cfs/cosmo/data/legacysurvey/dr5/tractor/188/tractor-1884p077.fits),
release 5000, brick ID 375657, object 743, the seven catsHTM `FluxErr_*` values
match inverse variances. The normalized one-sigma error in nJy is
`3631/sqrt(ivar)`. Flux stays signed and the three DR5 placeholder bands stay
raw. SDSS types 3 and 6 describe galaxy and star on the matched source. The
UKIDSS merged star and galaxy probabilities carry source taxa while merged
noise has no taxon. Neither catalogue supplies a transient hypothesis. The
southern diagnostic fixture records the raw GALEX and SkyMapper rows from a
10 arcsec query at (62.451846°, −48.48862°). Field meanings and units still
held in raw data are tracked in the per-survey ledgers.

NGC 4526 supplies native **NEDz** `z=0.002058` at **2.0225138365 arcsec**. It maps
to `crossmatch@ned:alerce.redshift` from that same response. The client's
`catshtm_redshift` scans `crossmatch_all` for a `z` column; no extra call, optional
call or component requirement is added. `catshtm_conesearch` remains declared,
but no recipe uses it: all nearby sources are not associations. The client raw-JSON
adapter preserves the service response before its table/unit conversion.

**XMM follow-up.** The earlier captures labelled radians as degrees and reported
0.403″ and 0.033″ for matches that were 16.02″ and 1.87″ away. Both separations
now agree with the degree coordinates in the repaired service responses.
The `xmm_dr7` producer maps ICRS position and native separation when the labelled
units and the original query geometry agree. Legacy rows with inconsistent
coordinates are held. The live rows carry no source ID. The capture also shows
WISE `ErrDec` now labelled `arcsec`. See the [two responses](../tests/fixtures/alerce/catshtm/xmm_repaired.json).

`SDSSoffset` is captured but remains wholly unmapped: its meaning was not
established in the reviewed [catsHTM catalogue documentation](https://webhome.weizmann.ac.il/home/eofek/matlab/doc/catsHTM_Content.html)
or [upstream repository](https://github.com/maayane/catsHTM). The approved
`sdss_offset` qualifier is gated on that confirmation; no interpretation is guessed.

An existing catalogue-scoped example:

```text
object ZTF20aafqubg from ztf via antares
with crossmatch from gaia_dr3 via antares
filter crossmatch@gaia_dr3:antares.classification.assessment.dsc_star.probability >= 0.99
```

This is a matched-source condition, not the candidate's class. No new live result
for this object is claimed here.

## ALeRCE photometric statistics

Request these statistics through the existing summary recipes, for example
`with summary.photometry.g.psf.mag` on ZTF or
`with summary.photometry.g.psf.flux` on Rubin. The endpoint is bound to each
candidate. Ordinary object lookups keep their existing route. A request for
both statistics and features acquires both receipts.

- **ZTF.** Each legacy magstats row supplies one band's PSF difference-magnitude
  statistics in mag, its own contributing detection count, and first and last
  epochs in MJD UTC. The captured g and r means are 16.074663 and 13.769836 mag
  for 677 and 367 measurements, respectively. They match the differences
  recorded as `magpsf`. The reported scatter uses population standard deviation.
  The `corrected`, `ndubious`, and `stellar` fields stay raw as correction
  diagnostics. The correction-step ID stays raw as pipeline provenance.
- **Rubin.** The statistics REST response supplies a DiaObject validity
  snapshot in MJD TAI, with difference-image PSF weighted means, aggregate
  errors, counts, scatter and extrema per band. The flux unit is nJy and the
  maximum signed time-ordered slope is in nJy/day. Adjacent observations in the
  same capture reproduce the large g and r slopes over roughly 46 and 37 seconds.
  Science-image weighted means and their uncertainties map to
  `science_image.forced_photometry.<band>.psf.flux.mean` and its `.error` leaf. Legacy
  `fpFluxMean` fields, rounded astrometry, unverified first and last epochs,
  and the rolling 12-month DiaSource count stay raw.
- **Other reviewed fields.** ZTF forced-photometry readout channel `rcid`
  maps on measurements and the corresponding lightcurve forced points. Rubin
  discovery rows preserve their native rank on the same selected classifier
  record.

The ledgers use four dispositions for held fields. The original inventory
contributes 685 ZTF and 667 Rubin entries. Later catsHTM captures add 72 entries
per survey, and the Rubin statistics capture adds 20 held fields.

## Native producer names (D5)

Producer names use `[A-Za-z0-9][A-Za-z0-9_-]*` and must contain at least one ASCII
letter. This applies to a requirement's `from` and the first qualifier after `@`,
including `crossmatch@3hsp:fink` and `crossmatch@2mass_psc`. It does not rename
normalized records or establish retrieval support. Origins, brokers, channels,
methods, parameters and numeric literals keep their existing rules. `match from`
names a counterpart origin (`MatchClause.counterpart_origin`), so it is unchanged.
Purely numeric producer names remain invalid, including before a letter-bearing
channel or field path. The saved ALeRCE classifier and Lasair catalogue labels
contain no digit-only producer slug under the current normalization rule.

Fink uses the semantic catalogue names `3hsp`/`4lac` on both surveys:

| Catalogue | ZTF mapping and native response fields | LSST mapping and native response fields |
|---|---|---|
| 3HSP | `crossmatch@3hsp:fink.identity.object_id` from `objects`/`sso`/`latests`/`anomaly` field `d:x3hsp` | `crossmatch@3hsp:fink.classification.assessment.catalogue.class` from `sources`/`conesearch` field `f:xm_x3hsp_type` |
| 4LAC | `crossmatch@4lac:fink.identity.object_id` from `objects`/`sso`/`latests`/`anomaly` field `d:x4lac` | `crossmatch@4lac:fink.classification.assessment.catalogue.class` from `sources`/`conesearch` field `f:xm_x4lac_type` |

The leading `x` is native Fink column spelling, not part of the semantic catalogue
name. Native response keys and endpoint parameter values remain unchanged; these
endpoint declarations contain no `3hsp`/`4lac` catalogue enum. ZTF's matched
identifier and LSST's matched-source type label retain their different paths and
meanings. The LSST qualifier rename is clean, with no compatibility aliases.
The existing ZTF ID-targeted recipe now serves these mapped columns too.

## Phase 3 ALeRCE/LSST temporal route (2026-12-03)

Base `16fade3` (#406). This inventory audits temporal selection and object
recency only; it does not claim new photometric/crossmatch field depth. Existing
[authoritative client captures](../tests/fixtures/alerce/lsst/README.md) retain
all delivered values. The following source/meaning checks admit this route:

| Native field / endpoint | Meaning and owner | Disposition / evidence |
|---|---|---|
| `query_objects#oid`, `query_object#oid` | LSST object identity; multiple selected-classifier rows can share one OID | Existing summary identity mapping; merge candidates by survey/OID, preserve assertions |
| `query_objects#firstmjd`, `query_object#firstmjd` | Object's earliest ordinary-detection MJD, TAI | Existing `summary.time.first_mjd` stays raw; convert UTC first-window request bounds to TAI and recheck returned extrema |
| `query_objects#lastmjd`, `query_object#lastmjd` | Object's latest ordinary-detection MJD, TAI | Existing `summary.time.last_mjd` stays raw; last-window bounds convert to TAI, latest/walk keys convert to UTC |
| `query_objects#n_det`, `query_object#n_det` | Number of ordinary detections | Captured count 16 agrees with the 16 returned detection rows; not used to fabricate history |
| `query_lightcurve.detections#measurement_id`, `query_detections#measurement_id` | Native detection identity, distinct from object identity | Existing measurement mappings; retain each supplied detection |
| `query_lightcurve.detections#mjd`, `query_detections#mjd` | Ordinary-detection instant copied from `midpointMjdTai` | Existing measurement/lightcurve MJD remains raw TAI; required complete detection branch owns default within's witness |
| `query_lightcurve.detections#psfFlux` and `#band` | Existing ordinary photometry and band, used to identify actual detection evidence | Existing scientific mappings; no SNR, probability or sign threshold added |
| `query_lightcurve.forced_photometry#mjd` | Forced-measurement time; not a detection witness | Retained unchanged. Captured 10 returned rows versus `n_forced=23` proves no forced-history completeness; not used for temporal admission |
| `query_lightcurve.non_detections` | Non-detection branch | Captured empty for this object only; never a positive detection witness |

Clock source: ALeRCE [ingestion transforms at `30ca8b1`](https://github.com/alercebroker/pipeline/blob/30ca8b15e0e7c6efbc63e09edd4e970c745cd0c4/ingestion_step/ingestion_step/lsst/transforms.py)
copy `midpointMjdTai` directly into source/forced `mjd` and object `firstmjd` /
`lastmjd`. No UTC conversion occurs there. Declare `tai` only for this audited
pair; Fink, Lasair and ANTARES LSST require independent phase-3 reviews.

Completeness/source inspection, web-services `544e4c3`:
[object filters and inclusive bounds](https://github.com/alercebroker/web-services/blob/544e4c3edab719037f6e28c5a614b67013cec19d/multisurveys-apis/src/object_api/services/statements_sql.py),
[stable object paging](https://github.com/alercebroker/web-services/blob/544e4c3edab719037f6e28c5a614b67013cec19d/multisurveys-apis/src/core/repository/queries/objects.py),
and [unfiltered complete detection query](https://github.com/alercebroker/web-services/blob/544e4c3edab719037f6e28c5a614b67013cec19d/multisurveys-apis/src/core/repository/queries/detections.py).
The last-date minimum is a candidate superset; full detection evidence still
rejects a history straddling the interval without a detection inside. First/last
native requests include both closed bounds. `lastmjd DESC` paging has a native
OID tie-break; the walk buffers equal-MJD groups and orders IDs deterministically.
Missing/malformed histories and pagination saturation fail, never truncate.

Acceptance policy is the existing [execution policy](../alertissimo/data_layer/execution/policy.yaml),
SHA-256 `bee7a9e31ca308944f012f635fda69824fae6171ab926d1304e795f0dff0ba53`: page size 1000, maximum 3 auto pages, evidence soft/hard
200/1000 and walk maximum 1000 calls. Controlled offline tests pin page size 2, maximum 20 pages, soft/hard evidence
200/1000 and walk maximum 1000 (the cap counterexample sets maximum pages to 1)
to exercise paging and limits without changing production policy. The route
regressions use copied capture shapes with explicitly synthetic identities/dates;
this is not nonempty live acceptance. D6's full-suite/release gate is handed to
the maintainer; only focused tests run in the sandbox. Verification: 288 focused
tests passed, followed by four strengthened execution/replay download guards.
The checked environment used Astropy 8.0.3, astropy-iers-data
0.2026.11.30.0.36.9 (bundle expires 2027-06-28), and PyERFA 2.0.1.5. UTC/TAI
conversion never uses a downloaded or system leap table. Bundle changes require
a process restart; covered historical replay does not depend on today's date.

## Phase 3 Fink/LSST temporal audit (2026-12-03)

**Reviewed disposition: temporal and latest admission is blocked upstream.**
Existing ID-bounded object, source, forced-photometry and classification queries
are unchanged. This is a discovery-completeness limitation, not a rejection of
Fink material or a reinterpretation of its reported MJD values.

The audit pins `astrolabsoftware/fink-object-api` at
[`1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c`](https://github.com/astrolabsoftware/fink-object-api/tree/1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c).
Its [cone implementation](https://github.com/astrolabsoftware/fink-object-api/blob/1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c/apps/routes/v1/lsst/conesearch/utils.py)
sets an HBase limit of at most 100 rows for each intersecting HEALPix pixel.
The [decoder](https://github.com/astrolabsoftware/fink-object-api/blob/1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c/apps/utils/decoding.py)
then groups by object; date and exact-radius filters run afterward. There is no
cursor or overflow flag. Fewer than 100 returned objects, even an empty response,
therefore cannot establish exhaustion. Subdividing a cone does not remove the
cap on the same underlying pixel. Supplying dates does not move their filters
ahead of that cap; distance sorting is not a recency-ordering contract.

Offline reproduction executed the pinned `run_conesearch` and decoder functions
with fake HBase/HEALPix boundaries, no provider calls: one synthetic intersecting
pixel contained 101 distinct objects, its first 100 outside the exact 1-arcsec
circle and its last object at the centre. With `n=100`, the function returned zero
objects; the uncapped control returned the last object. The fake scan models the
published limit; grouping and exact-radius filtering are the actual upstream code.

Alternatives checked: `objects`/`sources` require known IDs and cannot recover
undiscovered candidates; their shared client also uses a configured server limit.
`tags` requires a particular science-filter population and exposes no exhaustive
all-object contract. `explore` serves capped catalogue samples, not the full
population. The existing [captures](../tests/fixtures/fink/lsst/README.md) establish
TAI field values and a 16-source object history, not complete cone discovery.
No temporal/latest binding is added on this pair. Acceptance needs upstream
exhaustion/paging evidence before this reviewed limitation can be lifted.

## Phase 3 Lasair/LSST temporal route (2026-12-03)

Source pin: `lsst-uk/lasair-lsst` at
[`8cc2e33de7bad664829152d782c1947b68783467`](https://github.com/lsst-uk/lasair-lsst/tree/8cc2e33de7bad664829152d782c1947b68783467).
The [object-feature schema](https://github.com/lsst-uk/lasair-lsst/blob/8cc2e33de7bad664829152d782c1947b68783467/common/schema/object_features.py)
explicitly defines first/last source times as MJD TAI. The
[API serializers](https://github.com/lsst-uk/lasair-lsst/blob/8cc2e33de7bad664829152d782c1947b68783467/webserver/lasairapi/serializers.py)
compile requested SQL with `LIMIT`/`OFFSET` and return all cone matches within the
declared 1000-arcsec maximum. The
[history reader](https://github.com/lsst-uk/lasair-lsst/blob/8cc2e33de7bad664829152d782c1947b68783467/webserver/lasair/lightcurves.py)
iterates Cassandra source results without a per-object top-N clause.

| Native field or surface | Meaning and disposition |
|---|---|
| `query#diaObjectId` | Existing survey/object identity; stable SQL secondary order |
| `query#ra`, `query#decl`, `query#nDiaSources` | Existing summary position/count paths; identity-scoped projection |
| `query#firstDiaSourceMjdTai`, `query#lastDiaSourceMjdTai` | Earliest/latest ordinary-source times, TAI; existing summary time paths, unchanged numeric values |
| `object#diaObjectId` | Singular response identity, checked against the requested ID even when nested summary copies exist |
| `diaSourcesList#diaSourceId`, `diaSourcesList#midpointMjdTai`, ordinary flux | Identified detection evidence; retained at its raw time, compared in UTC |
| `object#diaObject.nDiaSources` | Independent reported count checked against distinct returned source IDs before trusting a complete history |
| `diaForcedSourcesList` | Retained in material; never a detection-window witness |
| Cone `objects[].object` | Complete finite cone identity collection; no fabricated array response or cone-centre substitution |

First/last windows compile closed TAI bounds on native extrema and recheck them
locally. Default within uses a summary-overlap superset followed by required
ordinary-source history at each candidate ID (`lasair_added=false`); it does not
trim the returned history. Missing branches, mismatched IDs, duplicate sources
or disagreement with the reported count fail visibly. The unchanged captured
sample has 245 sources versus `nDiaSources=259`: it **does not** prove a complete
history and the temporal guard rejects it. Matching counts are a consistency
guard on the audited iterator, not a rule inferred from an arbitrary short page.

The SQL latest binding declares `newest_first` and TAI. Its walk uses
`ORDER BY objects.lastDiaSourceMjdTai DESC, objects.diaObjectId`; identity-only
paging remains the complete non-walk/fallback path. Default within's composite
recipe evaluates histories before ranking. Cones require complete, identity-
aligned summary coverage before ranking, using the summary binding's TAI scale.
Malformed/missing cone collections cannot become empty results. Replay rebuilds
the same coverage checks from receipts and makes no calls; continuation does not
refill past a latest cutoff. No new persisted fields, IR operations or version
bump are needed beyond the existing version-15 scale representation.

Acceptance policy remains SHA-256
`bee7a9e31ca308944f012f635fda69824fae6171ab926d1304e795f0dff0ba53`:
page size 1000, maximum 3 auto pages, evidence soft/hard 200/1000, walk 1000.
Offline route tests use page size 2 and maximum 20 pages to exercise boundaries,
ties, fallback, history coverage and caps. Synthetic identities/dates use existing
capture shapes. This is not live acceptance. D6's full-suite/release gate remains
in the maintainer's local commands.

## Phase 3 ANTARES/LSST temporal route (2026-12-03)

The audited client is the project's pinned `antares-client==1.14.0`, not the
now-published 2.0 documentation. Reproducible source artifact:
[`antares_client-1.14.0-py3-none-any.whl`](https://pypi.org/project/antares-client/1.14.0/),
SHA-256 `717055d29f7da9c69a4982dfc853c8c149dd01d69d60b52fdc9aa3e18f077407`.
Its `search.py:search` uses `_api/api.py:_list_all_resources`, following every
`links.next`; `cone_search` delegates a sky-distance query to that iterator.
`models.py:Locus.alerts` loads the locus's associated alerts and caches the list.
The selected `Locus.lightcurve` representation is never substituted for that
history. These are the same pinned transport owners as the audited ZTF route.

| Native field/surface | Meaning and route disposition |
|---|---|
| `properties.survey.lsst.dia_object_id[0]` | Existing mapped LSST object identity; no expansion to additional array members |
| Elasticsearch `properties.survey.lsst.dia_object_id` | The actual indexed array field used by the pinned LSST lookup; `exists` scopes numeric-coordinate searches without inventing a `.0` index name |
| `locus_id` | Discovery/history partition identity; a different returned locus cannot supply the requested object's recency |
| `ra`, `dec` | Existing centroid mappings; numeric coordinate predicates remain the authored search scope |
| `alerts[].properties.lsst_diaSource_diaObjectId` | Existing per-source survey/object attribution; unrelated portfolios cannot enter the discovery population |
| `alerts[].properties.lsst_diaSource_diaSourceId` | Required ordinary-detection identity |
| `alerts[].properties.lsst_diaSource_midpointMjdTai` | Raw exposure midpoint, MJD TAI, at existing measurement/lightcurve time paths |
| `alerts[].properties.ant_mag`, LSST band | Existing ordinary photometry used with the identified LSST source; no thresholds or label rules added |
| Generic locus update time, selected lightcurve, forced-only material | Not substituted for LSST ordinary-source extrema or detection membership |

The unchanged [captured alerts](../tests/fixtures/antares/lsst/alerts.json) contain
16 identified LSST detections and preserve equality of the native midpoint,
`ant_mjd` and alert MJD aliases. The native
[Rubin field definition](https://sdm-schemas.lsst.io/lsstcam.html) explicitly gives
`midpointMjdTai` in International Atomic Time. Only temporal comparisons convert;
delivered values and plain numeric predicates remain raw.

All three temporal modes and latest are admitted on coordinate-scoped search
and native cone routes. Required singular LSST lookups consume the discovery
IDs, verify the mapped response identity and (for latest) the same locus partition.
Default within needs an identified ordinary detection in the closed UTC window;
first/last reduce the same complete source history. Latest ranks temporal and
initial-condition survivors by the maximum LSST source time. Missing/invalid
history is unknown and fails visibly, never a proven negative. History calls use
the existing run-wide evidence budget and fail with "narrow your search" at its cap.
Conflicting object identities in a returned history retain the existing explicit
ambiguity error; the route never merges them or infers a winning object.

The native mixed-survey update order is **not** an LSST recency contract, so the
route evaluates completely before ranking; it makes no newest-first claim.
Cones retain the existing physical coordinate binding. Only their new temporal/
latest recipes add a local mapped-survey identity guard before requesting history.
Both execution and replay use stored source receipts; continuation never refills
a selected population. Explicit later retrievals retain the existing candidate
barrier and target only survivors. Plain unscoped semantic search still needs an
authored native query; no all-sky predicate is fabricated.

Acceptance policy remains SHA-256
`bee7a9e31ca308944f012f635fda69824fae6171ab926d1304e795f0dff0ba53`:
page size 1000, maximum 3 executor-auto pages, evidence soft/hard 200/1000 and walk
1000 calls. The client owns native iterator paging; evidence-budget tests lower
only the hard call count. Offline controls cover 20-second TAI boundaries,
historical extrema, mixed UTC/TAI latest, foreign discovery rows, partition/ID
mismatches, replay and no-refill continuation. The 16-alert capture is also tested
unchanged. This is not a new live acceptance claim. D6's full-suite/release gate
is in the maintainer's local commands; no version or persisted-shape change.

## Phase 3 ANTARES/ZTF temporal cone route (2026-12-03)

Base `334c22e` (#409). This closes the remaining ZTF native-cone gap using the
same pinned `antares-client==1.14.0` artifact and complete-history owners described
in the [LSST audit](#phase-3-antareslsst-temporal-route-2026-12-03). In that source,
`search.py:cone_search` compiles a sky-distance query and delegates to `search`;
`_api/api.py:_list_all_resources` follows `links.next` to exhaustion. The native
order is mixed-survey locus update time, not ZTF ordinary-detection recency.
No newest-first claim is made: every eligible history is evaluated before ranking.

| Native field/surface | Meaning and route disposition |
|---|---|
| `ra`, `dec`; native `center`, `radius` | Existing shared-sky cone geometry and Astropy encoders; plain cone binding unchanged |
| `properties.ztf_object_id` | Existing ZTF identity; foreign-only loci are removed by the mapped-survey guard before any history call |
| `locus_id` | Discovery/history partition; ambiguous or mismatched loci cannot establish latest |
| `alerts[].properties.ztf_object_id`, `ztf_candid` | Same-object attribution and required ordinary-detection identity |
| `alerts[].mjd` | Existing ZTF UTC measurement/lightcurve clock, used unchanged for bounds and recency |
| `alerts[].properties.ant_survey`, `ant_mag`, `ant_passband` | Existing ordinary-detection/limit and photometry rules; upper limits never witness detection membership or set recency |
| Selected client lightcurve, generic update time | Not substituted for complete identified ordinary-source history |

The existing `get_by_ztf_object_id` material supplies `locus_alerts` to the new
cone alternatives. Default within asks for an ordinary detection in the closed
window; first/last reduce the full detection history; latest ranks the initial
survivors by overall maximum detection time, including detections outside the
window. Histories and delivered UTC MJD values are retained intact. Missing,
malformed or wrongly attributed evidence fails visibly; it never proves absence.
No all-sky semantic query, scientific threshold or new default is introduced.

The unchanged [316-alert capture](../tests/fixtures/antares/ztf/alerts.json) executes
through the cone route: 70 identified detections plus 246 limits remain in the
result. Synthetic controls test closed and 20-second UTC boundaries, gap objects,
unsorted extrema, tied recency, foreign-survey roots, partition/identity failures,
empty discovery/history, required-call failure and evidence-budget exhaustion.
Replay uses stored receipts only; continuation never rediscovers or refills.
Explicit later Gets retain the existing selection barrier and target survivors.
This is offline evidence, not a new live-provider acceptance claim.

Acceptance keeps the execution policy unchanged, SHA-256
`bee7a9e31ca308944f012f635fda69824fae6171ab926d1304e795f0dff0ba53`:
page size 1000, maximum 3 executor-auto pages, evidence soft/hard 200/1000 and walk
1000 calls. The native client owns iterator paging; required per-object history
calls share the evidence budget. D6's full-suite/release gate remains in the
maintainer's local commands. No runtime, persisted shape or version change.

## Phase 3 Fink/ZTF audit and cone mitigation (2026-12-03)

Base `b8a4e9a` (#410). The maintainer reviewed and accepted the remaining Fink/ZTF
upstream limitations, alongside the separately reviewed Fink/LSST cone limit.
The pinned API source is
[`1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c`](https://github.com/astrolabsoftware/fink-object-api/tree/1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c).

| Field or route | Audited meaning and disposition |
|---|---|
| ZTF cone `ra`, `dec`, `radius` | Existing native geometry; plain discovery remains admitted |
| ZTF cone `n` | Alert-row limit per HEALPix scan, before grouping and exact-radius filtering; declare `n: {value: 10000}` as the production-tested mitigation |
| ZTF cone `startdate`/`stopdate` | First-detection index range, not the default detection-window proposition; no temporal/latest proof added |
| ZTF `i:jdstarthist`, `i:jdendhist`, class-alert `i:jd` | Existing UTC snapshot/index values stay mapped; historical class-alert order cannot prove current object recency |
| ZTF `objects` history | Uses configured server `NLIMIT` (10000 in the pinned config), with no response-declared ceiling, date slicing or cursor; ID-bounded acquisition remains admitted, completeness is not inferred |
| LSST cone | Declare the permitted default `n=100`, correcting the old `1000` that the pinned handler rejects with HTTP 400; no temporal/latest proof follows |

The [ZTF cone handler](https://github.com/astrolabsoftware/fink-object-api/blob/1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c/apps/routes/v1/ztf/conesearch/utils.py)
converts `n` to an integer and declares no maximum. The
[decoder](https://github.com/astrolabsoftware/fink-object-api/blob/1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c/apps/utils/decoding.py)
groups after the scan; spatial filtering follows. Raising `n` reduces practical
loss but cannot prove exhaustion. The
[object handler](https://github.com/astrolabsoftware/fink-object-api/blob/1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c/apps/routes/v1/ztf/objects/utils.py)
inherits the configured limit from the shared client. Alternatives reviewed:
larger `n`, spatial/date subdivision and skymap reuse the capped pixel population;
ID lookups cannot recover undiscovered IDs; class-alert dates and historical
snapshot extrema do not establish complete current object histories.

Offline controls executed the pinned cone/decoder with synthetic HBase inputs:
a 1000-row scan hid a real match behind an empty result; grouping hid a full scan
behind one returned object. A separate 10001-alert object history lost its latest
source at the configured 10000-row boundary. These controls are not live captures.

The [LSST handler](https://github.com/astrolabsoftware/fink-object-api/blob/1bd5c161497f515b0d0b343a42c10f2bc8f3fd2c/apps/routes/v1/lsst/conesearch/utils.py)
defaults to 100 and rejects requests above 100. The LSST endpoint declaration now
uses that permitted default, as separately approved by the maintainer; it does
not increase the upstream limit.

### Production cone comparisons (3 December 2026)

The following are maintainer production runs, not new sandbox live acceptance.
All cones used radius 600 arcsec. The three attached XMM-LSS captures are copied
unchanged as ID-list comparisons; they are not full endpoint payloads and contain
neither query coordinates nor ID-lookup receipts. Coordinates and ID recoverability
below come from the maintainer's accompanying report.

- **ZTF, RA 270.0, Dec -28.0:** `n=100` returned 23 objects; `n=1000` and
  `n=10000` returned 50. All 27 missing objects lie inside the radius, including
  the nearest at 225 arcsec. This supports the production-tested mitigation
  value, not an upstream maximum or a completeness proof.
- **LSST, ECDFS, RA 53.13, Dec -28.10:** `n=10` returned 274 objects, `n=30`
  returned 817, and `n=100` returned 1301, identical to ALeRCE's complete paginated
  cone. The per-pixel cap was active, and 100 sufficed for this field and run.
  It does not establish completeness in other fields or future runs. One repeat
  returned HTTP 502, a transient upstream error, not an empty or complete result.

**LSST, XMM-LSS:** the captured Fink object sets were identical at `n=30` and
`n=100`. The reported checks found no full pixel, yet objects returned by ALeRCE
were missing from Fink's cone. Every missing object checked is known to Fink by ID;
the maintainer reports all misses recoverable through complete-broker discovery
followed by Fink ID lookups.

| Centre (RA, Dec) | Fink `n=10` | Fink `n=30` | Fink `n=100` | ALeRCE | Missing from Fink | Supplied ID lists |
|---|---:|---:|---:|---:|---:|---|
| 34.40, -4.40 | 123 | 129 | 129 | 132 | 3 | [dense_1.json](../tests/fixtures/fink/lsst/cone_comparison/dense_1.json) |
| 35.80, -6.40 | 134 | 134 | 134 | 146 | 12 | [dense_2.json](../tests/fixtures/fink/lsst/cone_comparison/dense_2.json) |
| 35.80, -5.80 | 98 | 105 | 105 | 118 | 13 | [dense_3.json](../tests/fixtures/fink/lsst/cone_comparison/dense_3.json) |

These XMM-LSS deficits are **observed, unexplained omissions**, not attributed to
the `n` cap. Candidate explanations are radius-edge position definitions,
pixel-index lag behind the sources table, and a default time filter. None is
established by these captures. Equality at two scan limits cannot itself diagnose
the cause or turn a short response into proof of completeness.

Both pinned cone handlers scan fixed HEALPix pixels: ZTF at `nside=128`, LSST at
`nside=1024`. ZTF's declared 10000 is a limit per pixel scan, not one total budget
for the whole cone; LSST cannot request more than 100 per pixel. Sub-cones that
intersect the same pixel still face that pixel's limit: splitting a requested cone
does not subdivide the underlying pixels or establish completeness. Accumulating
survey rows increase the risk of hitting those limits. ID lookups bypass cone
limits but retain their own configured history cap.

Only the two cone endpoint declarations carry fixed `output.warnings` caveats,
with `provider_truncation_possible:` and their route names. The result may be
incomplete even when empty or shorter than the requested limit. One deduplicated
entry per route and step is retained in `StepRun.warnings`, replay and
continuation. No scientific result, admission rule or error is changed by the
caveat. Objects/ID lookups carry none. Temporal/latest on Fink cones remains
blocked; the existing ZTF class-plus-within and ID-bounded queries stay admitted.

Acceptance retains execution-policy SHA-256
`bee7a9e31ca308944f012f635fda69824fae6171ab926d1304e795f0dff0ba53`.
Phase 3 is complete: six pairs admit temporal/latest selection; both Fink pairs
retain their reviewed upstream blocks, now supported by the production evidence
above and the fixed caveats. D6's full-suite/release gate remains in the local
handoff. Phase 4 still requires the maintainer's go.

## Completion and maintenance

Require reviewed dispositions, faithful normalized examples, unit/ownership/
multiplicity regressions and executable admitted requests. Update this snapshot
when code/evidence changes; keep unsupported versus dynamically unproven versus
planning ambiguity distinct. Do not assume native population or time/latest proof
from catalogue support; see [discovery integration](discovery_integration.md).

Useful current regressions:
[`test_dsl_crossmatch_catalogues.py`](../tests/test_dsl_crossmatch_catalogues.py),
[`test_dsl_crossmatch_recipes.py`](../tests/test_dsl_crossmatch_recipes.py),
[`test_orchestration_crossmatch_recipes.py`](../tests/test_orchestration_crossmatch_recipes.py),
and the provider authoritative-payload tests. Historical fixture reports may retain
old counts alongside follow-ups; calculate current counts with the audit tool.

## Fink classification producer split (version 26)

The reviewed remodel now gives each Fink science module its own classification
record. `classification@fink` keeps the broker composite best. The following
crosswalk moves existing mapped values; it does not introduce a threshold,
renormalize numbers, merge versions, or fabricate an additional class vector.
Both surveys use the same module slug when the model is available there.

| Previous relative path under classification@fink | New record and relative path | Survey |
| --- | --- | --- |
| assessment.rf_snia_vs_nonia.probability | classification@random_forest_snia:fink.contest.SNIa.nonIa.probability | ZTF |
| assessment.sn_vs_all.probability | classification@snn:fink.contest.supernova.all.probability | ZTF |
| assessment.snn_snia_vs_nonia.probability | classification@snn:fink.contest.SNIa.nonIa.probability | ZTF |
| assessment.kn_vs_nonkn.probability | classification@kilonova:fink.contest.kilonova.nonKilonova.probability | ZTF |
| assessment.microlensing.score | classification@microlensing:fink.assessment.microlensing.score | ZTF |
| assessment.slsn.score | classification@superluminous:fink.assessment.SLSN.score | ZTF |
| assessment.anomaly.score | classification@anomaly_detection:fink.assessment.anomaly.score | ZTF |
| assessment.early_snia.score | classification@random_forest_snia:fink.contest.SNIa.nonIa.score | LSST |
| assessment.snn_sn_vs_others.score | classification@snn:fink.contest.supernova.others.score | LSST |
| assessment.cats.class / description / score | classification@cats:fink.assessment.<reported class>.class / description / probability | LSST |
| assessment.transient.value | summary@ztf:fink.feature.is_transient | ZTF |
| assessment.blazar_extreme_state_<statistic>.value | summary@ztf:fink.feature.blazar_stats_<statistic> | ZTF |
| assessment.elephant.hostless_science_score | summary@lsst:fink.feature.clf_elephant_kstest_science | LSST |
| assessment.elephant.hostless_template_score | summary@lsst:fink.feature.clf_elephant_kstest_template | LSST |

`classification@sextractor:fink.assessment.star_galaxy.score` and the embedded
Pan-STARRS counterpart move to their own `contest.star.galaxy.score` paths.
Version 34 subsequently qualifies the packet producer as `panstarrs_dr1`.
Blazar statistics retain the five native names cdf_quantile, instantness_low,
robustness_low, instantness_high and robustness_high. Legacy m0/m1/m2 remain raw
and ledgered; they are not aliases for the newer statistics. is_transient keeps
Boolean false, blazar sentinels stay unknown, and ELEPHANT preserves both tests
and nulls. The Fink native fast-transient rate product is unchanged.

CATS's captured source rows report science **8.52.0** and broker **5.0rc0**.
The matching [broker tag, science.py lines 324–352](https://github.com/astrolabsoftware/fink-broker/blob/312430be17c91e035dee7de3f1d133a8ab307d14/fink_broker/rubin/science.py#L324-L352)
selects argmax and array_max from the probability vector returned by the
[matching science processor](https://github.com/astrolabsoftware/fink-science/blob/ec01ab7c03bad16c46b3cb383b711dae5ad9badd/fink_science/rubin/cats/processor.py).
Its class-index translation is 0–4 to wire 11/12/13/21/22. Output names are
SN_like, Fast, Long, Periodic and AGN, respectively; only the delivered selected
output is created. The native selection also supplies best.class/probability.
Unknown wire classes keep their raw class under an unknown-named output; no
class or taxon is guessed. A nonpositive CATS maximum is an unprocessed sentinel
in the pinned broker code, so its probability stays unknown; the raw value remains
in the receipt. RF and Rubin SNN retain their score quantities and
unreviewed task/domain rows.

Reported Fink science package and broker versions remain in their original
measurement channel provenance, linked by the exact internal source row. No
science package version is relabelled as a model checkpoint. Summary features
retain the native extractor package version in channel.science_version. Versions and values in
raw receipts are untouched. Same-row internal sources retain alert attribution.

Named retrieval (for example `with classification from cats via fink`) uses the
existing classification recipe and all its required target-bound calls. An
explicit producer must occur in that required output union; unknown names and
unproved dynamic producers are rejected. Generic retrieval keeps complementary
object and source evidence. A conjunction within one producer still needs one
assertion witness. Different qualified producers may use different assertions;
old queries relying on the former fused Fink record must be recompiled.

Version 26 rejects changed path/owner references, including affected broad
classification selectors (including unqualified native Rubin best.class and
best.probability) and source-summary counts, with the recompilation
remedy. Unqualified derived headline fields, including best.taxon and best.status,
retain their headline-only meaning and load unchanged. Fresh retired spellings name
their replacements. Unrelated older workflows, source captures and completed
historical receipt fields are not rewritten; shared presentation still reads historical assessment spellings.

PR 2b implements per-output assessment taxon
from reviewed vocabularies for ALeRCE vectors on both surveys, Gaia DSC, Fink's
microlensing/superluminous targets and CATS. The v28 follow-up materializes
`contest.<positive>.taxon` for delivered contests with a reviewed positive.
The conditional domain `within` stays in the vocabulary. PR 3 (v29) moves
Fink catalogue labels and the Gaia variability catalogue class to
`classification.assessment.catalogue.class` on their crossmatch records. The
other broker/survey mappings already use catalogue assessments for their
embedded source labels.

PR 4 (v30) adds `--derived_from-->` from Fink alert classifications to the
measurement from the same payload row. On Lasair/LSST, the `r0b_lvra` annotation
supplies `contest.real.bogus.score` and its native version. Its explicit
`blame_diaSourceId` links it to a unique entry in `diaSourcesList` in the same
response. A missing, invalid or ambiguous source leaves the score unlinked.
Source identifiers stay in measurements and raw receipts. Object-level labels
such as Fink's Rubin composite, TNS and Sherlock carry no measurement edge.
