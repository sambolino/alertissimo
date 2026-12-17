# Working on Alertissimo

Read [ARCHITECTURE.md](ARCHITECTURE.md) for the current owners, scientific
invariants, retired interfaces and functional priorities before changing code.

## Scope and autonomy

- Follow the user's current scope. Complete authorized fixes without repeated
  permission requests; clarify missing scientific choices instead of inventing them.
- Consult before adding any architecture layer; an approved feature is not approval
  for a new engine, registry, coordinator or service.
- Deployment is deploy-yourself. Future NLP may use the project's LLM server and
  emit validated DSL. Do not add hosted session/database/service infrastructure.
- Use the stable implementation IDs in [next functional work](docs/next_functional_work.md).
  Coarse normalization, universal `best`, catalogue coverage, discovery/selection
  and the agreed collection DSL are required priorities; cutouts come last.
- Do not silently choose unreviewed thresholds, taxonomy, output eligibility,
  model precedence or cross-method score comparisons.
- Use a focused branch from current main. Do not mutate implementation branches
  or GitHub PRs through tools. The authorized delivery exception writes generated
  `.patch` files only to `artifact-delivery`; the maintainer fetches/applies them
  and runs tests and all implementation git/gh commands locally. Include the full
  retrieval, apply, test, commit, push, PR, check and squash/update commands.
  After opening a PR, wait five seconds before the first `gh pr checks --watch`.

## Scientific and architectural contracts

- Keep one public facade, canonical WorkflowIR, ontology and normalized Portfolio.
  Preserve existing semantic IDs; prefer additive mappings over renaming.
- Keep `with` requirements tied to Portfolio record nouns/family members.
  `with <product>.<component>` strengthens that product's own recipe; components
  and enum values do not become standalone nouns. References may strengthen only
  unexecuted retrievals, never add a Get or rewrite a completed continuation prefix.
  Optional element bindings and on-demand forced-photometry computation remain deferred.
- Provider details belong in declarations and pure adapters, not broker switches
  in the DSL, planner or UI. Do not restore retired `core` execution code.
- Keep scientific extraction in shared presentation. Display dictionaries are
  transient formatting, not another domain model or scientific truth.
- Preserve survey/object identity, provenance, unknown evidence, assertion-local
  comparisons, material lineage, reuse and exact time/completeness semantics.
- Preserve upstream outputs and distinguish probability, score, rank and timing.
- Extend existing per-provider `unmapped_fields.yaml` ledgers and payload-coverage
  tooling. Zero unaccounted leaves does not mean zero scientific mapping debt.
  Resolve field ownership, units and conventions before mapping.
- Temporal operators/global latest must keep the same scientific meaning across
  brokers. Missing implementation remains work; a new deferral is not completion.
- Keep current contracts in documentation; retain superseded notes in Git history.

## Repository procedures

Read the relevant procedure; do not load every historical plan:

| Task | Procedure |
|---|---|
| Provider declarations, mappings, encoders | `.agents/skills/provider-contract-change/SKILL.md` |
| DSL, planning, execution, continuation | `.agents/skills/semantic-orchestration-change/SKILL.md` |
| Scientific UI, charts, fixtures | `.agents/skills/scientific-ui-change/SKILL.md` |

These are repository-owned skills, portable with a checkout. They do not install
anything into a personal ChatGPT skill directory.

## Verification and handoff

Use `rg` and trace callers/contracts before editing. Add meaningful regressions
for scientific defects; never weaken checks or relabel failures to obtain PASS.
Run focused owner checks, then appropriate integration/release checks. Do not
repeat overlapping suites without a change or unresolved concern that needs it.
State actual test/live evidence, tested revision and limits. Parsing, planning,
empty results and diagnostic pages do not establish nonempty live acceptance.
Update authoritative ownership guidance when it changes; use Git history for
superseded plans instead of maintaining competing architecture documents.
