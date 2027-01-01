# Provider limits

One row is one item returned by a provider. ALeRCE and Lasair object queries return object rows. Fink can return several alert rows for the same object. ANTARES returns loci, which can contain alerts from more than one survey.

- **Page size** is the number of rows per request. Alertissimo follows pages until the provider indicates exhaustion or a page is short. A safe requested size can be lower than the provider's maximum.
- **Pages followed** is Alertissimo's ceiling on a paginated scan. When another page is required beyond that ceiling, Alertissimo fails and asks you to narrow the search.
- **Result ceiling** is the maximum rows in a single limited response. When the response reaches the ceiling, Alertissimo fails because more rows may exist.
- **Scan cap** limits how many rows a provider reads before filtering. Alertissimo warns because an empty response can still be incomplete.
- **Client-managed paging** is followed by the provider's client. Alertissimo counts ANTARES loci before survey filtering and fails on reaching 3000 loci in one execution. The ceiling uses the default automatic page size multiplied by the page allowance. ANTARES `search` also has a fixed upper ceiling of 3000 loci. Narrow your search if the ceiling is reached.

**Run-wide evidence budgets.** Alertissimo warns above 200 planned evidence calls and fails before exceeding 1000 actual evidence calls. A latest walk has its own ceiling of 1000 evidence calls. A policy stop means the search stopped before completeness was established.

**Monitoring policy.** Minimum batch interval 900 seconds. Maximum 100 watched objects per program. Default polling overlap 3600 seconds when a broker and survey lack a declared cadence or measured lag.

The weekly audit checks declared requests and records availability. A failed probe records its failure class and retains the last verification. The audit reports differences for review and leaves the declarations for a normal PR.
Before merging an audit draft, the maintainer runs or approves the Documentation pages workflow on the draft branch and checks that it passes.

## alerce / LSST

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `query_objects` | object | Page size | 200 rows per page | Alertissimo asks for up to 200 rows per page and follows full pages. The provider rejects more than 200 | Unavailable (2026-12-28). Probe unavailable. Failure class: HTTP 504. Last verified (2026-12-21). Pages returned 200 and 200 rows with 0 overlapping rows. 201 rejected (HTTP 422). |
| `query_objects` | object | Pages followed | 200 × 3 = 600 object rows per paginated execution | Fail if another page is needed. Narrow the search | Local execution policy |

## alerce / ZTF

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `query_objects` | object | Page size | 1000 rows per page | Alertissimo asks for up to 1000 rows per page and follows full pages | Verified (2026-12-28). Pages returned 1000 and 1000 rows with 0 overlapping rows. 1001 accepted (1001 rows). |
| `query_objects` | object | Pages followed | 1000 × 3 = 3000 object rows per paginated execution | Fail if another page is needed. Narrow the search | Local execution policy |

## antares / LSST

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `cone_search` | locus | Client-managed paging | Provider iterator, local ceiling of 3000 loci | Follow the iterator to exhaustion or fail at the local result ceiling | Not measurable (2026-12-28). Availability probe succeeded. |
| `search` | locus | Client-managed paging | Provider iterator, local ceiling of 3000 loci | Follow the iterator to exhaustion or fail at the local result ceiling | Not measurable (2026-12-28). Availability probe succeeded. |

## antares / ZTF

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `cone_search` | locus | Client-managed paging | Provider iterator, local ceiling of 3000 loci | Follow the iterator to exhaustion or fail at the local result ceiling | Not measurable (2026-12-28). Availability probe succeeded. |
| `search` | locus | Client-managed paging | Provider iterator, local ceiling of 3000 loci | Follow the iterator to exhaustion or fail at the local result ceiling | Not measurable (2026-12-28). Availability probe succeeded. |

## fink / LSST

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `sources` | alert | Data availability | Database updated in real time | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `objects` | alert | Data availability | Database updated in real time | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `fp` | alert | Data availability | Database updated in real time | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `conesearch` | alert | Scan cap | `n` = 100 alert rows per HEALPix pixel | Warn that the provider may have scanned an incomplete population | Not measurable (2026-12-28). Availability probe succeeded. |
| `conesearch` | alert | Data availability | Database updated in real time | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `sso` | alert | Data availability | Database updated in real time | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `skymap` | alert | Data availability | Database updated in real time | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `tags` | alert | Data availability | Database updated in real time | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `tag_most_likely_sn` | alert | Result ceiling | `n` = 100 | Fail when the returned row count reaches the ceiling | Unavailable (not yet audited) |
| `tag_most_likely_sn` | alert | Data availability | Database updated in real time | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `tag_early_snia_candidate` | alert | Result ceiling | `n` = 100 | Fail when the returned row count reaches the ceiling | Unavailable (not yet audited) |
| `tag_early_snia_candidate` | alert | Data availability | Database updated in real time | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `tag_extragalactic_new_candidate` | alert | Result ceiling | `n` = 100 | Fail when the returned row count reaches the ceiling | Unavailable (not yet audited) |
| `tag_extragalactic_new_candidate` | alert | Data availability | Database updated in real time | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `tag_sn_near_galaxy_candidate` | alert | Result ceiling | `n` = 100 | Fail when the returned row count reaches the ceiling | Unavailable (not yet audited) |
| `tag_sn_near_galaxy_candidate` | alert | Data availability | Database updated in real time | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |

