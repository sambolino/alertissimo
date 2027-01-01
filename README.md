# Alertissimo
*An über broker for transient alert orchestration*

Alertissimo is a provider-neutral orchestration backend for astronomical transient-alert brokers. It separates scientific intent from physical provider APIs, plans broker calls from declarative capabilities, normalizes heterogeneous responses into semantic Portfolios, and preserves workflow/provenance structure across multi-provider execution.

The **0.1.0** release is a dissertation research prototype. Its public interfaces may change during further development. The packaged provider registry currently covers ALeRCE, ANTARES, Fink, and Lasair. The public user-facing language in this release is the Alertissimo DSL; natural-language and visual-block front ends can target the same canonical workflow layer later without changing provider execution semantics.

For current ownership and contributor procedures, read [ARCHITECTURE.md](ARCHITECTURE.md)
and [AGENTS.md](AGENTS.md). Deployment is currently deploy-yourself. The retired
executable-model/broker prototype is replaced by the public facade; retained old
data-layer import paths are aliases, not another execution engine. The
[next functional work](docs/next_functional_work.md) records the numbered beta work,
including ELAsTiCC headline comparison, native `best` selection and the planned collection DSL.
The [collection contract](docs/dsl_collections.md) and
[field-coverage contract](docs/provider_field_coverage.md) retain the agreed scientific
requirements and explicit remaining decisions.

## Install

From a source checkout:

```bash
python -m pip install .
```

For development:

```bash
python -m pip install -r requirements.txt
```

Alertissimo requires Python 3.10 or newer.

## Public Python API

External clients should use the high-level facade rather than assembling parser, planner, execution, and normalization layers themselves:

```python
from alertissimo.api import validate_dsl, execute_dsl

source = """objects from ztf via alerce
inside (124.87996115142856, -6.0205001, 1arcsec)
latest 1
fetch lightcurve via fink
"""

validation = validate_dsl(source)   # no provider API calls
if validation.is_runnable:
    result = execute_dsl(source)    # real provider execution
```

`execute_dsl()` returns the finalized semantic workflow result and browser-safe serialization helpers while keeping raw provider payloads behind the execution boundary.

`alertissimo.api.cite_run(result, format="text")` renders the credits for the completed run from its answered execution receipts, including empty responses and evidence for candidates removed later. Use `format="bibtex"` or `format="json"` for exports. Each format lists Alertissimo's own paper first and includes the digest of the citation registry used to render it. [Citing a run](docs/citing.md) explains what a run credits and why.

Interactive clients should make continuation context explicit:

```python
validation = validate_dsl(source, continue_from=None)
if validation.is_runnable:
    first = execute_dsl(source, continue_from=None)
    fragment = "filter measurement@ztf:fink.quality.real_bogus >= 0.8"
    continuation = validate_dsl(fragment, continue_from=first)
    if continuation.is_runnable:
        second = execute_dsl(fragment, continue_from=first)
```

Store the returned result in the client session. Explicit `None` starts fresh;
a supplied result owns continuation without reading or replacing process-wide
active state. Omitting `continue_from` retains implicit continuation for existing
single-client scripts. Planning, credentials, and provider execution can still
fail after validation; the previous result remains available.

Read final candidates through `result.portfolios`. The
[application access guide](docs/application_portfolio_access.md) shows per-object
selection, classification and crossmatch evidence, photometry views, reported
counts, and serialization with provenance. Its checkout example preserves each
candidate's survey identity and qualified records.
The [discovery integration guide](docs/discovery_integration.md) records the
eight-provider/survey support matrix, original reference-workflow regressions,
and explicit temporal/completeness limits.
The [catalogue guide](docs/provider_field_coverage.md) records release-qualified
crossmatch names, retrieval routes and captured association limits.

## Declarative runtime

Provider recipes and predicate/selection bindings, physical endpoint contracts,
semantic mappings, the ontology, DSL grammars, and execution safety policy are
package resources. The [recipe runtime guide](docs/recipe_runtime.md) describes
their ownership and the validation/planning boundary. Automatic provider
pagination is bounded by:

```text
alertissimo/data_layer/execution/policy.yaml
```

Reaching that physical safety limit raises an explicit error; Alertissimo does not silently truncate scientific results.

## DSL examples

The [language reference](docs/language.md) describes every clause of the
current language, with checked examples.

