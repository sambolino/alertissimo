# Current developer context

Read [AGENTS.md](../AGENTS.md) and [ARCHITECTURE.md](../ARCHITECTURE.md) for operating
rules and architecture pillars, then the relevant repository procedure.

[Next functional work](../docs/next_functional_work.md) owns stable implementation
IDs 1–11 and their current/target states. Coarse classification, universal best,
catalogue diversity, semantic discovery and uniform temporal/latest selection are
required priorities. Cutouts are the last required feature expansion.

- [Collection contract](../docs/dsl_collections.md): counts/extrema use ranges;
  quantifiers use Kleene logic and exact NOT duality. Membership is branch-local.
  Guaranteed material, occurrence lineage, immutable continuation and non-refilling
  latest remain mandatory. Competing products retain `ambiguous_product` warnings.
  Item 4a now supplies admitted initial measurement/product/classification evidence
  per origin/broker pair before the whole condition, confirmation and latest.
  Components strengthen their own unexecuted Get; they never rewrite a prefix.
  Collection propositions in confirmation remain outside scope.
- Item 4a is complete through #393 plus its docs closeout. Discovery origin/broker
  lists form explicit pairs; lookups name one survey and may list brokers. Every
  pair must plan, with a named diagnostic on failure. Survey/object identities and
  assertions remain separate. `found_by` counts root discovery executions only.
  Default confirm names discovery brokers, never all their classifiers. A lookup
  question remains for its declared voters, without adding a source-broker condition.
- New WorkflowIR uses version 10. Collections need 2, measurement/components 3,
  automatic initial evidence 4, confirm-before-latest 5, native interpretation 6,
  producer voices 7, source lists/default confirm 8, discovery plan references 9,
  and optional walk receipts 10. Compatible older workflows keep their version;
  continuations never upgrade implicitly. The version-5 refusal of older combined
  confirm/latest and version-6 native/digest refusals remain. Versions 9/10 add no
  new refusal of compatible older runs. Older runtimes refuse newer workflows.
- Automatic Gets alone carry `evidence_for`; explicit requirements stay strict and
  avoid duplicates. Failed automatic required calls exclude unknown candidates
  with bounded `evidence_unavailable:` warnings; failed methods never justify
  selecting another model. Systemic outages and ordinary operational limits fail.
  Discovery evidence shares receipts: exact exhausted searches with the declared
  native time proof can settle misses. Supersets require top-ups; unacquired
  budget-limited top-ups stay unknown with `evidence_topup_budget:`. No missing
  evidence becomes support or exact absence. Replay uses stored receipts.
- Newest-first walking requires every stream's explicit `order: newest_first`.
  Simple ALeRCE/ZTF `query_objects` and Lasair/ZTF `query` routes currently claim
  it; unclaimed/composite routes retain complete evaluation then global ranking.
  Native temporal membership is rechecked before evidence or counting a survivor.
  Recency stays frozen to discovery. Lasair uses recency DESC plus ID in the walk
  and identity order for complete scans; ALeRCE buffers complete recency ties.
  `StepRun.latest_walk` stores exhaustion/cutoff and discarded receipt IDs.
  Early-stopped plans cannot settle absence. Discarded calls stay raw audit only;
  temporal checks, views, reuse and replay exclude them. Order violations trigger
  bounded `recency_order_violation:` fallback under the original budgets. Later
  filters and continuation never refill. A single-broker confirm is not rewritten
  as multi-broker discovery; there is no cross-survey merge.
- [Classifier policy](../docs/classification_headline_policy.md): C1–C6 are done.
  Inventories own classifier kinds, vocabularies and sentinels; headline lists
  alone own precedence. Native taxon/status and interpretation digests are scoped
  to their own record/entry/version; unqualified taxon remains headline-based.
  `producer:broker` names a classifier/channel and never overrides origin. Missing
  classifiers in a candidate survey abstain; multiple explicit voices from one
  broker are not independent opinions. Both ANTARES headline lists remain empty.
  Superphot+ input-survey proof and DeSoto meaning remain evidence debt.
