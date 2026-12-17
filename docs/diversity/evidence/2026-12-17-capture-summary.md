# Documentation captures

Captured 2026-12-17T13:53:18+00:00 at commit `866fda83dc06879aa915de04db42e10fa6313fc8` (DSL version 41).

## SN 2023ixf: ZTF object ID by broker (10 arcsec cone)

- **alerce:** ZTF18aaksqum (8.161"), ZTF23aaklqou (0.067")
- **fink:** ZTF23aaklqou (0.111")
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
| sn2023ixf | cone_alerce | ok | 2 | classification@headline:alerce ×2, classification@none:alerce ×2, summary@alertissimo:alerce ×2, summary@ztf:alerce ×2 |  |
| sn2023ixf | cone_fink | ok | 1 | classification@fink ×1, classification@headline:fink ×1, crossmatch@simbad:fink ×1, measurement@ztf:fink ×1, summary@alertissimo:fink ×1, summary@ztf:fink ×1 | provider_truncation_possible: fink/ztf/conesearch; Fink limits cone-scan alert rows per HEALPix pixel (n=10000 sent) before grouping and spatial filtering, without an overflow flag; the result may be incomplete. |
| sn2023ixf | cone_lasair | ok | 1 | summary@alertissimo:lasair ×1, summary@ztf:lasair ×2 |  |
| sn2023ixf | cone_antares | ok | 2 | classification@headline:antares ×1, classification@isolation_forest:antares ×1, summary@alertissimo:antares ×2, summary@ztf:antares ×2 |  |
| quasar_3c273 | cone_ztf_alerce | ok | 3 | classification@headline:alerce ×3, classification@none:alerce ×3, summary@alertissimo:alerce ×3, summary@ztf:alerce ×3 |  |
| quasar_3c273 | cone_ztf_fink | ok | 0 |  | provider_truncation_possible: fink/ztf/conesearch; Fink limits cone-scan alert rows per HEALPix pixel (n=10000 sent) before grouping and spatial filtering, without an overflow flag; the result may be incomplete. |
| quasar_3c273 | cone_ztf_lasair | ok | 3 | summary@alertissimo:lasair ×3, summary@ztf:lasair ×6 |  |
| quasar_3c273 | cone_ztf_antares | ok | 2 | classification@headline:antares ×1, classification@isolation_forest:antares ×1, summary@alertissimo:antares ×2, summary@ztf:antares ×2 |  |
| quasar_3c273 | cone_lsst_alerce | ok | 0 |  |  |
| quasar_3c273 | cone_lsst_fink | ok | 0 |  | provider_truncation_possible: fink/lsst/conesearch; Fink limits cone scans to 100 rows per HEALPix pixel before grouping and filtering, and live checks found objects known to Fink by ID missing from cone results even bel |
| quasar_3c273 | cone_lsst_lasair | ok | 0 |  |  |
| quasar_3c273 | cone_lsst_antares | ok | 0 |  | candidate_survey_identity_missing: antares/lsst/cone_search excluded 2 loci without a Rubin object ID |
| sets | match_ztf_to_lsst_via_lasair | ok | 4 | classification@headline:lasair ×2, classification@sherlock:lasair ×2, classification@tns:lasair ×2, crossmatch@2mass_ps1:lasair ×1, crossmatch@ned:lasair ×1, crossmatch@tns:lasair ×2, measurement@ztf:lasair ×191, summary@lsst:lasair ×4, summary@ztf:lasair ×2 |  |
| sets | match_ztf_to_lsst_via_fink | ok | 0 |  | evidence_unavailable: fink/lsst/conesearch for Match 1: count=3, ids=[('ztf', 'ZTF26abbrrpr'), ('ztf', 'ZTF26aaonmha'), ('ztf', 'ZTF23aaklqou')] |
| sets | match_lsst_to_ztf_via_lasair | ok | 6 | classification@headline:lasair ×3, classification@r0b_lvra:lasair ×3, classification@sherlock:lasair ×3, classification@tns:lasair ×3, crossmatch@2mass_ps1:lasair ×1, crossmatch@tns:lasair ×3, crossmatch@unknown:lasair ×2, lightcurve@lsst:lasair ×3, measurement@lsst:lasair ×624, summary@lsst:lasair  |  |
| sets | match_lsst_to_ztf_via_alerce | ok | 6 | classification@none:alerce ×3, summary@lsst:alerce ×3, summary@ztf:alerce ×3 |  |
| set_ztf | alerce_classification | ok | 5 | classification@headline:alerce ×5, classification@lc_classifier:alerce ×64, classification@lc_classifier_atat_forced_phot_beta:alerce ×128, classification@lc_classifier_bhrf_forced_phot:alerce ×84, classification@lc_classifier_bhrf_forced_phot_beta:alerce ×44, classification@lc_classifier_bhrf_force |  |
| set_ztf | alerce_crossmatch | ok | 5 | crossmatch@apass:alerce ×2, crossmatch@decals_dr5:alerce ×3, crossmatch@first:alerce ×2, crossmatch@gaia_dr1:alerce ×3, crossmatch@gaia_dr2:alerce ×4, crossmatch@galex_dr6plus7:alerce ×1, crossmatch@hsc_v2:alerce ×2, crossmatch@ned:alerce ×3, crossmatch@nvss:alerce ×1, crossmatch@ptf_photometric_cat |  |
| set_ztf | alerce_lightcurve | ok | 5 | lightcurve@ztf:alerce ×5, measurement@ztf:alerce ×642, summary@ztf:alerce ×10 |  |
| set_ztf | alerce_summary_feature | ok | 5 | summary@ztf:alerce ×9 |  |
| set_ztf | fink_classification | ok | 4 | classification@fink ×100, classification@headline:fink ×4, classification@kilonova:fink ×8, classification@random_forest_snia:fink ×1, classification@sextractor:fink ×115, classification@snn:fink ×45, classification@superluminous:fink ×14, classification@tns:fink ×97, crossmatch@gaia_dr1:fink ×115,  |  |
| set_ztf | fink_crossmatch | ok | 4 | classification@fink ×100, classification@headline:fink ×4, classification@kilonova:fink ×8, classification@random_forest_snia:fink ×1, classification@sextractor:fink ×115, classification@snn:fink ×45, classification@superluminous:fink ×14, classification@tns:fink ×97, crossmatch@gaia_dr1:fink ×115,  |  |
| set_ztf | fink_lightcurve | ok | 4 | classification@fink ×100, classification@headline:fink ×4, classification@kilonova:fink ×8, classification@random_forest_snia:fink ×1, classification@sextractor:fink ×115, classification@snn:fink ×45, classification@superluminous:fink ×14, classification@tns:fink ×97, crossmatch@gaia_dr1:fink ×115,  |  |
| set_ztf | lasair_classification | ok | 5 | classification@headline:lasair ×5, classification@sherlock:lasair ×5, classification@tns:lasair ×4, crossmatch@2mass_ps1:lasair ×1, crossmatch@ned:lasair ×1, crossmatch@ned_d:lasair ×1, crossmatch@ned_sdss_milliquas_gaia:lasair ×1, crossmatch@ned_sdss_ps1:lasair ×1, crossmatch@tns:lasair ×5, measure |  |
| set_ztf | lasair_crossmatch | ok | 5 | classification@headline:lasair ×5, classification@sherlock:lasair ×10, classification@tns:lasair ×4, crossmatch@2mass_ps1:lasair ×2, crossmatch@gaia_dr2:lasair ×1, crossmatch@gsc_v2_3:lasair ×1, crossmatch@milliquas_v5_2:lasair ×1, crossmatch@ned:lasair ×4, crossmatch@ned_d:lasair ×2, crossmatch@ned |  |
| set_ztf | lasair_lightcurve | ok | 5 | classification@headline:lasair ×5, classification@sherlock:lasair ×5, classification@tns:lasair ×4, crossmatch@2mass_ps1:lasair ×1, crossmatch@ned:lasair ×1, crossmatch@ned_d:lasair ×1, crossmatch@ned_sdss_milliquas_gaia:lasair ×1, crossmatch@ned_sdss_ps1:lasair ×1, crossmatch@tns:lasair ×5, lightcu |  |
| set_ztf | antares_classification | ok | 5 | classification@headline:antares ×5, classification@isolation_forest:antares ×1, classification@sextractor:antares ×196, crossmatch@gaia_dr1:antares ×89, crossmatch@gaia_dr3:antares ×1, crossmatch@panstarrs_dr1:antares ×89, crossmatch@rc3:antares ×1, crossmatch@sdss_gals:antares ×1, crossmatch@sdss_s |  |
| set_ztf | antares_crossmatch | ok | 5 | classification@headline:antares ×5, classification@isolation_forest:antares ×1, classification@sextractor:antares ×196, crossmatch@gaia_dr1:antares ×89, crossmatch@gaia_dr3:antares ×1, crossmatch@panstarrs_dr1:antares ×89, crossmatch@rc3:antares ×1, crossmatch@sdss_gals:antares ×1, crossmatch@sdss_s |  |
| set_ztf | antares_lightcurve | ok | 5 | classification@headline:antares ×5, classification@isolation_forest:antares ×1, classification@sextractor:antares ×196, crossmatch@gaia_dr1:antares ×89, crossmatch@gaia_dr3:antares ×1, crossmatch@panstarrs_dr1:antares ×89, crossmatch@rc3:antares ×1, crossmatch@sdss_gals:antares ×1, crossmatch@sdss_s |  |
| set_ztf | multi_classification | ok | 5 | classification@fink ×200, classification@headline:alerce ×5, classification@headline:antares ×5, classification@headline:fink ×4, classification@headline:lasair ×5, classification@isolation_forest:antares ×2, classification@kilonova:fink ×16, classification@lc_classifier:alerce ×64, classification@l |  |
| set_ztf | multi_confirm_supernova | ok | 3 | classification@fink ×66, classification@headline:alerce ×3, classification@headline:antares ×3, classification@headline:fink ×3, classification@headline:lasair ×3, classification@kilonova:fink ×16, classification@lc_classifier:alerce ×32, classification@lc_classifier_atat_forced_phot_beta:alerce ×63 |  |
| set_lsst | alerce_classification | ok | 4 | classification@headline:alerce ×4, classification@stamp_classifier_rubin_beta:alerce ×20, classification@stamp_classifier_rubin_beta_20260421:alerce ×20, summary@lsst:alerce ×8 |  |
| set_lsst | alerce_crossmatch | ok | 4 | crossmatch@apass:alerce ×1, crossmatch@decals_dr5:alerce ×2, crossmatch@gaia_dr1:alerce ×1, crossmatch@gaia_dr2:alerce ×2, crossmatch@galex_dr6plus7:alerce ×2, crossmatch@ned:alerce ×2, crossmatch@ptf_photometric_catalogue:alerce ×1, crossmatch@sdss_dr10:alerce ×2, crossmatch@skymapper:alerce ×1, cr |  |
| set_lsst | alerce_lightcurve | ok | 4 | lightcurve@lsst:alerce ×4, measurement@lsst:alerce ×730, summary@lsst:alerce ×8 |  |
| set_lsst | alerce_summary_feature | ok | 4 | summary@lsst:alerce ×4 |  |
| set_lsst | fink_classification | ok | 4 | classification@cats:fink ×219, classification@fink ×4, classification@headline:fink ×4, classification@snn:fink ×219, classification@tns:fink ×219, crossmatch@gaia_dr3:fink ×219, crossmatch@legacy_survey_dr8:fink ×154, crossmatch@mangrove:fink ×219, crossmatch@tns:fink ×219, lightcurve@lsst:fink ×4, |  |
| set_lsst | fink_crossmatch | ok | 4 | classification@cats:fink ×219, classification@fink ×4, classification@headline:fink ×4, classification@snn:fink ×219, classification@tns:fink ×219, crossmatch@gaia_dr3:fink ×219, crossmatch@legacy_survey_dr8:fink ×154, crossmatch@mangrove:fink ×219, crossmatch@tns:fink ×219, lightcurve@lsst:fink ×4, |  |
| set_lsst | fink_lightcurve | ok | 4 | classification@cats:fink ×219, classification@fink ×4, classification@headline:fink ×4, classification@snn:fink ×219, classification@tns:fink ×219, crossmatch@gaia_dr3:fink ×219, crossmatch@legacy_survey_dr8:fink ×154, crossmatch@mangrove:fink ×219, crossmatch@tns:fink ×219, lightcurve@lsst:fink ×8, |  |
| set_lsst | lasair_classification | ok | 4 | classification@headline:lasair ×4, classification@r0b_lvra:lasair ×4, classification@sherlock:lasair ×4, classification@tns:lasair ×3, crossmatch@2mass_ps1:lasair ×1, crossmatch@desi:lasair ×1, crossmatch@tns:lasair ×4, crossmatch@unknown:lasair ×2, lightcurve@lsst:lasair ×4, measurement@lsst:lasair |  |
| set_lsst | lasair_crossmatch | ok | 4 | classification@headline:lasair ×4, classification@r0b_lvra:lasair ×4, classification@sherlock:lasair ×8, classification@tns:lasair ×3, crossmatch@2mass_ps1:lasair ×1, crossmatch@desi:lasair ×3, crossmatch@gaia_dr3:lasair ×1, crossmatch@legacy_survey_dr10:lasair ×1, crossmatch@ned:lasair ×1, crossmat |  |
| set_lsst | lasair_lightcurve | ok | 4 | classification@headline:lasair ×4, classification@r0b_lvra:lasair ×4, classification@sherlock:lasair ×4, classification@tns:lasair ×3, crossmatch@2mass_ps1:lasair ×1, crossmatch@desi:lasair ×1, crossmatch@tns:lasair ×4, crossmatch@unknown:lasair ×2, lightcurve@lsst:lasair ×4, measurement@lsst:lasair |  |
| set_lsst | antares_classification | ok | 4 | classification@headline:antares ×4, crossmatch@gaia_dr3:antares ×1, crossmatch@sdss_gals:antares ×1, crossmatch@sdss_stars:antares ×1, crossmatch@tns:antares ×4, crossmatch@twomass_xsc:antares ×1, lightcurve@lsst:antares ×4, measurement@lsst:antares ×610, summary@lsst:antares ×291 |  |
| set_lsst | antares_crossmatch | ok | 4 | crossmatch@gaia_dr3:antares ×1, crossmatch@sdss_gals:antares ×1, crossmatch@sdss_stars:antares ×1, crossmatch@tns:antares ×4, crossmatch@twomass_xsc:antares ×1, lightcurve@lsst:antares ×4, measurement@lsst:antares ×610, summary@lsst:antares ×291 |  |
| set_lsst | antares_lightcurve | ok | 4 | crossmatch@gaia_dr3:antares ×1, crossmatch@sdss_gals:antares ×1, crossmatch@sdss_stars:antares ×1, crossmatch@tns:antares ×4, crossmatch@twomass_xsc:antares ×1, lightcurve@lsst:antares ×4, measurement@lsst:antares ×610, summary@lsst:antares ×291 |  |
| set_lsst | multi_classification | ok | 4 | classification@cats:fink ×219, classification@fink ×8, classification@headline:alerce ×4, classification@headline:antares ×4, classification@headline:fink ×4, classification@headline:lasair ×4, classification@r0b_lvra:lasair ×8, classification@sherlock:lasair ×8, classification@snn:fink ×219, classi |  |
| set_lsst | multi_confirm_supernova | ok | 3 | classification@cats:fink ×81, classification@fink ×6, classification@headline:alerce ×3, classification@headline:fink ×3, classification@headline:lasair ×3, classification@r0b_lvra:lasair ×6, classification@sherlock:lasair ×6, classification@snn:fink ×81, classification@stamp_classifier_rubin_beta:a |  |