`tags` and `resolver` are unused by Alertissimo capabilities.

## fink / ZTF

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `objects` | alert | Oldest data served | 2019-11-01 (documented start of the Fink ZTF archive) | Provider declaration | Declared ([source](https://fink-broker.org/news/2020-11-11-science-portal/)) |
| `objects` | alert | Data availability | Database updated daily after the observing night | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `conesearch` | alert | Scan cap | `n` = 10000 alert rows per HEALPix pixel | Warn that the provider may have scanned an incomplete population | Not measurable (2026-12-28). Probe unavailable. Failure class: HTTP 502. |
| `conesearch` | alert | Oldest data served | 2019-11-01 (documented start of the Fink ZTF archive) | Provider declaration | Declared ([source](https://fink-broker.org/news/2020-11-11-science-portal/)) |
| `conesearch` | alert | Data availability | Database updated daily after the observing night | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `latests` | alert | Result ceiling | `n` = 100 | Fail when the returned row count reaches the ceiling | Unavailable (2026-12-28). Probe unavailable. Failure class: HTTP 502. Last verified (2026-12-21). Requested 3, received 3 alert rows. |
| `latests` | alert | Data availability | Database updated daily after the observing night | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `anomaly` | alert | Result ceiling | `n` = 1000 | Fail when the returned row count reaches the ceiling | Unavailable (2026-12-28). Probe unavailable. Failure class: HTTP 502. Last verified (2026-12-21). Requested 3, received 3 alert rows. |
| `anomaly` | alert | Data availability | Database updated daily after the observing night | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |
| `sso` | alert | Data availability | Database updated daily after the observing night | Provider declaration | Declared ([source](https://doc.lsst.fink-broker.org/data/ztf_to_lsst/)) |

## lasair / LSST

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `topic` | object | Stream retention | Approximately 7 days | Provider declaration | Declared ([source](https://lasair-lsst.readthedocs.io/en/main/core_functions/alert-streams.html)) |
| `latest_image_links` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair-lsst.readthedocs.io/en/main/core_functions/rest-api.html)) |
| `object` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair-lsst.readthedocs.io/en/main/core_functions/rest-api.html)) |
| `cone` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair-lsst.readthedocs.io/en/main/core_functions/rest-api.html)) |
| `query` | object | Page size | 1000 rows per page | Alertissimo asks for up to 1000 rows per page and follows full pages | Verified (2026-12-28). Pages returned 1000 and 1000 rows with 0 overlapping rows. 1001 accepted (1001 rows). |
| `query` | object | Pages followed | 1000 × 3 = 3000 object rows per paginated execution | Fail if another page is needed. Narrow the search | Local execution policy |
| `query` | object | Batch size | `conditions` = 100 | Split identity requests into declared batch sizes | Declared (endpoint binding) |
| `query` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair-lsst.readthedocs.io/en/main/core_functions/rest-api.html)) |
| `sherlock_object` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair-lsst.readthedocs.io/en/main/core_functions/rest-api.html)) |
| `sherlock_position` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair-lsst.readthedocs.io/en/main/core_functions/rest-api.html)) |

