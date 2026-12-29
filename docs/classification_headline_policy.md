# Classifier inventory, taxon and confirmation policy

Current contract after C1–C6 and item 4a, checked on 1 December 2026; stable work
items **1 and 2**. The dictionary is
`alertissimo/data_layer/semantic_model/classification_taxonomy.yaml`. All eight
provider inventories use `mapping_version: elasticc-v1` and policy IDs ending in
`-v2`. Native taxon took DSL version 6, explicit producer voices took version 7,
and the operational audit does not change workflow meaning. Item-4a chunk 3 now
admits reviewed headline-taxon discovery for ALeRCE/ZTF below. Item 4a also
implements source lists, exact absence/selective top-ups and declared newest-first
walks; the classification remodel foundations below use version 25. The [closeout](next_functional_work.md#4-semantic-discovery)
records the remaining route-specific limits.

## Classifier inventory

Each pair now loads `providers/<broker>/<survey>/classifiers.yaml`, schema version
2, through the existing loader. ALeRCE/ZTF uses YAML anchors for shared reviewed
rows; other files may retain the JSON-subset format. `classifiers`
contains named entries with a kind, description, selection rules, vocabulary and
sentinels. Its list order has no scientific meaning; `headline` alone declares
ordered precedence, and `[]` means no default headline. Conditional models, filter
tags, score-only and reported entries cannot be headlines.

| Kind | Meaning and default-headline eligibility |
|---|---|
| `model` | Model assessment; eligible only with reviewed candidate rows and an explicit headline entry |
| `contextual` | Object-context assessment; the same explicit eligibility rule applies |
| `broker_composite` | Broker-computed assessment; the same explicit eligibility rule applies |
| `conditional_model` | Presupposes a class or input scope; never a default headline |
| `filter_tag` | Filter membership or verdict; never a default headline |
| `score_only` | Supplied score without an established categorical label; never a default headline |
| `reported` | Externally reported transient classification (TNS), usually spectroscopic; never a default headline |

Conditional models may supply explicit native taxon/voices only under their own
reviewed label, version and input-scope requirements. A kind alone grants no vote.
The loader rejects duplicate producers, invalid row statuses, absent headline
entries, forbidden headline kinds and headlines without reviewed candidate rows.

Vocabulary belongs to each classifier. A row's `status` is `candidate` (reviewed
codes), `catalogue_association` (null codes), or `unreviewed` (null codes, always
abstains). These inventory statuses are distinct from stored outcome fields:
catalogue rows still give `best.status: recognized_no_proposition` and
`best.candidate_status: reported`; unreviewed labels give `best.status: unreviewed`.
Known unreviewed outputs do not trigger fallback, and unknown labels remain explicit
`unmapped_label` errors.

