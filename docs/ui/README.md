# Alertissimo DSL — UI builder guide

Generate the existing DSL and validate it through the backend. Blocks are editing
aids; canonical WorkflowIR, ontology and capabilities own scientific meaning.
Keep the generated text visible and editable. Do not maintain another provider
matrix, query model or executor in the UI.

## Validation levels

1. Parsing accepts the surface syntax.
2. Semantic/capability checks establish known references and admitted operations.
3. Lowering and offline planning establish a runnable physical workflow.

None proves provider availability or successful execution. Prefer the public
facade, which composes these checks without provider calls:

```python
from alertissimo.api import validate_dsl
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph

graph = build_capability_graph()
validation = validate_dsl(text, graph=graph, continue_from=None)
# Inspect is_valid, is_runnable, parse_error and lowering_error.
```

Use the same visible parent execution for validation and execution of a fragment.
Explicit `None` requires a complete fresh program; an explicit `DSLExecutionResult`
continues that result. Omitted `continue_from` retains compatibility active state
and is unsuitable for selecting a UI editor's parent. Failures retain the last
successful view; replacing a parent clears old descendant results.

Low-level parser, semantic/capability reports and compiler diagnostics remain
available for block feedback. `validate_surface_semantics` reports severity, code,
message and clause index; capability checks distinguish supported, unsupported,
deferred and not_applicable with source evidence. `SurfaceLoweringError` retains
code/clause metadata. Suggest providers/fields from those owners, not endpoint
names or physical parameters.

## Candidate population and clauses

`from` on the initial candidate statement means survey; `via` means broker:

```text
objects from lsst, ztf via alerce
inside (150.124522, 0.877582, 300arcsec)
match on position inside 1arcsec
fetch lightcurve via fink
```

Match retains candidates participating in a successful relation; only survivors
feed later retrievals. Named lookup uses the same canonical pipeline:

```text
object ZTF21abfmbix from ztf via alerce
fetch classification via alerce
```

Lookup does not admit initial inside/within/latest. Continuation cannot change the
initial population or its constraints; use later `filter` and retrieval clauses.

| Intent | Surface form |
| --- | --- |
| Spatial selection | `inside (RA, DEC, 5arcsec)` |
| Temporal selection | `within 7d`, `first within 7d`, `last within 7d` |
| Global latest | `latest 10` |
| Initial condition | `where <expression>` |
| Later candidate refinement | `filter <expression>` |
| Material | `with <record noun> via <broker>` |
| Matching | `match on position inside 1arcsec` |
| Display ordering | `order by <expression> [asc\|desc]` |

Emit explicit angle units (`arcsec`, `arcmin`, `deg`). Unitless angles may parse
but do not lower safely. Temporal/latest admission differs by route; consult the
[discovery matrix](../discovery_integration.md). In particular, Fink cone latest
is deferred. `order by` is display intent, not a candidate-selection Step.

```text
objects from ztf via alerce
inside (124.87996, -6.02050, 1arcsec)
latest 10
fetch classification via fink
filter classification@snn:fink.contest.supernova.all.probability >= 0.5
```

Here the explicit later filter refines the selected latest population and never
refills it. An initial `where` instead precedes global latest evaluation, even
when required evidence must first be retrieved. Its placement among initial
clauses is declarative; `where`/inside/within/latest after an explicit `filter`
are rejected. Unbounded or unproven evidence dependencies defer before calls.

Multiple retrievals accumulate material for each candidate:

```text
objects from ztf via lasair
inside (124.87996, -6.02050, 5arcsec)
latest 1
fetch lightcurve via fink
fetch lightcurve via alerce
```

## Predicates and qualifications

Comparisons are `=`, `!=`, `>`, `<`, `>=`, `<=`; combine them with AND, OR, NOT,
exists and parentheses. Keywords are case-insensitive. Indentation is cosmetic;
newlines and a trailing colon do not imply grouping, scope or AND.

```text
classification@fink:fink.best.class = "SN candidate" AND classification@snn:fink.contest.supernova.all.probability >= 0.5
```

