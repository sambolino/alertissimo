# Next functional work

Implementation IDs are stable references, not a fixed PR count or merge order.
Split later work as 4a/4b without renumbering unrelated items. Architecture belongs
in [ARCHITECTURE.md](../ARCHITECTURE.md); only implementation items are numbered here.

Milestone notes were removed in this PR and remain available in Git history before its commit.

Goal: a deploy-yourself beta with UI and deterministic DSL, without NLP. Maximize
semantically covered broker diversity. Coarse classification, native headline selection,
catalogues and discovery/selection are required work; cutouts come last.

Current-state notes were checked on main `b7f9905` (7 November 2026): public offline
planning, relevant source/fixtures, focused regressions and a clean installed wheel.
They are not fresh live acceptance. Items 1–2, 4a, 6 and 7 record later accepted
merges. Item 4a's closeout was checked against main `b1c5409` on 1 December 2026;
other provider/UI states retain the earlier audit baseline unless stated otherwise.
Recheck the current revision before coding.

## 1. Coarse classification normalization

**Decision taken (13 November 2026):** use the ELAsTiCC hierarchy plus the reviewed
local moving-source extension, code-set aliases and three-valued ancestry comparison.
See the approved strict tuple IR amendment in the headline policy.

**Current:** the reviewed finite headline policies are connected to immutable
material views, normalized predicates and the comparison UI. Native outputs and
alternatives remain distinct. ANTARES native Superphot+/DeSoto retrieval is admitted,
with unresolved input scope/defaults explicitly abstaining. See the authoritative
[headline policy](classification_headline_policy.md) for defaults and limits.