- Only ALeRCE/ZTF has an audited native positive headline-taxon realization today.
  Fink/ZTF's historical index/latest-headline mismatch and ALeRCE/LSST's exact
  version rule need separate audits; other pairs lack the matching realization.
  Bounded evidence/local interpretation are separate capabilities. Raw ALeRCE
  best-class and taxon-derived requests explicitly send `ranking=1`. Predicate
  binding constants validate against endpoint parameters and conflicts fail planning.
  Empty headline lists warn that a condition is always unknown, without inventing
  policy-based support. The `values_by_producer` proposal stays withdrawn.
- The weekly classifier audit uses semantic producer slugs. Unknown kinds persist
  in every issue until reviewed; at least three distinct labels still produce a
  headline suggestion marked "kind unknown, needs review". Draft additions never
  guess kind, codes, precedence, removals or version rules. Follow the existing
  review procedure; inventory drift is not automatic scientific authorization.
- [Item 7](../docs/next_functional_work.md#7-measurements-non-detections-and-lightcurve-boundaries)
  remains complete for its agreed scope: eight measurement acquisition recipes,
  attributable ordinary/forced status and own-recipe component promotion.
  Required empty receipts do not fabricate records. Detection-scoped completeness
  uses existing ZTF proofs plus raw-row/identity/point accounting; delivery is
  separate (g/r for ALeRCE/ANTARES, g/r/i for Lasair). Unknown/dropped rows withhold
  closure. Mixed totals, extrema, measurement collections and LSST stay open.
  Lasair's 688 captured forced epochs retain native flux/error and calibration.
- Phases 2–6 of the maintainer's pre-freeze instruction each require a separate go.
  Item-4a closeout does not authorize their code, YAML or docs work.
- Use the documented scientific idioms and their limits. Exact last-limit/first-
  detection ordering and arbitrary flux/error significance multipliers still need
  separate DSL review (items 6/10); local `LightcurveStep` construction is deferred.
  Optional `as p` remains item 10; new photometry computation remains item 11.
  LSST precovery availability depends on retrieval time; do not infer survey or
  collection completeness from the ordinary detection flag.
- The maintainer runs tests and all implementation Git/GitHub commands locally.
  Deliver generated `.patch` files only through `artifact-delivery`; leave
  implementation branches and PRs untouched. Include fetch/git-show, apply,
  appropriate local checks, commit/push/PR/check/squash/update commands. Do not use
  sandbox downloads or inline Base64 unless requested. Markdown-only closeout
  does not call for a repeated backend suite.
- [Field coverage](../docs/provider_field_coverage.md): extend existing ledgers and
  audit tooling; preserve catalogue scope, units and ownership.
- [Discovery baseline](../docs/discovery_integration.md): route-specific admitted
  behaviour, not a complete beta target or fresh all-provider live report.

Keep Portfolio nouns as the basis of `with`. Components are requested beneath
their product noun; `with forced_photometry` is not an admitted standalone noun.
Classification headlines follow the reviewed
[ELAsTiCC policy](../docs/classification_headline_policy.md); additional thresholds
or precedence changes require explicit scientific review.

Deployment is deploy-yourself with deterministic DSL and UI; future NLP emits the
same DSL/IR. Consult before a new architecture layer. Do not add hosted session,
database or service infrastructure. The user controls GitHub mutations.

The obsolete execution stack is retired and both photometry paths share scientific
extraction. Superseded development notes remain in Git history. Fresh and reused
enrichment must preserve selected candidate membership during staging,
normalization and finalization, while retaining complete execution evidence.
Continuation keeps the finalized prefix and its stored policy interpretation.

CI checks the whole PR diff with `scripts/ci_change_scope.py`. Markdown and
verified YAML comment/formatting changes skip backend suites. The scope helper,
its tests and the three existing workflows use focused CI regressions; other
changes keep full applicable suites. Manual workflow dispatch forces full runs.
Keep required `validate` check names and do not replace uncertainty with a skip.
