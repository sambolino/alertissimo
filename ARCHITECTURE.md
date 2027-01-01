# Alertissimo architecture and development contract

This is the current ownership guide, read with `AGENTS.md`. Superseded milestone
notes are available in Git history; current user instructions take precedence.

## Product and deployment

Alertissimo orchestrates heterogeneous astronomical providers into attributable,
object-centric semantic Portfolios. The current deployment target is **deploy
yourself**, with a UI and deterministic DSL. Future NLP may use the project's LLM
server and must emit the same validated DSL/IR, rather than directly call brokers.

Maximize scientifically meaningful broker diversity; do not manufacture candidate
classifiers or interchangeable products to fill a parity table. Shared temporal
operators/global latest still require identical scientific meanings across brokers.
Consult before adding any architecture layer.

Do not create a hosted session/database/service project. Explicit continuation
is already owned by the caller. The implicit single-client compatibility context
and its lock remain known constraints, outside the present cleanup scope.

## Canonical execution

UI/Python clients use `alertissimo.api`. Parsing and validation lower DSL into
`orchestration.ir`. Capability resolution and planning select admitted physical
realizations; binding resolves declared inputs. Staged execution obtains runtime
IDs and calls registry transports. Normalization and local semantics produce
immutable occurrence-aligned Portfolio views. Canonical serialization feeds UI
presentation. `WorkflowIR` owns scientific intent; `ResultViewSpec` owns display
intent. Neither stores UI session state or raw responses.
Version 46 stores retrieval, pruning, and recency as separate semantic operations.
A population owns its spatial, temporal, native, and ontology conditions in
`where`. Adjacent local prunes fold into their retrieval, and conjunctions and
disjunctions have a stable operand order. A completed continuation prefix keeps
its occurrences. The historical step classes live behind the stored-workflow
migration boundary. Provider recipe keys still describe physical acquisition
routes such as a cone search or an identifier lookup.

Version 11 normalizes multi-key result ordering to a list with explicit directions;
legacy single-key views remain readable. `orchestration.results.apply_result_view`
is a pure presentation helper used by UI and JSON export. Execution preserves
its scientific result order. An `order by` clause never selects candidates or
refills latest slots.

### Workflow IR (versions 46 to 50)

A compiled program is a `WorkflowIR`: a list of steps that the planner schedules
in order. The IR has two layers. *Operations* are value types that carry meaning
(conditions, relations in time and space, native queries, regions, instants,
sources and targets); each is defined once in `orchestration/ir/operations.py` or
`orchestration/ir/predicates.py` and validates itself, and lowering is the only
code that creates them. *Steps* (`orchestration/ir/steps.py`) are the units the
planner schedules; each names one kind of thing the workflow does and holds the
operations that belong to it.

There are no search subclasses. A search by class, by cone, by native text or by
identifiers is one `RetrievePopulationStep`, and its `where` says which; the planner
reads that `where` to choose endpoints and parameters. `within` is always a
`TemporalRelation` condition, except on a derivation, where it limits the input
points. `first` and `last` select one detection through `Subject.element`.
`Binding` names a population or measurement in pair conditions. `Instant` of
kind `of` anchors a relative time condition to a binding. `Expression` carries
arithmetic inside comparisons, and `SkyMap` represents sky-map regions.

```mermaid
classDiagram
  direction LR
  class Predicate {
    <<union>>
  }
  Predicate <|-- ComparisonPredicate
  Predicate <|-- BooleanPredicate
  Predicate <|-- NotPredicate
  Predicate <|-- ExistsPredicate
  Predicate <|-- QuantifierPredicate
  Predicate <|-- TemporalRelation
  Predicate <|-- SpatialRelation
  Predicate <|-- NativeQuery
  class ComparisonPredicate {
    operator: = != < <= > >=
    left: operand
    right: operand
  }
  class QuantifierPredicate {
    quantifier: any, every
    parameter: band, output, optional
    subject: Subject, optional
  }
  class TemporalRelation {
    subject: Subject
    start: Bound, optional
    end: Bound, optional
  }
  class SpatialRelation {
    subject: Subject
    region: Region
  }
  class NativeQuery {
    form: query, topic
    text: str
    source: Source
  }
  class Subject {
    set: str, optional
    grain: object, measurement
    element: first, last, optional
  }
  class Binding {
    set: str
    quantifier: any, every, optional
    alias: str, optional
  }
  class Bound {
    anchor: Instant
    offset: timedelta
  }
  class Instant {
    kind: now, at, of, previous_run
    at: datetime, optional
    of: Subject, optional
  }
  class Region {
    <<union>>
  }
  Region <|-- Cone
  Region <|-- SkyMap
  class Cone {
    center: Position or Subject
    radius: Quantity
  }
  class SkyMap {
    of: Subject
    level: float
    version: str, optional
    as_of: datetime, optional
  }
  class Expression {
    operator: plus, minus, times, divide
    operands: list
  }
  class Source {
    origin: str, optional
    broker: str, optional
    producer: str, optional
  }
  Subject <|-- Binding
  TemporalRelation --> Subject
  TemporalRelation --> Bound
  Bound --> Instant
  SpatialRelation --> Subject
  SpatialRelation --> Region
  NativeQuery --> Source
  ComparisonPredicate --> Expression
```

```mermaid
classDiagram
  direction TB
  class Step {
    <<abstract>>
  }
  class RetrieveStep {
    <<abstract>>
    sources: list of Source
  }
  class RetrievePopulationStep {
    name: str, optional
    target: TargetSelector, optional
    where: Predicate, optional
  }
  class EnrichStep {
    <<abstract>>
    target: TargetSelector, optional
    required_components
    evidence_for: int, optional
    where: Predicate, optional
  }
  class MonitorStep {
    mode: live, batch
    interval: timedelta, optional
  }
  class PruneStep {
    where: Predicate
  }
  class ConfirmStep {
    voices: list of Source
    where: Predicate, optional
    required_agreement: int
  }
  class RecencyStep {
    count: int
  }
  class MatchStep {
    bindings: list of Binding
    where: Predicate
  }
  class DeriveStep {
    <<abstract>>
    method: str
    window: TemporalRelation, optional
  }
  class AnalyzeStep {
    <<abstract>>
  }
  class ActionStep {
    <<abstract>>
  }
  Step <|-- RetrieveStep
  RetrieveStep <|-- RetrievePopulationStep
  RetrieveStep <|-- EnrichStep
  RetrieveStep <|-- MonitorStep
  EnrichStep <|-- RetrieveSummaryStep
  EnrichStep <|-- RetrieveMeasurementStep
  EnrichStep <|-- RetrieveLightcurveStep
  EnrichStep <|-- RetrieveCrossmatchStep
  EnrichStep <|-- RetrieveCutoutStep
  EnrichStep <|-- RetrieveForcedPhotometryStep
  EnrichStep <|-- RetrieveClassificationStep
  EnrichStep <|-- RetrieveSpectrumStep
  EnrichStep <|-- RetrieveDataProductStep
  Step <|-- PruneStep
  Step <|-- ConfirmStep
  Step <|-- RecencyStep
  Step <|-- MatchStep
  Step <|-- DeriveStep
  DeriveStep <|-- DeriveLightcurveStep
  DeriveStep <|-- DeriveColorMagnitudeStep
  DeriveStep <|-- DeriveColorColorStep
  Step <|-- AnalyzeStep
  AnalyzeStep <|-- MethodAnalysisStep
  AnalyzeStep <|-- ClassifyStep
  AnalyzeStep <|-- AggregateStep
  AnalyzeStep <|-- CompareStep
  AnalyzeStep <|-- UtilityScoreStep
  Step <|-- ActionStep
  ActionStep <|-- NotifyStep
  ActionStep <|-- ExportStep
  ActionStep <|-- FollowupRequestStep
```

Lowering produces one canonical IR, so equivalent programs compile to the same
steps. Adjacent prunes fold into one conjunction. A prune directly after a
retrieval folds into that retrieval's `where`, conjunct by conjunct: a conjunct
moves only when the retrieval can evaluate it, and a native query of a broker
outside the retrieval's sources stays behind as a prune, because a native query is
run by its own broker. A `where` on an enrichment directly after the population
moves to the population, where the planner can send it to a broker's search.
Conditions are kept in a normal form with sorted operands. A prune never folds
into a confirmation, match, derivation or analysis.

