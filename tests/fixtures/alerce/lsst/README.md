# Authoritative ALeRCE/LSST Python-client fixtures

The August fixtures are the JSON-serialized return values captured on **2026-08-11** from the official `alerce` **2.3.1** package, using `alerce.core.Alerce` through its multisurvey LSST route with `survey="lsst"`, `format="json"`, a finite 20-second HTTP timeout, and live OID `170587117485817955`. They are captured client return values, not schema-generated examples and not direct REST responses. `capture_manifest.json` records the calls and outcomes.

## Observed response shapes

| Call | Captured result |
|---|---|
| `query_objects` (requested OID only) | `list[2]`; both rows have the same `oid`, `tid`, and `sid`, and each carries a classification |
| `query_object` | `dict` with 15 scalar leaves |
| `query_detections` | `list[16]`, with 102 distinct scalar leaf names |
| `query_forced_photometry` | `list[10]`, with 14 distinct scalar leaf names |
| `query_non_detections` | `list[0]` |
| `query_lightcurve` | `detections=list[16]`, `non_detections=list[0]`, `forced_photometry=list[10]` |
| `query_probabilities` | `list[10]`, with 5 distinct scalar leaf names |
| `query_magstats` | `NotImplementedError: Multisurvey query_magstats not implemented.` |
| `query_features` | `NotImplementedError: Multisurvey query_features not implemented.` |

The object summary reports `n_det=16`, `n_forced=23`, and `n_non_det=0`. The 16 returned detections agree with `n_det`, and the empty non-detection result agrees with `n_non_det`. In contrast, both `query_forced_photometry` and the light-curve forced-photometry branch contain 10 rows, which does **not** equal `n_forced=23`. These fixtures establish only the observed 10 returned rows; they do not establish why the counts differ or that all forced measurements were returned.

The empty non-detection fixture is authoritative for this object only. It does not establish a concrete non-detection row shape or imply that the endpoint is globally empty. The client endpoint and all three LSST light-curve branches remain represented, while no non-empty row is fabricated.

## Leaf accounting

Counts are distinct observed scalar leaf paths after homogeneous list rows are collapsed. The light-curve total audits both populated delegated row families; its 116 branch leaves are structural at the bundle level and independently accounted by the nested definitions.

| Fixture/branch | Observed | Mapped | Intentionally unmapped | Delegated/structural | Unaccounted |
|---|---:|---:|---:|---:|---:|
| `query_objects` | 19 | 5 | 14 | 0 | 0 |
| `query_object` | 15 | 9 | 6 | 0 | 0 |
| `query_detections` | 102 | 88 | 14 | 0 | 0 |
| `query_non_detections` | 0 | 0 | 0 | 0 | 0 |
| `query_forced_photometry` | 14 | 11 | 3 | 0 | 0 |
| `query_lightcurve` populated delegated branches | 116 | 99 | 17 | 116 | 0 |
| `query_probabilities` | 5 | 5 | 0 | 0 | 0 |

## Semantic audit boundary

The audit covers the captured core object, detection, forced-photometry, light-curve, and classification payloads. `query_objects` is classification-bearing: one OID can occur in multiple rows because separate classifiers contribute selected results. Each captured rank-1 result remains an independent `classification@{producer}:alerce` record, with the classifier/model as producer and ALeRCE as channel. The row `oid` is also emitted as a minimal `summary@lsst:alerce` so the classifier result retains its object association through the shared internal payload key/index. Repeated same-OID rows can therefore produce duplicate minimal summaries; generic summary deduplication is intentionally outside this corrective patch. The remaining repeated object-statistic columns stay intentionally unmapped rather than duplicating the full summary for every classifier row. Full probability rows remain assessments rather than synthesized winners.

The Python-client capture supplies no nonempty non-detection row or results for uncaptured `query_feature`, classifier/class vocabulary, stamp, AVRO, or catsHTM methods.


## December REST feature captures

The three `query_features*.json` files were captured through
`GET https://api-lsst.alerce.online/features_api/features` with `survey_id=lsst`
and the documented `oid` parameter. They preserve the unfiltered response.
The largest capture, `query_features.json` (object `313893021775560722`),
has 549 rows of `27.9.0`, including all five colour pairs, and one
row of `27.5.7a31`. Objects `170050494073930754` and `171171985433296957`
contribute another 33 and 13 rows of `27.9.0`. Explicit summary feature
retrieval requests `version=27.9.0`; tests use the unfiltered captures to
exercise the redundant local version check as well.

Refresh the spelling hints from the fixture arrays or newer captured responses
with the declared version. Run from the repository root.

```sh
PYTHONPATH=. python scripts/generate_feature_name_hints.py \
    alertissimo/data_layer/providers/alerce/lsst/mappings.yaml \
    tests/fixtures/alerce/lsst/query_features*.json \
    > alertissimo/data_layer/providers/alerce/lsst/feature_names.yaml
```

For ZTF, use the `ztf` paths in the same command. Names are scoped to observed
feature containers and provide spelling hints for future requests.


## December REST magstats capture

`query_magstats.json` contains the 82-field DiaObject statistics row for
`170587117485817955`, captured from the Rubin REST endpoint
`/magstat_api/magstats?survey_id=lsst&oid=170587117485817955`. The August
Python-client outcome above remains part of the capture record. The REST
snapshot preserves the original nulls and rounded values. The normalization
tests also use the August detection rows to recompute the reported maximum
signed slopes in nJy/day for g, r and i.