**Accepted baseline:** merged in #355 after local/package validation and green CI.
Open scientific choices remain listed in the headline policy.
Reported TNS types are explicit native evidence/voices for Fink and Lasair on
both surveys; `reported` never supplies a headline or a default confirmation vote.
Fink/ZTF `(TNS) ...` composite labels remain catalogue associations. See the
[TNS contract](classification_headline_policy.md#reported-tns-classifications-phase-2-item-9).
No cross-method probability ordering or new probability threshold is introduced. Catalogue labels without a reviewed candidate proposition
remain recognized context.

## 2. Native headline selection and normalized confirm

**Current:** separate `classification@headline:<broker>` records retain the selected
native labels/taxon code sets, policy digest, source method/version and input record IDs.
Confirm obtains each broker's full classification recipe and evaluates only its own
occurrence-local evidence. It counts each broker once; missing and incompatible
outputs do not become positive NOT votes. Native best queries remain compatible.
Continuation retains finalized prior views and pinned interpretations. Only new
eligible material permits a new interpretation; deserialization/UI do not remap.

**Accepted baseline:** merged in #355 after counterexample and CI validation:
method precedence, composed confirmation, immutable continuation, visible unknown-label
abstentions, input scope and initial filtering before latest. Further changes to
selection policy require a new decision; continue with the remaining work items.

## 3. Catalogue crossmatches and field coverage

**Current:** all eight pairs have mappings/debt ledgers and existing audit tooling.
Coverage remains partial. Phase 2 item 10 admits crossmatch retrieval on all eight
pairs: ALeRCE uses candidate-position catsHTM calls at a declared 10 arcsec radius;
Lasair composes object TNS context with full Sherlock assertions, batching ZTF
IDs. Fink and ANTARES retain their targeted routes. Catalogue qualifiers now
include established releases, and Fink/LSST MILLIQUAS type is mapped. Version 14
requires recompilation of older workflows referencing changed catalogue names.
The [coverage account](provider_field_coverage.md#phase-2-item-10-names-assertion-coverage-and-routes)
records releases, captures, XMM's upstream defect and the gated SDSSoffset mapping.

**D5 / native names — done:** producer/catalogue slugs may start with a digit and
must contain a letter, in requirement `from` and the first reference qualifier
after `@`. No names are renamed, and no IR/schema/version change is needed.
Origin/broker/channel/method/parameter/numeric rules and `match from` counterpart
origins are unchanged. Phase 2 item 10 maps Fink/ZTF `3hsp`/`4lac` on the targeted
`objects` recipe, following its upstream all-column main-table contract. The [native-name accounting](provider_field_coverage.md#native-producer-names-d5)
records that route and the fixture audit for digit-only slugs. Fink's semantic
catalogue qualifiers are now `3hsp`/`4lac` on both surveys, with no aliases. Native
Fink keys/parameter values keep their spelling; ZTF matched-identifier paths and
LSST type-label paths retain their different meanings.

**Target/work:** follow [field coverage](provider_field_coverage.md). Map every
scientifically established field possible, correct existing mappings, resolve
uncertain units/identity/scope, preserve provenance and discuss genuinely missing
concepts. Revisit existing intentional debt rather than count bookkeeping as done.
Resolve real route/target selection; do not drop crossmatch from enrichment to
hide failure. Preserve ANTARES catalogue classes and Sherlock contextual meaning.

**Completion:** accounted-for audited fields with evidence and dispositions;
ownership/unit regressions; executable admitted public requests. Neither zero
unaccounted leaves nor a provider-wide mapping proves exhaustive coverage.

## 4. Semantic discovery

**Item 4a: complete for the agreed scope.** Chunks 1–6 are merged through #393;
this closeout records the resulting contracts and limits. Current workflows use
`dsl_version: 10`. This is offline regression acceptance, not fresh live-provider
acceptance or completion of every semantic route in item 4.

Discovery establishes a population, native narrowing where admitted. Required
initial evidence then supports local evaluation of the whole `where`, followed
by initial `confirm` and global `latest`. Clause order does not move latest ahead
of confirmation. Recency comes from discovery, not later enrichment. An explicit
later Filter/Match refines the selected population without refill.

| Delivered slice | Contract |
|---|---|
| Budgets and initial evidence (#372–#374, #376) | Existing Gets supply missing measurement/product/classification material. Only automatic Gets carry `evidence_for`; explicit requirements stay strict and avoid duplicates. Per-candidate failures exclude unknown candidates with bounded warnings; systemic failure and operational limits remain fatal. |
| Confirmation before latest (#375, #377; version 5) | Rank after the whole initial condition and all initial confirmations. Workflows through version 4 containing both confirm and latest require recompilation; other compatible older workflows keep their version. |
| Audited taxon discovery (#389) | ALeRCE/ZTF expands reviewed headline labels into native class streams, then verifies the original taxon condition locally. |
| Source lists and polish (#390–#391; version 8) | Discovery lists form explicit origin/broker pairs; lookups name one survey and may list brokers. Every pair must plan. Evidence is scheduled per pair; default confirm names discovery brokers, never all their classifiers. `found_by` credits root discovery calls only. |
| Absence, top-ups and cross-pair latest (#392; version 9) | Stored `discovery_evidence_from` references share discovery decisions and completed classification receipts. Exact, exhausted searches with declared native time proof can settle misses; other misses receive top-ups or remain unknown with `evidence_topup_budget:` when the shared budget is spent. Latest ranks globally over admitted pairs. |
| Newest-first walk (#393; version 10) | Every discovery stream must explicitly declare `order: newest_first`. The walk checks temporal membership, obtains required evidence, evaluates the whole condition and confirms until N pass. `StepRun.latest_walk` records exhaustion, cutoff and discarded attempts for safe replay and continuation. |

The absence shortcut is attached only to **multi-broker discovery whose initial
question is a headline-taxon equality**. It does not extend to single-broker
searches, raw class questions or arbitrary predicates.

An exact absence requires **every used binding to be exact**, complete discovery
without a page-cap failure, and any time window to be proved on its declared
binding path. Walked plans additionally need their own index in
`exhausted_plan_indexes`; early-stopped misses never establish absence. Superset
hits still require whole-condition verification. Replay uses stored receipts and
makes no new provider calls. Versions 8/9 load and continue without a new refusal
or implicit upgrade; newer workflows are refused by older runtimes.

The [architecture budget rules](../ARCHITECTURE.md#declarations-are-complementary)
cover the shared evidence limit, planning warnings and the separate walk limit.
Unknown population estimates stay unknown. A walk counts discovery pages and
fallback attempts under `evidence_latest_walk_max_calls`; page/evidence limits
remain independently enforced. Order violations discard the attempt's semantic
results, retain its raw receipts and fall back within those same budgets with a
bounded `recency_order_violation:` warning. Limits never return truncated success.

**Remaining limits:** the walk is currently enabled only for simple declared
ALeRCE/ZTF and ALeRCE/LSST `query_objects`, and Lasair/ZTF `query` streams, including admitted
ALeRCE taxon label streams. All streams must qualify; unclaimed routes and
composite history/summary routes retain complete evaluation before ranking.
Lasair keeps identity-ordered exhaustive scans outside the walk. ALeRCE buffers
complete equal-MJD groups before sorting IDs; a large tie group can reach a cap.
Source lists grant no temporal/latest proof beyond each pair's own audited
route. ALeRCE/LSST now declares TAI; the other LSST pairs remain unadmitted. Survey/object IDs
remain separate: there is **no cross-survey merge**. Rewriting single-broker
`confirm via` as a multi-broker discovery is deferred. Collection propositions
inside confirm, raw SQL/Elasticsearch escape hatches and the withdrawn
`values_by_producer` proposal remain outside this work.

### Headline-taxon route audits

These are native population-search audits, distinct from local interpretation,
bounded evidence retrieval and raw class searches. The [policy guide](classification_headline_policy.md#audited-headline-taxon-discovery-4a-chunk-3)
owns the evidence and exact realization rules.

| Pair | Native headline-taxon discovery | Audit boundary/follow-up |
|---|---|---|
| ALeRCE/ZTF | Positive headline equality admitted | Reviewed LC/stamp label contract, explicit `ranking=1`, local whole-headline verification; native bindings remain non-exact. |
| ALeRCE/LSST | Deferred | Align the native search with the exact reviewed headline classifier version. |
| Fink/ZTF | Deferred | Historical class-index membership has not been proved to find every latest-observation headline supporter. |
| Fink/LSST | Deferred | No reviewed compatible native class/producer search realization. |
| Lasair/ZTF | Deferred | Raw Sherlock equality has a separate SQL contract; no reviewed headline-taxon realization. |
| Lasair/LSST | Deferred | No reviewed compatible native class/producer search realization. |
| ANTARES/ZTF | No headline classifiers | Bounded headline conditions are always unknown, with a plan warning; native taxon search is not admitted. |
| ANTARES/LSST | No headline classifiers | Same headline abstention; no candidate scope or search contract is inferred. |

Phase-2 item 7 also admits positive named-model taxon discovery on ALeRCE/ZTF:
LC/stamp individually and `lc_classifier_bhrf_forced_phot`, using only the named
model's reviewed candidate labels and retaining whole-condition verification.
BHRF sends its case-sensitive native name and `ranking=1` through an existing
qualified binding. The [policy guide](classification_headline_policy.md#named-model-taxon-discovery-alerceztf-phase-2-item-7)
records the 2026-12-02 evidence and the remaining seven pair outcomes: no
additional pair meets this item's reviewed rank-one, non-conditional model
search contract. Their bounded/native interpretation, raw class requests and
existing admission remain unchanged. Exact-version and selected-label-only
search contracts are not inferred. This closes item 7's per-pair audit without a
stored-shape or version change. Next: phase 3 temporal selection and global
latest, one PR per route, with completeness evidence or an investigated concrete
upstream limitation; new deferral alone is not completion.

Use a cone or a supported window such as `within 7d` for taxon examples. Broad
searches still hit page/evidence caps without latest, on non-walk routes, or when
a walk cannot find enough passing candidates. The walk is an optimization under
a declared order; it grants no new route admission or completeness claim.

### Bounded examples

Fink's supernovae that ALeRCE confirms:

```text
objects from ztf via fink
inside (124.879961, -6.020500, 300arcsec)
fetch classification via alerce
confirm by 1 via alerce where classification.best.taxon = "supernova"
```

Objects both call supernovae:

```text
objects from ztf via fink, alerce
inside (124.879961, -6.020500, 300arcsec)
fetch classification via fink, alerce
confirm by 2 where classification.best.taxon = "supernova"
```

An explicit classifier voice alongside a broker's headline voice:

```text
objects from ztf via fink
inside (124.879961, -6.020500, 300arcsec)
fetch classification via alerce
confirm by 2 via alerce, lc_classifier_bhrf_forced_phot:alerce where classification.best.taxon = "supernova"
```

These last two voices belong to one broker and are not independent opinions.
`producer:broker` always names a classifier producer and channel; the candidate's
survey supplies origin. A missing classifier in a candidate survey abstains,
unknown rather than support. These examples establish admission, not live results.

### Classifiers C1–C6 and follow-ups

All eight `classifiers.yaml` inventories, reviewed meanings, native-record taxon
(version 6), producer voices (version 7), weekly audit and classifier docs are
implemented (#378–#381, #385–#386, #388). Native assertions, per-classifier kinds,
headline precedence and scoped interpretation digests stay distinct. The [review
procedure](classification_headline_policy.md#drift-checks-weekly-audit-and-review)
owns subsequent scientific decisions.

Unresolved classifiers remain in the audit issue on every run until a reviewed
kind is inventoried. At least three distinct labels still produce a headline
suggestion marked "kind unknown, needs review"; a draft never guesses their kind.
Review advertised removals/versions and safe unreviewed additions separately.
ANTARES input-survey proof and DeSoto upstream meaning remain evidence debt;
Superphot+ does not gain a headline slot. New headline eligibility, label meanings
or native search audits require review, not an automatic inventory update.

**Other item-4 work remains:** unwindowed cones and lookup plan for all eight pairs,
but semantic translations are uneven. ALeRCE has object/class/selected-summary
routes; Fink/ZTF has eight audited ordinary class-index labels; Lasair/ZTF has
selected numeric conjunctions and Sherlock equality. Lasair/LSST has audited
numeric/time routes; both ANTARES surveys require scoped coordinate predicates
for semantic search. Fink/LSST discovery remains blocked by the reviewed API cap.
Preserve actual input, identity, projection and completeness contracts when
expanding routes. The [discovery baseline](discovery_integration.md) distinguishes
contract inspection and offline evidence from live acceptance.

**Phase 2 is authorized.** #395 fixed matching validation: external-counterpart
and temporal match forms are deferred before provider calls; executable local
positional matching remains admitted. Its ordering deferral was a wrong diagnosis
and is reverted: `order by` is runnable result-view intent in `ResultViewSpec`,
outside `WorkflowIR`, applied by presentation, never workflow execution.
Version 11 stores a non-empty, duplicate-free `view.order_by` list (or `null`),
with canonical scalar references and explicit directions (default `asc`). Legacy
single-key views normalize to lists. The shared pure `apply_result_view` helper
orders the already-selected results key by key, unknowns last in either direction,
then survey/object ID. Duplicate matching records give unknown; statically
ambiguous unqualified references require qualification. UI and JSON export use
this helper; `execute_dsl` preserves scientific result order and latest membership.
ZTF↔LSST external counterparts are admitted at version 12: `match from lsst via
fink on position inside 1arcsec` acquires cones from each candidate's summary
position through existing recipes and the shared evidence budget. Matched objects
retain separate survey identities and symmetric `--spatially_near--` edges;
unmatched and unknown candidates do not survive. Physical receipts stay auditable,
including rows outside the accepted relation. Replay and continuation use those
receipts without new provider calls. Fink/LSST and Lasair/LSST use their existing
object lookups to supply summary positions; Lasair/ZTF uses its existing compact
summary query. Fink/ZTF is explicitly deferred: its mapped positions belong to
measurements, and no reviewed object-position selection/derivation rule exists.
Local-only Match is unchanged. Temporal
matching still needs object-level time anchors; multi-messenger matching stays
deferred. Phases 3–6 still require their separate go.

**Ranking in the beta DSL** uses two existing clauses: derive values with
`with <product> using <method>`, then sort by an attribute of the separate
`@alertissimo` product with `order by <attribute path> asc|desc`. A method may
produce several attributes; ordering chooses one without adding scientific work.
Only registered, executable methods are admitted. For example, a future
`chance_coincidence_v1` method could populate
`crossmatch@alertissimo:<broker>.association.chance_probability`; this example
is a design illustration, not an implemented crossmatch derivation.

`ranked by` stays in grammar and code as a retained, unscoped mechanism for possible
future custom ranking, outside the beta DSL. Validation rejects it with guidance
to derive and then order. The NLP generator must never emit it; this exclusion is
part of the phase-6 NLP handoff. Keeping only the best N by score is also post-beta.

**Phase 2 item 6: agreed post-beta boundary.** Named element bindings, general
arithmetic in expressions, nested aggregates, temporal match, multi-messenger
match and top-N selection by score are outside the beta DSL. Existing representations
for future work remain; parsing a retained form does not make it runnable. Nested
aggregate expressions are rejected explicitly at DSL admission; stored IR still
loads without a new refusal or format change. Nested quantifiers, sibling aggregates,
field-versus-field comparisons and result-view `order by` keep their current meaning.
Combining `latest N` with `order by` displays the most recent survivors in a chosen
order; it does not keep the N best scores. See the
[boundary regressions](../tests/test_dsl_capability_validation.py) and
[collection scope guards](../tests/test_dsl_collection_syntax.py).

## 5. Uniform temporal selection and global latest

**Phase 3 complete:** six pairs (ALeRCE, Lasair and ANTARES, each on ZTF and
LSST) admit temporal selection and latest on their declared routes. Both Fink
pairs retain reviewed upstream blocks for cone temporal selection and latest;
Fink/ZTF's remaining history-dependent first/last/latest also remain blocked.
There is no runtime, schema or version change in that evidence closeout. Phase 4
is now authorized, starting with the version-16 naming-consistency prerequisite
and then one reviewed ANTARES catalogue PR at a time. The
[full rename report](provider_field_coverage.md#quantity-naming-consistency-version-16-5-december-2026)
records every moved mapping key and offline value-equivalence check. Catalogue
additions remain separate from that prerequisite; stop after NED before another pair.
The prerequisite is merged as #413. The first catalogue slice, merged as #414, implements the
reviewed Gaia DR3 source subset on both ANTARES pairs at version 17, including
corrected angular-error units, source-only DSC outputs, native fluxes and declared
Gaia band domains. See its [coverage and compatibility contract](provider_field_coverage.md#antares-gaia-dr3-source-depth-version-17-5-december-2026).
Merged #415 reviews Gaia DR3 variability on both pairs and Bailer-Jones EDR3
distances on ZTF at version 18. It renames the variability output to `catalogue`,
rejects retired output names at compile time, and preserves null native-flux
metadata. See the [slice contract](provider_field_coverage.md#antares-gaia-variability-and-bailer-jones-distances-version-18-5-december-2026).
Merged #416 supplies the AllWISE slice at version 19, including declared W1/W2/W3/W4 bands,
the reviewed source photometry and uncertainty guards. It also maps the accepted
Bailer-Jones upper bounds and diagnoses empty-band quantifiers. See the
[AllWISE coverage contract](provider_field_coverage.md#antares-allwise-depth-version-19-5-december-2026).
Merged #417 supplies the 2MASS PSC slice at version 20 on ANTARES/ZTF, using the reviewed
source fields, total magnitude uncertainties and source bands. Its AllWISE
deltas separate aperture limits from primary limits and keep `sigra` ledgered
with the exact documented wording. See the
[2MASS coverage contract](provider_field_coverage.md#antares-2mass-psc-depth-version-20-6-december-2026).
The GSC slice follows at version 21 on both ANTARES pairs. The fixture check
found six nonblank, distinct `hstID` values and no collisions before adopting
them as public source IDs. It maps the reviewed source quantities, retains
native plate bands and null placeholders, and keeps `positionangle` ledgered
because East of North is not established. See the
[GSC coverage contract](provider_field_coverage.md#antares-gsc-depth-version-21-6-december-2026).
MILLIQUAS is merged as #421. The final reviewed NED slice is described below; stop after NED.

The priority compiler correction at version 22 preserves literal parameter
spelling (bands, outputs and other `{...}` values) while canonicalizing fixed
ontology keys. Gaia `photometry.G.mag`, AllWISE `photometry.W1.psf.mag` and GSC
`photometry.Fpg.mag` no longer need a quantifier as a spelling workaround.
`in [G, BP, RP]` still deliberately excludes Gaia's bright-star-only Grvs band.
Historical workflows with possibly folded literal parameters require
recompilation from their DSL text; unrelated intent and completed receipts
remain unchanged. Merged #419 supplies this case fix. Its follow-up restores
lowercase producer/channel qualifier canonicalization while retaining native
parameter spelling. This changes DSL spelling resolution only: stored IR and
receipts retain their interpretation, so the workflow version remains 22.
The slug correction is merged as #420. The MILLIQUAS slice now reviews its seven
accepted source fields on ANTARES/LSST, adding native B/R magnitudes and their
producer domain; `qpct` stays ledgered and no ZTF payload is introduced. See the
[MILLIQUAS field contract](provider_field_coverage.md#antares-milliquas-depth-6-december-2026).
The NED slice completes this ANTARES sequence: 28/136 raw LSST fields mapped,
108 ledgered with reviewed reasons, no ZTF NED payload invented. Version 23
reserves the fixed unbanded/cosmological/kinematics/morphology namespaces;
affected older intent requires recompilation, while unrelated intent and
completed receipts are unchanged. `Redshift_1` stays mapped pending alias evidence.
See the [NED field contract](provider_field_coverage.md#antares-ned-depth-version-23-6-december-2026).
Merged #422 completes the catalogue PRs. The version-24 closeout retires the
query-centre separation leaf (NED and its Fink cone users), reclassifies 2MASS
`pts_key`/Gaia variability `solid` as bookkeeping, and adds GSC Dec motion/error
after checking the GSC 2.4 metadata. RA motion and shape remain ledgered where
conventions or angular units are unestablished; NED aliases still await a live capture.
See the [closeout contract](provider_field_coverage.md#antares-catalogue-closeout-version-24-6-december-2026).
Classification remodel pass 1b closes with the following changes. Code 0's
all-root union applies to ordinary taxon sets.

1. **Foundations (version 25):** core taxon, contest, summary feature containers,
   crossmatch transient, local Static codes 1200/1300 and aliases, ordinary code-0
   resolution, and validated contest vocabulary rows. Existing mappings stay put.
2. **Fink split (version 26):** separate module producers, native contests and
   feature relocations from the reviewed crosswalk. CATS keeps its delivered
   selected class and native maximum probability; the matching 5.0rc0/8.52.0
   upstream tags establish that wire contract. Existing scalar sources and
   immutable receipts are preserved.
   **PR 2b (version 27):** runtime per-output taxon derivation
   from reviewed vocabulary rows, covering both ALeRCE vectors, Gaia DSC
   (Star 1200, Galaxy 1300, quasar 2332), Fink microlensing (2235), superluminous
   (2242) and CATS. Unreviewed and sentinel outputs stay unknown. Version 28
   adds the reviewed contest positive taxon and keeps the domain in the vocabulary.
3. **Catalogue labels (version 29, #430):** embedded source labels move from `best`
   to `assessment.catalogue`, including Fink's Gaia variability class. The
   ANTARES/ZTF Superphot+ and Fink/LSST TNS probes exercise the delivered labels.
4. **Measurement lineage (version 30, #431):** `--derived_from-->` links Fink
   classifiers to their alert row and Lasair r0b to its explicit diaSource.
5. **Contest quantification (version 31, #432):** paired `any` uses delivered
   contests on each assertion. The assessment/output quantifier keeps its scope.
6. **Closeout (version 32):** paired `every` requires a named producer and follows
   the existing assertion ambiguity rule. [Collection syntax and semantics](dsl_collections.md)

Every stored path/meaning move gets the next free version and targeted
“recompile from its DSL text”. Completed receipts remain immutable. The next
gated step is the ANTARES non-catalogue pass. Other pair-depth passes follow
with separate maintainer approval.

All modes/latest plan on admitted ALeRCE/ZTF and Lasair/ZTF routes.
Phase 3 admits ALeRCE/LSST temporal discovery and temporal cones using audited TAI
bounds and complete ordinary-detection histories; first/last use native extrema.
Its unwindowed/native first/last latest joins the newest-first walk. Default
within plus latest evaluates the required complete history before ranking, as on
ALeRCE/ZTF; histories are never cut down to the window.
ANTARES/ZTF supports all three modes/latest on scoped coordinate search and
native cones, using complete identified UTC histories. Its mixed-survey index
order is not trusted for a walk; it evaluates then ranks. See the
[dated ZTF cone inventory](provider_field_coverage.md#phase-3-antaresztf-temporal-cone-route-2026-12-03).
Fink/ZTF keeps default within on its eligible class route; its remaining
first/last/latest and temporal cones are reviewed as blocked upstream. Plain
Fink cones remain admitted on both surveys with fixed possible-truncation caveats.
ZTF declares `n=10000`, the production-tested mitigation, never a completeness
proof. This closes phase 3 with the two reviewed Fink limitations. See the
[dated Fink/ZTF audit](provider_field_coverage.md#phase-3-finkztf-audit-and-cone-mitigation-2026-12-03).
Lasair/LSST now admits temporal/latest queries with
declared TAI bounds, paged object summaries and guarded source-history coverage;
its SQL latest binding joins the newest-first walk. Fink/LSST is reviewed as
blocked by its cone API's 100-row-per-HEALPix-pixel cap before grouping/filtering,
with no cursor or overflow flag; ID-bounded queries stay unchanged. See the
[dated route audits](provider_field_coverage.md#phase-3-finklsst-temporal-audit-2026-12-03).
ANTARES/LSST now admits all temporal modes/latest on scoped coordinate search and
native cones, using complete identified LSST histories with TAI comparisons.
Its mixed-survey index order is not trusted for a walk; it evaluates then ranks.
See the [dated ANTARES/LSST inventory](provider_field_coverage.md#phase-3-antareslsst-temporal-route-2026-12-03).

**Production evidence, 3 December 2026.** ZTF at RA 270.0, Dec -28.0,
radius 600 arcsec returned 23 objects at `n=100` and 50 at `n=1000`/`n=10000`;
all 27 omissions were within radius, including the nearest at 225 arcsec.
LSST ECDFS (53.13, -28.10; 600 arcsec) returned 274, 817 and 1301 objects at
`n=10`, 30 and 100; the last set equalled ALeRCE's complete paginated cone.
One ECDFS repeat returned transient HTTP 502. In three LSST XMM-LSS fields
(34.40/-4.40, 35.80/-6.40 and 35.80/-5.80; 600 arcsec), Fink sets were unchanged
between `n=30` and 100, with no reported full pixel, yet missed 3, 12 and 13
ALeRCE objects. Every one checked was known to Fink by ID. These omissions remain
unexplained, not attributed to `n`; position definitions, index lag and a default
time filter are possible causes, not established diagnoses. See the
[ID-list captures and full report](provider_field_coverage.md#production-cone-comparisons-3-december-2026).
Fixed warnings now distinguish ZTF's per-pixel scan budget from LSST's per-pixel
ceiling and observed omissions below it. Multi-broker spatial discovery plus
Fink ID-based evidence recovered the reported misses; those ID calls bypass
cone limits but keep their own configured history cap.

Version 15 adds explicit source-clock declarations and optional persisted
`EndpointPlan.recency_time_scale` (omitted for UTC). Bounds and recency comparison
keys convert; plain `time.mjd > 60000` and other numeric predicates still compare
the delivered raw numbers. Global latest compares UTC keys across UTC/TAI routes.
Conversions use bundled leap seconds offline, and reject dates beyond bundle
expiry explicitly. See the [dated ALeRCE/LSST inventory](provider_field_coverage.md#phase-3-alercelsst-temporal-route-2026-12-03)
for source pins, completeness and execution-policy evidence. Older compatible
runs retain their version and load/continue without a new refusal.

**Contract:** identical within/first/last/latest meanings everywhere, with native
or sufficient complete local evidence. Default within needs an ordinary detection
in the closed interval; first/last test actual extrema. Latest ranks survivors of the whole initial condition and confirmation. Complete
evaluation or a proven newest-first prefix must establish the same global result. Verify UTC/TAI,
history, object recency, identity, pagination and saturation. Keep survivors' full
returned histories; later filter does not refill.

**Completion:** per-pair/route composition and completeness evidence, or a reviewed
concrete upstream limitation after investigating alternatives. Missing mappings/
recipes remain our implementation gaps; a new deferral alone is not completion.
No first-page sorting, silent window shrinking, dropped conditions or alert-order
substitution. Script `--window-hours 24` is not a DSL cap.

For a closed [59010,59011] window: A=[59009,59012] does not satisfy within;
B=[59010.5,59020] and C=[59010.7,59011] do. Latest 1 among B/C is B using overall
object recency. If another initial predicate excludes B, C must be considered
before ranking. An upper limit inside the window is not a detection witness.

## 6. Collection DSL

**Accepted baseline:** syntax/IR #359, evaluation #360 and admission #361 are
merged after maintainer-run checks and CI. Scoped nodes, multiline coordinates,
count/extrema ranges, Kleene quantifiers, branch membership and ambiguity warnings
are connected to later filters over guaranteed preceding material. Version-2
continuations preserve the immutable prefix and scientific diagnostics; acquisition
warnings still block continuation. Later filtering does not refill latest.
Item 4a now schedules missing initial collection material and composes it with
latest on admitted bounded/native populations. Unsupported placements still
report their material/route boundary; collection propositions in confirm remain
rejected. This is offline regression
acceptance, not a new live-provider acceptance claim.
Item 7 now implements ALeRCE/ZTF and ANTARES/ZTF detection-scoped completeness
with g/r delivery, plus Lasair/ZTF with g/r/i delivery. The approved loader amendment
stores immutable delivery metadata on existing RecipeCalls; other routes retain open completeness until audited.

With admitted material, witnessed lower bounds (`count >= N`), `min < x`
and `for any` work with open completeness. Exact counts, `count = 0`, `min > x`
and `for every` failing only on a short band remain unknown until a route establishes
collection completeness. The three audited ZTF detection subsets are now the
scoped exceptions; mixed nonempty totals and extrema stay open. Known contradictory
witnesses can still disprove a claim.

**Completed scope:** the [agreed contract](dsl_collections.md) is implemented in
existing semantic-model, expression/IR, evaluator and planner owners. Count/min/max,
any/every, exact NOT duality, serialization, continuation and compatibility have
accepted regressions. The instruction accounting records each requirement's status.
Use `{band}`/`{output}`, relative paths and `where for …: (...)`; no second variable
notation or ordinary-case aliases were introduced.

**Remaining limits:** initial acquisition still needs an admitted population and
a complete recipe/material proof for every pair. Completing item 4a does not
authorize unsupported routes or unbounded scans; collection confirm remains out
of scope. Exact last-limit/
first-detection comparisons require reviewed filtered extrema/correlation (items
6/10); general flux/error significance multipliers require reviewed scalar
arithmetic or eligible supplied S/N (item 6). The [supported idioms and limits](dsl_collections.md#measurement-and-forced-photometry-idioms)
keep these outside runnable claims. Optional pairwise aliases remain item 10;
on-demand FP computation remains item 11. Item 7's acquisition/status/completeness
scope is complete, with the explicit open populations recorded there.

## 7. Measurements, non-detections and lightcurve boundaries

**Status: complete for the agreed acquisition, status and scoped-completeness work.**
The [instruction accounting](dsl_collections.md#item-7-instruction-accounting) records
implemented requirements, evidence and explicit deferrals. This does not establish
survey completeness or fresh live-provider acceptance.

**Current:** `with measurement` lowers to `GetMeasurementStep`/`get_measurement`
and has declared acquisition recipes for all eight pairs. New workflows use
`dsl_version: 13`; compatible older workflows retain their existing version.
The pre-version-5 combination of confirm and latest is refused under A0.
Measurement retrieval requires at least 3; older continuations never upgrade implicitly.
Provider lightcurve retrieval plans on all pairs. Opt-in `with lightcurve using
photometry_v1` now derives from earlier material through the existing `LightcurveStep`;
see [derived products](dsl_collections.md#derived-lightcurve-products). Ordinary upper-limit flag mappings now cover
all eight pairs on measurements and existing lightcurve points: ALeRCE/ZTF uses
the source array, Lasair/ZTF uses non-null `candid` before `diffmaglim`, Fink/ZTF
uses `d:tag` (`badquality` remains unknown), ANTARES/ZTF uses `ant_survey`, and LSST
DIASource rows are detections. Forced-only epochs acquire no ordinary status.
Lasair/ZTF detection-only values use a same-row guard to prevent copied rich-format
limit values from becoming PSF measurements. No route completeness is enabled by
these flag mappings.

**Acquisition sources (27 November 2026):** existing endpoint/mapping contracts and
the saved fixtures establish these choices, not collection completeness.

| Pair | Measurement route | Source evidence |
|---|---|---|
| ALeRCE/ZTF | `query_lightcurve`; optional `query_forced_photometry` | `tests/fixtures/alerce/ztf/query_lightcurve.json`: both detections and non-detections, whereas `query_detections.json` contains only detections. |
| ALeRCE/LSST | `query_lightcurve`; optional `query_forced_photometry` | Corresponding LSST fixtures supply DIASource rows and bundled forced epochs; the separate forced endpoint is already mapped to measurements. |
| Fink/ZTF | `objects` with `withupperlim: true` | `objects_withupperlim.request.json` and response in `tests/fixtures/fink/ztf/`: 14 valid and 19 upper-limit rows. The endpoint contract says the option also includes bad-quality rows, whose status stays unknown. |
| Fink/LSST | `sources`; optional `fp` | `tests/fixtures/fink/lsst/sources.json` and `fp.json`: ordinary DIASources and separate forced measurements. |
| Lasair/ZTF | `lightcurves` | Maintainer's `ZTF23aamxeqf` object/lightcurves captures each contain 21 candidate/limit rows; the lightcurves mappings also supply guarded PSF measurements. Existing object-candidate magnitude debt is unchanged. |
| Lasair/LSST | `object`, `diaSourcesList` | Existing object fixtures and mappings retain DIASource rows and the separately named forced-source array. |
| ANTARES/ZTF | `get_by_ztf_object_id`, `locus_alerts` | Saved locus plus `alerts.json` contains 316 authoritative alerts; the 280-row secondary client lightcurve is not substituted. |
| ANTARES/LSST | `get_by_lsst_dia_object_id`, `locus_alerts` | Saved locus plus `alerts.json` supplies the LSST DIASource properties used by measurement mappings. |

Optional calls retain the lightcurve policy, including omission of a singular
optional call when a dependency's target population is not yet known. Required
calls still fan out through the binder. Plain lookup/lightcurve recipes are
unchanged. No-route measurement requests name the broker and fail admission;
incidental observation predicates do not silently gain history calls. Existing
mapped records/products remain distinct in material views; point arrays and
measurement records are never pooled into one count.

For example, this requests the existing broker history before selecting objects
with a witnessed detection in g:

```text
object ZTF23aamxeqf from ztf via lasair
fetch measurement
filter count(measurement@ztf:lasair where photometry.g.upper_limit = false) >= 1
```

This counts measurement records, not distinct upstream observation identities;
the existing collection contract still requires a reviewed identity rule for
distinct counting. Material history is preserved rather than deduplicated by a
guessed scientific key.

**Component acquisition:** `with <product>.<component>` and reference-driven
promotion are implemented in version 3 through the existing IR/resolver. Only
calls in that product's own recipe are promoted, with no declaration edits.
Qualified requirements retain origin/producer/broker scope. Empty successes retain
objects; explicit empty collection receipts can prove zero without closing a
nonempty history or introducing result fields. Missing/malformed payloads and
normalization loss stay unknown. Sibling arrays stay separate and competing arrays
remain ambiguous. See [the component rules](dsl_collections.md#required-components-and-references).
Completed prefixes are immutable: a later unguaranteed reference keeps the material
error; an explicit new component retrieval may reuse identical prior required
calls, but cannot treat an optional prior call as guaranteed. Plain plans and
version-1/2 wire formats are preserved; component metadata requires version 3.

**Lasair/ZTF forced photometry:** object and lightcurves payloads map the captured
688 forced epochs into `lightcurve.forced_photometry_points`, separate from ordinary
points. Flux/error retain native DN through unit-neutral paths; calibration reuses
`<calibration>(L1)` with its zero point in mag. No magnitudes are derived. Missing
`-99999` flux/error values stay unavailable; genuine negative fluxes remain signed.
`ranr`/`decnr` remain nearest-reference-source coordinate debt, without a new branch.
Required empty child arrays are proved against their declared parent object IDs;
missing/malformed children or omitted parents do not prove zero. Two separately
retrieved series retain the existing product-ambiguity rule. Capture provenance and
sources are in the [fixture notes](../tests/fixtures/lasair/README.md).

**ZTF detection completeness:** ALeRCE `query_lightcurve.detections`, Lasair
`lightcurve_candidates` and ANTARES `locus_alerts` use their existing material
proofs on required identity-bound acquisitions. Counts close only when their
condition entails `upper_limit = false`. Every raw row must be accounted for by
source-indexed measurements; matching detection points retain the same mapped
fields, time and known status. Lasair batches require exactly the requested parent
IDs and preserve global row indices. Bad/omitted rows and contradictory identities
withhold closure. Materialized ANTARES Alerts are used; proof inspection never
invokes lazy getters or substitutes the secondary client lightcurve.

Delivery is declared separately: g/r for ALeRCE and ANTARES, g/r/i for Lasair,
backed by existing captures. Fully covered empty histories can prove zero in
those delivered detection bands without fabricating product records. No whole
nonempty mixed-array, extrema or measurement completeness is asserted. LSST lacks
the matching material time proofs and remains open.

**LSST availability:** audited Rubin schemas v8.0–v11.2 have no separate
non-detection-limit records. Ordinary LSST points are DIASource detections; forced
photometry supplies below-threshold evidence. Alert-delivered precovery becomes
available after discovery, so pre-discovery history depends on retrieval time.
ALeRCE/LSST retains both forced-only measurements and detection rows with own-epoch
forced values; their branches and the separate forced-point product stay distinct.

**Explicit deferrals:** LSST and measurement completeness remain open,
as do nonempty mixed-array totals and extrema. Temporal correlation and general
significance arithmetic are post-beta; on-demand
photometry services remain item 11. Point display controls remain item 8 and never
change acquired evidence. The runtime audit can still withhold closure for an
individual response; route support never overrides unknown evidence or failure.

The [route accounting](dsl_collections.md#detection-completeness-first-route) records
the current enabled and open populations. Any additional YAML structure beyond the
approved delivered-band declaration still needs review.

**Delivered boundary:** explicit measurement intent, attributable ordinary/forced
status and values, general component requirements, and audited detection-count
completeness through existing owners. Incidental evidence, product distinctions
and shared presentation remain intact. The later approved `photometry_v1` uses the
existing local operation; it adds no retrieval, ontology attribute or workflow field.

## 8. Deployable UI

**Current:** investigation ID/basic cone forms use saved normalized evidence; DSL
mode executes live. Validation-only and upload/replay viewers also exist. A clean
installed wheel fails investigation startup through `scripts.build_ui_fixtures`;
the DSL editor HTML asset is absent. Shared scientific extraction is already fixed.

**Target/work:** intended live ID/cone controls use the existing deterministic
pipeline; keep demos/replays/uploads explicit. Remove development-only startup
dependencies, package actual assets, provide a reproducible installed launch path
and preserve visible-result continuation. Keep reported detections, loaded points,
products, quantity/kind/limits and evidence outcomes distinct.

**Completion:** clean installed startup, actual component/browser interactions,
critical live/replay/continuation flows and scientific boundary checks. No replacement
framework or hosted session/database/service architecture.

## 9. Cutouts — last required feature expansion

**Current:** Fink and ALeRCE admit object-level `data_product` stamp arrays on both
surveys. Fink/ZTF uses its latest archived alert. Fink/LSST and both ALeRCE
routes select the latest detection by observation time, breaking ties with the
higher native source ID. The combined receipt retains the source lookup and
stamp material. The product identifies the selected source and carries science,
template and difference arrays. An unavailable or incomplete latest triplet
fails the required call.

ANTARES and Lasair admit object-level cutout links on both surveys, using the
same latest-detection rule. ANTARES retrieves PNG thumbnails by native alert ID.
Lasair retrieves FITS links from ZTF candidates or from Rubin's source-ID keyed
image list. Each verified link produces one `data_product` with the selected
source ID, observation time, image role, and URI. The archive check reads a
bounded image prefix. The raw execution receipt includes verification outcomes
for each role. A failed link leaves any verified sibling links available. A
latest source with no verified links fails the required call.

**Target/work:** investigate verified native stamps/image links/thumbnails and
ownership after higher-priority work. Reuse existing data-product structures/enums.

**Completion:** truthful admitted routes, normalized products, shape/ownership and
failure evidence. Do not add `with cutout` or new record containers for enum values.
This plan does not add a spectrum programme.

## 10. Optional element bindings — deferred

**Current:** no named collection binders, self-joins or correlated collections.

**Later decision:** reevaluate `as p` only for multiple element scopes, such as paired
points or an FP measurement near each outer point. Review scope, distinctness,
temporal ordering and units then. Exact last-limit/first-detection selection also
needs a reviewed filtered-extrema or correlation design; the current aggregate-to-
aggregate comparison prohibition stays in force. Do not complicate ordinary
one-element predicates or imply that a new binder alone implements that query.

## 11. On-demand forced-photometry services — deferred

**Current:** existing FP retrieval uses the component rule in item 7.
Programmatic `GetForcedPhotometryStep` remains available; public
`with forced_photometry` remains outside the Portfolio noun gate. Plain recipes
can include optional FP calls; ALeRCE/LSST also returns bundled FP.

**Later decision:** requests that trigger new computation, such as IPAC ZTF or an
on-demand broker run. Item 7 retrieves existing data only; no service invocation,
new FP noun/record or automatic computation is introduced by the component rule.
