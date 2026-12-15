# Provider limits

One row is one item returned by a provider. ALeRCE and Lasair object queries return object rows. Fink can return several alert rows for the same object. ANTARES returns loci, which can contain alerts from more than one survey.

- **Page size** is the number of rows per request. Alertissimo follows pages until the provider indicates exhaustion or a page is short. A safe requested size can be lower than the provider's maximum.
- **Pages followed** is Alertissimo's ceiling on a paginated scan. When another page is required beyond that ceiling, Alertissimo fails and asks you to narrow the search.
- **Result ceiling** is the maximum rows in a single limited response. When the response reaches the ceiling, Alertissimo fails because more rows may exist.
- **Scan cap** limits how many rows a provider reads before filtering. Alertissimo warns because an empty response can still be incomplete.
- **Client-managed paging** is followed by the provider's client. Alertissimo counts ANTARES loci before survey filtering and fails on reaching 3000 loci in one execution. The ceiling uses the default automatic page size multiplied by the page allowance. Narrow your search if the ceiling is reached.

**Run-wide evidence budgets.** Alertissimo warns above 200 planned evidence calls and fails before exceeding 1000 actual evidence calls. A latest walk has its own ceiling of 1000 evidence calls. A policy stop means the search stopped before completeness was established.

The weekly audit checks declared requests and records availability. A failed probe records its failure class and retains the last verification. The audit reports differences for review and leaves the declarations for a normal PR.
Before merging an audit draft, the maintainer runs or approves the Documentation pages workflow on the draft branch and checks that it passes.

## alerce / LSST

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `query_objects` | object | Page size | 200 rows per page | Alertissimo asks for up to 200 rows per page and follows full pages. The provider rejects more than 200 | Unavailable (2026-12-15). Probe unavailable. Failure class: HTTP 504. Last verified (2026-12-13). Pages returned 200 and 200 rows, with zero overlapping rows when ordered by oid. 201 rejected (HTTP 422). |
| `query_objects` | object | Pages followed | 200 × 3 = 600 object rows per paginated execution | Fail if another page is needed. Narrow the search | Local execution policy |

## alerce / ZTF

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `query_objects` | object | Page size | 1000 rows per page | Alertissimo asks for up to 1000 rows per page and follows full pages | Verified (2026-12-15). Pages returned 1000 and 1000 rows with 0 overlapping rows. 1001 accepted (1001 rows). |
| `query_objects` | object | Pages followed | 1000 × 3 = 3000 object rows per paginated execution | Fail if another page is needed. Narrow the search | Local execution policy |

## antares / LSST

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `cone_search` | locus | Client-managed paging | Provider iterator, local ceiling of 3000 loci | Follow the iterator to exhaustion or fail at the local result ceiling | Not measurable (2026-12-15). Availability probe succeeded. |
| `search` | locus | Client-managed paging | Provider iterator, local ceiling of 3000 loci | Follow the iterator to exhaustion or fail at the local result ceiling | Not measurable (2026-12-15). Availability probe succeeded. |

## antares / ZTF

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `cone_search` | locus | Client-managed paging | Provider iterator, local ceiling of 3000 loci | Follow the iterator to exhaustion or fail at the local result ceiling | Not measurable (2026-12-15). Probe unavailable. Failure class: AntaresException. |
| `search` | locus | Client-managed paging | Provider iterator, local ceiling of 3000 loci | Follow the iterator to exhaustion or fail at the local result ceiling | Not measurable (2026-12-15). Availability probe succeeded. |

## fink / LSST

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `conesearch` | alert | Scan cap | `n` = 100 alert rows per HEALPix pixel | Warn that the provider may have scanned an incomplete population | Not measurable (2026-12-15). Availability probe succeeded. |

`tags` and `resolver` are unused by Alertissimo capabilities.

## fink / ZTF

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `conesearch` | alert | Scan cap | `n` = 10000 alert rows per HEALPix pixel | Warn that the provider may have scanned an incomplete population | Not measurable (2026-12-15). Availability probe succeeded. |
| `latests` | alert | Result ceiling | `n` = 100 | Fail when the returned row count reaches the ceiling | Verified (2026-12-15). Requested 3, received 3 alert rows. |
| `anomaly` | alert | Result ceiling | `n` = 1000 | Fail when the returned row count reaches the ceiling | Verified (2026-12-15). Requested 3, received 3 alert rows. |

## lasair / LSST

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `query` | object | Page size | 1000 rows per page | Alertissimo asks for up to 1000 rows per page and follows full pages | Verified (2026-12-15). Pages returned 1000 and 1000 rows with 0 overlapping rows. 1001 accepted (1001 rows). |
| `query` | object | Pages followed | 1000 × 3 = 3000 object rows per paginated execution | Fail if another page is needed. Narrow the search | Local execution policy |

## lasair / ZTF

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `query` | object | Page size | 1000 rows per page | Alertissimo asks for up to 1000 rows per page and follows full pages | Verified (2026-12-15). Pages returned 1000 and 1000 rows with 0 overlapping rows. 1001 accepted (1001 rows). |
| `query` | object | Pages followed | 1000 × 3 = 3000 object rows per paginated execution | Fail if another page is needed. Narrow the search | Local execution policy |
