# Discovery support and scientific baseline

The starting reports came from Bibin Thomas's
[nucleuswatch integration notes](https://github.com/bibinthomas123/nucleuswatch/blob/f0b4ee7fff4db6faf508d01e5b8b0311f0e3d52d/docs/alertissimo.md).
Nucleuswatch is an external reference application with its own nuclear-transient
cuts, consensus and publishing policies. It is not an Alertissimo dependency or
an endorsed classifier. Its scientific selections are not certified by the
acquisition contracts below.

Use the [application guide](application_portfolio_access.md) for per-candidate
access and [live acceptance guide](discovery_live_acceptance.md) for evidence
collection. Admission below is a baseline, not completion of the
[next functional work](next_functional_work.md).

## Retrieval and discovery baseline

**ALeRCE classification endpoint ambiguity:** fresh ZTF retrieval plans required
`query_probabilities` plus LC and stamp `query_objects` summary calls for each ID.
Validation includes offline planning, so deterministic
ambiguity cannot be advertised as runnable. Classifications retain their producer,
version, class, probability and rank instead of selecting an implicit winner.

```text
objects ZTF21abfmbix from ztf via alerce
fetch classification via alerce
```

**Unsupported ALeRCE classifier argument:** a named classifier is selected locally
from the returned normalized assertions. It is not passed as an unsupported
`classifier` keyword to `query_probabilities`. Matching versions and classes are
all retained; no match leaves the candidate's other material available.

```text
objects ZTF21abfmbix from ztf via alerce
fetch classification from lc_classifier via alerce
```

**Fink class/time discovery:** the reported seven-day request now has a declared
class-index recipe, exact local time/class rechecking, and a saturation guard.

```text
objects from ztf via fink
within 7d
fetch classification via fink where best.class = "SN candidate"
fetch lightcurve via fink
```

The public entry points are `validate_dsl(source, continue_from=None)` and
`execute_dsl(source, continue_from=None)`. Validation makes no provider calls.
Execution can still fail on credentials, availability, malformed responses or
incomplete evidence. Use the final `result.portfolios` for consumers and
`result.to_json()` to preserve the final candidates plus workflow/run metadata.
The [headline policy](classification_headline_policy.md) owns selected native
outputs, taxonomy and provenance; all upstream alternatives remain available.

## Eight-provider/survey support matrix

Here **admitted** means that the current registry can validate and plan the
specified request. Recorded regressions exercise selected response contracts;
this is not a report that eight deployed services were just tested. An admitted
request can fail explicitly when execution cannot establish the required evidence.

| Broker / survey | Semantic discovery | Existing unwindowed cone | `within`, `first within`, `last within` | Global `latest N` |
| --- | --- | --- | --- | --- |
| ALeRCE / ZTF | Admitted object discovery; mapped first/last MJD minima and existing classification conditions; residual rechecking | Admitted | All three admitted on semantic and cone routes; default requires full ordinary-detection history | Admitted with complete pagination and declared object recency, after residual/time selection |
| ALeRCE / LSST | Existing class/model/probability discovery and raw first/last MJD minima | Admitted | Admitted with TAI bounds: complete ordinary-detection history for default within; native extrema for first/last, including cones | Admitted with UTC comparison keys; unwindowed/native first/last can walk, composite detection membership evaluates before ranking |
| Fink / ZTF | Eight ordinary class-index labels and the bounded anomaly-tag route | Admitted with `n=10000` mitigation and a fixed possible-truncation caveat | Default `within` on class and anomaly-tag routes | Held because historical class or tag recency and capped histories cannot establish current object recency |
| Fink / LSST | Deferred: mandatory physical search inputs have no generic semantic recipe translation | Admitted with a fixed possible-truncation caveat | Reviewed upstream block: per-pixel cap plus unexplained omissions of known objects below that cap | Blocked by the incomplete discovery population; ID-bounded queries unchanged |
| Lasair / ZTF | Admitted numeric last-epoch conjunctions and native Sherlock label equality | Admitted with a compact summary supplement | SQL: detection and last. Cone: detection, first and last | Admitted for SQL discovery and unpredicated cones; cone summary coverage is required |
| Lasair / LSST | Admitted finite numeric summary conjunctions or declared time windows; no bare unconstrained scan | Admitted | First/last use TAI extrema; default requires identified histories agreeing with their reported source count | Admitted SQL walk and complete cone-summary ranking, with explicit TAI comparison keys |
| ANTARES / ZTF | Admitted numeric RA/Dec conditions scoped to mapped ZTF identities; coordinate condition required | Admitted as its existing shared-sky population | All three admitted on scoped coordinate search and native cones, using complete identified UTC histories | Complete history evaluation on both routes, then global ranking; mixed-survey index update order is not a ZTF walk contract |
| ANTARES / LSST | Admitted numeric RA/Dec conditions scoped to the mapped LSST identity array | Admitted; plain binding unchanged | All three admitted on scoped coordinate search and native cones, using identified full LSST histories and TAI comparisons | Complete history evaluation on both routes, then global ranking; native mixed-survey update order is not an LSST walk contract |

**Fink cone coverage.** ZTF limits alert rows per fixed HEALPix pixel scan
(`nside=128`); Alertissimo sends `n=10000` as a production-tested mitigation.
LSST limits each fixed `nside=1024` pixel scan to at most 100 alert rows; that
ceiling cannot be raised. Both limits apply before grouping and spatial filtering.
Sub-cones that intersect the same pixel still face its limit: splitting a cone
does not subdivide the fixed pixels or guarantee complete coverage. As rows
accumulate over the survey, the risk of truncation grows.

LSST live checks also found unexplained omissions below the cap: three XMM-LSS
fields had identical Fink sets at `n=30` and `n=100`, but missed 3, 12 and 13
objects present in ALeRCE; every one checked was known to Fink by ID. These are
not diagnosed as cap losses. ECDFS reached the same 1301 objects as ALeRCE at
`n=100`, which demonstrates that field's agreement, not universal completeness.
Neither API signals truncation. Plain Fink cone results therefore carry the
route-specific `provider_truncation_possible:` warning, while temporal selection
and `latest` on Fink cones remain blocked. The
[dated production evidence](provider_field_coverage.md#production-cone-comparisons-3-december-2026)
records the scan-limit comparisons and the unexplained omissions separately.

For complete coverage that includes Fink's opinion, use multi-broker spatial
discovery, then request Fink evidence explicitly:

```text
objects from lsst via alerce, lasair, fink
inside (34.40, -4.40, 600arcsec)
fetch classification via fink
```

The complete brokers supply objects Fink's cone misses; Fink's evidence for the
union is requested by ID. ID lookups bypass cone limits while retaining their
own configured history cap. All reported XMM-LSS misses were recoverable this
way. This is a plain spatial program; adding a temporal clause or `latest` still
requires a complete discovery contract on every pair, which Fink does not supply.

Geometry, semantic discovery and temporal selection are separate contracts. A
working cone is not evidence for a generic class scan, a complete historical
search, or globally correct latest selection. Existing lookup/lightcurve retrieval
routes across these broker/survey combinations remain available independently of
semantic-discovery expansion. Enrichment-family membership does not activate a
missing provider capability.

Important provider limits:

- ALeRCE's pushed `firstmjd`/`lastmjd` minima are explicit object-summary predicates.
  Other operators can remain local residuals. ZTF class conditions must be
  rechecked against actual returned producer/class material; absence is not a
  matching classification. Do not infer new join tables from a client parameter.
- Lasair ZTF SQL discovery supports numeric `=`, `<`, `<=`, `>`, `>=` conjunctions
  on `summary.time.last_mjd`. The SQL schema has no verified full-history first epoch
  or detection count. Detection windows use the latest epoch as a lower bound
  and check membership with complete fetched light curves. Cone `first within`
  selects the earliest identified detection from those histories. The audited Sherlock join also admits
  eight native label equalities: `AGN`, `BS`, `CV`, `NT`, `ORPHAN`, `SN`,
  `UNCLEAR`, `VS`. `!=`, OR/NOT, other joins, untranslated fields
  and arbitrary raw SQL lowering remain deferred. Initial predicates on thin-ID
  cone/latest discovery remain deferred. After an explicit object lookup, local filters
  can use the full-history first epoch and detection count.
- Fink admits eight ordinary class streams: `SN candidate`, `Early SN Ia candidate`,
  `Kilonova candidate`, `Microlensing candidate`, `Tracklet`, `Solar System MPC`,
  `Solar System candidate`, `Ambiguous`.
  Its finite default `n=100` counts alert rows, not unique objects. A response reaching that limit
  fails as incomplete even if its unique-object count is small. The physical
  request pads the seven-day window outward by three hours at each edge for the
  native index encoding; local selection uses the original closed interval.
  Class-alert recency is not authoritative overall object recency. The audited
  `objects` scan has a deployment-configured cap without an exhaustible paging
  contract; cone scans cap per pixel before grouping/geometric pruning.
- Fink/ZTF anomaly discovery selects the tagged-alert population through
  `/api/v1/anomaly`. The flag is true for rows returned by that endpoint and
  unknown on other routes. Lower native anomaly scores indicate greater
  anomaly. The API receives inclusive UTC calendar dates and Alertissimo
  rechecks the original closed interval against the tagged alert observation
  times. A response reaching `n=1000` fails before duplicate collapse or time
  filtering. A shorter array completes the tagged population for the request,
  including an empty array. Global `latest` stays held because tag order does
  not establish object recency. This route is unsupported on Fink/LSST.

  ```text
  objects from ztf via fink
  within 3d
  fetch classification from anomaly_detection where assessment.anomaly.flag = true
  ```

- ANTARES semantic coordinates are numeric summary RA/Dec conditions, not arbitrary
  Elasticsearch input. Complete iteration and required histories underpin temporal
  and latest selection. Conflicting loci sharing one ZTF ID cannot silently be
  ranked from the native lookup's first matching locus.

## Initial material and selection

For admitted bounded cone or native/temporal discovery, required evidence Gets
are scheduled per origin/broker pair before local evaluation of the whole initial
condition, confirmation and global latest. Mixed OR/NOT conditions are not
partially pruned against discovery-only material. Required projected call outputs must cover each reference across all
eligible routes; later refinements and optional supplements cannot supply proof.
Latest uses the original discovery recency, not newer enrichment dates. A general
`where` may follow initial `with` clauses; explicit `filter` ends that initial
stage. Unsupported/unbounded dependencies fail before calls.

## Temporal meaning and completeness

`within 7d` means at least one valid ordinary detection in the last seven days,
ending at the execution occurrence's pinned reference time. It does not mean
first or last detection, summary-interval overlap, recent processing, or a count
of upper limits. `within "start", "end"` uses explicit closed bounds.
`first within` and `last within` test the corresponding detection extrema only
where the declared native summary or complete-history contract proves them.

`latest N` ranks the objects that reach that clause by declared object recency.
To select the newest objects satisfying a condition, attach it to `latest N where …`
or put a `filter` first. A filter or confirmation after `latest` can reduce its
result without refilling it. Simple ALeRCE/ZTF, ALeRCE/LSST, Lasair/ZTF and Lasair/LSST streams that all explicitly declare
newest-first order can establish the result from an ordered prefix; other routes
retain complete evaluation. Native temporal windows are rechecked before an
examined candidate can fill a latest slot. ANTARES derives that recency from complete ordinary-detection history; ALeRCE/Lasair use their
verified mapped object-summary evidence. Ties use survey/object identity. All
returned measurements of each survivor remain available, including dates outside
the selection interval. Candidate selection is not measurement restriction.

An observed valid detection can establish positive membership; absence needs
complete relevant coverage. First/last and recency require authoritative extrema,
so malformed history cannot be ignored merely because another point is valid.

Observable saturation, required-call failure, invalid coverage or exhausted
pagination policy cannot become successful completeness or a successful empty
population. A genuine complete empty response can. Fink has an explicit row-limit
guard; complete paginated scans exhaust their declared pages. An early-stopped
walk is explicitly unexhausted and cannot settle exact absence for its misses;
those require top-ups or remain unknown under the shared budget. Order violations
trigger visible bounded fallback; discarded attempts supply no semantic evidence.
See the [item 4a closeout](next_functional_work.md#4-semantic-discovery). This proves
neither an atomic snapshot across changing requests nor all physical observations ever made.
Lasair's upstream cone helper can hide a database error as an empty response;
the client cannot distinguish an error the service does not expose.

## Recorded acceptance cases and direct comparison

`tests/test_discovery_integration_acceptance.py` is offline. It uses real public
facade execution with fake transports/native clients, not provider requests.

| Named case | Evidence checked |
| --- | --- |
| `alerce-classification` | Both original examples validate and execute; strict native signature accepts no classifier argument; normalized model/version/label/probability/rank multiset equals direct parsing of selected recorded rows |
| `fink-class-time` | Exact seven-day SN request at a frozen reference clock; padded physical bounds; candidate identity; original history's source IDs, times, magnitudes/errors and pixel distances preserved |
| `discovery-filter-retrieve` | Recorded class alerts, mapped residual selection, survivor-only downstream IDs, and all returned survivor lightcurve points |
| `multi-object-consumer` | Two different unchanged captured objects have their own IDs, photometry and classifications after normalization/serialization |
| `empty-window` | Complete empty discovery remains empty and makes no downstream history request |
| `incomplete-window` | Synthetic saturation and controlled interruption raise; neither returns an empty/successful result |
| `provider-discovery-matrix` | Public offline validation covers all eight contracts, baseline cones, admitted ZTF temporal/latest variants and representative deferred requests |

The ALeRCE report's `ZTF21abfmbix` lookup is reproduced by explicitly rebinding
the captured summary's identity; probability rows are unchanged. The Fink SN
class-response fixture routes unchanged rows from `objects_core.json` through
the compatible class-response shape. This is not a newly captured class search.
The fixed-clock November class case uses unchanged `latests.json`; the two-object
case combines unchanged rows from the July object-history and November class
captures. These routes establish ownership/normalization behavior, not a historical
population spanning those captures. Saturation repeats rows deliberately to test
the native alert-row cap.

Direct comparisons use the **same rows** on both paths. They compare scientific
values, ownership, unit fields and class/version/rank tuples; internal generated
IDs, output ordering and payload list order are not scientific equality criteria.
The core Fink capture has 14 loaded ordinary measurements while the most recent
reported summary count is 17. Normalization keeps both facts and historical count
snapshots rather than making a count match by dropping or inventing observations.

The original nuclear recipe is a different selection policy. Its cuts all refer
to a single native alert row and then choose the brightest passing alert. A
Portfolio-level candidate filter may have different measurement or catalogue
witnesses. Correlate source rows explicitly for an exact application comparison;
do not weaken Alertissimo's candidate semantics to force equal populations.
Per-alert real/bogus, positive subtraction, pixel versus angular distances,
missing context and producer/version rules remain described in the
[application guide](application_portfolio_access.md).
