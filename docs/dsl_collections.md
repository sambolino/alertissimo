# Collection expression contract

This owns the language contract for [item 6](next_functional_work.md#6-collection-dsl)
and the measurement/forced-photometry idioms delivered in
[item 7](next_functional_work.md#7-measurements-non-detections-and-lightcurve-boundaries).
The existing validator/planner proves material availability; the existing
normalization evaluator applies the predicates. Audited ZTF detection subsets can
close count bounds under the rules below. This contract adds no query engine and
does not authorize on-demand photometry computation.

## Canonical forms

GSC catalogue photometry uses its producer's native domain
`[U, B, V, R, I, J, H, K, Jpg, Fpg, Npg]`, on either candidate survey.
J/H/K are placeholders in the reviewed captures, so a numerical comparison
over every band remains unknown when it reaches those null values, including
under `NOT`. To address the photographic bands explicitly, use, for example:

```text
filter for every {filter} in [Fpg, Jpg]: (
    crossmatch@gsc:antares.photometry.{filter}.mag < 20
)
```

This is a user-selected threshold over previously requested GSC material.
The native plate bands are not converted to standard filters. Both quantified
symbols and literal band components preserve their spelling from version 22;
`crossmatch@gsc:antares.photometry.Fpg.mag` is also a valid literal reference.

```text
where count(measurement@ztf:fink
            where quality.real_bogus > 0.9) >= 5
```

```text
where for every {filter}: (
    count(lightcurve.points
          where photometry.{filter}.psf.mag exists
            and photometry.{filter}.upper_limit = false) >= 5
)
```

```text
where for every {filter} in [g, r]: (
    count(lightcurve.points
          where photometry.{filter}.psf.mag exists
            and photometry.{filter}.upper_limit = false) >= 5
)
```

```text
where for any {filter}: (
    min(lightcurve.points.photometry.{filter}.psf.mag) < 19
)
```

```text
where for any {output}: (
    classification.assessment.{output}.probability >= 0.8
)
```

```text
filter for any {positive}, {reference}: (
    classification@snn:fink.contest.{positive}.taxon = "snia"
    and classification@snn:fink.contest.{positive}.{reference}.probability >= 0.8
)
```

```text
filter for every {positive}, {reference}: (
    classification@snn:fink.contest.{positive}.{reference}.probability > 0.5
)
```

The SuperNNova consistency query above checks each delivered probability against
an example threshold. `for every` requires one named producer. `for any` accepts
qualified or unqualified selectors. Each pair keeps the producer's spelling and
its own assertion. You can test the positive taxon alongside a probability or
native score. A taxon leaf alone creates no pair, and an unreviewed positive's
taxon remains unknown. An empty contest domain is unknown even under negation.
Both forms can use element-relative paths inside a record count.

`every` ranges over the contests the producer actually delivers, so check the
broker's documentation because adding a question can change the result.
When multiple assertions match the named producer, a stand-alone `for every`
returns unknown with an ambiguity diagnostic, as it does for `{output}`.

DSL v31 adds paired `any` and stores both parameter names in the quantifier's
`parameter` array. DSL v32 adds paired `every`. Single-parameter nodes retain
their string shape. A continuation raises the version when a new quantifier
requires it and keeps the completed prefix.

Magnitude examples do not imply automatic conversion of flux-only/negative values.
`max(<projection path>) <op> <number>` is admitted by the design symmetrically
with `min`. Quantifiers may nest, but an inner parameter may not shadow an outer
one. Parenthesized bodies/aggregate arguments may span lines with `#` comments;
indentation is cosmetic and error coordinates must refer to the original text.

An admitted example is a later filter over requested material:

```text
objects ZTF20aaaaaaa, ZTF20bbbbbbb from ztf via alerce
with lightcurve via fink
filter for every {filter} in [g, r]: (
    count(lightcurve@ztf:fink.points
          where photometry.{filter}.psf.mag exists
            and photometry.{filter}.upper_limit = false) >= 5
)
```

This selects only established true candidates. Five g and five r witnesses suffice;
a short band remains unknown without completeness and does not select. Native
fields need the initial scheduling rules below or guaranteed preceding material;
unsupported routes and missing material remain admission errors.
The earlier `where` examples state expression semantics; initial admission depends
on the scheduling rules below.

## Scope and domains

- Reuse ontology path parameters. Do not introduce `$band`, bracketed variable
  lookup or `as p` for an ordinary one-element predicate.
- Collection boundaries come from ontology array declarations. Relative paths in
  a collection `where` refer to that same element, not nearby Portfolio records.
- Work within the current candidate's material view, not across candidates or all
  historical snapshots. Preserve producer/channel qualifiers and output-local
  label/metric association.
- `{filter}` uses the referenced catalogue producer's declared bands for
  crossmatch records, and the candidate origin's declared filters for native
  products. Observed bands are not a substitute. `in [g, r]` restricts a native
  domain deliberately.
- Other parameters share binding mechanics but need scoped domains. `{output}`
  refers to the relevant producer/model/container, not unrelated global outputs.
- Declare missing metadata in existing semantic/provider owners. Require an
  explicit domain or report an unresolved one instead of inventing a default.
- Parenthesized bodies delimit `for …:`; indentation remains cosmetic. Preserve
  existing scalar, existence and Boolean forms.

For Gaia DR3 photometry, restrict ordinary all-band conditions to `in [G, BP, RP]`.
Its declared domain also includes `Grvs`, which exists only for bright stars;
an absent Grvs magnitude remains unknown rather than disappearing from the domain.

AllWISE declares `[W1, W2, W3, W4]` on either candidate survey. Its profile-fit
magnitude is `photometry.{filter}.psf.mag`; native fluxes use `.flux.native` in DN.
Literal references such as `crossmatch@allwise:antares.photometry.W1.psf.mag`
retain the native band spelling. Explicit `in` restrictions select a subset of
bands; they are not a case-preservation workaround. A new DSL quantifier over an
explicitly empty producer domain fails validation with
`<producer> declares no photometric bands`. It never falls back to survey bands.
Previously saved empty-domain predicates retain unknown at replay.

2MASS PSC declares `[J, H, K]`; its primary magnitude is `.mag` with the
combined total `.mag.error`, and its standard-aperture measurement is separate.
The reviewed ANTARES payload is ZTF-only. A band-level `.upper_limit` describes
the band's primary measurement. AllWISE's `.aperture.upper_limit` independently
describes its standard aperture, using only aperture flag bit 32; one limit flag
must never stand in for the other.

```text
with crossmatch from gaia_dr3 via antares
filter for every {filter} in [G, BP, RP]: (
    crossmatch@gaia_dr3:antares.photometry.{filter}.mag exists
)
```

## Measurement and forced-photometry idioms

The complete programs below use existing syntax and mappings. Counts select
objects with established witnesses; every surviving object's supplied records and
points remain available. The numeric cuts are explicit query examples, not default
quality or classifier policies. Runtime results still depend on available evidence.

### Detections in one band

<!-- item7-example: detection-band -->
```text
object ZTF17aaabasp from ztf via alerce
with lightcurve via lasair
filter count(lightcurve@ztf:lasair.points
             where photometry.g.upper_limit = false) >= 5
```

The flag selects detections. `= true` selects supplied limits. Missing flags do
not satisfy either condition. A limiting depth attached to a detection does not
create another non-detection. Measurements and ordinary/forced point arrays are
separate collections; never add their counts as if they were distinct observations.

### At least two detections passing an image-shape cut

<!-- item7-example: vetted-measurements -->
```text
object ZTF17aaabasp from ztf via alerce
with measurement via fink
filter count(measurement@ztf:fink
             where photometry.g.upper_limit = false
               and image_metrics.elongation < 1.5) >= 2
```

This counts records carrying both the detection flag and that row's vetting field.
Measurement completeness stays open; two known qualifying records still establish
the lower bound. Image elongation is mapped for Fink/ZTF. Fink/LSST's
`solar_system.elongation` is a solar elongation angle, not image shape, and cannot
be substituted. Check each broker/survey's mapped quantity, scope and units.

### Last non-detection before first detection: expression limit

General correlated epoch selection still needs deferred named element bindings.
For the already specified consecutive-epoch question, opt in to the
[derived lightcurve method](#derived-lightcurve-products). A limit-preceded rate
records the preceding constraint and interval, subject to completeness; it does
not by itself identify the first-ever detection. Min/max still have no filtered
argument, and aggregate-to-aggregate comparisons remain outside the language.

The existing language can instead ask for two witnesses around a chosen literal
UTC MJD boundary. This does not establish that they are the last limit and first
detection in the broker's history:

<!-- item7-example: temporal-witnesses -->
```text
object ZTF17aaabasp from ztf via alerce
with lightcurve via lasair
filter (
    count(lightcurve@ztf:lasair.points
          where photometry.g.upper_limit = true and time.mjd < 60000) >= 1
    and count(lightcurve@ztf:lasair.points
              where photometry.g.upper_limit = false and time.mjd >= 60000) >= 1
)
```

### Forced flux and an explicit significance condition

Keep flux and uncertainty in the same band's forced epoch. On Lasair/ZTF their
native units are DN, with `calibration.<filter>.zero_point` supplied separately;
other providers' flux paths and units can differ. Negative flux is retained data,
and a null magnitude from it is not a non-detection flag. The following positive
one-sigma witness uses an existing field-to-field comparison, with positive error:

<!-- item7-example: forced-one-sigma -->
```text
object ZTF17aaabasp from ztf via alerce
with lightcurve.forced_photometry_points via lasair
filter count(lightcurve@ztf:lasair.forced_photometry_points
             where forced_photometry.r.flux.error > 0
               and forced_photometry.r.flux >= forced_photometry.r.flux.error) >= 1
```

This is the special case of flux/error at least one. General user-chosen
multipliers, such as a five-sigma ratio, require scalar arithmetic or an eligible
producer-supplied forced-flux S/N field. Arithmetic is not admitted by the current
grammar, and no current forced-point mapping supplies that S/N field. General ratio
cuts require a separate item 6 decision; this work derives no S/N or magnitude and
introduces no automatic significance threshold.

### ALeRCE/LSST measurement composition and LSST precovery

ALeRCE/LSST measurements can have a `forced_photometry.<filter>` branch without an
ordinary `photometry.<filter>` branch. These are forced-only epochs. A detection
can also carry its own-epoch forced values. Neither case merges measurements with
`lightcurve.forced_photometry_points`, and neither creates two observations merely
because two branches exist. `with measurement.forced_photometry` requests the
eligible calls; a predicate separately requires supplied values for selection.

The [audited Rubin schema snapshot](https://github.com/lsst/alert_packet/tree/eb8d19e65416c3fb378f00d350f388fe8cb2df42/python/lsst/alert/packet/schema)
(v8.0 through v11.2) has `prvDiaSources` and `prvDiaForcedSources`, with no separate
non-detection-limit records. For these LSST routes ordinary points are DIASource
detections; below-threshold evidence comes through forced photometry, without a
fabricated ordinary limit flag. Precovery history arrives in alert packets after
discovery, so the available pre-discovery evidence depends on retrieval time.
This is an availability limitation, not LSST collection-completeness evidence.

## Counting, projection and evidence

### Required components and references

```text
object ZTF18abbuksn from ztf via alerce
with lightcurve.forced_photometry_points
```

This requires the producing calls in the lightcurve recipe and keeps an object
whose calls succeed with empty arrays. It does not select objects with FP. To
select those that actually have it, use either:

```text
object ZTF18abbuksn from ztf via alerce
with lightcurve where forced_photometry_points exists
```

```text
object ZTF18abbuksn from ztf via alerce
with lightcurve
filter count(lightcurve@ztf:alerce.forced_photometry_points where time.mjd > 60000) >= 1
```

The reference strengthens the existing retrieval; it does not create another Get.
Without guaranteed preceding material, admission still needs a supported initial
evidence recipe under the scheduling rules below. Component promotion itself
does not add a Get or make an optional-only prior call a guarantee. A completed
continuation prefix is never strengthened retroactively. Request the component
explicitly in a new retrieval if the prefix did not guarantee it; identical earlier
required calls may be reused, while an earlier optional call is not a guarantee.

The same rule applies to other ontology components, including
`with measurement.forced_photometry` on ALeRCE/LSST. Every matching producer call in
that Get's own recipe becomes required. Another product's recipe cannot supply a
missing route. Unknown paths and no-route brokers are rejected. Plain requests
retain their recipe policy, including optional supplements and cardinality guards.

A successful required empty collection receipt can establish
`count(lightcurve.forced_photometry_points) = 0`. This is reconstructed from the
required calls, their explicit raw arrays and bound object identities. Missing,
null or malformed arrays and nonempty rows omitted during normalization do not
prove empty. No empty observation or product record is invented. This proof does
not close a nonempty history, a measurement record collection, or an unavailable
band. Band delivery is separately declared for the audited detection routes below.

Sibling arrays returned in separate records of the same qualified product do not
compete for the named array: Fink/LSST `points` and `forced_photometry_points` remain
separate. Multiple records carrying the requested array, multiple qualified
products, and malformed competing arrays retain `ambiguous_product` handling.

`count` counts named collection elements. Records, values and distinct observations
are not interchangeable. One record containing ordinary and forced values is not
automatically two observations; neither may its measurement and lightcurve
representations be silently added together. Distinct counting needs a reviewed,
trustworthy identity rule.

Keep `lightcurve.points` and `lightcurve.forced_photometry_points` distinct. Scalar
paths crossing arrays project the values used by min; they do not silently apply
a quality/censoring policy. “Valid” requires explicit criteria or a reviewed named
rule; no universal `measurement.valid = true` is defined.

Known complete empty can count as zero; unavailable material cannot. Missing fields
and upper-limit flags remain unknown. Empty min has no fabricated numeric value.
Five established qualifying witnesses can prove at least five without proving
exactly five when further membership is unknown. None of this bypasses required
retrieval failures or current execution-policy completeness failures.

## D3 decisions

These are the agreed evaluator/admission contract. Syntax/IR represents and
validates the constructs. The existing normalization predicate evaluator now
implements their local evaluation. Workflow admission proves the material and
placement rules below without changing these scientific decisions.

1. **Counts are ranges.** For `count(C where P)`, L is the number of true members;
   U is L plus unknown members only when C is known complete, otherwise infinity.
   Absent material gives [0, infinity). A comparison is true when it holds for
   every integer in the range, false when it holds for none, unknown otherwise.
   Equality is true only for an exact singleton. Completeness must come from
   existing, applicable execution/selection evidence, never mere response success.
   Incidentally present measurement records retain open completeness (item 7b).
2. **Quantifiers use Kleene logic.** `any` is OR; `every` is AND. A true witness
   proves `any` despite unknowns; a false witness disproves `every` despite
   unknowns. Otherwise an unknown member leaves the result unknown. NOT must
   preserve `not every B = any not B` and its dual exactly.
3. **Empty domains.** Static `in []` is invalid and a declared domain is nonempty.
   Both quantifiers over an empty data-derived domain, including `{output}`,
   produce unknown, also under NOT. Express emptiness with existence/counts.
4. **Extrema are ranges.** A known minimum is an upper bound; unknown members or
   open completeness open its lower bound to minus infinity. Max is symmetric.
   A complete empty collection has no extremum and comparisons are unknown.
   Thus one 18.5 witness proves `min < 19`; proving `min > 19` needs a complete
   collection with all values known and above 19. No silent censoring/quality
   policy applies; a limit point without `psf.mag` contributes unknown to that
   projection.
5. **Projection membership is branch-local.** A point belongs to a filter only
   when its `photometry.<filter>` branch exists. A g point is not an r point;
   a missing leaf within an existing branch is unknown. In an element condition,
   a reference to an absent parameterized branch is false, preventing another
   band's point from contributing to the count.
6. **Declared and delivered bands differ.** The default filter domain is the
   origin's declaration (`ztf: [g, r, i]`, `lsst: [u, g, r, i, z, y]`) on
   `<photometry>.<{filter}>` in `ontology.yaml`. `in [...]` restricts it. A complete
   route delivering a band with no members gives [0, 0]; an undelivered band gives
   [0, infinity). Delivery must be declared per lightcurve route in the existing
   `capabilities.yaml`; undeclared routes make all bands unavailable. Observed
   bands never redefine the origin's domain or prove completeness. ALeRCE/ZTF and
   ANTARES/ZTF declare g/r delivery; Lasair/ZTF declares g/r/i.
   The existing recipe loader retains these as immutable call metadata.
   Delivery alone never closes a count.
7. **Bind one product.** An aggregate/quantifier collection selector binds one
   qualified product and named array per candidate, without pooling or first-match
   selection. Candidate products are selected from mapping declarations, not response contents.
   A product whose mappings cannot produce that array does not compete, even across
   producer qualifiers. A declared producer still competes if its array is missing
   or empty in this response; missing data cannot resolve ambiguity.
   Statically visible ambiguity requires an existing qualifier, for example
   `lightcurve@ztf:fink.points`. Multiple runtime records carrying the requested
   array produce unknown and a visible `ambiguous_product` diagnostic, not an exception. Never combine
   measurement records with lightcurve points into one count.
8. **Data-derived domains use one assertion at a time.** `every {output}` and
   `every {positive}, {reference}` require qualification to one producer.
   Multiple matches give unknown with `ambiguous_product` outside an
   element-relative count. Unqualified `any {output}` and either qualification
   of paired `any` use the implicit any-record binding.
9. **Scalar compatibility.** Scalar predicates on multi-record nouns keep their
   existing implicit any-record meaning, including under NOT. Use counts or
   `every` for all/none. Scalar, existence, Boolean, taxon and broker-local voting
   semantics stay unchanged; version 5 changes the ordering of latest and initial confirmation.
10. **Language version.** No text marker is added. Newly constructed WorkflowIR
    defaults to integer `dsl_version: 34`; serialized IR missing the field loads
    as pre-collection version 1, including within a WorkflowRun. A runtime refuses
    a newer version. Scalar continuation preserves the existing version. Version
    2 remains sufficient for collection syntax; `get_measurement` and nonempty
    `required_components` require version 3; automatic initial evidence requires
    version 4. Every later stored-shape or meaning change gets a separate bump:
    native classifier interpretation C3 uses 6, producer voices C4 use 7, and
    broker/origin lists with default confirmation use 8. Version 9 adds optional
    discovery-evidence references to plans; version 10 adds optional walk receipts
    to StepRun. Neither change adds a refusal of compatible older runs.
    Version 5 ranks after initial confirmation. Loading versions through 4
    containing both confirm and latest fails with "this workflow's meaning changed
    in version 5; recompile from its DSL text". Other compatible older workflows
    keep their version and behavior; native-interpretation/digest guards are in the
    [classifier policy](classification_headline_policy.md#native-record-taxon-c3-dsl-version-6).
    Version 33 retires the old ANTARES photometry leaves. Recompile affected
    workflows from their DSL text using the
    [ANTARES feature names](provider_field_coverage.md#antares-locus-statistics-version-33-8-december-2026).
    Version metadata alone never asserts runnability.

## Representation and validation

The existing comparison keeps its `left`, `operator` and `right` fields. One side
may be an aggregate; the other must be a finite numeric literal. Aggregate-to-
aggregate/reference comparisons and aggregates inside existence tests are invalid.
A count condition uses explicit element-reference nodes, bound to its innermost
count. Absolute record references in that condition are rejected. Min/max require
a scalar-valued field below an array boundary; scalar fields may themselves have
uncertainty/metadata children in the ontology. Count requires an array or concrete
record collection.

Only `{filter}` and `{output}` are quantified. Parameters must occupy their ontology
scope, may not shadow an enclosing binding, and must be bound inside element paths.
Explicit restrictions are nonempty and duplicate-free and must belong to a declared
finite domain. Thus filter restrictions use the origin's declared filters; a named
`{output}` restriction currently fails validation because its domain is data-derived,
not a statically declared finite vocabulary. Unrestricted `{output}` remains valid;
`every` requires one producer-qualified classification selector.

All new expression/IR nodes are frozen and discriminated by `kind`. Canonical
workflow validation checks placement/scope even after JSON deserialization. Version
1 rejects all collection nodes, including those nested below Boolean/NOT predicates.
Collection references and relative leaves feed the existing material/headline
walkers. Native predicate realization leaves collection expressions residual.

## Evaluation boundary

The existing predicate owner exposes a three-valued internal result; its existing
Boolean callers still select only established `True`. Scalar assertion binding,
explicit absence and taxon comparisons retain their existing meaning. Collection
comparisons do not create provider parameters or retrievals.

The evaluator accepts transient explicit evidence keyed by
`(internal_record_id, exact_array_path)`, with completeness and delivered-band
values. A third key member, `detections`, restricts the evidence to count conditions
that entail `photometry.<filter>.upper_limit = false`; it never closes a mixed-array
total or an extremum. Required-component receipts separately prove explicitly empty
requested arrays, keyed by Portfolio identity and qualified array path. These
proofs are transient and add no Portfolio, StepRun or WorkflowIR fields. A fully
covered empty detection history can use a scoped Portfolio/qualified-array receipt
when normalization emits no point record; it proves zero only in delivered bands.
Missing/malformed arrays, normalization losses, summary counts and observed bands
do not establish completeness.

Competing array products or qualified classification versions yield unknown and
`ambiguous_product` messages in the existing StepRun `warnings`. Messages retain
candidate and selector identity even when selection removes that candidate, and
survive run serialization. Physical audit groups follow the material decision;
collection predicates are not re-evaluated against partial physical fragments.

## Scheduling and compatibility

Required initial predicate material precedes evaluation and global latest. A later
written retrieval cannot justify evaluation against missing material. Later
`filter` retains non-refilling semantics. Preserve continuation, serialization,
occurrence lineage and physical reuse.

Extend existing expression/IR, evaluation, planning and semantic metadata. New
functions/operators may be added, but existing canonical programs retain meaning.
Keep round-trip, unknown/evidence and compatibility examples suitable for NLP
training. Collection predicates always evaluate locally; never translate them to
provider parameters.

A later `filter` is admitted only when every candidate origin has guaranteed
preceding mapped material for the entire predicate. Required outputs are checked
per feasible route and authored projection; optional calls, endpoint-wide mappings
outside the route, future retrievals and another origin's fields are not proof.
Matching a bound `{filter}`/`{output}` path proves possible mapped material, not
that every branch or value is present. Missing values remain unknown at evaluation.
Classification method selection removes other methods from the material proof.

Initial measurement, product and classification conditions can schedule existing
Get recipes per origin/broker pair for missing mapped material, before a
whole-condition Filter, initial confirmation where admitted, and global `latest`.
A cone, supported temporal population or native narrowing must establish the
population; this never opens an unbounded collection/taxon archive scan.
Guaranteed discovery material avoids an additional retrieval. Fields already
mapped but insufficient to prove a collection claim keep their existing unknown
semantics; this slice does not infer history completeness or add repeated fetches.
Other placements without guaranteed material retain their route/material
diagnostic; a legacy item-4a diagnostic does not authorize an unsupported route.
A later filter after latest refines the selected population without refilling it.

```text
objects from ztf via alerce
inside (10, 20, 30arcsec)
where count(measurement@ztf:alerce where photometry.g.psf.mag < 19) >= 3
latest 1
```

Only automatically added Gets carry `evidence_for`, the index of their later
initial Filter. An explicit `with measurement` or component request that supplies
the needed evidence wins without a second Get, keeps strict failure behavior and
has no marker. One failed automatic required call excludes that candidate with a
bounded `evidence_unavailable:` warning naming the Filter, route, count and at
most ten IDs; failure across every requested candidate is fatal. Policy limits
remain fatal. Empty success is distinguished from failure by existing bound-request
receipts. Normalization replay derives the same exclusions without new result
fields; continuation preserves indices and the selected immutable prefix.

Classification-only initial evidence uses the same policy, including bounded
headline/taxon selection. Every required call of its classification recipe must
succeed for the candidate; failure is not evidence for fallback to another method.
Successful empty material stays unknown. Explicit classification remains strict,
and existing producer/channel and method-selection guards remain. For example:

```text
objects from ztf via alerce
inside (10, 20, 30arcsec)
where classification@lc_classifier:alerce.assessment.SNIa.probability >= 0.8
latest 1
```

Latest ranks after initial confirmation, independently of clause order. Saved
workflows through version 4 containing both confirm and latest are refused on
load and must be recompiled from their DSL text. Other older workflows retain
their existing execution and continuation behavior.
An explicit later filter does not refill the confirmed/ranked population.
Searches may schedule missing non-collection evidence per pair before attached
confirmation. The whole initial condition selects first;
each voter must then support the proposition from its own evidence. Confirmation
routes are validated, explicit retrievals and confirmation stay strict, and only
automatic initial evidence uses per-candidate outage exclusion. Already-admitted
search and lookup questions retain their existing behavior. For example:

```text
objects from ztf via alerce
inside (10, 20, 30arcsec)
where classification.best.taxon = "supernova"
confirm by 1 via fink
latest 1
```

The cone establishes the bounded population. Positive ALeRCE/ZTF headline-taxon
equality can also use its separately audited native class-label union; other
pairs retain their own search audits. Multi-broker/origin discovery forms explicit
pairs and requires every pair to plan. Lookup statements still name one survey.
See [item 4a closeout and examples](next_functional_work.md#4-semantic-discovery).

For admitted latest, every discovery stream must explicitly declare newest-first
order before the runtime can walk an ordered prefix. Temporal membership is
rechecked before evidence acquisition or a candidate filling a latest slot.
Initial collections retain the same local evaluator and completeness rules; an
ordered walk does not turn an open count into an exact count. Unclaimed/composite
routes evaluate the full population before ranking. The stored version-10 cutoff
prevents refill; early-stopped plans cannot settle exact absence. Discarded walk
calls remain raw audit receipts and are excluded from results, temporal evidence
and replay. An order violation falls back within the existing budgets and emits
`recency_order_violation:`. Older runs retain their completed views.

Collection propositions in `confirm` are rejected, including conditions attached
through `where` or a scoped material request. A bare confirm after an explicit
collection filter remains a separate existence question. Surface compilation and
canonical planning enforce the same boundaries.

Continuation uses its immutable canonical prefix, including inherited product
qualifiers; future products do not make an earlier filter ambiguous. Version-2
continuations admit collection filters when material is proven. A version-1
continuation refuses collection syntax explicitly and is not implicitly upgraded;
scalar continuation preserves its existing version. Existing StepRun warnings also
retain discovery-residual ambiguity before supplementary calls and finalization.
`ambiguous_product` is scientific abstention, not incomplete acquisition: immutable
continuation retains these diagnostics. Recorded `evidence_unavailable:` on
automatic initial Gets, `evidence_topup_budget:` on discovery-reference plans, and
receipt-backed `recency_order_violation:` warnings also survive continuation.
Other acquisition warnings still prevent continuation under the existing safety
rule.

## Acceptance examples

| Evidence | Expected condition result |
|---|---|
| Six declared bands have counts 5,5,5,5,5,4 | Every-band at-least-five is false with completeness; unknown with open completeness. |
| Only g/r happen to arrive | Do not silently narrow the default domain; distinguish known empty and unavailable bands. |
| Explicit [g,r], each with five qualifying points | Other bands are outside this restricted query. |
| Bright limiting magnitude on an upper-limit point | Does not satisfy a predicate explicitly excluding limits. |
| Missing upper-limit flag | Does not automatically satisfy `upper_limit = false`. |
| Duplicate representations of an observation | No implicit observation double-count. |
| Initial collection predicate plus latest | Admitted per pair when bounded/native discovery and required recipes prove the material. Evaluate the whole condition before ranking; walk only explicitly ordered streams. Unsupported placements still fail admission. |
| Equivalent later filter | Refine existing candidates without refill. |

Flag mappings follow explicit broker status; missing status stays unknown (item 7). Current grammar is
[`expression.lark`](../alertissimo/dsl/expression.lark); repetition/domain metadata
must be retained by the existing semantic-model owner.

## Detection completeness: first route

ALeRCE/ZTF `query_lightcurve`, Lasair/ZTF `lightcurves` and ANTARES/ZTF
`get_by_ztf_object_id` use their existing material detection proofs for the same
required, identity-bound history acquisitions. A temporal selection clause is not
required. Completeness is relative to the broker's holdings at retrieval time,
never to the survey. The ordinary `points` arrays continue to mix detections and
limits; only count conditions entailing `upper_limit = false` can close.

```text
object ZTF18abbuksn from ztf via alerce
with lightcurve
filter count(lightcurve@ztf:alerce.points
             where photometry.g.upper_limit = false
               and quality.real_bogus >= 0.8) = 2
```

The equality can be established when every relevant value is known. A missing
vetting value leaves that member unknown. Explicit negation and equivalent Boolean
forms retain Kleene semantics; an OR branch that admits limits prevents closure.

The runtime audit requires a successful required call, explicit history arrays,
one source-indexed normalized measurement per raw row, usable times and Boolean
status. The normalized detection points must match the measurement population's
times, bands and every shared mapped point field. Equal-time duplicates cannot
hide a lost row with different photometry or vetting. Mixed histories also account
for limit rows without extending the proof to their completeness. Contradictory
object IDs, missing/invalid status or time, unknown bands and dropped rows withhold
closure. Raw responses and normalized point records remain unchanged.

For batched Lasair responses every requested object must have exactly one declared
parent identity, with no unexpected parents and an explicit child array. Per-object
row indices retain their global positions in that physical response, including
when parent order differs from request order. Missing, duplicate or malformed
parents/children do not establish exact counts. Explicit empty children can prove
zero detections for delivered bands without creating an empty product record.

Receipt inspection reads mapping values or materialized public attributes only;
it does not invoke lazy relationship getters or make provider calls. Opaque or
unmaterialized history evidence leaves closure unknown. ANTARES native model
support therefore requires the actual Alerts array to be materialized, as in its
saved rich-Locus composite; a secondary client lightcurve is never substituted.

| Route | Delivery and accounting evidence |
|---|---|
| ALeRCE/ZTF `query_lightcurve.detections` | g/r; existing detection-only payload accounting and saved `query_lightcurve.json`. The combined point array also retains its non-detections. |
| Lasair/ZTF `lightcurve_candidates` | g/r/i; the [saved capture](../tests/fixtures/lasair/ztf/lightcurves_ZTF17aaabasp.json) has 1,404 mixed candidates with all three bands. All 10 point-field mappings share their measurement sources/transforms; parent IDs and raw-row indices are checked per batch. |
| ANTARES/ZTF `locus_alerts` | g/r; the [Alerts capture](../tests/fixtures/antares/ztf/alerts.json) has 70 detections and 246 limits. All 22 point-field mappings share measurement sources/transforms. Known `ant_survey` values and canonical g/R-to-g/r passband mappings delimit the detection population. |
| LSST routes | No matching material detection proof; completeness remains open. |

Mixed nonempty totals, limit-only counts, extrema and measurement-record counts
remain open. An observed band never supplies delivery metadata. ALeRCE and ANTARES
i-band counts remain unavailable for closed-bound claims; the origin's default
filter domain still includes i.

Do not split arrays, add result-model fields or broaden a temporal proof implicitly.
Delivery is validated for endpoint existence, the exact produced collection, and a
non-empty, duplicate-free subset of the origin's ontology filter domain. It never
establishes completeness by itself.

## Derived lightcurve products

Derivation is explicit and never retrieves source material:

```text
objects ZTF18abbuksn from ztf via alerce
with lightcurve via alerce
with lightcurve using photometry_v1
filter count(lightcurve@alertissimo:alerce.magnitude_rate_points
             where from_upper_limit = true) >= 1
```

`using` names an Alertissimo method, without an `alertissimo:` prefix. The only
registered lightcurve method is `photometry_v1`; unknown names are rejected with
the registered names. It requires an earlier `with lightcurve via <broker>` or
inherited continuation material, and cannot combine with `from`/`via`. It derives
one separate `lightcurve@alertissimo:<broker>` record per usable source lightcurve,
linked to that source by `--derived_from-->` with `method = photometry_v1`. Brokers
are never pooled, sources are untouched, and replay/continuation make no new calls.
Without `using`, no local lightcurve is derived: existing unqualified counts keep
their result. After derivation, both products can declare `points`, so an
unqualified `lightcurve.points` is ambiguous and requires a producer/broker qualifier.

The fixed method's conventions are:

- Consecutive reported epochs in the same filter produce a rate point at the later
  epoch. A measured rate is `(later magnitude - earlier magnitude) / elapsed days`;
  its uncertainty is the quadrature magnitude uncertainty divided by elapsed days.
  Duplicate epochs are barriers, not an arbitrary ordering; missing operands do
  not get skipped to manufacture a consecutive interval.
- A preceding upper limit yields `from_upper_limit = true` and `time.delta`, with
  `photometry.<band>.mag.rate` **unknown**. Subtracting a limiting magnitude yields
  a bound, not a measured rate. This method does not reproduce Fink's Monte Carlo
  estimates or invent a distribution behind a limit.
- Each g detection pairs with its nearest r detection within **0.3 days inclusive**,
  following [Fink's published colour implementation](https://github.com/astrolabsoftware/ztf.fink-portal.org/blob/master/apps/utils.py).
  The same r epoch may serve multiple g epochs; ties choose the earlier r epoch.
  Colour is g−r, with quadrature uncertainty when available. No limit becomes a
  measured colour.
- `time.delta` follows the ontology: secondary minus primary epoch in **days**.
  Rate points use the later epoch as primary, so their delta is negative. Colour
  points use g as primary, so their delta is r−g.
- Supplied flux and flux error are retained; signed SNR is finite flux divided by
  positive finite flux error. Missing inputs stay unknown: magnitude alone does
  not supply calibrated signed flux, and limits never become measured flux. Ordinary values use
  `points.photometry.<band>.psf.snr`. Forced values keep the ontology's forced noun:
  `forced_photometry_points.forced_photometry.<band>.psf.snr`.

Completeness follows the source's proven population and delivered bands. A
`from_upper_limit` assertion is unknown in aggregates without a full source-history
proof; a detection-only proof is insufficient. Thus the example can return unknown
on routes without proven mixed-history completeness. LSST forced epochs, including
low-SNR or negative flux, never acquire an ordinary upper-limit flag. The LSST
analogue of a preceding non-detection remains a separate undecided rule.

Fink's native fast-transient outputs are preserved as
`lightcurve@fast_transient_rate:fink.magnitude_rate_points`, independently of its
existing query-time `lightcurve@fink.magnitude_rate_points`. The native rate,
uncertainty and percentiles are unchanged; `d:from_upper` maps to the flag, and
positive elapsed `d:delta_time` changes sign to match the ontology's primary-epoch
convention. The source is [Fink's fast-transient module](https://github.com/astrolabsoftware/fink-science/blob/master/fink_science/ztf/fast_transient_rate/processor.py).
Neither native method is overwritten by local derivation.

Version 13 also changes array selection to use declarations across producers.
`lightcurve.points` and `lightcurve.forced_photometry_points` can now ignore Fink's
rate/colour/feature-only products; same-qualified sibling payloads are likewise
selected by their declared arrays rather than delivered contents. An unqualified
`lightcurve.magnitude_rate_points` remains ambiguous when both native methods can
produce it, including when one array is absent. Existing qualifiers disambiguate.
There is no new refusal of older saved workflows or runs.

## Deferred extension

The beta DSL excludes named element bindings, general arithmetic, nested
aggregates, temporal match, multi-messenger match and top-N selection by score.
`ranked by` is retained future intent and is rejected as outside the beta DSL.

A `count(... where ...)` condition cannot contain another `count`, `min` or `max`.
Nested aggregates are rejected with "nested aggregates are not part of the beta DSL".
This does not ban several aggregates combined with AND/OR, or nested quantifiers
with distinct ontology parameters. Existing field-versus-field comparisons remain
available; multiplication/division and general expression arithmetic do not.
Use supplied or explicitly derived SNR where available rather than inventing an
arithmetic expression. Stored expression representations remain loadable; beta
admission is not an IR-model serialization restriction.

`order by` only orders a result view. `latest N` still selects by recency; adding
score ordering does not turn it into a top-N-by-score selection.

Named binders such as `as p` are reserved for later reevaluation of self-joins and
correlated nested collections (item 10). They must not replace the simple forms
above. On-demand FP computation is separately deferred in item 11. Broker-held FP uses
the required-component rule above.

## Completed instruction accounting

| Requirement | Status / owner of remaining work |
|---|---|
| Ordered arrays/items, parameter scopes, declared filters | Done in the foundation and syntax/IR; metadata unchanged by admission. |
| D3.10 versioning and JSON representation | Done in foundation/syntax. Admission preserves version 2 and explicitly refuses collection additions to version-1 continuations; no schema fields added. |
| Count/min/max/quantifier syntax and canonical nodes | Done in #359; local filter admission accepted in #361. |
| Parenthesized multiline, comments, source coordinates | Done in syntax/IR; grammar unchanged here. |
| D3.3 static empty restrictions, domain members and shadowing | Static checks done in syntax/IR; empty runtime domains remain unknown, including under NOT, in evaluation. |
| D3.7–8 product/output qualification and runtime ambiguity | Evaluation accepted in #360. Admission scopes static products to the occurrence/prefix and retains runtime warnings through facade serialization and discovery residuals. |
| Reference/material/headline walkers; no native pushdown | Done in syntax/IR. Material selection now controls collection audit projection without fragment re-evaluation. |
| D3.1–2 count ranges, quantifiers, exact NOT duality | Done in #360, including synthetic complete-evidence tests. Unrestricted production histories remain open; the three audited ZTF routes supply detection-scoped evidence, and explicit required-component empty-array receipts can establish zero. |
| D3.4–5 extrema ranges and branch-local membership | Done in #360. Facade regressions exercise witnessed bounds, unavailable flags and short bands. |
| D3.6 actual route completeness and delivered bands | ALeRCE/ZTF, Lasair/ZTF and ANTARES/ZTF detection-scoped routes and audited band delivery are implemented under item 7. LSST and measurement completeness remain open. |
| D3.9 scalar/exists/Boolean/taxon compatibility | Done: existing semantics and taxon validator retained, with maintainer-run regression acceptance through #361. |
| Later filter, continuation, non-refill, facade acceptance | Done in #361 with controlled native payloads, selected downstream IDs, immutable continuation, failure propagation and non-refilling latest. |
| Initial where/latest and missing-material placements | Item 4a is complete for admitted per-pair populations: existing Gets precede the whole initial Filter, confirmation and latest. Explicit requirements stay strict; residual discovery predicates use only discovery material. Collection confirm remains rejected. |
| Collection confirm | Explicit rejection done in #361, including attached propositions; bare existence confirm after a filter remains independent. Collection voting is out of scope. |
| Measurement acquisition, named binders, FP policy | Measurement acquisition and broker-held FP component requests are implemented under item 7. Named binders remain item 10; on-demand FP services remain item 11. |
| Provider mappings and route metadata | Item 7 adds status mappings, measurement recipes, Lasair forced rows and audited delivery metadata; endpoints, transports and execution policy stay unchanged. |

With admitted material and open completeness, witnesses can prove
lower bounds (`count >= N`), a bright minimum (`min < x`) and `any`. Exact counts,
zero-count claims, `min > x`, and an `every` failure based only on a short band stay
unknown until applicable collection completeness exists. An explicit empty-array
receipt for a required component can prove its zero count; it does not prove band
delivery or close a nonempty history. The audited ZTF detection subsets are
the scoped exceptions described above. A contradictory known
witness can still disprove a comparison. Local evaluation does not bypass the
public DSL or canonical planner material/placement guards.


## Item 7 instruction accounting

| Requirement | Status and owner/evidence |
|---|---|
| Decision 1: flags on all eight pairs, unchanged native rows and unsplit points | Done; [status regressions](../tests/test_provider_observation_status.py). Fink bad-quality/missing tags stay unknown; LSST forced-only epochs acquire no ordinary flag. Missing flux is never a status rule. |
| Approved same-row `requires` guard and Lasair copied magnitudes | Done; options are documented once in [field coverage](provider_field_coverage.md#per-field-transform-options). [Schema tests](../tests/test_mapping_schema.py) reject unknown options and cross-payload guards; rich-limit fixtures produce no measured PSF magnitude. No other provider uses the guard in this item. |
| Decision 2 / additions 3a–b: measurement operation, eight recipes and source choice | Done; the [item 7 source table](next_functional_work.md#7-measurements-non-detections-and-lightcurve-boundaries) records each endpoint and evidence. [Facade regressions](../tests/test_dsl_measurement_retrieval.py) cover sparse lookups, named no-route errors, required failure, optional supplements and incidental material. |
| Decision 3 / addition 3c: ontology-valid components and own-recipe call promotion | Done; [component regressions](../tests/test_dsl_required_components.py) cover every producing call, projections, unknown paths, missing routes, empty/failure outcomes and unchanged plain plans. Calls are never imported from another operation's recipe. |
| Decision 4: reference-driven requirements and retrieval/selection separation | Done for matching unexecuted retrievals; component promotion adds no Get. Initial evidence acquisition is the separate, completed item-4a scheduling rule. Completed continuation prefixes stay immutable; explicitly request new material when a prior optional call was not guaranteed. |
| Decision 5: detection-scoped completeness and normalization accounting | Done for ALeRCE/ZTF, Lasair/ZTF and ANTARES/ZTF; [single-source](../tests/test_collection_detection_completeness.py) and [mixed/batched](../tests/test_collection_mixed_detection_completeness.py) regressions cover required success, identities, unknown/dropped rows, equal-time duplicates, raw/point correspondence and empty histories. Limits never broaden the proof to the whole array. |
| Addition 3d: validated immutable delivered-band metadata | Done in the existing loader/RecipeCall; g/r for ALeRCE/ANTARES, g/r/i for Lasair. The source captures and route audit are above. Delivery alone cannot prove completeness; default domains never shrink to observed bands. |
| Decision 6: existing forced data, ALeRCE/LSST mixed branch composition | Done; measurement behavior is retained and documented above. Forced values, errors and producer units stay attributable; negative flux does not create a limit or inferred magnitude. |
| Decision 6 / approved calibration reuse: Lasair's 688 forced epochs | Done for object/lightcurves captures; [forced-photometry regressions](../tests/test_lasair_ztf_forced_photometry.py) and [ontology unit check](../tests/test_semantic_paths.py). One calibration trait reference was reused; `ranr`/`decnr` remain defined nearest-reference-source debt. Original capture bytes and provenance are retained. |
| Decision 7: LSST limits/precovery availability | Documented above against the pinned Rubin schemas; retrieval time affects delivered precovery. No separate LSST limit population or new completeness claim is inferred. |
| Requested scientific idioms | Detection, image-vetting and a positive one-sigma witness are represented above with admitted syntax. Exact last-limit/first-detection ordering remains a reviewed item 6/10 extension; arbitrary flux/error significance multipliers remain a reviewed item 6 extension. No unsupported spelling is presented as runnable. |
| Version, round trips and compatibility | Measurement retrieval and nonempty component metadata require 3; current new workflows use 10. Existing versions retain their version/wire shape, with no implicit continuation upgrade; [version](../tests/test_workflow_language_version.py), measurement and component regressions cover refusal and round trips. Scalar predicates, taxon rules, non-refilling filters and evidence-preserving continuation remain the existing contracts. |
| Architecture, files and offline boundary | Existing IR, recipe, mapping and normalization owners were extended. No new module, registry, transport, endpoint or execution policy was introduced; new implementation files are test modules/captures only. Completeness evidence is transient, with no new Portfolio/StepRun/result fields. Regressions use offline captures or controlled payloads; fixture acceptance is not fresh live acceptance. |
| Explicitly deferred work | LSST lacks matching material detection proofs; measurement collections and nonempty mixed totals/extrema remain open. Opt-in `LightcurveStep` derivation is specified above; general element bindings remain item 10 and on-demand computation item 11. Provider mapping debt remains in existing ledgers. |