A condition may test a product that no earlier step retrieved; lowering then adds
the retrieval, marked with `evidence_for`, and its calls count against the
evidence budget and appear in the receipt. A headline class condition reaches a
broker's search only on a route the provider's classifier policy declares `exact`;
a broker that cannot run the population's search is left out of it with a note in
the result and still votes in `ConfirmStep`
([classification policy](docs/classification_headline_policy.md)). Version 47 adds
the derivation steps; their records are named `<product>@<method>:alertissimo`,
and the composite light curve's rules are given in the
[language reference](docs/language.md#5-products-and-computation).

Version 48 lets a program select several populations, each named with `as` and
planned on its own. A `MatchStep` holds a `Binding` for each member, a population
or one of its measurements, and a `where` whose paths start from a binding; it
uses the final material of each bound population. A population with no
identifiers and no region stays a declaration: the match searches it in a cone
around each position of the other member and owns those calls and their
receipts. A pair's receipt stores the identities of both members together. A
retrieval after a match keeps the pair view and reaches each member through the
broker that found it. A pair's composite light curve groups points by survey
before it matches epochs, and a band condition on it must name the survey, so
that ZTF and Rubin bands are never compared as one band.

Version 49 lowers arithmetic in a comparison to an `Expression`. Lowering
resolves each operand's unit against the ontology and keeps the authored
quantities, planning schedules the records the operands read, and the local
evaluator computes on normalized values. An unknown operand makes the expression
unknown.

Version 50 adds gravitational-wave events. An event population is a
`RetrievePopulationStep` with origin `lvk` and broker `gcn`; the GraceDB adapter
reads the superevent, its notices and their VOEvents in one call and keeps the
notice and VOEvent versions and the SHA-256 of each embedded map. Its nested HTTP
calls count against the evidence budget. `SkyMap` is a `Region` bound to an
event: it names the credible level and, optionally, a file version or an as-of
time, and without either it means the latest map. Alertissimo computes credible
levels locally from the retained map bytes, with astropy-healpix. A match with an
open optical population chooses its route per broker: a declared search by sky
map, else a cover of the credible region by the broker's cone searches, else a
search of the time window with the credible level tested locally. The cover is
greedy over cells of HEALPix order 7, counting a cell only when it lies wholly
inside a cone, and a broker gets at most 50 cones (`skymap_max_cones` in
`policy.yaml`). At a 5° radius the 90% region of S250206dm takes 23 cones for the
offline map, 38 for `Bilby.multiorder.fits,1` and 57 to 90 for the earlier maps;
the 50-cone cap admits the two later covers. A radius of 1,000 arcsec is below the
order-7 cell bound, so it always uses the time window. Batch monitoring of
events reuses the polling runner.

Within version 50, `first` and `last` were corrected to bind the broker's
detections only (decision D18). Before, they could bind a ZTF upper limit, which
has no position, and on real data that emptied gravitational-wave matches: in the
C14 capture each object's earliest record is an upper limit before the merger.
The match step's note gives the number of upper limits skipped per element and
broker. Stored runs from versions 48 to 50 that bind `first` or `last` to
measurements are refused on continuation with the message to recompile. The C14
fixtures (`tests/fixtures/gcn/c14`) replay the example programs for GW230529 and
S250206dm with real ALeRCE data and three ways of choosing the map.

### Distance from the cone centre

An `inside` search derives `summary@alertissimo:<broker>.separation.total`
in arcseconds from that broker's normalized summary position to the ICRS cone
centre. The record includes `separation.reference` and `separation.method`.
Its `--derived_from-->` edge identifies the broker summary that supplied the
position. Missing or conflicting positions leave the distance unavailable.

The calculation uses the Vincenty great-circle formula,
`atan2(hypot(cos δ₂ sin Δα, cos δ₁ sin δ₂ − sin δ₁ cos δ₂ cos Δα),
sin δ₁ sin δ₂ + cos δ₁ cos δ₂ cos Δα)`, converted to arcseconds.
This form preserves precision for small angles and remains stable near
the poles and antipodes.

ALeRCE supplies its mean object coordinates, ANTARES its locus coordinates,
and Fink the coordinates of the representative alert row returned by the
cone, marked as a representative detection in position provenance. Lasair
supplies mean ZTF object coordinates or Rubin diaObject
coordinates through a compact summary query for the cone IDs.
Fink's `v:separation_degree` and Lasair's upstream separation stay in the
physical receipts. Replay computes the derived distance from the captured
summary positions and cone coordinates.

The distance helps identify a target among neighbours and compare it with
a host position or a transient localization. Differences between brokers
can be smaller than an arcsecond because they use different positions for
the same object. Compare each separation with the position and localization
uncertainties when assessing an association. Use the field in `where`,
`filter`, or `order by`. For example, `order by
summary@alertissimo:lasair.separation.total` selects Lasair's distance
for display order.

DSL version 47 uses `fetch` for broker products and `derive` for local
products. `where` attaches to a search, `latest`, `confirm`, or `fetch`.
Conditions and derivations acquire missing broker material as target-bound
evidence steps. Derived-field conditions require their derivation ahead of
selection. Native filters use ID-bound provider queries and date-only bounds
cover UTC calendar days in a closed interval.

DSL version 44 adds value quantifiers and channel-only qualifiers
(`crossmatch@*:fink`). Value quantifiers and implicit array comparisons
lower to count predicates with element scope. Unqualified counts and value
quantifiers can combine matching products, with every member counted and
completeness based on existing evidence for each collection. The photometric
parameter is `{band}`. Saved workflows retain the earlier parameter spelling,
extrema and non-pooling count representation.

DSL version 43 accepts attached unit literals such as `2arcmin` in comparisons,
including extrema and element conditions inside `count`. The compiler resolves
the ontology unit for the field and uses Astropy to convert the threshold.
For flux-density fields, a `mag` threshold gives the corresponding AB flux.
The comparison operator stays as authored. WorkflowIR stores the canonical
number in `value` and the exact input spelling in `authored_literal`, which
travels with the workflow receipt. Planning and evaluation consume the number.
Earlier serialized workflows keep their original version. A continuation
that appends a unit comparison uses version 43 for the extended workflow.

DSL version 41 stores an explicit `where native` or `where topic` as an
opaque candidate source on the search step. A native query's text or the saved
topic name is preserved verbatim after decoding the DSL string. Both double
and single delimiters are accepted. Inside a single-delimited string a
backslash can escape the delimiter or a backslash. Other backslashes remain
part of the provider text. Scientific `where` terms become a local filter
over the returned candidates. One-off native discovery uses Lasair's query
or the ANTARES search iterator for the requested survey. Lasair receives the
original conditions and each table prefix as written. Lasair validates the
table names and reports query errors. Alertissimo sets the projection and
row limit. ANTARES accepts JSON and also accepts single quotes for JSON
keys and strings. Its decoder enforces the existing single query object,
finite numbers and unique keys. ANTARES receives the decoded query and counts
all delivered loci before keeping those with an identity in the requested survey.
The receipt keeps the original text alongside the issued parameters, and citations
name the answered route. `alertissimo.api.monitor_dsl` runs a batch monitor through
the ordinary planner and executor. Pass a local `state_path` and iterate over
the `MonitorBatch` results. Each successful batch checkpoints its start time
and reported survey/object pairs. The first batch starts with one interval.
Structured searches extend the lower bound by the declared cadence or the
longest measured first-appearance delay plus one probe interval, whichever
is larger. With neither source, the policy default is one hour.
A search spanning several broker/survey pairs uses their largest lookback
to keep a shared candidate population. Relative authored windows get the same
overlap. Absolute authored windows keep their original bounds.
Explicit object lists and watch fragments refresh their IDs. The first poll
uses the lookback window. Later polls compare each broker's latest detection
with the last one recorded for that object, including detections delivered
after their observation window. A discovery reports each object once. A watch
reports an object again when its newest reported detection time advances. A
watch fragment takes its IDs and brokers from the previous result's final
Portfolios.

Native monitors repeat the original request and warn from 90 percent of the
physical ceiling. Each batch retains the original provider receipts and exposes
new objects in its result view. If supplied, the delivery handler receives
those objects and the authored action Steps before the checkpoint advances.
The state file uses an adjacent process lock and an atomic replacement.
For a saved Lasair filter, use `where topic "lasair_2ExactTopic"` with
`monitor batch 15min` or `monitor live`, and select the survey that owns the
filter. Include `objects.objectId` (ZTF) or `objects.diaObjectId` (Rubin) in the
filter's projection. Set initial sky and time constraints in the Lasair filter.
Install the optional consumer with `pip install '.[kafka]'`. The public Kafka
servers are declared per survey. Local deployments can override them with
`LASAIR_ZTF_KAFKA_BOOTSTRAP_SERVERS` or `LASAIR_LSST_KAFKA_BOOTSTRAP_SERVERS`.
Object lookups use the ordinary Lasair API token for the survey.

A new batch monitor starts at the Kafka timestamp for its first window,
and a new live monitor starts at the current end. Earlier messages are
excluded. Existing groups resume their committed offsets. A batch reads
its partition snapshot up to the default 3,000-message ceiling and reports any
backlog for the next batch. Live mode groups queued messages up to Lasair's
100-ID summary query size. Both use a consumer group derived from the
compiled program and its resolved checkpoint path.

Topic messages stay in `MonitorBatch.topic_receipt`. A grouped Lasair
query supplies the scientific summaries. The monitor retries missing
summaries twice more, then records a skip in the receipt and email digest.
A new trigger for a skipped object can look it up again. The JSON export
includes topic receipt metadata, and citations include the Kafka route.
The monitor deduplicates reported objects and acknowledges processed
offsets after delivery and local checkpointing.

One-off runs and nonempty monitor batches accept `export as json`,
`jsonl`, `csv`, `ecsv`, or `watchlist-csv`. Supply `to "path"` to
choose a local file. The defaults are `alertissimo.json`, `alertissimo.jsonl`,
`alertissimo.csv`, `alertissimo.ecsv`, and `alertissimo-watchlist.csv` in the
working directory. JSON includes the workflow, run, final portfolios, and
citations for the executed routes. JSON Lines writes one canonical portfolio
per line. Both use normalized material and execution receipts. CSV and ECSV
write one row per survey/object ID with position and the producer-qualified
fields used by `where`, `filter`, and `order by`. Cells with several values
use JSON arrays. ECSV also carries declared ontology units. Watchlist CSV
writes headerless RA, Dec, ID, and a two-arcsecond radius. Each watchlist row
requires a unique ID and an unambiguous sky position.

Monitor JSON Lines appends each reported batch. The other formats replace
the previous file with the latest nonempty batch. An interruption between
export and the checkpoint can cause a batch to be written again on restart.
A custom delivery handler owns delivery when supplied.

`notify email to me` uses `ALERTISSIMO_EMAIL_TO`. An explicit recipient uses
`notify email to "name@example.org"`. Alertissimo sends one digest for a one-off
run or a nonempty monitor batch. Each digest includes up to 25 objects in
result order, their survey, position, values used by the program, broker links
and run citations. A monitor checkpoints after the digest succeeds.

Set `ALERTISSIMO_SMTP_SENDER` and `ALERTISSIMO_SMTP_HOST` for live delivery.
`ALERTISSIMO_SMTP_PORT` defaults to 587 with STARTTLS. Port 465 uses implicit
TLS. Set `ALERTISSIMO_SMTP_USER` and `ALERTISSIMO_SMTP_PASSWORD` together when
authentication is required. Preview files use the configured sender and
recipient addresses and require no SMTP connection.

```bash
python -m alertissimo.api program.dsl --dry-run --email-directory previews
```

Add `--state monitor.json` for a batch monitor. The Python facade accepts
`dry_run=True` and `email_directory` on both entry points.

```python
from alertissimo.api import monitor_dsl

program = "objects from ztf via lasair\nmonitor batch 15min"
for batch in monitor_dsl(program, state_path="lasair-ztf-monitor.json"):
    print(batch.end, len(batch.portfolios))
```

Beta ranking composes `derive <product> using <method>` (registered local derivation
into a separate `@alertissimo` product) and ordinary `order by` on one produced
attribute. `ranked by` remains in grammar/code as retained, unscoped future custom
ranking intent, but validation rejects it as outside the beta DSL and NLP generation
must never emit it. Top-N selection by score is post-beta.

Nested aggregates and arithmetic functions remain outside the beta DSL. Quantifiers
may nest with distinct ontology parameters; sibling aggregates and existing
field-versus-field comparisons remain admitted. Nested aggregate representation
is retained, but DSL validation/lowering rejects it before execution. This is an
admission boundary: it adds no IR-model load refusal, persisted shape or alternate
execution path. `latest N` selects by recency before presentation ordering; it is
not a top-N-by-score clause.

Version 12 admits ZTF↔LSST external `MatchStep` acquisition. Its existing source
and geometry select declared cone recipes; each unique candidate summary position
is bound through those recipes, with calls and receipts owned by the Match step.
The shared evidence budget includes these calls. Exact survey identities stay
separate, and the existing positional matcher emits symmetric adjacency, retaining
only participants. Local-only Match remains execution-free. Failed acquisition is
unknown with a bounded warning; systemic failures and page/budget limits fail.
Replay uses stored receipts and continuation never retries a completed Match.

The initial population follows discovery, required per-candidate evidence,
local evaluation of the whole `where`, initial confirmation, then global `latest`.
Native temporal membership is rechecked locally before evidence acquisition or a
walk candidate filling a latest slot. A rejected candidate cannot stop the walk.
Clause order does not move latest ahead of initial confirmation.
`SearchSelection.after_step` may name the final initial Confirm; ranking still
uses the frozen discovery recency. A later explicit Filter/Match ends this initial
stage and never refills it. Workflows saved through version 4 that contain both
`confirm` and `latest` are refused on load with
"this workflow's meaning changed in version 5; recompile from its DSL text".
Other older workflows retain their execution and continuation behavior except
the version-6 native-interpretation/digest refusals described below;
there is no legacy confirmation/selection execution path. Confirmation costs and
budgets bound evidence acquisition before ranking. Routes with an explicit
newest-first claim may examine a proven ordered prefix; other routes evaluate
the complete initial population before applying the same global ranking.

| Owner | Responsibility |
|---|---|
| `data_layer/semantic_model` | Ontology, semantic paths and semantic validation |
| `data_layer/providers/<broker>/<survey>` | Physical endpoints, field mappings and audited realization contracts |
| `data_layer/runtime` | Declaration interpretation, capability index and normalization/serialization support |
| `data_layer/execution` | Request validation, credentials, transport, pagination and physical provenance |
| `data_layer/transforms` | Declared pure value/request encodings |
| `orchestration/ir` | Canonical scientific operations and predicates |
| Orchestration validation/planner/binding | Eligibility, realizations, dependencies and physical input resolution |
| Orchestration pipeline/runtime/incremental/local semantics | Staging, lifecycle, reuse, material lineage and continuation |
| `data_layer/presentation` | Shared scientific extraction from normalized records |
| `ui_portfolios`, `app_plot`, `app_search`, `ui/` | Transient layout, controls, charts and evidence inspection |
| `api.py` | Public composition of these owners |

Root UI modules remain supported; moving files merely for directory appearance
is unnecessary. `app.py` launches `app_search.main`. UI controls may generate DSL
but may not invent their own executor or provider compatibility matrix.

Version 14 gives catalogue qualifiers their established releases. Older workflows
referencing renamed qualifiers require recompilation; unaffected saved workflows
keep their version and behavior. The catalogue contracts and bounded evidence
are recorded in `docs/provider_field_coverage.md`.

ALeRCE's positional GetCrossmatch recipes use each candidate's ALeRCE summary
position. If that candidate has no ALeRCE summary, the recipe uses a single
position agreed on by the available summaries. Missing or ambiguous positions
leave crossmatch unknown for that candidate. The 10 arcsec request radius and
the chosen centre stay in the receipt. Normalization aligns all stored receipts,
including empty ones, to the same candidate order and replays them without
calls. The catsHTM payloads declare a 0.01 arcsec tolerance for agreement between
the service separation and the geometry of the request centre and matched
position. This also guards XMM. NEDz redshift comes from the same catsHTM response.
Version 36 qualifies the WISE All-Sky, DECaLS DR5 and UKIDSS DR10
producers. Affected saved selectors require recompilation. Matched-source
classification and photometry stay on the crossmatch record.

Version 37 adds `get_summary` to the existing Get operations. A plain
`with summary` selects an object-summary recipe. An explicit feature component
or a feature condition on an available summary retrieval selects the feature
recipe. Object lookup retains its original route. ALeRCE ZTF projects the exact
`27.5.7a32.dev1` rows from its legacy feature history. Rubin requests `27.9.0`
through the versioned feature REST endpoint, then checks the same version on the
returned rows. The builder binds the name and band from each row and assembles
one summary per requested candidate and declared version. Receipts preserve the
entire response. Conflicting values make that leaf unknown, with a bounded
diagnostic. Replay and continuation preserve the candidate's other features.
The provider spelling hints are generated from captured responses and never
rewrite authored paths.

### Declarations are complementary

`endpoints.yaml` describes physical calls; `mappings.yaml` gives returned fields
meaning and transformations; per-provider `capabilities.yaml` declares which
requests finite recipes satisfy, with required material and completeness claims.
`CapabilityGraph` is their derived index, not another scientific authority.
Recipe failure must not fall back to unrelated legacy endpoint evidence.

Predicate bindings may include physical constant `params`, using the same
`{value: ...}` form as latest-selection bindings. Each name must be a declared
endpoint parameter distinct from that binding's primary parameter; the existing
constant validator checks types, enums and finite JSON values. Constants are sent
whenever their binding is realized, including implied producer selectors. Different
values from realized bindings, recipes or selection bindings fail planning. The
ALeRCE/ZTF `best.class` binding explicitly sends `ranking=1` for both raw class
and taxon-derived queries, preserving the previous top-class meaning.

A predicate-binding `path` may name its producer/channel, checked against that
endpoint's mappings. Qualified predicates use only compatible bindings. An
unqualified raw-class equality may borrow a qualified binding only when the
other producers of that path across the whole pair cannot emit that literal,
according to their complete declared vocabularies (all statuses and sentinels).
Unknown producers/vocabularies cannot establish exclusivity. Native TNS labels
remain intact; headline/default-confirm exclusion never removes `best.class`.

Graph construction reuses a bounded process-local cache keyed by provider root
and a digest of every provider YAML's path and bytes, plus the ontology used to
validate recipe delivery domains. Edits, additions and deletions invalidate the
cache independently of timestamps. Cached graphs are deeply immutable, including
nested transform maps; callers can use dataclass replacement for isolated variants.
Execution and classifier policies remain outside graph construction.

Runtime YAML parsing shares the safe LibYAML loader when available, with the
Python safe loader as fallback; the shared helper rejects duplicate mapping keys
with source file and line, including cached byte loads. Ordered ontology directives
retain their separate reader and meaningful repetition.
Classifier inventories, taxonomy, normalization mappings and endpoint declarations
cache parsed content under resolved paths and byte digests, returning defensive
copies so callers retain ordinary dict/list behavior without sharing mutable state.
Mapping validation also keys on optional endpoint/unmapped siblings and ontology;
inventory validation keys on taxonomy content. File edits and sibling lifecycle
changes invalidate cached validation without relying on timestamps. Canonical IR
collection-path validation likewise caches by resolved ontology path and content
digest, parsing that exact snapshot so edits are visible within one process.

Mapping `string_character` extracts one zero-based character and optionally uses
the existing scalar map/default lookup; missing, non-string and short input is
unknown. `uncertainty_guard` is restricted to `.error` leaves and only suppresses
a value using a same-row field, optional character index, and exactly one of
`invalid_values` or `invalid_bits`. It never substitutes a value or mutates raw
payloads; missing guard data is unknown. The mapping loader checks option types,
uncertainty scope and same-payload field ownership. Per-source mappings document
the native codes; the shared builder applies them without provider branches.
`requires_missing` accepts only absent or null same-row fields and lets native
fallbacks keep a value and its error on the same source pair.
`requires_match` requires a string field from the same row to fully match a
validated pattern. It supports scientific checks such as Gaia source designation
without treating a raw failure token as a delivered identity.
`bit_test: {mask: ...}` is a standalone Boolean transform with a positive integer
mask. Any set masked bit gives true; zero gives false; missing, negative or
non-integer flags give unknown without coercion. It does not form a pipeline
with another value transform.

**Execution budgets.** Tune `data_layer/execution/policy.yaml`, not provider declarations or Python
constants. Pagination retains its per-discovery-execution page cap. The run-wide
`evidence_soft_calls` warns in planning; `evidence_max_calls` fails before an
additional evidence invocation would exceed the limit, asking for a narrower
search. Counts cover `get_*`, `confirm` and candidate-dependent discovery follow-up
calls across every origin/broker. A bound ID-list batch counts once; physical
reuse and replay consume no new calls. Transport pagination remains independently
capped. Failed evidence attempts consume budget, and policy limits are fatal even
for supplementary calls. The approved discovery-evidence top-up case is explicit:
unacquired evidence stays unknown with `evidence_topup_budget:`; it never becomes
support or exact absence. Other evidence-limit failures remain fatal. No limit
silently truncates a successful result.

`validate_dsl(...).plan` and planned runs expose per-pair `expected_calls` and
`plan_warnings`, separately from acquisition warnings. Bounds use declared batching
and known lookup populations; unbounded populations report unknown and warn rather
than borrow a page size as a completeness proof. Estimates do not reserve calls or
reject a plan: actual execution enforces the hard budget. Cost metadata is omitted
from serialization. Existing positional pagination-policy construction takes the
new defaults from the packaged YAML; authored policy files declare all three
positive integer evidence keys. `evidence_latest_walk_max_calls` bounds the
declared newest-first walk, including its discovery page requests and fallback
attempts. It fails with "narrow your search" before another call exceeds the
bound; ordinary evidence and pagination
limits remain independently enforced. A route without `order: newest_first` in
`selection_bindings.latest` retains complete evaluation followed by local ranking.
The loader accepts only that value, only on a latest binding with a recency path.
Every discovery stream must carry the claim; composite summary/history plans keep
evaluate-then-rank. Current simple walk routes are ALeRCE/ZTF and ALeRCE/LSST
`query_objects`, and Lasair/ZTF and Lasair/LSST `query`, including ALeRCE's audited
taxon label streams. LSST routes declare their audited TAI comparison scale.
Ordering is never inferred from physical parameter names. Lasair's walk compiles
`ORDER BY objects.jdmax DESC, objects.objectId` only after all identity-ordered SQL
fragments are conjoined. Its identity-ordered fallback scans explicit offset
pages within the same walk call budget. ALeRCE's API accepts one sort column, so the walk reads an
entire equal-MJD group before sorting survey/object IDs locally. Repeated IDs
across pages or non-monotone received pages cause fallback, not trusted partial
selection. When native paging splits an equal-epoch group, the receipt warns
that objects may be missed. A tie group exceeding a limit fails rather than
being cut short.

Version 10 adds optional `StepRun.latest_walk`, omitted when unset. `completed`
records `exhausted_plan_indexes` and the last examined `cutoff` (MJD, survey,
object ID). "Examined" means one candidate's discovery residual and, if eligible,
whole initial condition and every initial confirmation were assessed, including
permitted unknown outcomes. Fetching/lookahead and duplicate membership do not
advance the cutoff. A null cutoff requires all walked discovery plans exhausted.
Later work consumes the selected view and never refills beyond that frontier.
Chunk-5 exact absence can use a walked plan only if its index is explicitly
exhausted. A `fell_back` receipt requires completed fallback results; the step's
own `discarded_execution_ids` remain raw audit receipts but are excluded from all
views, temporal proofs, absence decisions, reuse and replay. Temporal validation
and recency-history alignment use only active execution IDs. Owning evidence
steps also retain their own discarded attempt receipts. A bounded
`recency_order_violation:` warning names the route. Fallback and new acquisitions share the original call budgets.
Compatible older runs load without a new refusal or implicit version upgrade;
their completed prefix remains immutable. This is the completed item-4a contract;
future route admission still needs its own ordering and completeness proof.

`fetch` requirements use Portfolio record nouns and admitted abstract families.
Ontology components retain their parent product. `derive lightcurve` makes one
product per object and method, qualified as `lightcurve@<method>:alertissimo`.
The default `photometry_v1` computes features from the composite of scoped
broker curves. A preceding explicit fetch selects input brokers; otherwise
lowering adds targeted lightcurve evidence. `--derived_from-->` edges retain
input provenance and staged execution and replay evaluate the same pinned window.

Array selectors now use mapping declarations, including the originating payload
when known. Missing arrays remain candidates if declared; rate-only products do
not compete for `points`. Declaration-dependent ambiguity belongs to orchestration
validation, while canonical IR retains provider-independent expression validation.
Both validation and runtime use the same declared-product index. The version bump
also covers formerly ambiguous selectors that now resolve: `lightcurve.points`
and `lightcurve.forced_photometry_points` ignore Fink's rate/colour/feature-only
products; qualified array selectors likewise ignore sibling payloads whose mappings
cannot produce their array. `lightcurve.magnitude_rate_points` still needs a
producer qualifier when both native rate methods are available. Native and derived
products both declaring the selected array remain ambiguous. Older workflows/runs
load unchanged, without a new refusal.

`with measurement` uses `GetMeasurementStep` and provider-local `get_measurement`
recipes for the broker's existing per-epoch observations, including supplied limits.
It shares the existing retrieval, binding and material-lineage owners. Optional
forced calls follow the lightcurve policy. No recipe means unsupported acquisition;
incidental measurement predicates retain their existing scheduling. Measurement
record counts remain open; the audited detection-count rules below apply only to
eligible lightcurve populations. ALeRCE/LSST retains forced-only measurement epochs
and own-epoch forced values on detections without merging them with the forced
series product. LSST precovery arrives through alerts after discovery and depends
on retrieval time; missing magnitude/flux is never an ordinary limit flag.

An ontology-valid `fetch <product>.<component>` records qualified semantic references
in the Get's `required_components`. The existing resolver promotes every producing
call within that product's own recipe, without changing declarations or importing
another operation's calls. References strengthen matching unexecuted Gets; completed
continuation prefixes stay immutable. Required empty successes keep the object;
existing receipts can prove an empty requested array transiently, without adding
Portfolio fields or fabricated records. Missing/malformed arrays and normalization
loss are not empty evidence. Scalar values keep their existing existence semantics;
container existence asks for supplied content. Sibling arrays are distinct, while
multiple records carrying the requested array remain ambiguous. Unrestricted
nonempty histories remain open; only the audited detection subsets can close count
bounds. Empty component metadata is omitted from serialization;
nonempty metadata requires version 3, preserving older workflow wire formats.

Initial measurement, product and classification conditions may
schedule missing evidence through existing Get recipes before a whole-condition
Filter and latest. Multi-source discovery proves each origin/broker pair through
the same population and material checks as single-source discovery. The existing
Search/Get/Filter IR retains each pair's native superset plus the full question;
the planner verifies that correspondence before realizing source-specific calls.
Only
automatic Gets carry optional `evidence_for`, a later initial Filter index; explicit
requirements win without duplicate acquisition and retain strict failures. One
candidate's unavailable automatic evidence is excluded with a bounded route warning;
failure for every requested candidate and execution limits remain fatal. Get and
Confirm acquisition share the same execution owner; Confirm behavior is unchanged.
Existing bound-call receipts reconstruct exclusions on replay without new result
fields. Marker indices survive continuation; unset markers are omitted. This field
requires version 4, and every subsequent stored-shape change gets a new version.
Automatic classification uses the existing classification recipe: every
required call must succeed for the candidate, even when another method returned a
supporting label. Successful empty material stays unknown. Existing producer/channel
and method-selection guards remain; native scalar discovery retains its residual
boundary when it already supplies the condition. A search previously
unable to evaluate its initial material may schedule these Gets before the initial
Filter and attached Confirm. Confirmation capability checks still validate each
voter's own recipe, and confirmation acquisition stays strict. Already-admitted
search and lookup confirmation retain their existing proposition behavior; lookup
questions do not acquire an additional source-broker condition. Collection voting
and unbounded, unaudited taxon discovery remain outside admission.

An abstract-family request expands deterministically into supported concrete Gets
using the supplied capability graph and candidate origins. Identical explicit or
continued requests are deduplicated. Deferred members are not activated, an empty
expansion fails, and admitted required-call failures are not silently skipped.
Family-level producer/method restrictions and predicates are rejected rather than
distributed across heterogeneous children. `$is` expresses transitive family
membership without copying fields; abstract containers cannot be instantiated.

The recipe interpreter currently inspects IR field/operator contracts through
lazy imports in `data_layer/runtime/recipes.py`. This is an explicit, bounded
schema bridge, not another workflow implementation. The dependency graph is not
strictly acyclic. Relocating that compiler requires preserving one implementation
and graph behavior; do not duplicate IR schemas or add a coordinator to hide it.

## Scientific invariants

- Preserve semantic IDs, upstream assertions and original evidence. Keep ontology
  levels as declared by the ontology, including the survey container's L7. The
  old L0-L3 directory sketch is historical rather than the package map.
- Candidate identity is survey plus object ID. Catalogue context does not become
  candidate classification just because it contains a class label.
- Required evidence precedes whole initial-condition evaluation; admitted global
  `latest` follows initial selection. A later `filter` does not refill a population.
- Candidate filters select objects; measurement display controls select plotted
  values. Neither deletes evidence from a surviving object.
- Compare label/metric on the same assertion. Missing evidence is unknown, not a
  positive NOT result or a quorum vote. Confirm counts explicit voices, not proven independent methods.
- Stage selected IDs for downstream requests and finalize immutable material views
  afterward. Execution reuse does not erase scientific Step occurrences.
- Fresh and reused targetless enrichment extend only the source candidate
  population; complete physical responses remain available as execution evidence.
- Keep exact time bounds and resolved clocks. Pagination caps fail explicitly;
  there is no DSL 24-hour cap or permission to silently truncate.
- Probability, raw score, rank and observation/production/retrieval times are
  distinct. Scaling a score does not calibrate its scientific meaning.

### Predicate and confirmation scope

Each exact `(record noun, producer, channel)` selector has one assertion witness
across the whole Boolean expression, including mixed summary/classification
conditions. Different explicit selectors can have different witnesses. If native
pushdown consumes one condition but leaves another on the same selector local,
retain the original predicate as residual: server object selection does not
identify its assertion witness. Required projected material must prove that
residual can be evaluated before execution.

For ordinary scalar comparisons, missing/null/nonfinite values, incompatible types
and nonscalar operands are unknown. Numeric strings are not coerced and booleans
are not scores. Only established True selects or votes. NOT preserves unknown.
Explicit NOT EXISTS checks all matching records in the current material view; a partial record cannot
prove absence if another supplies the field. This is not evidence of absence at
an unqueried provider or proof of retrieval completeness.

Version 8 admits discovery origin/broker lists and lookup broker lists. A lookup
names exactly one survey; stored canonical source lists retain their meaning.
Lowering writes the explicit Cartesian product into existing Step.sources; every listed pair must
plan, and failures name that pair. The existing normalization owner merges only
matching survey/object IDs, retaining all broker assertions and execution evidence.
Version 9 adds optional `EndpointPlan.discovery_evidence_from`, omitted when empty.
These earlier same-survey/broker discovery-plan references qualify a candidate
input; they are not a fourth dependency mode. The existing exclusive dependency
check remains, with an additional rejection of discovery evidence plus whole-call
execution reuse. Earlier runs load and continue without adding these references.
Exact, exhausted searches may settle misses only with complete native temporal
membership on the declared mode; supersets require shared evidence top-ups.
Discovery hits retain whole-headline verification. Completed classification
receipts are shared with confirmation; unacquired budget-limited evidence remains
unknown with bounded diagnostics. Replay resolves the same decisions from stored
receipts and never calls providers. Cross-pair `latest` remains one global ranking
of confirmed survivors, using the original discovery recency and each pair's
existing admission rules; this does not grant LSST routes a new temporal contract.

`result.found_by(portfolio)` reads the discovery occurrence's own root executions.
Later enrichment, confirmation and evidence calls never add discovery credit.
An individual discovery stream cannot be reused as evidence for a same-survey
union containing objects found only by another stream. With multiple explicit discovery brokers,
omitted confirm via lowers exactly like their explicit broker list, with no
producer voices; bare confirmation keeps its existence meaning, and unqualified
classification conditions use headlines. A single discovery broker still requires
via. Compatible older explicit-source workflows retain their version; default
confirm in an older continuation requires recompilation. A headline-taxon condition
targeting an empty headline inventory is admitted with an always-unknown plan
warning; it never becomes support, including under NOT.
On continuation, prior headline warnings remain pinned with the completed prefix;
only new acquisitions or assessments consult the current classifier inventory.
Local filters over prior material do not reload policy. Exact-search absence and selective top-ups share discovery receipts; cross-pair
latest ranks the resulting candidates globally. The declared newest-first walk
and its version-10 receipt are described above. No IR operations or runtime
layers are added; optional predicate-binding `params` is the approved declaration
extension described above.

One authored confirmation condition survives intervening material requests,
initial selectors and view ordering. Filter, Match or an earlier Confirm ends
attachment; a new API fragment does not inherit a prior call's proposition.
Different canonical conditions in one confirmation stage are ambiguous and rejected;
repeated identical conditions are not. A bare Confirm asks about existence.
Each voter must prove the whole proposition from its own occurrence-local evidence.

## Shared photometry

`data_layer/presentation/portfolio_lightcurve.py` is the single row extractor for
typed and serialized Portfolios. The upload viewers and investigation adapter
consume it. It expands supported bands/quantities and distinguishes ordinary,
forced and upper-limit evidence, preserving unknown errors and negative fluxes.
An exposure's limiting depth alongside a measured value is retained as record
metadata, not plotted as a fabricated additional non-detection.
Adapters may attach record-local provenance and formatting, not re-parse field
names. Do not mix flux with magnitude on an axis, treat limits as measured
brightest/latest magnitudes, discard valid zero coordinates, or manufacture
records. Keep original evidence accessible through the inspector.

## Retired code and compatibility

The old executable `core.schema`/`core.orchestrator`, SMBBH pipeline, broker adapter
implementations and global capability-string loader are retired. They maintained
a competing IR/API route disconnected from the public facade. Source is retained
in Git history. Clients of those prototype classes must use `alertissimo.api`
or the canonical data-layer interfaces.

Old import paths under `core/portfolio`, `core/brokers/execution` and the remaining
registry shims still alias the exact canonical objects. They are compatibility
imports, not engines. Do not reconstruct the removed broker factory behind them.

## Functional priorities

[Next functional work](docs/next_functional_work.md) owns the implementation IDs,
current/target states and completion criteria. The reviewed headline selection and
finite vocabulary policy is recorded in [classification headline policy](docs/classification_headline_policy.md).
It is integrated as stored `classification@headline:<broker>` records. Shared
presentation reads the stored result; it never derives scientific fields. Normalized
Confirm composes its own classification recipe evidence per broker before voting.
Continuation preserves finalized prior material and its pinned policy interpretation. Fresh ALeRCE/ZTF classification retrieval
now supplies broker-selected LC and stamp summaries alongside all probability
versions through its existing declarative recipe.

Provider-local `classifiers.yaml` files (schema 2) own per-classifier vocabularies,
kinds and selection rules. The separate ordered `headline` list owns precedence;
inventory order does not. Reviewed candidate rows can support a taxon; catalogue
and unreviewed rows cannot. Conditional models, filter tags and score-only entries
cannot be headlines. Both ANTARES pairs have empty headline lists. C2 covers all
sources named by current mappings/captures, including embedded Fink assessments
without changing their record ownership. Score annotations and tag membership
do not become categorical candidate evidence. DeSoto's existing mapping interface
remains unverified, and ANTARES captures do not establish Superphot+ input survey.
Inventory producer identifiers use the existing record-builder semantic slug
normalizer; raw names stay in descriptions, and C5 normalizes listings identically.
Shared reviewed YAML rows retain model-specific vocabularies and parent meanings.
Six ALeRCE branch classifiers are conditional; anomaly verdicts remain filter tags.
Version 6 materializes each native classification record's own reviewed taxon and
status. Supplied best wins over explicit rank 1; selection never crosses records,
versions or producers. Qualified native taxon uses semantic slugs; unqualified
taxon remains headline-only. Conditional input-survey proof remains mandatory.
Native and headline policy digests cover only their owning classifier entries
(and the headline list for headlines) plus used taxonomy nodes and ancestry.
Raw values, immutable record/view history, edges and execution attribution are
preserved; stored interpretations are not reloaded by presentation/continuation.
Older workflows referencing native derived fields, producer-qualified best
containers or classification interpretation digests must recompile with version 6.
Version 7 adds optional Source.producer only on Confirm sources, omitted on
the wire when unset. Explicit classifier voices use their own reviewed native
assessment and keep the candidate survey. A classifier absent in that survey
abstains, even if another candidate survey admits it. Voices from one broker share
classification acquisition and are not independent opinions. Compatible older
broker-only workflows keep their meaning; producer voices in older workflows
require recompilation. Reviewed positive headline equality can narrow ALeRCE/ZTF discovery:
classifier-local reviewed labels form a native class union through existing
non-exact bindings, merged by survey/object ID. Shared classification retrieval
and the whole original local condition verify every survivor before confirm/latest.
Fink/ZTF remains deferred for historical-index/latest-headline misalignment;
ALeRCE/LSST remains deferred for native/headline-version alignment. The classifier
policy guide records the per-route audit and native rank-1 contract. This uses
existing Boolean IR and Search/Get/Filter operations without a version bump.
The same owner admits named ALeRCE/ZTF LC/stamp and BHRF forced-photometry model
taxon discovery under their reviewed rank-one label contracts. Labels belong to
the named model, without headline precedence. BHRF's qualified binding supplies
its case-sensitive native classifier name through existing constant params; the
generic class binding remains the fallback for other producers. Conditional and
unaudited models stay bounded. See the policy guide's dated native route audit.

The weekly/manual classifier audit is an operational tool, separate from offline
test CI. It reuses existing classification recipes, compares confirmed listings
and finite probes, and reports drift in one rolling issue. Only complete listings
establish removals. Safe additions go to draft PRs as unreviewed rows; reviewed
meaning, versions and headline precedence are never changed automatically.
Unknown-kind classifiers remain issue-only, with three-label headline suggestions
marked for kind review and carried forward even when later probes omit them.
No kind is guessed and no PR auto-merges. The classifier policy guide owns the
[credentials, probe coverage and review procedure](docs/classification_headline_policy.md#10-drift-checks-weekly-audit-and-review).

- Headline normalization maps selected native labels to ELAsTiCC code sets plus a
  reviewed local extension. Explicit ancestry gives support/opposition/unknown;
  aliases resolve once into strict frozen IR tuples that never reach pushdown. `best` does not choose a scientifically strongest cross-broker result.
  Prefer the broker-designated headline; use the reviewed Alertissimo method
  default where designated. Keep native outputs, scope, conflicts and alternatives.
  No cross-method score comparison or additional probability threshold is used.
  Confirm retains broker-local evidence and counts each explicit voice at most once.
- Catalogue coverage is a major workstream. Extend existing debt/audit machinery,
  mapping every scientifically established field possible and correcting existing
  meanings. Preserve catalogue-source scope and producer/channel attribution.
- Complete semantic discovery and uniform within/first/last/latest behaviour.
  Native and complete local realizations may differ; population and meaning may
  not. A missing recipe is an implementation gap, not provider impossibility.
- [Collection predicates](docs/dsl_collections.md) use ontology path parameters,
  relative element paths, filtered aggregates and parenthesized quantifier bodies.
  Extend existing semantic-model/expression/IR owners rather than add an engine.
  The ordered ontology reader retains array items and scoped parameter domains;
  syntax/IR adds scoped aggregates and quantifiers. Local evaluation extends the
  existing normalization predicate owner with ranges and Kleene quantifiers.
  The existing capability validator/planner admit filters from guaranteed preceding
  required-call outputs and projections, preserving origin and classifier scope.
  Static product ambiguity uses occurrence-local/inherited material. Initial
  collections can use scheduled Gets per candidate origin/broker pair before latest;
  unsupported populations or unproven material still fail admission after item
  4a's closeout. Collection confirm is rejected. Scalar continuation retains its
  version; collections require 2. Ambiguity uses existing StepRun warnings,
  surviving rejected candidates, serialization and immutable continuation.
  Recorded initial-evidence abstentions, budget-unknown top-ups and receipt-backed
  recency fallback warnings are retained; other acquisition warnings still block
  continuation. Physical audit projection follows the
  material decision rather than re-evaluating collection fragments. Synthetic
  transient evidence exercises complete bounds. Existing ZTF material detection
  proofs plus raw-row/normalized-point accounting can close detection-only counts
  for ALeRCE, Lasair and ANTARES. Batch parents and global source indices stay
  identity-bound; unknown/lost rows withhold closure. Delivery is separate immutable
  RecipeCall metadata: g/r for ALeRCE/ANTARES, g/r/i for Lasair. Empty histories can
  supply scoped zero-count receipts without fabricated records. Proof inspection
  never invokes lazy getters. Mixed nonempty totals, extrema, measurement and LSST
  completeness remain open. Required-component receipts independently prove explicit
  empty arrays; no persisted result fields are added.
  No Portfolio/result schema or runtime layer is added. WorkflowIR carries
  `dsl_version`: new construction uses 44; unversioned serialized IR loads as 1,
  and newer versions are refused. Existing version-1/2/3/4 workflows retain their
  versions, except the refused pre-version-5 combination of confirm and latest;
  `get_measurement` requires 3 and cannot implicitly upgrade continuation.
  Route delivery and collection completeness are
  separate evidence; observed bands establish neither the full domain nor completeness.
- Preserve measurement/product/display boundaries. Non-detections are measurements;
  missing flux alone does not establish one, and limiting depth alongside a value
  is not another observation.
- Cutouts follow the higher-priority scientific work. Optional `as p` bindings and
  on-demand FP computation remain deferred. The component rule retains Portfolio
  nouns and preserves automatic supplementation when no component is required.

The [field coverage contract](docs/provider_field_coverage.md) owns the audit
checklist and dated targeted-catalogue snapshot. The existing
[discovery guide](docs/discovery_integration.md) remains the implementation support
baseline. Neither a mapping nor an admitted plan is live acceptance.

## Fink Rubin Legacy Survey DR8 photometric redshift (version 42)

The Legacy Survey DR8 redshift and uncertainty are available at
`crossmatch@legacy_survey_dr8:fink.redshift.photometric` and
`crossmatch@legacy_survey_dr8:fink.redshift.photometric.error`.
Saved predicates using the former paths require recompilation. A bare
crossmatch redshift predicate also requires recompilation if its workflow
can read Fink Rubin material. Completed receipts retain their original
fields and native values.

## Catalogue producer domains and Gaia source depth (version 17)

The existing ordered ontology/domain owner reads `producer_domains` beside the
survey `domains` on the photometry filter parameter. Crossmatch quantifiers use
the referenced catalogue producer; native products retain their survey domain.
The shared IR/domain helper serves validation and normalized evaluation, with
no band inference from delivered values and no union of incompatible producer
domains. Missing declarations are explicit; empty declarations never fall back
to survey bands. Gaia DR3 declares G/BP/RP/Grvs on both ANTARES pairs.

ANTARES Gaia source mappings use the reviewed source-only quantities, native
instrumental flux units and corrected mas-to-deg angular uncertainties. Ontology
descriptions stay generic; per-field mappings own catalogue definitions,
algorithms and percentile conventions. Source DSC outputs have short `dsc_*`
prefixes and never populate source `best` or candidate headlines. Version 17
requires recompilation only for affected historical Gaia references or catalogue
filter quantifiers; other old workflows preserve their version. Receipts are
never migrated. The [Gaia source contract](docs/provider_field_coverage.md#antares-gaia-dr3-source-depth-version-17-5-december-2026)
records coverage, renames, units and fixture evidence. Later catalogue changes
remain separate PRs.

Version 18 names ANTARES's Gaia variability source output `catalogue`, with its
native class and method and no source-best selection. Bailer-Jones geometric and
photogeometric posterior distances remain separate estimates in pc; unverified
upper-bound aliases were initially kept in the ledger. Version 19 maps the accepted
case-disambiguated CDS upper bounds in pc, guarded by frozen quantile-order tests.
The frozen distance payload is ZTF-only.
The shared semantic-path owner lists retired output spellings with their
producer/channel scope, replacement and introduction version. Compilation,
component checks, collection validation and result ordering use that owner, so
retired names cannot fall through an ontology wildcard. Historical workflows
touching the renamed output require recompilation; unrelated workflows retain
their version and completed receipts are never migrated. See the
[variability and distance contract](docs/provider_field_coverage.md#antares-gaia-variability-and-bailer-jones-distances-version-18-5-december-2026).

Version 19 reviews AllWISE on both ANTARES pairs: profile-fit magnitudes are
`psf.mag`, instrumental flux is `flux.native` in DN, standard apertures remain
separate, and native flags retain their documented interpretation. AllWISE bands
are W1/W2/W3/W4, independently of candidate survey and observed values. Old
AllWISE generic-magnitude references require recompilation; unrelated historical
workflows retain their version and receipts. New DSL filter quantifiers reject
an explicit empty producer domain with the producer's name. Historical empty-domain
predicates still load and replay to unknown. See the [AllWISE contract](docs/provider_field_coverage.md#antares-allwise-depth-version-19-5-december-2026).

Version 20 reviews 2MASS PSC on ANTARES/ZTF; no reviewed LSST payload is declared.
Primary magnitude errors now map native combined total `*_msigcom` values, with
F/U/X flags suppressing invalid uncertainties. Only affected older ZTF uncertainty
references require recompilation; other historical intent and receipts retain
their values and version. Source bands are J/H/K, and the position error ellipse
keeps arcsec axes and degrees East of North. AllWISE standard-aperture limits use
bit 32 independently of the band's primary limit flag; `sigra` stays ledgered
because the on-sky projection convention is not explicit in the checked source.
See the [2MASS and AllWISE delta contract](docs/provider_field_coverage.md#antares-2mass-psc-depth-version-20-6-december-2026).

Version 21 reviews GSC source context on both ANTARES pairs. The source identity
uses the public `hstID`, after a collision check across all six frozen rows;
there is no fallback to the internal `gscID2`. Historical intent referencing an
affected crossmatch identity requires recompilation; unrelated version-20 intent
still loads, and completed receipts retain their original IDs. GSC declares
U/B/V/R/I/J/H/K/Jpg/Fpg/Npg bands independent of candidate survey and delivered
values; null J/H/K placeholders remain unknown. Native morphology and flags
describe the source, with no source `best` or transient vote. The unverified
position-angle convention stays ledgered. See the
[GSC coverage contract](docs/provider_field_coverage.md#antares-gsc-depth-version-21-6-december-2026).

## Fink classification producer split (version 26)

Fink science module names now own the native model records: random_forest_snia,
snn (both questions share one producer), kilonova, microlensing, superluminous,
anomaly_detection and cats. The broker composite retains `classification@fink`
best. Embedded catalogue labels use the matched-source assessment. Producer
qualifiers distinguish assertions: two questions in one SNN record share one
witness, while explicitly different producers are independent witnesses.

Blazar diagnostics, is_transient and ELEPHANT image tests are native-name summary
features, without fabricated class labels or a new feature product. Native
Fink science package and broker versions stay in provenance; a software package
version is not a claimed training checkpoint. CATS's captured 8.52.0 science /
5.0rc0 broker contract explicitly supplies a class argmax and maximum probability;
normalization preserves those numbers and does not reconstruct other classes.
Other scores keep their measure and unresolved contest metadata.

Classification recipes retain every required targeted material call. Named
producer support is proved by the required output union, allowing complementary
calls to return different static producers. Every call still needs classification
outputs and direct target proof; an unproved dynamic producer cannot supply a
named classifier. No provider-specific planner branch or recipe shape is added.
Changed historical paths and affected broad assertion/summary counts require
recompilation; unrelated older workflows and completed receipts remain intact.
Shared classification presentation handles contests and continues to display
historical assessment spellings from stored material.

PR 2b (v27) materializes assessment taxa from reviewed producer vocabularies.
Its v28 follow-up uses the same normalization owner to materialize
`contest.<positive>.taxon` for delivered contests with known positives.
The qualifier `within` stays in the inventory. These taxa describe the output
targets and do not select a class or establish membership.

## Matched-source catalogue labels (version 29)

Matched-source labels use `crossmatch.classification.assessment.catalogue.class`.
The Fink Gaia DR3 variability catalogue's class uses the same output. The
catalogue producer and delivering broker remain on the crossmatch qualifier.
TNS reports about the candidate keep their separate `classification@tns` record.
Stored workflows with affected selectors require recompilation. Persisted
material keeps the field names recorded at acquisition.

## Classification remodel foundations (version 25)

The classification core owns `taxon`, preserving `best.taxon` and allowing each
assessment's reviewed target. The new `contest.<positive>.<reference>` container
holds native probability/score measures. Contest vocabulary rows use a
`positive.reference` label and `positive`/`within` taxon sets instead of `codes`;
reference means within minus positive, and probability means P(positive | within).
No taxon codes are copied onto the reference node. Unresolved task/checkpoint
domains remain unreviewed, and score-only contest metadata cannot become a
categorical headline, discovery label or default confirmation voice.

Taxonomy code 0 resolves, everywhere, to the union of every dictionary root and
its descendants, including future roots. Meta's stored numbering and children
are unchanged. Local Star (1200, non-variable stellar source) and Galaxy (1300)
are Static children, explicitly marked as Alertissimo extensions. Older intent
using code 0 requires recompilation; unrelated older workflows still load.

Summary features have native-name leaves at `feature.<name>` (multi-band) and
`photometry.<band>.feature.<name>` (band-specific), with extractor/version in
provenance and units in mapping descriptions. `crossmatch.transient.classification`
reserves the association hypothesis separately from source classification.
The new container namespaces refuse affected pre-25 intent with the recompilation
remedy. These foundations do not move existing producer records, mappings or
completed receipts.

## Paired contest quantifiers (versions 31 and 32)

Paired `any` and `every` bind delivered contests on one assertion. The body is
evaluated locally and can test the pair's probability or score alongside its
positive taxon. Paired `every` requires a named producer and uses the same
assertion ambiguity rule as `every {output}`. Both return unknown on an empty
domain. See [collection predicates](docs/dsl_collections.md).

## ANTARES catalogue closeout (version 24)

The query-context leaf `separation.from_search_center` is retired. NED
`Distance_arcmin` and Fink cone `v:separation_degree` remain raw specialist detail;
none becomes `separation.total` or a transient association separation. Affected
intent requires recompilation; unaffected older workflows and completed receipts
retain their versions and fields. GSC Dec proper motion/error map in mas/yr on
both ANTARES pairs after the 2.4 metadata check; RA's cosine convention, the
pixel scale and an East-of-North shape orientation remain unestablished.
2MASS `pts_key` and Gaia variability `solid` are bookkeeping, never source IDs.
NED aliases remain unestablished pending a live capture. See the
[closeout contract](docs/provider_field_coverage.md#antares-catalogue-closeout-version-24-6-december-2026).
The classification remodel is covered above. ANTARES locus-level features are
tracked in the separate non-catalogue pass.

## NED source context (version 23)

ANTARES/LSST maps the reviewed NED subset in the existing crossmatch record:
foreground extinction/reddening, unbanded magnitude, native morphology,
heliocentric radial velocity, CMB Hubble-flow distance and cosmological distance
kinds. Null values remain unknown; distance/scale units require their own known
input. The original search-centre offset stays raw and ledgered after the closeout.
No source best, transient hypothesis or cosmology is inferred. See the
[NED field contract](docs/provider_field_coverage.md#antares-ned-depth-version-23-6-december-2026).

Fixed `photometry.unbanded` is outside all filter domains. Fixed ontology
children take precedence over dynamic children consistently in path validation,
canonicalization and parameter scope resolution. Version 23 refuses historical
intent in the newly reserved unbanded/cosmological/kinematics/morphology
namespaces; unaffected older intent loads unchanged. Completed receipts remain
untouched. ANTARES catalogue depth stops here pending maintainer review.

## Literal parameter spelling (version 22)

ANTARES/LSST's reviewed MILLIQUAS subset adds native B/R magnitude channels and
the `[B, R]` producer domain. The release remains unpinned; `qpct` remains raw
ledger debt, and native source labels never supply candidate headlines or a
selected source `best`. This additive data slice keeps version 22 and the existing
lookup recipe. See the [MILLIQUAS field contract](docs/provider_field_coverage.md#antares-milliquas-depth-6-december-2026).

Version 22 preserves literal ontology-parameter spelling in expressions, including
bands, outputs and other dynamic names. Parsing keeps the input; scope resolution
canonicalizes only fixed ontology keys, including within collection elements.
Producer/channel qualifiers canonicalize to lowercase slugs when parsing DSL;
literal path parameters retain their native case. Normalization
preserves `{output}` case while retaining punctuation-to-underscore sanitization;
producer slug normalization remains unchanged. Thus ALeRCE's vector uses
`assessment.SNIa`, while Fink's declared lowercase outputs retain their names.
Result-view ordering uses the same reference resolution, without execution sorting.
Historical workflows with literal band/output components, or possibly folded
other parameter values, require recompilation from DSL text. Fixed paths and
unfolded parameter placeholders keep their version; completed receipts are never
rewritten. A vocabulary-backed spelling hint is a warning, never a case-insensitive
alias or a change in admission. The showcase includes literal Gaia/AllWISE bands.

## Quantity paths (version 16)

A scalar bracket leaf may carry metadata children: `redshift` and
`redshift.error`, `distance.estimate.geometric` and its `.modulus`, or
`position.ra` and `.error`. Reusable scalar roots participate in `$ref` composition
through the existing SemanticPathModel. Quantities have no `.value` wrapper;
`_classification_core.value` is a measure kind and remains unchanged. Qualifiers
are children rather than `_error`/`_unit` suffixes. Mean error and error of the
mean remain separate quantities, at `.error.mean` and `.mean.error`.

WorkflowIR checks retired references before validating collections/components,
with an explicit recompilation remedy; the semantic-path owner prevents wildcard
fallback from accepting retired names. Only workflows touching changed paths or
the collapsed containers' former presence semantics require recompilation.
Other older workflows keep their version and load unchanged. Result-view
ordering stays outside execution and rejects retired expressions too. Historical
records and completed receipts are never rewritten. The full per-pair rename and
fixture-equivalence report is in the [field coverage contract](docs/provider_field_coverage.md#quantity-naming-consistency-version-16-5-december-2026).

## Temporal comparison scales (version 15)

Request time-encoder options and `selection_bindings.latest` declare `time_scale`
(`utc` by default; `tai` only where the route audit establishes it). The existing
TimeSelectionRealization retains that scale. EndpointPlan stores
`recency_time_scale` only for TAI, so replay, latest walks, cutoffs and global
ranking across surveys use the original source clock. Older compatible runs keep
loading with UTC defaults; newer runs are refused by older runtimes.

The shared temporal transform converts bounds and comparison keys only. Delivered
MJD fields, numeric predicates and presentation values stay raw. TAI conversion
uses Astropy's explicitly opened bundled leap-second table, with IERS downloads
and leap-second URLs disabled. A locked conversion replaces external ERFA leap
rows with bundled rows, then restores ERFA/config state. Coverage is checked
against the represented instant and bundled expiry, never today's date. Beyond
coverage, fail explicitly and require an astropy-iers-data update; never silently
extrapolate. Historical replay therefore does not expire with wall-clock time.
No provider switch, new clock service or parallel temporal evaluator is added.

Lasair/LSST uses paged SQL object extrema for first/last and latest. Default
within acquires singular identified histories, and checks their independently
reported source count before accepting a completeness claim. Latest cone coverage
resolves the existing mapped identity collection inside the native object wrapper;
the required SQL summary's declared scale owns recency. Execution and replay use
the same graph-backed checks without new persisted fields. Fink/LSST temporal and
latest admission is reviewed as blocked by its hidden per-pixel cone cap; existing
ID-bounded queries remain available. Fink/ZTF's remaining temporal/latest route
has the reviewed pixel-scan and configured object-history limits too. Plain cones
remain admitted with fixed caveats. ZTF declares `n=10000` as the production-tested
mitigation, never as proof of completeness. LSST uses its permitted default of
100; the previous 1000 was rejected upstream. The dated inventories record the audits.

Both ANTARES surveys reuse complete native iterators plus singular identified
source histories for coordinate-scoped discovery and temporal/latest cones.
The client iterator ceiling uses the default automatic page size multiplied by
the page allowance. Both search routes fail at 3,000 loci under the packaged
policy. The count is per execution, before survey filtering or deduplication.
LSST Elasticsearch identity scoping uses the indexed array field corresponding
to the mapping's existing first member; a numeric array index is never an
Elasticsearch field.
Complete mixed-survey cone recipes add a local mapped-object identity guard.
The same-locus history supplies detection membership, first/last reductions
and recency on its declared clock: ZTF UTC, LSST TAI. Mixed-survey index update
order is not a walk claim. No persisted fields or scientific thresholds are added; the dated route inventory pins the
client artifact, raw capture and execution policy.

Endpoint `output.warnings` holds fixed, single-line caveats, validated both by the
endpoint registry and graph loader. The known-prefix catalog and validator live
in `data_layer/execution/models.py`. Bound calls carry immutable warning strings;
successful execution, including an empty response, records each distinct caveat
once per route and step in existing `StepRun.warnings`. No payload conditions,
templating, provider branches, persisted fields or version bump are introduced.
Only the two Fink cone endpoints declare caveats. They do not affect results,
admission or errors; continuation preserves the returned population and its
caveat without rediscovery. Other acquisition warnings retain their existing gate.

## Verification

Choose tests by changed owners. Presentation changes need both UI paths, scientific
edge cases and frozen-fixture checks; provider changes need declaration validation
and native/local population equivalence; orchestration changes need predicate,
lineage, reuse and continuation regressions. Run package checks when packaged
modules/resources change. Final CI must correspond to the implementation merged.

AppTest does not execute editor JavaScript in a browser. Planning is not provider
acceptance. Keep empty, unavailable, policy failure and nonempty PASS separate,
with the tested SHA and actual scope. The user performs pushes/PRs/merges; provide
copyable commands and reviewable bundles rather than mutating GitHub through tools.
