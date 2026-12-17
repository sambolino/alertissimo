# Documentation captures

Captured 2026-12-12T18:54:41+00:00 at commit `cf946ad786ae94b7d82d4fb66d17ca774d6084e7` (DSL version 38).

## SN 2023ixf: ZTF object ID by broker (10 arcsec cone)

- **alerce:** ZTF18aaksqum (8.161"), ZTF23aaklqou (0.067")
- **fink:** ZTF23aaklqou (?")
- **lasair:** ZTF23aaklqou (0.008")
- **antares:** ZTF23aaklqou (0.061"), ZTF18aaksqum (8.256")

Chosen ID: `ZTF23aaklqou` (votes: {'ZTF18aaksqum': 2, 'ZTF23aaklqou': 4})

## Documentation sets

- **ztf:** `ZTF23aaklqou` (SN 2023ixf), `ZTF26aaonmha` (SN 2026gzf), `ZTF26abbrrpr` (AT 2026pab), `ZTF20aaywnna` (3C 273), `ZTF26aahjpbx` (counterpart from match_lsst_to_ztf_via_lasair)
- **lsst:** `170587117485817955` (AT 2026qhm), `170032917163016282` (AT 2026ekf), `314003014107006318` (supernova with pre-explosion activity), `170503521580875964` (counterpart from match_ztf_to_lsst_via_lasair)

Cross-survey counterparts kept by each match:

- match_ztf_to_lsst_via_lasair: `314003014107006318`, `170503521580875964`
- match_ztf_to_lsst_via_fink: none
- match_lsst_to_ztf_via_lasair: `ZTF26aahjpbx`, `ZTF26aaonmha`, `ZTF26abbrrpr`
- match_lsst_to_ztf_via_alerce: `ZTF26aahjpbx`, `ZTF26aaonmha`, `ZTF26abbrrpr`

## Programs

| Group | Program | Status | Portfolios | Record types | Note |
|---|---|---|---|---|---|
| sn2023ixf | cone_alerce | ok | 2 | classification@headline:alerce ×2, classification@none:alerce ×2, summary@ztf:alerce ×2 |  |
| sn2023ixf | cone_fink | ok | 1 | classification@fink ×1, classification@headline:fink ×1, crossmatch@simbad:fink ×1, measurement@ztf:fink ×1, summary@ztf:fink ×1 | provider_truncation_possible: fink/ztf/conesearch; Fink limits cone-scan alert rows per HEALPix pixel (n=10000 sent) before grouping and spatial filtering, without an overflow flag; the result may be incomplete. |
| sn2023ixf | cone_lasair | ok | 1 | summary@ztf:lasair ×2 |  |
| sn2023ixf | cone_antares | ok | 2 | classification@headline:antares ×1, classification@isolation_forest:antares ×1, summary@ztf:antares ×2 |  |
| quasar_3c273 | cone_ztf_alerce | ok | 3 | classification@headline:alerce ×3, classification@none:alerce ×3, summary@ztf:alerce ×3 |  |
| quasar_3c273 | cone_ztf_fink | ok | 0 |  | provider_truncation_possible: fink/ztf/conesearch; Fink limits cone-scan alert rows per HEALPix pixel (n=10000 sent) before grouping and spatial filtering, without an overflow flag; the result may be incomplete. |
| quasar_3c273 | cone_ztf_lasair | ok | 3 | summary@ztf:lasair ×6 |  |
| quasar_3c273 | cone_ztf_antares | ok | 2 | classification@headline:antares ×1, classification@isolation_forest:antares ×1, summary@ztf:antares ×2 |  |
| quasar_3c273 | cone_lsst_alerce | error |  |  | WorkflowExecutionError: step_index 0 execution failed: APIError: {'Error code': 422, 'Message': [{'type': 'less_than_equal', 'loc': ['query', 'page_size'], 'msg': 'Input should be less than or equal to 200', 'input': '10 |
| quasar_3c273 | cone_lsst_fink | ok | 0 |  | provider_truncation_possible: fink/lsst/conesearch; Fink limits cone scans to 100 rows per HEALPix pixel before grouping and filtering, and live checks found objects known to Fink by ID missing from cone results even bel |
| quasar_3c273 | cone_lsst_lasair | ok | 0 |  |  |
| quasar_3c273 | cone_lsst_antares | ok | 2 | summary@lsst:antares ×2 |  |
| sets | match_ztf_to_lsst_via_lasair | ok | 4 | classification@headline:lasair ×2, classification@r0b_lvra:lasair ×2, classification@sherlock:lasair ×4, classification@tns:lasair ×4, crossmatch@tns:lasair ×4, crossmatch@unknown:lasair ×4, lightcurve@lsst:lasair ×2, measurement@lsst:lasair ×363, measurement@ztf:lasair ×191, summary@lsst:lasair ×4, |  |
| sets | match_ztf_to_lsst_via_fink | ok | 0 |  | evidence_unavailable: fink/lsst/conesearch for Match 1: count=3, ids=[('ztf', 'ZTF26abbrrpr'), ('ztf', 'ZTF26aaonmha'), ('ztf', 'ZTF23aaklqou')] |
| sets | match_lsst_to_ztf_via_lasair | ok | 6 | classification@headline:lasair ×3, classification@r0b_lvra:lasair ×3, classification@sherlock:lasair ×3, classification@tns:lasair ×3, crossmatch@tns:lasair ×3, crossmatch@unknown:lasair ×3, lightcurve@lsst:lasair ×3, measurement@lsst:lasair ×542, summary@lsst:lasair ×3, summary@ztf:lasair ×6 |  |
| sets | match_lsst_to_ztf_via_alerce | ok | 6 | classification@none:alerce ×3, summary@lsst:alerce ×3, summary@ztf:alerce ×3 |  |
| set_ztf | alerce_classification | ok | 5 | classification@headline:alerce ×5, classification@lc_classifier:alerce ×64, classification@lc_classifier_atat_forced_phot_beta:alerce ×128, classification@lc_classifier_bhrf_forced_phot:alerce ×84, classification@lc_classifier_bhrf_forced_phot_beta:alerce ×44, classification@lc_classifier_bhrf_force |  |
| set_ztf | alerce_crossmatch | ok | 5 | crossmatch@apass:alerce ×2, crossmatch@decals_dr5:alerce ×3, crossmatch@first:alerce ×2, crossmatch@gaia_dr1:alerce ×3, crossmatch@gaia_dr2:alerce ×4, crossmatch@galex_dr6plus7:alerce ×1, crossmatch@hsc_v2:alerce ×2, crossmatch@ned:alerce ×3, crossmatch@nvss:alerce ×1, crossmatch@sdss_dr10:alerce ×3 |  |
| set_ztf | alerce_lightcurve | ok | 5 | lightcurve@ztf:alerce ×5, measurement@ztf:alerce ×642, summary@ztf:alerce ×10 |  |
| set_ztf | alerce_summary_feature | ok | 5 | summary@ztf:alerce ×9 |  |
| set_ztf | fink_classification | ok | 4 | classification@fink ×100, classification@headline:fink ×4, classification@kilonova:fink ×8, classification@random_forest_snia:fink ×1, classification@sextractor:fink ×115, classification@snn:fink ×45, classification@superluminous:fink ×14, classification@tns:fink ×97, crossmatch@gaia_dr1:fink ×115,  |  |
| set_ztf | fink_crossmatch | ok | 4 | classification@fink ×100, classification@headline:fink ×4, classification@kilonova:fink ×8, classification@random_forest_snia:fink ×1, classification@sextractor:fink ×115, classification@snn:fink ×45, classification@superluminous:fink ×14, classification@tns:fink ×97, crossmatch@gaia_dr1:fink ×115,  |  |
| set_ztf | fink_lightcurve | ok | 4 | classification@fink ×100, classification@headline:fink ×4, classification@kilonova:fink ×8, classification@random_forest_snia:fink ×1, classification@sextractor:fink ×115, classification@snn:fink ×45, classification@superluminous:fink ×14, classification@tns:fink ×97, crossmatch@gaia_dr1:fink ×115,  |  |
| set_ztf | lasair_classification | ok | 5 | classification@headline:lasair ×5, classification@sherlock:lasair ×5, classification@tns:lasair ×4, crossmatch@ned_d:lasair ×1, crossmatch@tns:lasair ×5, crossmatch@unknown:lasair ×4, measurement@ztf:lasair ×641, summary@ztf:lasair ×5 |  |
| set_ztf | lasair_crossmatch | ok | 5 | classification@headline:lasair ×5, classification@sherlock:lasair ×10, classification@tns:lasair ×4, crossmatch@ned_d:lasair ×2, crossmatch@panstarrs_dr1:lasair ×16, crossmatch@sdss_dr12:lasair ×2, crossmatch@tns:lasair ×5, crossmatch@unknown:lasair ×14, measurement@ztf:lasair ×641, summary@ztf:lasa |  |
| set_ztf | lasair_lightcurve | ok | 5 | classification@headline:lasair ×5, classification@sherlock:lasair ×5, classification@tns:lasair ×4, crossmatch@ned_d:lasair ×1, crossmatch@tns:lasair ×5, crossmatch@unknown:lasair ×4, lightcurve@ztf:lasair ×5, measurement@ztf:lasair ×1282, summary@ztf:lasair ×10 |  |
| set_ztf | antares_classification | ok | 5 | classification@headline:antares ×5, classification@isolation_forest:antares ×1, classification@sextractor:antares ×196, crossmatch@gaia_dr1:antares ×89, crossmatch@gaia_dr3:antares ×1, crossmatch@panstarrs_dr1:antares ×89, lightcurve@ztf:antares ×5, measurement@ztf:antares ×884, summary@ztf:antares  |  |
| set_ztf | antares_crossmatch | ok | 5 | classification@headline:antares ×5, classification@isolation_forest:antares ×1, classification@sextractor:antares ×196, crossmatch@gaia_dr1:antares ×89, crossmatch@gaia_dr3:antares ×1, crossmatch@panstarrs_dr1:antares ×89, lightcurve@ztf:antares ×5, measurement@ztf:antares ×884, summary@ztf:antares  |  |
| set_ztf | antares_lightcurve | ok | 5 | classification@headline:antares ×5, classification@isolation_forest:antares ×1, classification@sextractor:antares ×196, crossmatch@gaia_dr1:antares ×89, crossmatch@gaia_dr3:antares ×1, crossmatch@panstarrs_dr1:antares ×89, lightcurve@ztf:antares ×5, measurement@ztf:antares ×884, summary@ztf:antares  |  |
| set_ztf | multi_classification | ok | 5 | classification@fink ×200, classification@headline:alerce ×5, classification@headline:antares ×5, classification@headline:fink ×4, classification@headline:lasair ×5, classification@isolation_forest:antares ×2, classification@kilonova:fink ×16, classification@lc_classifier:alerce ×64, classification@l |  |
| set_ztf | multi_confirm_supernova | ok | 3 | classification@fink ×66, classification@headline:alerce ×3, classification@headline:antares ×3, classification@headline:fink ×3, classification@headline:lasair ×3, classification@kilonova:fink ×16, classification@lc_classifier:alerce ×32, classification@lc_classifier_atat_forced_phot_beta:alerce ×63 |  |
| set_lsst | alerce_classification | ok | 4 | classification@headline:alerce ×4, classification@stamp_classifier_rubin_beta:alerce ×20, classification@stamp_classifier_rubin_beta_20260421:alerce ×20, summary@lsst:alerce ×8 |  |
| set_lsst | alerce_crossmatch | ok | 4 | crossmatch@apass:alerce ×1, crossmatch@decals_dr5:alerce ×2, crossmatch@gaia_dr1:alerce ×1, crossmatch@gaia_dr2:alerce ×2, crossmatch@galex_dr6plus7:alerce ×2, crossmatch@ned:alerce ×2, crossmatch@sdss_dr10:alerce ×2, crossmatch@skymapper:alerce ×1, crossmatch@twomass_psc:alerce ×1, crossmatch@twoma |  |
| set_lsst | alerce_lightcurve | ok | 4 | lightcurve@lsst:alerce ×4, measurement@lsst:alerce ×590, summary@lsst:alerce ×8 |  |
| set_lsst | alerce_summary_feature | ok | 4 | summary@lsst:alerce ×5 |  |
| set_lsst | fink_classification | ok | 4 | classification@cats:fink ×209, classification@fink ×4, classification@headline:fink ×4, classification@snn:fink ×209, classification@tns:fink ×209, crossmatch@gaia_dr3:fink ×209, crossmatch@legacy_survey_dr8:fink ×154, crossmatch@mangrove:fink ×209, crossmatch@tns:fink ×209, lightcurve@lsst:fink ×4, |  |
| set_lsst | fink_crossmatch | ok | 4 | classification@cats:fink ×209, classification@fink ×4, classification@headline:fink ×4, classification@snn:fink ×209, classification@tns:fink ×209, crossmatch@gaia_dr3:fink ×209, crossmatch@legacy_survey_dr8:fink ×154, crossmatch@mangrove:fink ×209, crossmatch@tns:fink ×209, lightcurve@lsst:fink ×4, |  |
| set_lsst | fink_lightcurve | ok | 4 | classification@cats:fink ×209, classification@fink ×4, classification@headline:fink ×4, classification@snn:fink ×209, classification@tns:fink ×209, crossmatch@gaia_dr3:fink ×209, crossmatch@legacy_survey_dr8:fink ×154, crossmatch@mangrove:fink ×209, crossmatch@tns:fink ×209, lightcurve@lsst:fink ×8, |  |
| set_lsst | lasair_classification | ok | 4 | classification@headline:lasair ×4, classification@r0b_lvra:lasair ×4, classification@sherlock:lasair ×4, classification@tns:lasair ×3, crossmatch@desi:lasair ×1, crossmatch@tns:lasair ×4, crossmatch@unknown:lasair ×3, lightcurve@lsst:lasair ×4, measurement@lsst:lasair ×581, summary@lsst:lasair ×4 |  |
| set_lsst | lasair_crossmatch | error |  |  | WorkflowExecutionError: step_index 1 execution failed: HTTPError: HTTP Error 400: Bad Request |
| set_lsst | lasair_lightcurve | ok | 4 | classification@headline:lasair ×4, classification@r0b_lvra:lasair ×4, classification@sherlock:lasair ×4, classification@tns:lasair ×3, crossmatch@desi:lasair ×1, crossmatch@tns:lasair ×4, crossmatch@unknown:lasair ×3, lightcurve@lsst:lasair ×4, measurement@lsst:lasair ×581, summary@lsst:lasair ×4 |  |
| set_lsst | antares_classification | ok | 4 | classification@headline:antares ×4, crossmatch@gaia_dr3:antares ×1, lightcurve@lsst:antares ×4, measurement@lsst:antares ×581, summary@lsst:antares ×262 |  |
| set_lsst | antares_crossmatch | ok | 4 | crossmatch@gaia_dr3:antares ×1, lightcurve@lsst:antares ×4, measurement@lsst:antares ×581, summary@lsst:antares ×262 |  |
| set_lsst | antares_lightcurve | ok | 4 | crossmatch@gaia_dr3:antares ×1, lightcurve@lsst:antares ×4, measurement@lsst:antares ×581, summary@lsst:antares ×262 |  |
| set_lsst | multi_classification | ok | 4 | classification@cats:fink ×209, classification@fink ×8, classification@headline:alerce ×4, classification@headline:antares ×4, classification@headline:fink ×4, classification@headline:lasair ×4, classification@r0b_lvra:lasair ×8, classification@sherlock:lasair ×8, classification@snn:fink ×209, classi |  |
| set_lsst | multi_confirm_supernova | ok | 3 | classification@cats:fink ×81, classification@fink ×6, classification@headline:alerce ×3, classification@headline:fink ×3, classification@headline:lasair ×3, classification@r0b_lvra:lasair ×6, classification@sherlock:lasair ×6, classification@snn:fink ×81, classification@stamp_classifier_rubin_beta:a |  |
