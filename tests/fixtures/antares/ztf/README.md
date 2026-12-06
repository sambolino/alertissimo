# Authoritative ANTARES/ZTF client-visible evidence

Captured **2026-08-12** with the official **`antares-client 1.14.0`** for ZTF object `ZTF20aafqubg` / ANTARES locus `ANT2020nb5h6`. These frozen files cover `get_by_ztf_object_id`, `get_by_id`, `search`, `cone_search`, and the rich Locus's lazy `alerts`, `lightcurve`, and `catalog_objects` relationships. Search returned one locus; the 1-arcsec cone returned four. The six non-empty catalog families are AllWISE, 2MASS PSC, Gaia DR3 variability, Bailer-Jones Gaia EDR3 distances, Gaia DR3 source, and the Bright Guide Star Catalog.

The capture contains 316 Alerts: 70 candidates and 246 upper limits. The selected ANTARES lightcurve contains 280 unique Alert IDs (56 candidates and 224 upper limits), all a subset of the Alerts; it omits 36 valid Alerts, so Alert objects—not the lightcurve—are the authoritative observation history. No selection rule is inferred. A supplementary manual probe found 316 `locus.timeseries` rows; that duplicate representation was intentionally not committed.

To serialize client-visible Python values, datetime/Timestamp values became ISO strings, NumPy scalars became Python scalars, NaN/Inf became JSON `null`, and DataFrames became lists of row dictionaries. These are representation-only conversions, distinct from Alertissimo's semantic normalization. Tests assemble the independently frozen core, alerts, and catalogs in memory to mirror an accessed lazy Locus; no fixture claims to be a single raw HTTP response.

## Exact semantic leaf audit

| Evidence branch | Mapped | Intentionally unmapped | Delegated / structural | Unaccounted |
|---|---:|---:|---:|---:|
| rich `get_by_ztf_object_id` composite | 85 | 817 | 712 | 0 |
| `get_by_id` locus core | 4 | 187 | 0 | 0 |
| `search` locus rows | 4 | 186 | 0 | 0 |
| `cone_search` locus rows | 4 | 186 | 0 | 0 |
| Alert rows | 38 | 79 | 0 | 0 |
| 2MASS PSC | 9 | 58 | 0 | 0 |
| AllWISE | 11 | 288 | 0 | 0 |
| Bright Guide Star Catalog | 3 | 58 | 0 | 0 |
| Gaia DR3 source | 14 | 138 | 0 | 0 |
| Gaia DR3 variability | 3 | 3 | 0 | 0 |
| Bailer-Jones EDR3 distances | 3 | 7 | 0 | 0 |
| lightcurve secondary representation | 0 | 14 | 0 | 0 |

The rich audit separately selects the locus core, 316 Alert rows, and each of the six direct-row catalog branches. Lightcurve fields—including ANTARES corrected magnitudes—are explicit secondary-representation debt and do not emit duplicate detections. **Unaccounted leaves: 0.**

## Follow-up convergence audit

### Catalogue classification follow-up

The original audit table above is retained as historical evidence. Five former
debt leaves now map to classification fields on their existing crossmatch records:
the Gaia DSC-Combmod galaxy/quasar/star probabilities, and the Gaia variability
class and classifier-name fields. The paths match the existing ANTARES/LSST
catalogue mappings. No capture bytes changed, and no candidate-level
classification record or retrieval recipe was introduced.

| Current evidence branch | Mapped | Intentionally unmapped | Delegated / structural | Unaccounted |
|---|---:|---:|---:|---:|
| rich `get_by_ztf_object_id` composite | 224 | 678 | 712 | 0 |
| AllWISE | 48 | 251 | 0 | 0 |
| 2MASS PSC | 28 | 39 | 0 | 0 |
| Gaia DR3 source | 62 | 90 | 0 | 0 |
| Gaia DR3 variability | 5 | 1 | 0 | 0 |
| Bailer-Jones EDR3 distances | 10 | 0 | 0 | 0 |
| Bright Guide Star Catalog | 29 | 32 | 0 | 0 |

The current table includes the reviewed Gaia source, variability and distance
updates of 5 December 2026. Bailer-Jones medians and verified lower bounds stay
in pc. The maintainer accepted the `_2` aliases as upper bounds from CDS's
case-only bound naming and the frozen lower < median < upper ordering.
The AllWISE subset includes profile-fit and standard-aperture photometry, native
DN flux and native flags. Flagged uncertainties are unknown even when the imported
numeric field is zero; upper-limit magnitudes and all raw capture values remain.
AllWISE aperture-limit state now separately tests bit 32. The 2MASS review uses
total `*_msigcom` errors rather than component `*_cmsig` errors, with source
quality flags guarding invalid sigmas. The source error ellipse retains native
arcsec axes and East-of-North angle; source JD is converted to MJD without a
time-scale assumption. Raw IDs, including the designation's trailing space, are unchanged.
The variability classifier string is retained verbatim. No probability is inferred
from the remaining `solid` field. Locus anomaly outputs remain explicit debt pending
a verified method and validity interpretation; catalogue membership and filter tags
are not promoted to a transient physical class.

The GSC review uses public `hstID` instead of the internal `gscID2`: the one ZTF
row and five LSST rows have six distinct, nonblank names, with no collisions.
The native photometry, year epoch, morphology code and flags stay exact, including
the ZTF star code zero. J/H/K placeholders remain null. Imported degree helpers
agree with native radians within 1e-9 degree on all six rows. Position angle stays
raw because its East-of-North convention is unestablished. No capture bytes change.

### Alert and lightcurve convergence

The Alert audit now converges 17 additional established ZTF fields: aperture photometry (`ztf_magap`, `ztf_sigmagap`, `ztf_magapbig`, `ztf_sigmagapbig`), exposure (`ztf_exptime`), calibration (`ztf_magzpsci`, `ztf_magzpsciunc`, `ztf_magzpscirms`, `ztf_clrcoeff`, `ztf_clrcounc`), reference-source image metrics (`ztf_chinr`, `ztf_sharpnr`), and provenance (`ztf_pid`, `ztf_nid`, `ztf_rfid`, `ztf_field`, `ztf_programid`). All observed values of these mapped fields were inspected; none uses a missing-value sentinel in this fixture, so no sentinel transform is justified for them. Sentinel-bearing provider fields remain explicit debt rather than being cleaned generically.

The fixture-driven lightcurve audit mechanically unions every row's keys and compares them with an explicit audit-only secondary-debt namespace, confirming exactly 14 observed columns, 0 mapped columns, 14 intentionally secondary columns, and 0 unaccounted columns. It produces 0 semantic records and therefore does not duplicate the 316 Alert-derived detections. Alerts remain the runtime-authoritative observations; production portfolio construction neither requests nor accesses the lazy client lightcurve property.