C2 extends this to every classifier/label source named by current mappings or
captured fixtures. Offline tests compare both directions (emitted source to
inventory, inventory to evidence), check each source's label domain, and detect
new dynamic producers and annotation topics. Version 26 separates Fink's model
producers and moves their old embedded paths to native contests/assessments;
the composite `classification@fink` best and headline precedence stay unchanged.
The [split crosswalk](provider_field_coverage.md#fink-classification-producer-split-version-26)
records the renamed paths, evidence and recompilation boundary.
Native-record taxon and explicit producer voices are described below. The weekly
audit and its human review procedure are implemented by C5 and documented here.

## Native-record taxon (C3, DSL version 6)

Each actual `classification@<producer>:<broker>` record receives its own stored
interpretation from that classifier's vocabulary. Producer names are semantic
slugs. Native interpretation references require both producer and broker; no survey
segment or alternative nested-classifier spelling is introduced. The reference form is:

```text
object ZTF20aaaaaaa from ztf via alerce
fetch classification where classification@lc_classifier_bhrf_forced_phot:alerce.best.taxon = "tde"
```

The `with classification` clause supplies material for its condition.
A later `filter` can use the same material. Native taxon and status fields
are derived locally.
No new acquisition route or native taxon discovery is admitted by C3.
Unqualified `classification.best.taxon` and `classification@headline:<broker>`
continue to select the headline alone. Inventory-only embedded outputs do not
acquire invented records or alternate reference syntax.

Selection is assertion-local: supplied `best.class` wins, otherwise an explicit
rank-1 assessment is used unless `allow_rank_one` is false. No rank means missing
selection, not a probability maximum. Conflicting selected labels in one record
remain a conflict. Separate ALeRCE version records are translated separately;
a selected summary or another version never supplies their labels. Exact version
rules and `input_survey_field` requirements also apply to native interpretation.

Reviewed candidate labels get `best.taxon`, scope, basis, candidate status and any
reviewed subtype. The record also stores outcome/error, native label/metric,
source method/version/output and policy attribution. Unreviewed, catalogue,
sentinel, score-only and unmapped outputs retain explicit abstention/error
statuses and no taxon. Missing taxon remains unknown under NOT. Conditional
classifiers stay conditional: Superphot+ can support its subtype query only when
its classifier input survey is explicitly established. Current ANTARES captures
lack that proof; synthetic tests cover it. Neither ANTARES pair has a headline.

For example, BHRF `TDE` gives `[2243]`; `Transient` gives `[2220, 2242]` in
`lc_classifier_top`, and `[2220, 2242, 2243]` in
`lc_classifier_bhrf_forced_phot_top`. Shared spellings do not erase those domains.

**Digest scope:** a headline `best.policy_digest` hashes only its ordered
`headline` list, those classifiers' full entries and the taxonomy nodes/ancestry
used by their codes. A native digest hashes only its own classifier entry and
its used taxonomy nodes/ancestry. Unrelated classifiers, unrelated taxonomy nodes,
aliases and inventory-level narrative/version labels do not affect these hashes.
Stored interpretations remain pinned; neither presentation nor deserialization
reloads policy. Adding derived fields creates a new immutable record ID and view,
remapping incident edges while retaining supplied fields and source provenance.
Saved pre-C3 headline views remain unchanged until new evidence is added.

**Version-6 refusals:** workflows saved through version 5 that reference native
derived fields (including relative collection conditions), producer-qualified
`best` containers, or classification interpretation digests must recompile from
DSL. Their field/hash meanings changed. The error is
`this workflow's meaning changed in version 6; recompile from its DSL text`.
Ordinary headline/scalar/collection and raw native class/probability workflows
still load and retain their version. The version-5 confirm/latest refusal remains.
An older continuation cannot implicitly acquire version-6 meaning. A version-5
runtime refuses a version-6 workflow. Producer voices are separately versioned
at 7, as described below.

### Reported TNS classifications (phase 2, item 9)

All four Fink/Lasair survey pairs inventory `tns` as `kind: reported`. The
existing native-record interpretation and explicit voice mechanism apply:

```text
object ZTF20acpwljl from ztf via fink
fetch classification via alerce
fetch classification via lasair
confirm by 2 via alerce, tns:lasair where classification.best.taxon = "supernova"
```

A qualified condition such as `classification@tns:fink.best.taxon = "snia"`
queries the reported type. It is evaluated locally over retrieved material;
it does not introduce unbounded native taxon discovery. The candidate's survey
still selects the inventory. TNS never enters a headline or a default broker
voice, even when no other classification is available. Fink/ZTF `(TNS) ...`
labels in `v:classification` remain catalogue associations with null codes:
`confirm by 2 via fink, tns:lasair` cannot count the same report twice through
the default Fink voice. Explicit `tns:fink` and `tns:lasair` are separate authored
voices; no independent scientific origin is inferred from the transport broker.

Native TNS records retain their own `best.class`. The headline exclusion does
not remove native reported labels. Fink's physical class-index binding now names
`classification@fink:fink.best.class`: the loader checks that the producer,
channel and leaf are actually mapped by that endpoint. Both `@fink` and
`@fink:fink` predicates use that binding directly; `@tns:fink` never uses it.
An unqualified `classification.best.class = <literal>` may use the qualified
binding only if no other producer of that path anywhere in the pair can emit
the literal according to `classifiers.yaml`. All vocabulary rows and sentinels
count, including catalogue associations and unreviewed labels; headline
eligibility is irrelevant to raw labels. Unknown producers or missing/empty
vocabularies cannot prove exclusivity. This proof is independent of returned
data and checks other endpoints too. Fink's composite candidate labels qualify;
`SN Ia`, also a TNS type, does not. Overlapping literals stay local when bounded
material is available, or defer when the required discovery filter cannot be
bound. Unqualified inequalities cannot borrow a producer-specific binding across
multiple producers on the strength of literal exclusivity.

The added native mappings supplement existing crossmatch assertions:

| Pair | Reported label and existing retrieval route |
|---|---|
| Fink/ZTF | `d:tns`, `objects` (also mapped on `sso`, `latests`, `anomaly`) |
| Fink/LSST | `f:xm_tns_type`, `sources` (also `conesearch`); the classification recipe already composes `objects` and `sources` |
| Lasair/ZTF | `TNS.type`, context-bearing `objects` (also `object`) |
| Lasair/LSST | `lasairData.TNS.type`, context-bearing `object` |

The 43 published TNS spellings are inventoried in each pair, with 33 reviewed
translations. Generic `SN` retains the established union `[2220, 2242, 2246]`;
`SN Ia` is `[2222]`, `TDE` `[2243]`, and `Kilonova` `[2232]`. Ten labels
remain explicitly unreviewed rather than receiving a guessed dictionary meaning:
Afterglow, FRB, Galaxy, ILRT, Impostor-SN, LBV, Light-Echo, LRN, Other and SN Ib-Ca-rich.
Missing types, sentinels, unreviewed labels and unseen labels never supply a
positive or negative taxon vote. No model probability, assessment basis or synthetic source version is added.

TNS vocabulary review (2 December 2026): `SN IIb` → `[2224]`, subtype `IIb` (ALeRCE SNIIb, batch 1 spectroscopic definition); `CV` → `[2234, 2231]` (Sherlock CV / ALeRCE CV/Nova); `Nova` → `[2231]` (classical novae); `Varstar` → `[2320, 2233, 2234, 2331]` (Sherlock / ALeRCE VS); `M dwarf` → `[2233]` (M-dwarf flare); `SN I` → `[2222, 2223]` (Ia or Ib/c).

This is an inventory/mapping update under the existing native interpretation
contract: no IR shape or operation changes. Previously stored interpretations
remain pinned, including earlier unreviewed TNS receipts; replay and continuation
do not reinterpret them using a newly reviewed policy. New material uses its own
stored interpretation/digest. The weekly audit reports new TNS type labels and
proposes only unreviewed rows; `reported` is never a headline suggestion.

Offline regressions substitute controlled types into existing frozen response
shapes. Current LSST captures contain no classified TNS example, so these tests
prove contracts rather than nonempty live acceptance. Lasair's upstream
[`crossmatch_tns` schema](https://github.com/lsst-uk/lasair-lsst/blob/e2bdd3f039dafe726b265c731be3e2a6ffbb0549/common/schema/11_2/crossmatch_tns.py)
defines `type` as the transient type. The official [object API contract](https://lasair-lsst.readthedocs.io/en/develop/core_functions/client.html#object)
places TNS in `lasairData`. Fink's [ZTF](https://github.com/astrolabsoftware/fink-science/blob/master/fink_science/ztf/xmatch/processor.py)
and [Rubin](https://github.com/astrolabsoftware/fink-science/blob/master/fink_science/rubin/xmatch/processor.py)
implementations return the TNS type, with missing/unmatched results unavailable.

### C2 inventory and evidence limits

Counts below are scoped to current mappings/captures, not a claim about every
classifier a broker may ever run. C/K/U means candidate/catalogue/unreviewed rows.

| Pair | Entries and kinds | C / K / U |
|---|---|---|
| ALeRCE/ZTF | 8 models and 6 conditional branch models | 133 / 0 / 0 |
| ALeRCE/LSST | 2 stamp models | 10 / 0 / 0 |
| Fink/ZTF | Composite, 13 score-only sources, a transient filter flag and reported TNS | 43 / 711 / 10 |
| Fink/LSST | Composite, CATS model, crossmatch context, 3 score-only sources and reported TNS | 43 / 0 / 10 |
| Lasair/ZTF | Sherlock and reported TNS | 39 / 0 / 10 |
| Lasair/LSST | Sherlock, reported TNS and r0b score | 39 / 0 / 10 |
| ANTARES/ZTF | Conditional model, unverified DeSoto interface, 3 filter-tag sources and a score | 5 / 0 / 3 |
| ANTARES/LSST | Superphot+, unverified DeSoto interface and tags | 5 / 0 / 6 |

### Classifier meaning review, batch 1 (before C3)

`producer` and `headline` now contain semantic slugs from the record builder's
`_semantic_identifier`: lowercase, collapse each run of non-ASCII-alphanumeric
characters to `_`, trim, and use `unknown` only for an empty result. Raw native
names remain in descriptions; native request parameters are unchanged. The audit
normalizes listing names with this same function before comparing them.

From version 22, output identifiers preserve case while keeping the same
punctuation-to-underscore sanitization. ALeRCE `SNIa` is therefore
`classification@lc_classifier:alerce.assessment.SNIa.probability`; a native
`SN Ia` output becomes `SN_Ia`. Producer/channel slugs and Fink's already-lowercase
output names are unchanged. New DSL text must use the exact output spelling;
where the producer's vocabulary gives one unambiguous case-only alternative,
validation warns "did you mean …?" without aliasing the name. Historical literal
output references require recompilation; completed receipts retain their original
paths and values.

ALeRCE uses shared reviewed label meanings across its classifiers. YAML anchors
share identical rows, while each classifier retains its own vocabulary. The six
Periodic/Stochastic/Transient child classifiers are `conditional_model`, with
their branch presupposition stated explicitly. Both `_top` classifiers stay
`model`. None is added to the headline list.

| Newly reviewed label | Codes | Subtype |
|---|---|---|
| TDE | 2243 | |
| Microlensing | 2235 | |
| SNIIn | 2224 | IIn |
| SNIIb | 2224 | IIb |
| SESN | 2223, 2224 | SESN |
| EA | 2325 | EA |
| EB/EW | 2325 | EB/EW |
| RRLab | 2323 | RRab |
| RRLc | 2323 | RRc |
| RSCVn | 2321 | RS CVn |
| satellite | 9300 | |
| Periodic | 2320 | |
| Transient | LC top: 2220, 2242; BHRF top: 2220, 2242, 2243 | |
| Stochastic | LC top: 2330, 2234, 2231; BHRF top: 2330, 2234, 2231, 2235 | |

A parent label maps to the union of its own model's child meanings, compacted by
explicit taxonomy ancestry. Codes describe the object, not the placement in
ALeRCE's tree: microlensing is under ALeRCE Stochastic but ELAsTiCC Fast. SN IIb
uses the spectroscopic type-II meaning; SESN retains both stripped-envelope
readings. Code 2321's used-for description includes Periodic-Other and RS CVn
without introducing a second `/Other` meaning. All previously reviewed common
labels retain their codes. The non-headline Rubin stamp classifier (native 201)
uses the five reviewed stamp meanings without changing the pinned headline.

Fink/LSST CATS uses the already-agreed 11/12/13/21/22 code meanings. The pinned
[CATS utilities](https://github.com/astrolabsoftware/fink-science/blob/cfb7ced/fink_science/rubin/cats/utilities.py)
define the model category names (internal indices 0-4) and missing-output sentinel;
those internal indices are not substituted for the broker's emitted codes.
CATS `-1`, crossmatch `Fail`, and ANTARES/ZTF anomaly-mask `Fail` are sentinels.
`anomaly_type` is a filter verdict. Its captured `Inlier` and `Outlier` rows remain unreviewed.

Intentionally unreviewed: ANTARES tags and anomaly-type verdicts, Lasair TNS `SN`,
and the empty DeSoto interfaces. The captured `lantern_xgboost_t2.0.7_c0.95` value
is a tag only. The public [ANTARES filter index](https://nsf-noirlab.gitlab.io/csdc/antares/devkit/reference/filters/)
inspected for this review has no matching entry; no model, confidence threshold,
or astronomical type is inferred from the spelling.

The saved BHRF `2.1.0` probability payload contains SESN, but neither SNIbc nor
SNIIb. C5's [recorded ALeRCE/ZTF listing](../tests/fixtures/classifiers/alerce_ztf_listing.json),
captured on 1 December 2026, supplies the advertised classifier versions and label
sets used as an audit baseline. It does not establish a historical replacement,
the label of every object, or live service completeness. Captured labels remain
accounted for by per-classifier rows or sentinels.

**Coverage boundary:** actual classification record qualifiers are checked against
inventory slugs, and every inventory entry has mapped or captured source evidence.
These are not equal materialized-record sets: e.g. Fink/ZTF has 15 inventory
sources but only `fink` and `sextractor` record owners; Lasair/LSST annotations
and ANTARES tags are likewise not separate records. Strict reverse materialization
would require mapping/runtime work, outside this content-only batch. The source
coverage assertion is retained; no records are fabricated to obtain equality.

The frozen pre-review headline-policy fixture and captured material protect the
reviewed scientific headline outcomes. Native interpretation and digest scoping
are the version-6 contract above; producer voices use the version-7 contract below.

**Superphot+ input survey:** the ANTARES/ZTF audit probe for the confirmed SN
2023swf (`ZTF23aberpzw`) delivers a Superphot+ `SN II` assessment. Delivery
survey, locus membership and classifier version cannot establish the model's
input survey. The `input_survey_field: provenance.input_survey` requirement
applies to native interpretations and explicit voices. Missing proof gives
`input_scope_unresolved`. [Superphot+ probe evidence](../tests/fixtures/antares/ztf/classifier_audit_superphot_plus.json)

**DeSoto:** the repository maps `properties.desoto_transient_type` and
`properties.desoto_transient_prob`, but captures contain neither. Inspection of
the public ANTARES filter documentation and exact-name source searches did not
establish a separate upstream model definition. Its `model` inventory kind records
the existing model-shaped mapping interface only; algorithm, training domain,
labels, independence and any relationship to Superphot+ are unverified. No label,
code, version rule or headline eligibility is invented. This remains evidence debt.

**Lasair LSST annotations:** the captured `r0b_lvra` topic supplies a numeric string in the field
named `classification`. The [author's documentation](https://lasairvras.github.io/lvra-doc/r0b.html)
identifies a source-level real-or-bogus score, with restricted applicability.
The separate `LVRA` topic (inventory slug `lvra`) reports the champion's
`extragal` score in `classification`. Its annotation metadata distinguishes
the champion, challenger and retired model outputs. Both topics are score-only.
The audit probe `170028512510476404` shows both annotations on the same object.
[Public Lasair annotation evidence](../tests/fixtures/lasair/lsst/classifier_audit_425.json)

**ANTARES anomaly outputs:** the [published isolation-forest filter](https://nsf-noirlab.gitlab.io/csdc/antares/devkit/reference/filters/if_anomaly_detection/)
describes anomalousness and mask decisions. The existing probe `ZTF20aafqubg`
emits `anomaly_type: Inlier`, and the audit probe `ZTF25aadnurc` emits
`anomaly_type: Outlier` and `anomaly_mask: Pass`. The verdicts and the captured
tags carry no class codes. The native score is score-only, and `Fail` is a mask sentinel.
[ANTARES probe evidence](../tests/fixtures/antares/ztf/classifier_audit_425.json)

## Dictionary and scope

The original ELAsTiCC nodes through 2332 retain their numbering and parent links from Alex Malz and Rob Knop,
[LSSTDESC/elasticc commit 818ae71](https://github.com/LSSTDESC/elasticc/blob/818ae71e78d20b6f41810d7d6d9108ba4c17bcb1/taxonomy/taxonomy.ipynb).
Ancestry follows explicit `parent` links, including Meta codes 0, 100, 200 and 300.
It never follows digit arithmetic. Local Static children **1200 Star** (non-variable
stellar source) and **1300 Galaxy** are Alertissimo extensions, not ELAsTiCC codes.
The six nodes 9000, 9100, 9200, 9210, 9220 and
9300 are reviewed Alertissimo-local extensions for moving, Solar System and
artificial sources; they are not ELAsTiCC classes. No comet node is introduced.

**Code 0's ordinary taxon-set meaning (version 25):** wherever it occurs in a set,
resolve it to the union of every taxonomy root and all descendants, including
future roots. This includes Meta and its children, Static, Variable and Moving.
The dictionary itself documents this rule; it is not restricted to contests.
No node is renumbered or reparented. Older workflows using code 0 require
“recompile from its DSL text”; unaffected workflows and completed receipts stay
unchanged. `star`/`1200` and `galaxy`/`1300` are ordinary aliases for the new nodes.

### Remodel vocabulary foundations

Ordinary label rows retain `codes`. A contest row instead has a `positive.reference`
label plus `positive` and `within` code sets. Resolve the reference as within minus
positive, never a copied reference code list. The probability is P(positive | within);
a native score is not recalibrated. A documented versus-everything question uses
`within: [0]` through ordinary taxonomy resolution. Known sides of unresolved
domains may be recorded, but the row stays `unreviewed` with the unresolved side
null. A reviewed row needs both nonempty valid sets, positive contained in within,
and a nonempty reference. Contest labels are questions, not native categorical
labels; they cannot supply categorical discovery pushdown, headlines or voices.

DSL v28 exposes the reviewed positive target of a delivered contest at
`contest.<positive>.taxon`. A known positive can be exposed while its `within`
domain is unresolved. The `within` set lives in the vocabulary, and the third
component of a path such as `contest.SNIa.within` occupies the reference slot.
Conflicting positive sets for the same target on one record leave its taxon unknown.

The foundation records the reviewed SNN and star/galaxy domains under the existing
inventory owners. It keeps RF checkpoint breadth, KN's exact background, Rubin
SNN/EarlySNIa and LVRA physical taxonomy unresolved as approved. Splitting model
producers and moving their mappings is the next PR, with its own compatibility
boundary; this step does not create those records or alter current headlines.

The cached dictionary validates unique integer codes, existing parents, acyclicity,
unique trimmed/case-folded aliases and valid referenced codes. Every `/Other`
node has a meaning or `used_for: unused`. Only these meanings may be used by
provider mappings: 2321 other periodic variable stars (including Periodic-Other
and RS CVn), 2331 young stellar objects,
2231 classical novae. `/Other` codes behave as ordinary leaves in comparison.
A policy referencing an unused `/Other` node is a maintainer error.

Every node has decimal-code and lower-snake-case name aliases. Matching uses exact
case-folded, trimmed text; no fuzzy or regex resolution. Unknown aliases report
up to five `difflib` suggestions without accepting a guessed meaning. The dictionary
also contains readable aliases such as `snia`, `kilonova`, `microlensing`, `lpv`,
`yso`, `classical_nova`, `solar_system`, `satellite` and `moving`.

| Union alias | Codes | Reason |
|---|---|---|
| `supernova` | 2220, 2242, 2246 | ELAsTiCC places SLSN and PISN under Long |
| `cataclysmic_variable` | 2231, 2234 | Classical novae plus dwarf novae |
| `variable_star` | 2233, 2234, 2320, 2331 | Reviewed provisional grouping; membership remains an open decision |

There is no `nova` alias. Aliases are unique; a union is one unambiguous alias
whose meaning is a code set, not several competing alias definitions.

## Selection and attribution

| Pair | Selected source | Compatibility / fallback |
|---|---|---|
| ALeRCE/ZTF | `lc_classifier`, then `stamp_classifier` | `label_contract`; fallback only when LC has no selected/rank-1 output |
| ALeRCE/LSST | `stamp_classifier_rubin_beta_20260421` | Exact version `2.0.2` or integer `202`; no conversion between spellings |
| Fink/ZTF | Native `v:classification` | Label contract; latest exactly row-linked observation; missing order or contradictory latest ties abstain |
| Fink/LSST | Native `f:main_label_classifier` | Numeric label contract; source CATS and crossmatch assessments remain alternatives |
| Lasair/ZTF and LSST | Sherlock | Contextual label contract; no reliability threshold |
| ANTARES/ZTF | No default | `headline: []`; conditional Superphot+ is retained outside the headline |
| ANTARES/LSST | No default | `headline_unresolved` |

ALeRCE defaults are Alertissimo choices, not upstream endorsements.
Within a selected method, native selected summaries precede rank-1 probability
outputs. A boolean is not a numeric rank. Scores, probability magnitudes, version
ordering and retrieval times never choose a winner. Exact-version signatures
still include label and version; unsupported versions abstain.

For `label_contract`, the conflict signature is now the label alone. Identical
labels from different versions agree; different labels remain `conflict`.
One reported version remains scalar, including null. Several distinct versions
are retained as a sorted tuple of `_key` string forms (a missing version in a
mixed set is represented as `"null"`). Selected record IDs retain every witness;
differing metrics do not collapse into one metric. This fixes agreeing ALeRCE
LC versions without choosing the newest model.

Fresh ALeRCE/ZTF retrieval still obtains probability rows plus selected LC and
stamp summaries for the exact candidate ID. Both summary calls are required;
transport failure is not missing evidence. Explicit classifier selection, proven
discovery reuse, all other retrieval recipes and provider completeness guards
are unchanged. No extra calls are introduced by taxonomy comparison.

## Provider mappings and reviewed notes

The eight inventory files own each classifier's reviewed native-label rows.
Candidate rows require nonempty dictionary code lists; catalogue-association and
unreviewed rows require null codes. Reviewed codes, scope and subtype remain intact.
ALeRCE/ZTF separates the 15 LC labels from the five stamp labels; AGN appears in
both with the same reviewed meaning. C2's additional sources are listed above.

- **ALeRCE/ZTF:** SNIa 2222; SNIbc 2223; SNII 2224; SLSN 2242; SN uses the
  supernova union. QSO/AGN/Blazar map to 2332; CV/Nova to 2234+2231; YSO 2331;
  LPV 2326; E 2325; DSCT 2324; RRL 2323; CEP 2322; Periodic-Other 2321;
  VS uses variable_star; asteroid 9220; bogus 1000. These 19 distinct labels are
  the default LC/stamp domain, not the domain of every ALeRCE classifier. The
  additional models use their own batch-1 reviewed vocabularies and conditional
  branch rules above.
- **ALeRCE/LSST:** AGN 2332, SN supernova union, VS variable_star union,
  asteroid 9220, bogus 1000. All five labels occur in declared-method fixtures.
- **Fink/LSST:** 11→2220, 12→2230, 13→2240, 21→2320, 22→2332; −1 stays a
  sentinel. The last mapping follows Fink's `CATS_CLASS_DICT` label
  `non-Periodic (AGN)` at [fink-science cfb7ced](https://github.com/astrolabsoftware/fink-science/blob/cfb7ced/fink_science/rubin/cats/utilities.py).
- **Fink/ZTF:** SN candidate uses the supernova union; Early SN Ia candidate
  2222, SLSN candidate 2242, Kilonova candidate 2232, Microlensing candidate
  2235, Solar System candidate/MPC 9200, CTA Blazar high/low state 2332.
  Tracklet maps only to Moving 9000: satellite-glint versus fast-moving-object
  semantics are unverified, so narrower queries remain unresolved. Every SIMBAD
  and TNS prefixed row is retained and gains a bare catalogue row. The five shared
  labels **AGN, Galaxy, Nova, QSO, SN** each have one merged bare row. There are
  no collisions with Fink-own labels or sentinels. The 368 original rows plus
  353 unique bare rows give 721 vocabulary rows; Unknown/Ambiguous remain sentinels.
  Catalogue labels carry `recognized_no_proposition` and never vote.
- **Lasair/ZTF and LSST:** SN uses the supernova union; AGN 2332; VS the
  variable_star union; CV 2234+2231; BS 1000+2320+2233; NT 2332+2243+2220.
  BS (near a bright star: likely artefact or stellar) and NT (nuclear position)
  are contextual unions, not classes. Sherlock reliability remains a native
  score (1 synonym, 2 association, 3 annotation), not a probability. LVRA is not
  selected as a categorical label.
- **ANTARES/ZTF:** SN Ia 2222; SN II/SN IIn 2224; SN Ibc 2223; SLSN-I 2242.
  Existing subtypes remain under `kind: conditional_model`. Superphot+ presupposes
  a supernova and is never a default headline. Both ANTARES headline lists are
  empty, returning `headline_unresolved`. C2 found no input-survey proof in the
  captured payloads; explicit producer queries/voices retain that
  input-scope requirement. DeSoto and other methods remain alternatives.
- **ANTARES/LSST:** empty headline list; C2 inventories its mapped Superphot+/DeSoto
  interfaces and observed tags without inventing classifier input survey.

## Stored fields and comparison

Each broker retains its separate `classification@headline:<broker>` record.
Native `best.class` and other native fields are unchanged. `best.native_class`
retains the selected native label. `best.taxon` replaces the old coarse/context
fields: it is a sorted tuple of integer codes, set only for candidate scope with
status `available`. Catalogue context never gets a candidate code set.

Scope, basis, candidate status, subtype, method/version/output, metrics, policy
ID/version/digest and input/considered/eligible/selected record IDs are retained.
Unavailable outcomes remain explicit: missing, sentinel, conflict,
unsupported_version, input_scope_unresolved, identity_unresolved,
observation_order_unresolved, headline_unresolved, recognized_no_proposition and
error/unmapped_label. Candidate assessments never become physical confirmation.

For record set R and query set Q, `classification.best.taxon = <literal>` gives:

1. **True:** every r is a descendant-or-self of some q.
2. **False:** no r/q pair overlaps by ancestry in either direction.
3. **Unknown:** all remaining cases, including a broader record against a narrower query.

`!=` inverts True/False and preserves unknown. NOT preserves unknown. Only True
selects or votes; Confirm retains broker-local evidence and counts each explicit
voice at most once. A bare broker is its headline voice for unqualified taxon;
explicit same-broker classifiers can be distinct voices, as described below. Any other taxon comparison operator is a validation error.
SNIa supports snia and supernova but opposes snii. CATS 11 supports supernova but
is unknown against snia. Sherlock SN supports supernova; NT is unknown against
tde and opposes solar_system.

Unmapped native labels remain visible errors in the stored record/UI, contribute
unknown in predicates and no vote in Confirm, and no longer raise at evaluation.
Malformed policy/dictionary data still raise `HeadlinePolicyError` as maintainer
errors. Fixture drift regressions check declared-method labels instead of making
data drift crash a runtime filter.

## Approved amendment to Part E, step 3

The maintainer approved extending the existing `PredicateLiteral.value` with
`tuple[StrictInt, ...]`. The tuple must be nonempty, sorted and duplicate-free;
booleans and numeric strings are rejected as tuple elements. Equal code sets
therefore have equal immutable representations and hashes. The existing
`ComparisonPredicate` validator permits tuples only opposite a `classification`
reference at `best.taxon`, under `=` or `!=`; all other placements are rejected.

The existing DSL predicate-lowering function resolves aliases and integer/string
codes before constructing the comparison. The surface script retains the alias
exactly as typed, including case and spaces within the quoted literal. Existing
surface-based UI and diagnostics keep the user's words; no reverse alias is
invented from the code tuple. Unknown-alias errors quote the original literal.
The lowered IR holds only codes. Serialized JSON lists validate back into equal,
frozen tuples, so continuation does not reinterpret saved aliases if alias
membership later changes. ELAsTiCC ancestry remains immutable by contract.

Provider predicate realization explicitly refuses tuple literals in either
operand position, regardless of future provider bindings. No tuple reaches a
physical provider parameter. Regression cases cover this guard, strictness,
placement, JSON round trips, saved workflows and unchanged surface text.
No further schema, grammar, endpoint, capability or recipe extension is needed.

## Materialization, presentation and examples

The native-evidence fingerprint and immutable materialization rules are unchanged.
Unchanged evidence reuses stored interpretations; new evidence creates a new view.
Earlier results and native alternatives remain intact. Loading or displaying a
serialized Portfolio never derives new scientific fields or reruns provider policy.
The presentation reads stored codes and looks up dictionary names solely for
formatting, e.g. `2222 Ia` and `9220 Asteroid (Alertissimo ext.)`.

```text
objects ZTF20aaaaaaa from ztf via alerce
fetch classification via alerce
fetch classification via fink
fetch classification via lasair
confirm by 2 via alerce, fink, lasair where classification.best.taxon = "supernova"
```

```text
objects from ztf via alerce
inside (10, 20, 5arcsec)
fetch classification where classification.best.taxon = "snia"
latest 1
```

```text
filter classification.best.taxon != 2222
```

The final `filter` example is a continuation fragment and requires preceding
classification material. A broader SN result remains unknown in that example.
The object IDs above are illustrative; parse/plan admission is not live acceptance.
Normalized discovery
still acquires the required material before filtering and before global latest;
a normalized condition alone never authorizes an unbounded archive scan.
Headline metrics use `best.native_probability`/`best.native_score` on the same
assertion. Heterogeneous metrics are never compared to select a headline.

## Audited headline-taxon discovery (4a chunk 3)

A positive headline equality can supply native narrowing for an ALeRCE/ZTF
search:

```text
objects from ztf via alerce
fetch classification where classification.best.taxon = "supernova"
```

For each classifier in that pair's ordered `headline` list, the existing policy
interpreter takes only reviewed `candidate` rows whose entire code sets fall
inside the query's code set. It produces an explicitly qualified native class
union using existing Boolean IR nodes; the planner expands that union into
requests through the existing `exact: false` class/producer bindings. No code
tuple is sent upstream and no `values_by_producer` structure is added. With the
current inventory this query searches LC SNIa/SNIbc/SNII/SLSN and stamp SN, one
request per classifier/label combination. Inventory-only BHRF or unreviewed rows
are never silently added to headline discovery.

The existing candidate view merges duplicate results by **survey and object ID**,
retaining separate native assertions and execution provenance. The shared
classification Get recipe then supplies authoritative selected summaries and
probability alternatives, and an ordinary Filter evaluates the **whole original
condition** against recomputed headlines. A stamp-only SN is retained when LC
has no selected/rank-1 output. An LC=AGN/stamp=SN object is discovered by the stamp
stream and rejected locally. Neither an unsupported label stream nor a page-cap
failure can be dropped to manufacture successful partial results.

`latest` ranks across all label streams. Put it after verification and any
confirmation that must run before ranking. When every discovery stream explicitly declares newest-first order, the
version-10 walk merges the label streams and examines candidates until N pass.
Unclaimed/composite routes evaluate the complete population before ranking.
Broad searches still reach page/evidence caps when no walk applies or insufficient
candidates pass; use a cone or a supported window such as `within 7d`. Hitting a
cap fails with a request to narrow the search, never truncated success. ALeRCE
buffers complete equal-MJD groups before sorting object IDs, so ties also need
budget. Order violations retain discarded audit receipts, use bounded fallback
and report `recency_order_violation:`. Early-stopped streams cannot settle absence;
only exact, exhausted searches with the declared time proof may do so. Other
misses require top-up evidence or remain unknown with a bounded budget warning. ID lookups are already bounded and name one survey; they do not
take cone or temporal clauses. Raw native `best.class` equality keeps its existing
meaning and residual rules, and now explicitly sends `ranking=1`.
The same lowering supports an explicit `classification@headline:alerce` equality
and a literal on the left. Negative/NOT-only and unaudited queries still need another admitted
bounded/natively narrowed population. Named-model discovery has a separate audit below.

A class condition on the search line, such as `where classification.best.taxon = "supernova"`,
can be passed to a broker's search so that Alertissimo does not have to read the classification of
every object. Alertissimo then reads each candidate's classification itself and keeps only those that
meet the condition, so no object enters the result on the strength of the broker's search alone. The
search can only change which objects are found. For that reason a class condition is passed only to a
search that selects on the same classifier and label field that the headline reads; there, passing it
returns the same objects as reading every object, only faster. Each provider's classifier policy
declares this as its discovery route, `exact` with the test that audits it, or `none` with the reason
(decision D17, 29 December 2026). A broker whose route is `none` is left out of the search with that
reason in the result's note and still answers confirmations (decision D15).

| Route | Headline taxon discovery | Audit boundary |
|---|---|---|
| ALeRCE/ZTF | Exact | Reviewed LC/stamp label-contract policy; non-exact native class and producer bindings; explicit `ranking=1` |
| ALeRCE/LSST | Exact | The search names `stamp_classifier_rubin_beta_20260421`. It sends no rank, so it may also return objects where SN is not the top class, and the check against each object's classifier answer drops them. In the capture of 29 December, with `ranking=1`, it returned 100 objects newest first, all version 2.0.2; the 30 rechecked had SN as their top class, and over the 9 exposures they span (8,209 objects listed) it returned all 67 objects whose headline is SN. Every candidate is still checked against its own classifier answer, because the object listing sometimes carries the `stamp_sn_offnuclear_rubin_beta` row instead of the headline's (`tests/test_lsst_class_discovery.py`) |
| Lasair/ZTF | Exact | The SQL condition is on `sherlock_classifications.classification`, the field Lasair's headline reads. Without a time window the same query ordered by `objects.jdmax` answered HTTP 504 on 29 December, so add `within` |
| Lasair/LSST | Exact | Sherlock's label joined to `objects`, newest first by `objects.lastDiaSourceMjdTai` (`objects.maxTai`, listed on Lasair's schema page, does not exist). In the capture all 100 rows were SN and Sherlock's own answer agreed for the 5 checked. Sherlock's SN describes the object's position near a galaxy, not its light curve |
| Fink/ZTF | None | Fink's class index covers past alerts, while Alertissimo reads the class of the latest alert, so the two can differ |
| Fink/LSST | None | Fink/LSST has no search by its classification. Its tags, such as `most_likely_sn` (CATS SN with score at least 0.9, SuperNNova at least 0.7, quality cuts), are Fink's own narrower selections, not searches by class |
| ANTARES/ZTF | None (no headline classifiers) | Bounded headline conditions are always unknown with a plan warning; no native headline-taxon search |
| ANTARES/LSST | None (no headline classifiers) | Same headline abstention; no candidate scope or search contract is inferred |

One limit of the ALeRCE/LSST route is known and not yet handled. ALeRCE orders its object search by last detection time only, and one Rubin exposure gives thousands of objects the same time, so paging through one exposure repeats some objects and skips others (3,732 repeats in 12,000 rows in the capture). A search that needs only the first page, such as `latest 100`, is not affected; a longer walk can miss objects.

The [recorded contract audit](../tests/fixtures/alerce/ztf/headlines/taxon_search_contract.json)
retains the API's rank-1 description and a source excerpt. The class binding now
declares `params: {ranking: {value: 1}}`, applied whenever that binding is realized,
for ordinary class queries and taxon-derived queries alike. The pinned
[ALeRCE SQL repository](https://github.com/alercebroker/ztf_api/blob/a5fc62292190894276f084049f3b400e3fe6e7cf/astroobject/core/infrastructure/astroobject_sql_repository.py)
filters classifier/class on that same native probability query. Requests explicitly
send rank one and no longer rely on the API default. The existing LC/stamp headline captures record returned
selected labels. Offline controlled populations cover the stamp fallback,
contradictory LC, rank-2 alternatives, duplicate IDs, full local probability
conditions, pagination failure, continuation, confirmation and latest.
These are contract inspection and offline regressions, not new nonempty live
object acceptance. A future route or headline selection-rule change needs its own
supporter-completeness audit; a generic class parameter does not establish one.

The taxon realization uses existing Search/Get/Filter operations: native intent
is explicit in the IR and the original code-set condition remains its local
Filter. It adds no operation. Source lists use version 8,
discovery-evidence plan references use 9, and walk receipts use 10. Compatible
older runs load without a new refusal or implicit upgrade. Discovery supports
broker/origin lists with initial evidence planned independently for each pair. Default confirmation uses those discovery brokers;
explicit classifier taxon discovery uses the same owner under the audit below. A headline taxon
condition on a pair with no headline classifiers emits a plan warning: it is
always unknown for that pair.

### Named-model taxon discovery: ALeRCE/ZTF (phase 2 item 7)

A positive equality may narrow by **one named non-conditional model** with a
reviewed rank-one label contract. The existing label-union realization uses only
that model's reviewed `candidate` rows whose code sets make the requested
comparison true. It never borrows the headline's labels or precedence. Full
classification retrieval and the **whole original local condition** remain
mandatory; an overlapping/unknown code comparison supplies no discovery label.

```text
objects from ztf via alerce
fetch classification where classification@lc_classifier_bhrf_forced_phot:alerce.best.taxon = "tde"
latest 10
```

The 2026-12-02 [native audit](../tests/fixtures/alerce/ztf/headlines/taxon_search_contract.json)
checks the pinned probability-query source, the classifier listing and captured
probability rows. The API compares classifier/class names exactly and restricts
ranking to one, without imposing a classifier version unless requested. A
producer-qualified class binding supplies the case-sensitive physical name
`lc_classifier_BHRF_forced_phot` and explicit `ranking=1`. Its already established
native interpretation is recorded explicitly as `label_contract` with rank one
allowed. These are existing binding/constant forms, not a new search operation.
A specific qualified binding takes precedence over its generic fallback; its
constants own the physical selector. Conflicting recipe/selection constants
remain planning errors. Dynamic `{producer}` mappings admit fixed qualifiers
only at their declared channel and mapped leaf.

| ALeRCE/ZTF model | Discovery audit outcome |
|---|---|
| `lc_classifier_bhrf_forced_phot` | Enabled: reviewed rank-one label contract; exact native spelling supplied by the qualified binding |
| `lc_classifier`, `stamp_classifier` | Enabled individually under the existing rank-one label-contract audit; no headline fallback/precedence applied |
| Other inventory-only models | Not admitted: no reviewed rank-one label-contract search audit |
| Conditional children | Not admitted: a conditional branch cannot supply an unconditional candidate population |

#### Remaining pair audit outcomes (2026-12-02, main `889e3bb`)

The remaining pairs were checked against their existing reviewed inventories,
endpoint mappings, predicate bindings, classification recipes and recorded
payloads. This closes the per-pair audit for item 7 under its **rank-one,
non-conditional model** rule. It does not claim new live acceptance or that an
upstream service can never offer another search contract. No admission or
scientific interpretation changes in this audit closeout.

| Pair | Current native discovery outcome and evidence boundary |
|---|---|
| ALeRCE/LSST | Held. `stamp_classifier_rubin_beta_20260421` is explicitly `exact`, with endpoint-local versions `2.0.2` and `202`; it is not the ZTF label contract. The unversioned alias has no reviewed rank-one search contract. Keep the version distinctions; do not promote either entry to `label_contract`. See the [inventory](../alertissimo/data_layer/providers/alerce/lsst/classifiers.yaml) and [probability capture](../tests/fixtures/alerce/lsst/query_probabilities.json). |
| Fink/ZTF | Held. `fink` is a broker-composite selected label, not a reviewed rank-one model search contract. The declared `latests` binding covers only a finite class domain; embedded score outputs supply no reviewed categorical thresholds. Historical-index membership and latest-observation headline selection remain different questions. See the [inventory](../alertissimo/data_layer/providers/fink/ztf/classifiers.yaml) and [bindings](../alertissimo/data_layer/providers/fink/ztf/capabilities.yaml). |
| Fink/LSST | Held for discovery. The main `fink` output remains broker-composite. Version 26 maps CATS's delivered argmax and maximum probability into its own record; bounded ID retrieval can select that producer. There is still no audited native class predicate binding/rank-one discovery contract. See the [inventory](../alertissimo/data_layer/providers/fink/lsst/classifiers.yaml), [mappings](../alertissimo/data_layer/providers/fink/lsst/mappings.yaml) and [recipes](../alertissimo/data_layer/providers/fink/lsst/capabilities.yaml). |
| Lasair/ZTF | Held under this item's rank-one model rule. Sherlock is a contextual selected label; its reliability values describe synonym/association/annotation, not class rank or probability. The existing SQL equality binding is a raw-class contract, not a reviewed rank-one model contract. See the [inventory](../alertissimo/data_layer/providers/lasair/ztf/classifiers.yaml) and [bindings](../alertissimo/data_layer/providers/lasair/ztf/capabilities.yaml). |
| Lasair/LSST | Held. The same contextual Sherlock distinction applies, and this pair has no native class predicate binding. LVRA is a score, not a selected categorical label. See the [inventory](../alertissimo/data_layer/providers/lasair/lsst/classifiers.yaml) and [recipes](../alertissimo/data_layer/providers/lasair/lsst/capabilities.yaml). |
| ANTARES/ZTF | Held. Superphot+ is conditional on a supernova and needs classifier-input survey proof; DeSoto, tags and anomaly outputs retain the instruction's abstention decision. No unconditional reviewed rank-one model population can be obtained from those declarations. See the [inventory](../alertissimo/data_layer/providers/antares/ztf/classifiers.yaml). |
| ANTARES/LSST | Held independently for the same conditional/input-scope and DeSoto/tag boundaries. A lookup recipe does not establish population search completeness. See this pair's [inventory](../alertissimo/data_layer/providers/antares/lsst/classifiers.yaml) and [recipes](../alertissimo/data_layer/providers/antares/lsst/capabilities.yaml). |

Reviewed TNS rows on the four Fink/Lasair pairs remain `reported`; vocabulary
review does not establish a rank-one model search contract. Fink/LSST's existing
classification recipe also does not acquire the `tns` producer from its catalogue
mapping; a mapped record alone is not an acquisition route. Bounded native
questions, raw class requests, headlines and default confirmation retain their
existing admission and meanings. Selected-label-only or exact-version discovery would need a
separate reviewed search contract; none is inferred by this closeout. The public
facade regressions in [the discovery tests](../tests/test_dsl_taxon_discovery.py)
guard both the unbounded boundary and unchanged bounded admission for every pair.

In particular, a raw class parameter alone proves no taxon search contract. The same caps, global latest walk, local evidence budgets and
receipt-only replay apply. Broad searches can still hit a cap; add a cone or a
supported time window when needed. This is source inspection and controlled
offline execution, **not nonempty live acceptance**. Existing bounded/native
interpretation and headline selection are unchanged, so there is no version bump
or new refusal of older workflows/runs.

## Drift checks, weekly audit and review

### Offline test CI

`tests/test_classification_headline_policy.py` checks that each fixture-emitted
label is a row or sentinel of its own classifier, that headline entries are
eligible, and that mappings/fixtures and inventory sources cover each other.
`tests/test_audit_classifiers.py` feeds frozen listing/probe responses and fake
GitHub operations into the same audit code. It covers urgent missing headlines,
new ANTARES classifiers, unknown-kind suggestions and carry-forward, safe draft
additions, failure handling and no-drift behavior. These tests never call brokers
or publish GitHub artifacts. The live audit is not a step in any test workflow.

### Schedule, listings and probe coverage

[`classifier-audit.yml`](../.github/workflows/classifier-audit.yml) runs on Mondays
at **06:23 UTC**, or from Actions → Classifier drift audit → Run workflow with
`main` selected. Its main-only job invokes
[`scripts/audit_classifiers.py`](../scripts/audit_classifiers.py) with `--publish`.
It reads each pair's `audit` block and uses the existing classification recipe
for its probe object IDs; it adds no scientific retrieval route.

| Pair | Listing | Probe IDs from existing fixtures |
|---|---|---|
| ALeRCE/ZTF | `query_classifiers` | `ZTF18abbuksn`, `ZTF20aaelulu` |
| ALeRCE/LSST | None; declared listing is disabled | `170587117485817955` |
| Fink/ZTF | `/api/v1/classes` | `ZTF21abfmbix` |
| Fink/LSST | None confirmed | `170587117485817955` |
| Lasair/ZTF | None confirmed | `ZTF20acpwljl` |
| Lasair/LSST | None confirmed | `313761042336317573` |
| ANTARES/ZTF | None confirmed | `ZTF20aafqubg` |
| ANTARES/LSST | None confirmed | `170587117485817955` |

The ALeRCE listing describes classifiers and their label/version sets. Fink's
listing describes the composite label domain, not all of its models. The
[recorded Fink listing](../tests/fixtures/classifiers/fink_ztf_listing.json) and
ALeRCE listing retain their source URL and capture date. All other pairs are
probe-only. Missing classifier coverage is printed per pair; the current ANTARES
captures do not exercise DeSoto or establish Superphot+ input survey. A successful
probe is a finite observation, not proof of every classifier's output domain.

The Fink/LSST TNS probe `170028510695916335` delivers `SN 2025mbp` with type
`SN Ia` on the `sources` route. The candidate report is a `classification@tns:fink`
record. Its catalogue entry carries the source label at
`crossmatch@tns:fink.classification.assessment.catalogue.class`.
[Fink TNS probe evidence](../tests/fixtures/fink/lsst/classifier_audit_tns.json)

Only a successful complete listing can establish a removed classifier or an
absent advertised label. Probe absence never does. Advertised-label removals
compare against the captured listing where available, so Fink's intentionally
accepted bare catalogue aliases do not become false removal findings. Newly
observed version strings compare against exact reviewed versions and recorded
responses; they are reported, never automatically admitted to an exact rule.
A headline missing from the listing or emitting no labels in the probes is
**urgent**. A listing failure, failed probe or empty classifier response is
reported explicitly, with credentials and transport exception text omitted.

To add coverage, capture a real object response under the existing pair's fixture
directory, verify that its classifier output is exercised by the classification
recipe, then add that object's ID to the pair's existing `audit.probes` list.
Keep the list small and unique. For example, ALeRCE/ZTF currently declares:

```yaml
audit:
  listing: query_classifiers
  probes: [ZTF18abbuksn, ZTF20aaelulu]
```

Use `audit.listing: null` until a listing and its response contract are confirmed.
The current decoders support the two listings above; naming an arbitrary new
endpoint does not add a decoder. Add its evidence and tests in a separate reviewed
change. Audit metadata has no part in native or headline interpretation digests.

### Credentials and a local report

A maintainer sets repository Actions secrets `LASAIR_ZTF_TOKEN` and
`LASAIR_LSST_TOKEN` with the raw tokens, without the `Token ` prefix. Use repository
Settings → Secrets and variables → Actions → Secrets → New repository secret;
the [GitHub secret instructions](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets)
also describe the interactive `gh secret set` alternative. The executor adds
the declared authorization prefix. Missing credentials are reported as failed
Lasair probes; neither token is printed.

For a read-only local report, with the normal project dependencies installed and
any Lasair tokens exported in the environment, run:

```bash
PYTHONPATH=. python scripts/audit_classifiers.py --dry-run
```

This contacts the configured brokers and prints Markdown; it makes no GitHub
writes. It reports current observations. Published runs additionally read the
rolling GitHub issue and carry its unresolved observations forward. `--publish`
is the scheduled job's write mode and needs GitHub CLI authentication plus
`GITHUB_REPOSITORY` and a pinned `GITHUB_SHA`; ordinary tests use neither mode to
contact the network.

The workflow supplies `GH_TOKEN` from the repository's `GITHUB_TOKEN` and grants
only its audit job `contents`, `issues` and `pull-requests` write permissions.
Draft creation also depends on the repository policy allowing Actions to create
pull requests; see [GitHub's workflow permission settings](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository).
The script never changes settings, approves or merges a PR. For automation-created
PRs, follow any **Approve workflows to run** banner before assessing CI, as
[documented for GITHUB_TOKEN](https://docs.github.com/en/actions/concepts/security/github_token).
An absent or approval-pending run is not a passing check.

### Issue, suggestions and draft review

Drift updates the rolling issue titled **Classifier drift audit**, reopening it
if needed. It reports each pair's coverage, new labels/classifiers/versions,
removals, urgent headline gaps, failures and headline suggestions. No findings
means no new issue or PR. Safe additions produce a draft PR on a dated,
content-addressed `audit/classifiers-…` branch; retries of the same source/content
reuse it. Removed labels/classifiers and version rules are never edited
implicitly, and reviewed rows, sentinels and headline precedence are preserved.
The audit never auto-merges.

For a pair with an empty or missing/non-emitting headline, the issue suggests
classifiers of kind `model`, `contextual` or `broker_composite` whose reviewed
codes span at least two broad taxonomy branches (for example 2200/2300 or
2000/9000), or that have no reviewed candidate codes and emit at least three
distinct labels.
Conditional models, filter tags and score-only sources are not suggested.
A new classifier with **unknown kind** and at least three distinct labels is
still suggested, marked **kind unknown, needs review**. It is omitted from the
draft inventory until its kind is established; no name-based kind is guessed.
Its observations are carried in the issue across runs, even if later samples
stop emitting it, until a maintainer adds it to the inventory with a reviewed
kind. Preserve the issue's machine-readable unresolved-evidence comment when
editing the report. Adding a reviewed kind removes the pending-kind warning from
new audit output; it does not by itself grant a taxon or a headline slot. If a run
has no findings, it creates no GitHub update, so review any retained issue text
against the source revision and run link rather than treating it as a live view.

For #425, the ANTARES/ZTF suffix fallback duplicated `anomaly_type` as `anomaly`.
When a fresh probe supplies the original `anomaly_type: Inlier` verdict, the
audit clears that exact saved duplicate from the carried evidence.

Review the issue and draft as follows:

1. Investigate **urgent** missing/non-emitting headline methods first, including
   endpoint/probe failures. Fix the reviewed contract in a separate PR where
   needed; never silently promote an alternative or infer a global retirement
   from a few empty probes.
2. For each new label, establish reviewed codes or an explicit sentinel from
   source evidence. Catalogue associations retain their catalogue scope and null
   codes. Leave unresolved rows `unreviewed` with null codes; they cannot vote.
3. For each new classifier, review its kind, source identity, scope, presupposition
   and version/selection rules. Keep unknown kinds in the issue. Even an entry
   with an established kind stays non-voting until its vocabulary is reviewed;
   no classifier is automatically appended to `headline`.
4. Verify that the draft contains only safe unreviewed additions, that shared
   YAML vocabularies did not add labels to unrelated models, and that existing
   reviewed rows, sentinels, conditional input scope and precedence are intact.
   Review advertised removals and new versions separately; update captured
   baselines only with evidence, never merely to suppress a report.
5. Run the offline inventory/audit, native-taxon and confirmation regressions,
   mapping validation and package check before merging. Resolve approval-pending
   CI and require all checks to pass. Retain unresolved findings until reviewed.

## Open decisions (not implemented)

1. Whether ALeRCE/ZTF should prefer `lc_classifier_bhrf_forced_phot`, which has TDE.
2. Verification of Fink Tracklet semantics.
3. Review of `variable_star` union membership.
4. Whether Confirm should later restrict support by `best.basis`.

## Sources and captured evidence

These pinned audits establish provider meanings; they do not prove the current
service's availability or completeness for every response.

- **ALeRCE:** inspected client 2.3.1 signature and wheel digest are retained in
  [`probabilities_contract.json`](../tests/fixtures/alerce/probabilities_contract.json).
  `query_probabilities` accepts `oid`, `format`, `survey`, `index`, `sort`, without
  a classifier keyword. Native labels, version types, probabilities and ranks are
  preserved. The [ZTF headline captures](../tests/fixtures/alerce/ztf/headlines/contract.json)
  record selected LC/stamp summaries; rank-one probability rows are alternatives,
  not proof of the broker's selected current version.
- **Fink/ZTF:** official object API
  [`a10923b0626aa7b73ef41e684e198c96713f2dd3`](https://github.com/astrolabsoftware/fink-object-api/tree/a10923b0626aa7b73ef41e684e198c96713f2dd3):
  `assets/fink_types.csv` and `apps/routes/v1/ztf/classes/api.py` supply native labels;
  `apps/routes/v1/ztf/latests/utils.py` distinguishes ordinary class-index routes
  from rewritten SIMBAD/TNS aliases and grouped SLSN/CTA tables;
  `apps/utils/decoding.py` computes returned `v:classification`. The
  [classification guide](https://doc.ztf.fink-broker.org/broker/classification/)
  distinguishes provider tags from catalogue-derived classes. Physical acceptance
  of a label does not establish semantic discovery support. The
  [broker index source](https://github.com/astrolabsoftware/fink-broker/blob/d368cb1526c89fcd3c62bf7c4a9627e3f117f845/bin/ztf/archive_index.py)
  indexes observation JD, class and object identity; this is alert-dependent evidence.
- **Fink/LSST:** the [CATS definitions](https://github.com/astrolabsoftware/fink-science/blob/cfb7ced/fink_science/rubin/cats/utilities.py)
  establish the numeric label meanings above. Required `objects` and `sources`
  calls are complementary: object main labels, source CATS outputs and crossmatch
  assessments remain separate, attributable outputs. The existing capture has one
  object row and 16 source rows; it does not establish historical completeness.
- **Lasair:** official
  [`29379e154e6d46fc5099c0056e21f388e96623e3`](https://github.com/lsst-uk/lasair4/tree/29379e154e6d46fc5099c0056e21f388e96623e3)
  `common/schema/sherlock_classifications.{sql,py}` defines object-key uniqueness,
  context labels and integer reliability. `webserver/lasair/query_builder.py`
  joins Sherlock to `objects` on object ID; a joined search is eligible only when
  the whole predicate translates and positively uses joined material. Summary-only
  searches must not acquire that inner join. The [Sherlock guide](https://lasair.readthedocs.io/en/main/core_functions/sherlock.html)
  explains host/context associations, including SN. ZTF `objects` and LSST `object`
  captures retain reliability where the dedicated Sherlock response does not.
  A TNS registration without a type supplies no TNS classification.
- **ANTARES:** [Gaia DR3 source definitions](https://gea.esac.esa.int/archive/documentation/GDR3/Gaia_archive/chap_datamodel/sec_dm_main_source_catalogue/ssec_dm_gaia_source.html),
  [DSC outputs](https://gea.esac.esa.int/archive/documentation/GDR3/Data_analysis/chap_cu8par/sec_cu8par_apsis/ssec_cu8par_apsis_dsc.html)
  and [variability definitions](https://gea.esac.esa.int/archive/documentation/GDR3/Gaia_archive/chap_datamodel/sec_dm_variability_tables/ssec_dm_vari_classifier_result.html)
  establish matched-source scope. Captured Combmod galaxy/quasar/star probabilities
  are three exposed fields of a five-class model, not a distribution to renormalize.
  Captured variability class `RS` and method `nTransits:5+` remain verbatim on the
  crossmatch. The [ANTARES FAQ](https://antares.noirlab.edu/faq) describes tags as
  filter membership. The confirmed-SN ZTF audit probe supplies a native
  Superphot+ label and probability, with the input-scope guard described above.


## Explicit classifier voices in confirmation (version 7)

A confirmation entry is a broker name, such as `alerce`, or a classifier producer
and broker, such as `lc_classifier_bhrf_forced_phot:alerce`. The latter is always
the metamodel's classifier producer and broker channel; it never selects or
overrides the candidate survey. For example:

```text
object ZTF20aaaaaaa from ztf via fink
fetch classification via alerce
confirm by 2 via alerce, lc_classifier_bhrf_forced_phot:alerce where classification.best.taxon = "supernova"
```

A conditional voice can be named explicitly as well:

```text
object ZTF20aaaaaaa from ztf via fink
fetch classification via alerce
fetch classification via antares
confirm by 2 via alerce, superphot_plus:antares where classification.best.taxon = "supernova"
```

This is admitted syntax, not evidence of an ANTARES vote: the current captures
lack Superphot+ input-survey proof, so its explicit voice abstains there.

The initial condition retains its discovery meaning. During confirmation, an
explicit classifier evaluates that condition on its own translated assessment.
Its available status and condition must share one native assertion witness.
Unreviewed labels, catalogue-only assessments, missing evidence and unresolved
conditional-model input scope cannot supply support. An explicit foreign
qualifier cannot borrow another classifier's records.

A producer must have reviewed candidate rows in at least one candidate survey.
If another candidate survey lacks that classifier, the voice abstains there:
unknown, never support. In particular, the ZTF BHRF classifier cannot support an
LSST candidate. `ztf:alerce` means a classifier named `ztf` and is rejected;
there is no producer-versus-origin precedence rule.

Several explicitly named classifiers from one broker can count separately, and
their classification recipe is acquired once for that broker/survey. They are
**not independent opinions**. Rows, model versions and duplicate executions never
multiply a voice. Bare broker entries retain their existing existence/raw
proposition behavior and headline binding for unqualified taxon conditions;
default broker lists never expand into every classifier. After multi-broker
discovery, omitting `via` uses the discovery brokers. Single-broker discovery
still requires an explicit confirmation broker list.

The canonical source adds optional `producer` only for Confirm; unset values are
omitted from serialization. Version 7 preserves compatible older broker-only
workflows and refuses older workflows carrying producer voices with a recompile
message. A version-6 runtime refuses a version-7 workflow. No provider declaration,
taxonomy code or new conditional-model provenance mapping is introduced here.
