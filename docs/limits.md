# Provider limits

One row is one item returned by a provider. ALeRCE and Lasair object queries return object rows. Fink can return several alert rows for the same object. ANTARES returns loci, which can contain alerts from more than one survey.

- **Page size** is the number of rows per request. Alertissimo follows pages until the provider indicates exhaustion or a page is short. A safe requested size can be lower than the provider's maximum.
- **Pages followed** is Alertissimo's ceiling on a paginated scan. When another page is required beyond that ceiling, Alertissimo fails and asks you to narrow the search.
- **Result ceiling** is the maximum rows in a single limited response. When the response reaches the ceiling, Alertissimo fails because more rows may exist.
- **Scan cap** limits how many rows a provider reads before filtering. Alertissimo warns because an empty response can still be incomplete.
- **Client-managed paging** is followed by the provider's client. Alertissimo consumes the iterator until it ends.

Evidence calls also have run-wide planning and execution budgets. A policy stop means the search stopped before completeness was established.

The weekly audit checks declared requests and records availability. It reports differences for review and leaves the declarations for a normal PR.

## alerce / LSST

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `query_objects` | object | Page size | `page_size` = 200 (automatic default capped from 1000 where applicable) | Follow another page after a full page | Verified (2026-12-13). Pages returned 200 and 200 rows, with zero overlapping rows when ordered by oid. 201 rejected (HTTP 422). |
| `query_objects` | object | Pages followed | 3 | Fail if another page is needed. Narrow the search | Local execution policy |
| Evidence calls | — | Run budget | Warn above 200, fail before exceeding 1000 (including latest walks at 1000) | Warn or fail as indicated | Local execution policy |

## alerce / ZTF

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `query_objects` | object | Page size | `page_size` = 1000 (automatic default capped from 1000 where applicable) | Follow another page after a full page | Verified (2026-12-13). Pages returned 1000 and 1000 rows, with zero overlapping rows. 1001 accepted (1001 rows). |
| `query_objects` | object | Pages followed | 3 | Fail if another page is needed. Narrow the search | Local execution policy |
| Evidence calls | — | Run budget | Warn above 200, fail before exceeding 1000 (including latest walks at 1000) | Warn or fail as indicated | Local execution policy |

## antares / LSST

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `cone_search` | locus | Client-managed paging | Provider iterator | Consume the iterator until the provider ends it | Not measurable (2026-12-13). Availability not yet probed. |
| `search` | locus | Client-managed paging | Provider iterator | Consume the iterator until the provider ends it | Not measurable (2026-12-13). Availability not yet probed. |
| Evidence calls | — | Run budget | Warn above 200, fail before exceeding 1000 (including latest walks at 1000) | Warn or fail as indicated | Local execution policy |

## antares / ZTF

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `cone_search` | locus | Client-managed paging | Provider iterator | Consume the iterator until the provider ends it | Not measurable (2026-12-13). Availability not yet probed. |
| `search` | locus | Client-managed paging | Provider iterator | Consume the iterator until the provider ends it | Not measurable (2026-12-13). Availability not yet probed. |
| Evidence calls | — | Run budget | Warn above 200, fail before exceeding 1000 (including latest walks at 1000) | Warn or fail as indicated | Local execution policy |

## fink / LSST

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `conesearch` | alert | Scan cap | `n` = 100 alert rows per HEALPix pixel | Warn that the provider may have scanned an incomplete population | Not measurable (2026-12-13). Availability not yet probed. |
| Evidence calls | — | Run budget | Warn above 200, fail before exceeding 1000 (including latest walks at 1000) | Warn or fail as indicated | Local execution policy |

`tags` and `resolver` are unused by Alertissimo capabilities.

## fink / ZTF

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `conesearch` | alert | Scan cap | `n` = 10000 alert rows per HEALPix pixel | Warn that the provider may have scanned an incomplete population | Not measurable (2026-12-13). Availability not yet probed. |
| `latests` | alert | Result ceiling | `n` = 100 | Fail when the returned row count reaches the ceiling | Verified (2026-12-13). Requested 3, received 3 alert rows. |
| `anomaly` | alert | Result ceiling | `n` = 1000 | Fail when the returned row count reaches the ceiling | Verified (2026-12-13). Requested 3, received 3 alert rows. |
| Evidence calls | — | Run budget | Warn above 200, fail before exceeding 1000 (including latest walks at 1000) | Warn or fail as indicated | Local execution policy |

## lasair / LSST

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `query` | object | Page size | `limit` = 1000 (automatic default capped from 1000 where applicable) | Follow another page after a full page | Unavailable (2026-12-13). Credentials were unavailable for the initial check. |
| `query` | object | Pages followed | 3 | Fail if another page is needed. Narrow the search | Local execution policy |
| Evidence calls | — | Run budget | Warn above 200, fail before exceeding 1000 (including latest walks at 1000) | Warn or fail as indicated | Local execution policy |

## lasair / ZTF

| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |
|---|---|---|---|---|---|
| `query` | object | Page size | `limit` = 1000 (automatic default capped from 1000 where applicable) | Follow another page after a full page | Unavailable (2026-12-13). Credentials were unavailable for the initial check. |
| `query` | object | Pages followed | 3 | Fail if another page is needed. Narrow the search | Local execution policy |
| Evidence calls | — | Run budget | Warn above 200, fail before exceeding 1000 (including latest walks at 1000) | Warn or fail as indicated | Local execution policy |