## lasair / ZTF

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `topic` | object | Stream retention | Approximately 7 days | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/develop/core_functions/alert-streams.html)) |
| `latest_image_links` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/develop/core_functions/rest-api.html)) |
| `object` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/develop/core_functions/rest-api.html)) |
| `object` | object | Oldest data served | 2018 (documented start year of the Lasair ZTF archive) | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/main/more_info/faqs.html)) |
| `objects` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/develop/core_functions/rest-api.html)) |
| `objects` | object | Oldest data served | 2018 (documented start year of the Lasair ZTF archive) | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/main/more_info/faqs.html)) |
| `lightcurves` | object | Batch size | `objectIds` = 50 | Split identity requests into declared batch sizes | Declared (endpoint binding) |
| `lightcurves` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/develop/core_functions/rest-api.html)) |
| `lightcurves` | object | Oldest data served | 2018 (documented start year of the Lasair ZTF archive) | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/main/more_info/faqs.html)) |
| `cone` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/develop/core_functions/rest-api.html)) |
| `cone` | object | Oldest data served | 2018 (documented start year of the Lasair ZTF archive) | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/main/more_info/faqs.html)) |
| `query` | object | Page size | 1000 rows per page | Alertissimo asks for up to 1000 rows per page and follows full pages | Verified (2026-12-28). Pages returned 1000 and 1000 rows with 0 overlapping rows. 1001 accepted (1001 rows). |
| `query` | object | Pages followed | 1000 × 3 = 3000 object rows per paginated execution | Fail if another page is needed. Narrow the search | Local execution policy |
| `query` | object | Batch size | `conditions` = 100 | Split identity requests into declared batch sizes | Declared (endpoint binding) |
| `query` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/develop/core_functions/rest-api.html)) |
| `query` | object | Oldest data served | 2018 (documented start year of the Lasair ZTF archive) | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/main/more_info/faqs.html)) |
| `sherlock_object` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/develop/core_functions/rest-api.html)) |
| `sherlock_objects` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/develop/core_functions/rest-api.html)) |
| `sherlock_position` | object | Rate limit | 100 calls per hour per standard API account | Provider declaration | Declared ([source](https://lasair.readthedocs.io/en/develop/core_functions/rest-api.html)) |

## Measured data availability

First-appearance delay is measured from a detection time to the first sample in which it advances the route's newest detection. The first timed sample establishes a baseline unless the route was previously empty. Typical is the median. Cone and named selections describe their sampled populations.

When RA and Dec are omitted, the probe fixes the cone centre at the first sample where Lasair's newest object has a detection less than one hour old and a valid position.

A first appearance is a sample in which a route returns a newer detection than in the previous sample, so a six-hour run has at most 23. The count measures how often new data reached the route, not how many alerts it received. A route with no timed response was not measured. [Monitoring, section 4](monitoring.md#4-how-fresh-broker-data-is) explains the method and compares the published nights.

### LSST observing night of 2026-12-17

Started 2026-12-18T02:00:30.362088+00:00. Cadence 15 minutes. Sampled cone at (59.05611052561325°, -49.107905022602345°), 300.0 arcsec.

| Discovery route | Sample | Timed responses | Newest detection in last timed response (UTC) | First-appearance delay (minutes) | Other responses |
|---|---|---|---|---|---|
| `alerce/lsst/query_objects` | First 20 object rows ordered by last detection | 24/24 | 2026-12-18T07:39:19.983638+00:00 | 7.4 typical, 11.4 longest (5 first appearances) | — |
| `antares/lsst/cone_search` | Observed field, single-survey locus epochs | 12/24 | 2026-12-18T04:53:04.599319+00:00 | no new detection during the run | 12 waiting for cone |
| `antares/lsst/search` | Observed field, survey-scoped search, single-survey locus epochs | 12/24 | 2026-12-18T04:53:04.599319+00:00 | no new detection during the run | 12 waiting for cone |
| `fink/lsst/conesearch` | Observed field, declared per-pixel scan cap | 12/24 | 2026-12-18T04:53:04.599317+00:00 | 22.4 typical, 22.4 longest (1 first appearance) | 12 waiting for cone |
| `fink/lsst/tags` | 20 most_likely_sn alert rows | 21/24 | 2026-12-18T07:31:59.590349+00:00 | 16.1 typical, 18.6 longest (2 first appearances) | 3 unavailable |
| `lasair/lsst/cone` | Observed field, summary lookup of all cone IDs (up to 2000) | 12/24 | 2026-12-18T04:53:04.599319+00:00 | no new detection during the run | 12 waiting for cone |
| `lasair/lsst/query` | 20 objects ordered by last detection | 24/24 | 2026-12-18T07:39:59.596505+00:00 | 8.2 typical, 11.4 longest (4 first appearances) | — |

### ZTF observing night of 2026-12-17

Started 2026-12-18T07:00:45.009797+00:00. Cadence 15 minutes. No fresh Lasair detection supplied a cone centre.

| Discovery route | Sample | Timed responses | Newest detection in last timed response (UTC) | First-appearance delay (minutes) | Other responses |
|---|---|---|---|---|---|
| `alerce/ztf/query_objects` | First 20 object rows ordered by last detection | 24/24 | 2026-12-18T08:40:37.004176+00:00 | 98.0 typical, 155.5 longest (16 first appearances) | — |
| `antares/ztf/cone_search` | Observed field, single-survey locus epochs | 0/24 | — | not measured | 24 waiting for cone |
| `antares/ztf/search` | Observed field, survey-scoped search, single-survey locus epochs | 0/24 | — | not measured | 24 waiting for cone |
| `fink/ztf/anomaly` | 20 anomaly alert rows | 24/24 | 2026-12-17T12:25:37.004176+00:00 | no new detection during the run | — |
| `fink/ztf/conesearch` | Observed field, declared per-pixel scan cap | 0/24 | — | not measured | 24 waiting for cone |
| `fink/ztf/latests` | 20 SN candidate alert rows | 24/24 | 2026-12-17T13:55:06.003821+00:00 | no new detection during the run | — |
| `lasair/ztf/cone` | Observed field, summary lookup of all cone IDs (up to 2000) | 0/24 | — | not measured | 24 waiting for cone |
| `lasair/ztf/query` | 20 objects ordered by last detection | 0/24 | — | not measured | 24 unavailable |