The [offline DSL showcase](tests/test_dsl_showcase.py) contains 26 curated programs,
from object lookup to multi-broker taxon quorum, collections, literal catalogue
bands, local photometry and cross-survey counterparts. Every runnable entry
executes against existing recorded or synthetic fixtures and checks the resulting
identities; deferred entries name their current reason and make no provider calls.
The limit-predecessor example explicitly checks unknown evidence. Its complete DSL strings also seed the phase-6
NLP handoff; offline success does not establish live route coverage.

For live end-to-end DSL acceptance examples, use:

```text
scripts/live_dsl_facade_acceptance.py
```

The formal grammar is in:

```text
alertissimo/dsl/grammar.lark
```

## UI prototypes

Start the investigation UI with local object-ID/cone demonstrations, a live DSL
editor, result cards, and normalized object Portfolios:

```bash
PYTHONPATH=. python -m streamlit run alertissimo/app_search.py
```

Object-ID and basic cone controls use frozen broker evidence. Submitting a DSL
workflow makes live provider requests; credentials are loaded from the repository
`.env` without overriding environment variables.

For validation and an execution-plan preview without broker calls:

```bash
PYTHONPATH=. python -m streamlit run alertissimo/app_dsl.py
```

The single-object Portfolio demonstration is available through
`alertissimo/app_plot.py`; `alertissimo/ui/app.py` accepts serialized Portfolio
uploads for light-curve viewing. These are separate prototypes, not yet one
integrated application. The [UI overhaul plan](docs/ui_overhaul.md) tracks the
next small branches.

The UI is not exposed as a console command in the 0.1.0 package; the supported
integration boundary is `alertissimo.api`.

Natural-language entry page (uses the local Ollama QLoRA model and then the
same DSL execution flow as the search page):

```bash
python -m streamlit run alertissimo/app_nlp_search.py
```

## Local Qwen3 QLoRA model

Instructions for installing Ollama, creating the fine-tuned local model,
evaluating it, and sharing it with colleagues are in
[`docs/ollama_qlora.md`](docs/ollama_qlora.md).

## Release package check

Before tagging a release, build and inspect the wheel, compare its declarative
resources with the checkout, and validate/plan cone recipes for all eight
broker/survey pairs from the installed wheel copy:

```bash
PYTHONPATH=. python scripts/check_release_package.py
```

The check is offline with respect to astronomical broker APIs.

## Documentation pages

The Markdown documentation is also published as static HTML in [`docs/html`](docs/html/index.html), generated by `scripts/build_docs.py` from the documents listed in [`docs/build.yaml`](docs/build.yaml). Edit the Markdown, then rebuild and commit the pages:

```bash
python -m pip install 'Markdown==3.11.4' 'Pygments==2.21.0'
python scripts/build_docs.py          # write docs/html
python scripts/build_docs.py --check  # what CI runs: fail if the pages are stale
```

## Orchestration smoke scenarios

Offline multi-provider, batch, and expected-failure acceptance commands are documented in [`scripts/smoke/README.md`](scripts/smoke/README.md).

## Citation

If you use Alertissimo in research, please cite the paper first:

> Vujčić, V., Srećković, V. A. & Babarogić, S. (2026). Alertissimo - a tool for orchestration of LSST broker streams. *Contributions of the Astronomical Observatory Skalnaté Pleso*, 56(1), 186–193. [doi:10.31577/caosp.2026.56.1.186](https://doi.org/10.31577/caosp.2026.56.1.186)

```bibtex
@ARTICLE{2026CoSka..56a.186V,
      author = {Vujčić, V. and Srećković, V.A. and Babarogić, S.},
      title = "{Alertissimo - a tool for orchestration of LSST broker streams}",
      journal = {Contributions of the Astronomical Observatory Skalnaté Pleso},
      year = "2026",
      volume = {56},
      number = {1},
      pages = {186-193},
      DOI = "10.31577/caosp.2026.56.1.186",
      url = "https://doi.org/10.31577/caosp.2026.56.1.186",
      adsurl = {https://ui.adsabs.harvard.edu/abs/2026CoSka..56a.186V}
}
```

As a second reference, cite the archived version of the software you used. The version-specific Zenodo DOI will be added after the `v0.1.0` release has been published and archived. Citation metadata is in [`CITATION.cff`](CITATION.cff), which GitHub shows through the **Cite this repository** action with the paper as the preferred citation. `cite_run` lists the paper first for every run. The source repository is <https://github.com/sambolino/alertissimo>.