References have the forms `record.field`, `record@producer.field`, and
`record@producer:channel.field`. A measurement producer is normally the survey;
a classification producer is its method, not automatically a survey or broker.
Suggest actual mapped fields: Fink's named probabilities are not a generic
`best.probability`. Unknown evidence stays unknown under NOT. Class/metric
conditions on one selector require one assertion witness; qualification does not
calibrate different methods. Candidate filtering retains other survivor evidence.
The two explicitly different producers in the example may use different native
assertions. Two conditions on the same SNN producer still need one SNN assertion;
the model split does not allow borrowing values from different rows of that model.

## Products: fetch and derive

A product either comes from a broker or is computed by Alertissimo, and the two
have different clauses:

```text
fetch PRODUCT[.COMPONENT] [from PRODUCER] [via BROKER, ...] [where CONDITION]
derive PRODUCT [using METHOD] [within WINDOW]
```

`fetch` takes Portfolio record nouns or admitted family members. Typical nouns are
summary, measurement, classification, crossmatch, lightcurve and data_product.
Recognition alone is not retrieval support: `fetch forced_photometry` and
`fetch cutout` are refused, because forced photometry is a component of a
measurement or a light curve (`fetch measurement.forced_photometry`) and a cutout
is a data_product type. Spectrum requires an actual admitted retrieval. `using`
belongs to `derive`; on a `fetch` line it is refused.

`fetch enrichment` expands to supported concrete retrievals using the supplied
graph; unsupported or deferred members do not become enabled. Family-wide
predicates and producer/method restrictions are rejected rather than copied onto
unlike children. See [architecture](../../ARCHITECTURE.md) for family and
required-call rules.

`from` in a `fetch` line is contextual: classifier for classification, catalogue
for crossmatch. It never changes the candidate survey, so
`fetch lightcurve from ztf via fink` does not select ZTF candidates.

A scoped condition follows its `fetch` line inline or on the next line:

```text
object ZTF23aaklqou from ztf via alerce
fetch classification from lc_classifier where best.class = "SN" and best.probability >= 0.5
```

Use `where` without a colon. It attaches to the clause it follows: the search,
`fetch`, `latest` or `confirm`. Use `filter` for a separate stage. A condition
may test a product that no earlier line fetched, and Alertissimo then fetches it;
the interface and the program generator nevertheless write the `fetch` line
before the condition, so that every program shows where its values come from and
keeps its meaning if that convenience changes. A condition on a derived product
(`<product>@<method>:alertissimo`) needs its `derive` line before it.

Every retrieval product accepts a broker list drawn from the candidate's brokers.

```text
object ZTF21abfmbix from ztf via alerce, fink
fetch classification via alerce, fink
```

The list requests each broker's material; it is not quorum. An inline condition
is scoped wholly to one listed broker at a time and those alternatives are ORed.
A class at one broker and score at another cannot jointly witness that condition.
Explicitly qualified references retain their qualifiers. Duplicate brokers fail;
unavailable/ambiguous members are not silently dropped. Use Confirm for quorum.
A `from` model applies to every listed broker; it does not define model aliases.

## Deferred syntax and future work

`ranked by` is retained in grammar and code as an unscoped mechanism for possible
future custom ranking, outside the beta DSL. Validation rejects it. Beta ranking
uses two existing clauses: `derive <product> using <method>` derives a separate
`@alertissimo` product, then `order by <attribute path> asc|desc` sorts by one of
its attributes. This requires a registered, executable derivation method; it does
not admit arbitrary method names. Keeping only the best N by score is post-beta.
Named element bindings, general expression arithmetic, nested aggregates,
temporal match, multi-messenger match and top-N selection by score are post-beta.
Nested quantifiers and sibling aggregates remain supported within the existing
scope rules. `latest N` selects by recency; `order by` changes presentation only,
so combining them never selects the N best scores.
NLP generation must never emit `ranked by`. Unsupported selectors,
local construction methods or products must remain visibly deferred/unsupported;
parsing is not execution support. Collection aggregates/quantifiers and optional
element bindings follow the [collection contract](../dsl_collections.md); do not
advertise them as implemented or infer grouping from indentation.

Use grammar for possible next blocks and ontology/capability evidence for legal
values. Show incomplete, supported, deferred and rejected states distinctly.
Physical calls and detailed planning evidence belong in expandable technical
views, not ordinary scientific controls.
