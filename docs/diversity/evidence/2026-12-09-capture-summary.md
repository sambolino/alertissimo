# Documentation captures

Captured 2026-12-09T15:48:25+00:00 at commit `4dc8eaa32c06c25973a41c0da67dc5528bafe567` (DSL version 37).

## SN 2023ixf: ZTF object ID by broker (10 arcsec cone)

- **alerce:** ZTF18aaksqum (8.161"), ZTF23aaklqou (0.067")
- **fink:** ZTF23aaklqou (?")
- **lasair:** ZTF23aaklqou (0.008")
- **antares:** ZTF23aaklqou (0.061"), ZTF18aaksqum (8.256")

Chosen ID: `ZTF23aaklqou` (votes: {'ZTF18aaksqum': 2, 'ZTF23aaklqou': 4})

## Programs

| Group | Program | Status | Portfolios | Record types | Note |
|---|---|---|---|---|---|
| sn2023ixf | cone_alerce | ok | 2 | classification@headline:alerce ×2, classification@none:alerce ×2, summary@ztf:alerce ×2 |  |
| sn2023ixf | cone_fink | ok | 1 | classification@fink ×1, classification@headline:fink ×1, crossmatch@simbad:fink ×1, measurement@ztf:fink ×1, summary@ztf:fink ×1 | provider_truncation_possible: fink/ztf/conesearch; Fink limits cone-scan alert rows per HEALPix pixel (n=10000 sent) before grouping and spatial filtering, without an overflow flag; the result may be incomplete. |
| sn2023ixf | cone_lasair | ok | 1 | summary@ztf:lasair ×2 |  |
| sn2023ixf | cone_antares | ok | 2 | classification@headline:antares ×1, classification@isolation_forest:antares ×1, summary@ztf:antares ×2 |  |
| sn2023ixf | alerce_crossmatch | ok | 1 | crossmatch@first:alerce ×1, crossmatch@gaia_dr1:alerce ×1, crossmatch@gaia_dr2:alerce ×1, crossmatch@hsc_v2:alerce ×1, crossmatch@unwise:alerce ×1, summary@ztf:alerce ×1 |  |
| sn2023ixf | alerce_classification | ok | 1 | classification@headline:alerce ×1, classification@lc_classifier:alerce ×32, classification@lc_classifier_atat_forced_phot_beta:alerce ×65, classification@lc_classifier_bhrf_forced_phot:alerce ×21, classification@lc_classifier_bhrf_forced_phot_beta:alerce ×44, classification@lc_classifier_bhrf_forced |  |
| sn2023ixf | alerce_lightcurve | ok | 1 | lightcurve@ztf:alerce ×1, measurement@ztf:alerce ×294, summary@ztf:alerce ×2 |  |
| sn2023ixf | alerce_measurement | ok | 1 | lightcurve@ztf:alerce ×1, measurement@ztf:alerce ×294, summary@ztf:alerce ×2 |  |
| sn2023ixf | alerce_summary | ok | 1 | summary@ztf:alerce ×2 |  |
| sn2023ixf | alerce_summary_feature | ok | 1 | summary@ztf:alerce ×2 |  |
| sn2023ixf | fink_crossmatch | ok | 1 | classification@fink ×67, classification@headline:fink ×1, classification@kilonova:fink ×71, classification@microlensing:fink ×71, classification@random_forest_snia:fink ×71, classification@sextractor:fink ×71, classification@snn:fink ×71, classification@superluminous:fink ×5, classification@tns:fink |  |
| sn2023ixf | fink_classification | ok | 1 | classification@fink ×67, classification@headline:fink ×1, classification@kilonova:fink ×71, classification@microlensing:fink ×71, classification@random_forest_snia:fink ×71, classification@sextractor:fink ×71, classification@snn:fink ×71, classification@superluminous:fink ×5, classification@tns:fink |  |
| sn2023ixf | fink_lightcurve | ok | 1 | classification@fink ×67, classification@headline:fink ×1, classification@kilonova:fink ×71, classification@microlensing:fink ×71, classification@random_forest_snia:fink ×71, classification@sextractor:fink ×71, classification@snn:fink ×71, classification@superluminous:fink ×5, classification@tns:fink |  |
| sn2023ixf | fink_measurement | ok | 1 | classification@fink ×134, classification@headline:fink ×1, classification@kilonova:fink ×142, classification@microlensing:fink ×142, classification@random_forest_snia:fink ×142, classification@sextractor:fink ×142, classification@snn:fink ×142, classification@superluminous:fink ×10, classification@t |  |
| sn2023ixf | fink_summary | not_runnable |  |  | clause 0: fink/ztf: no get_summary recipe for fink/ztf [unsupported_capability] |
| sn2023ixf | fink_summary_feature | not_runnable |  |  | fink/ztf: no get_summary recipe can produce required component(s) (SemanticReference(kind='reference', semantic_type='summary', field_path='feature', producer=None, channel='fink'),) [unsupported_capability] |
| sn2023ixf | lasair_crossmatch | ok | 1 | classification@headline:lasair ×1, classification@sherlock:lasair ×3, classification@tns:lasair ×2, crossmatch@panstarrs_dr1:lasair ×1, crossmatch@tns:lasair ×2, crossmatch@unknown:lasair ×12, lightcurve@ztf:lasair ×1, measurement@ztf:lasair ×588, summary@ztf:lasair ×3 |  |
| sn2023ixf | lasair_classification | ok | 1 | classification@headline:lasair ×1, classification@sherlock:lasair ×2, classification@tns:lasair ×2, crossmatch@tns:lasair ×2, crossmatch@unknown:lasair ×2, lightcurve@ztf:lasair ×1, measurement@ztf:lasair ×588, summary@ztf:lasair ×2 |  |
| sn2023ixf | lasair_lightcurve | ok | 1 | classification@headline:lasair ×1, classification@sherlock:lasair ×1, classification@tns:lasair ×1, crossmatch@tns:lasair ×1, crossmatch@unknown:lasair ×1, lightcurve@ztf:lasair ×2, measurement@ztf:lasair ×588, summary@ztf:lasair ×2 |  |
| sn2023ixf | lasair_measurement | ok | 1 | classification@headline:lasair ×1, classification@sherlock:lasair ×1, classification@tns:lasair ×1, crossmatch@tns:lasair ×1, crossmatch@unknown:lasair ×1, lightcurve@ztf:lasair ×2, measurement@ztf:lasair ×588, summary@ztf:lasair ×2 |  |
| sn2023ixf | lasair_summary | not_runnable |  |  | clause 0: lasair/ztf: no get_summary recipe for lasair/ztf [unsupported_capability] |
| sn2023ixf | lasair_summary_feature | not_runnable |  |  | lasair/ztf: no get_summary recipe can produce required component(s) (SemanticReference(kind='reference', semantic_type='summary', field_path='feature', producer=None, channel='lasair'),) [unsupported_capability] |
| sn2023ixf | antares_crossmatch | ok | 1 | classification@headline:antares ×1, classification@isolation_forest:antares ×1, classification@sextractor:antares ×111, crossmatch@gaia_dr1:antares ×26, crossmatch@panstarrs_dr1:antares ×26, lightcurve@ztf:antares ×1, measurement@ztf:antares ×294, summary@ztf:antares ×1 |  |
| sn2023ixf | antares_classification | ok | 1 | classification@headline:antares ×1, classification@isolation_forest:antares ×1, classification@sextractor:antares ×111, crossmatch@gaia_dr1:antares ×26, crossmatch@panstarrs_dr1:antares ×26, lightcurve@ztf:antares ×1, measurement@ztf:antares ×294, summary@ztf:antares ×1 |  |
| sn2023ixf | antares_lightcurve | ok | 1 | classification@headline:antares ×1, classification@isolation_forest:antares ×1, classification@sextractor:antares ×111, crossmatch@gaia_dr1:antares ×26, crossmatch@panstarrs_dr1:antares ×26, lightcurve@ztf:antares ×1, measurement@ztf:antares ×294, summary@ztf:antares ×1 |  |
| sn2023ixf | antares_measurement | ok | 1 | classification@headline:antares ×1, classification@isolation_forest:antares ×1, classification@sextractor:antares ×111, crossmatch@gaia_dr1:antares ×26, crossmatch@panstarrs_dr1:antares ×26, lightcurve@ztf:antares ×1, measurement@ztf:antares ×294, summary@ztf:antares ×1 |  |
| sn2023ixf | antares_summary | not_runnable |  |  | clause 0: antares/ztf: no get_summary recipe for antares/ztf [unsupported_capability] |
| sn2023ixf | antares_summary_feature | not_runnable |  |  | antares/ztf: no get_summary recipe can produce required component(s) (SemanticReference(kind='reference', semantic_type='summary', field_path='feature', producer=None, channel='antares'),) [unsupported_capability] |
| sn2023ixf | multi_classification | ok | 1 | classification@fink ×134, classification@headline:alerce ×1, classification@headline:antares ×1, classification@headline:fink ×1, classification@headline:lasair ×1, classification@isolation_forest:antares ×2, classification@kilonova:fink ×142, classification@lc_classifier:alerce ×32, classification@ |  |
| sn2023ixf | multi_crossmatch | not_runnable |  |  | 1 validation error for RequirementClause   Value error, with broker lists currently require classification [type=value_error, input_value={'product': 'crossmatch',...tares'), 'method': None}, input_type=dict]     For fur |
| sn2023ixf | multi_confirm_supernova | ok | 0 |  |  |
| lsst_170587117485817955 | alerce_crossmatch | ok | 1 | crossmatch@galex_dr6plus7:alerce ×1, crossmatch@unwise:alerce ×1, summary@lsst:alerce ×1 |  |
| lsst_170587117485817955 | alerce_classification | ok | 1 | classification@headline:alerce ×1, classification@stamp_classifier_rubin_beta:alerce ×5, classification@stamp_classifier_rubin_beta_20260421:alerce ×5, summary@lsst:alerce ×2 |  |
| lsst_170587117485817955 | alerce_lightcurve | ok | 1 | lightcurve@lsst:alerce ×1, measurement@lsst:alerce ×39, summary@lsst:alerce ×2 |  |
| lsst_170587117485817955 | alerce_measurement | ok | 1 | lightcurve@lsst:alerce ×1, measurement@lsst:alerce ×39, summary@lsst:alerce ×2 |  |
| lsst_170587117485817955 | alerce_summary | ok | 1 | summary@lsst:alerce ×2 |  |
| lsst_170587117485817955 | alerce_summary_feature | ok | 1 | summary@lsst:alerce ×1 |  |
| lsst_170587117485817955 | fink_crossmatch | ok | 1 | classification@cats:fink ×16, classification@fink ×1, classification@headline:fink ×1, classification@snn:fink ×16, classification@tns:fink ×16, crossmatch@3hsp:fink ×16, crossmatch@4lac:fink ×16, crossmatch@gaia_dr3:fink ×16, crossmatch@gcvs:fink ×16, crossmatch@legacy_survey_dr8:fink ×16, crossmat |  |
| lsst_170587117485817955 | fink_classification | ok | 1 | classification@cats:fink ×16, classification@fink ×1, classification@headline:fink ×1, classification@snn:fink ×16, classification@tns:fink ×16, crossmatch@3hsp:fink ×16, crossmatch@4lac:fink ×16, crossmatch@gaia_dr3:fink ×16, crossmatch@gcvs:fink ×16, crossmatch@legacy_survey_dr8:fink ×16, crossmat |  |
| lsst_170587117485817955 | fink_lightcurve | ok | 1 | classification@cats:fink ×16, classification@fink ×1, classification@headline:fink ×1, classification@snn:fink ×16, classification@tns:fink ×16, crossmatch@3hsp:fink ×16, crossmatch@4lac:fink ×16, crossmatch@gaia_dr3:fink ×16, crossmatch@gcvs:fink ×16, crossmatch@legacy_survey_dr8:fink ×16, crossmat |  |
| lsst_170587117485817955 | fink_measurement | ok | 1 | classification@cats:fink ×16, classification@fink ×1, classification@headline:fink ×1, classification@snn:fink ×16, classification@tns:fink ×16, crossmatch@3hsp:fink ×16, crossmatch@4lac:fink ×16, crossmatch@gaia_dr3:fink ×16, crossmatch@gcvs:fink ×16, crossmatch@legacy_survey_dr8:fink ×16, crossmat |  |
| lsst_170587117485817955 | fink_summary | not_runnable |  |  | clause 0: fink/lsst: no get_summary recipe for fink/lsst [unsupported_capability] |
| lsst_170587117485817955 | fink_summary_feature | not_runnable |  |  | fink/lsst: no get_summary recipe can produce required component(s) (SemanticReference(kind='reference', semantic_type='summary', field_path='feature', producer=None, channel='fink'),) [unsupported_capability] |
| lsst_170587117485817955 | lasair_crossmatch | ok | 1 | classification@headline:lasair ×1, classification@r0b_lvra:lasair ×1, classification@sherlock:lasair ×2, crossmatch@desi:lasair ×3, crossmatch@tns:lasair ×1, lightcurve@lsst:lasair ×1, measurement@lsst:lasair ×39, summary@lsst:lasair ×2 |  |
| lsst_170587117485817955 | lasair_classification | ok | 1 | classification@headline:lasair ×1, classification@r0b_lvra:lasair ×1, classification@sherlock:lasair ×1, crossmatch@desi:lasair ×1, crossmatch@tns:lasair ×1, lightcurve@lsst:lasair ×1, measurement@lsst:lasair ×39, summary@lsst:lasair ×1 |  |
| lsst_170587117485817955 | lasair_lightcurve | ok | 1 | classification@headline:lasair ×1, classification@r0b_lvra:lasair ×1, classification@sherlock:lasair ×1, crossmatch@desi:lasair ×1, crossmatch@tns:lasair ×1, lightcurve@lsst:lasair ×1, measurement@lsst:lasair ×39, summary@lsst:lasair ×1 |  |
| lsst_170587117485817955 | lasair_measurement | ok | 1 | classification@headline:lasair ×1, classification@r0b_lvra:lasair ×1, classification@sherlock:lasair ×1, crossmatch@desi:lasair ×1, crossmatch@tns:lasair ×1, lightcurve@lsst:lasair ×1, measurement@lsst:lasair ×39, summary@lsst:lasair ×1 |  |
| lsst_170587117485817955 | lasair_summary | not_runnable |  |  | clause 0: lasair/lsst: no get_summary recipe for lasair/lsst [unsupported_capability] |
| lsst_170587117485817955 | lasair_summary_feature | not_runnable |  |  | lasair/lsst: no get_summary recipe can produce required component(s) (SemanticReference(kind='reference', semantic_type='summary', field_path='feature', producer=None, channel='lasair'),) [unsupported_capability] |
| lsst_170587117485817955 | antares_crossmatch | ok | 1 | lightcurve@lsst:antares ×1, measurement@lsst:antares ×16, summary@lsst:antares ×17 |  |
| lsst_170587117485817955 | antares_classification | ok | 1 | classification@headline:antares ×1, lightcurve@lsst:antares ×1, measurement@lsst:antares ×16, summary@lsst:antares ×17 |  |
| lsst_170587117485817955 | antares_lightcurve | ok | 1 | lightcurve@lsst:antares ×1, measurement@lsst:antares ×16, summary@lsst:antares ×17 |  |
| lsst_170587117485817955 | antares_measurement | ok | 1 | lightcurve@lsst:antares ×1, measurement@lsst:antares ×16, summary@lsst:antares ×17 |  |
| lsst_170587117485817955 | antares_summary | not_runnable |  |  | clause 0: antares/lsst: no get_summary recipe for antares/lsst [unsupported_capability] |
| lsst_170587117485817955 | antares_summary_feature | not_runnable |  |  | antares/lsst: no get_summary recipe can produce required component(s) (SemanticReference(kind='reference', semantic_type='summary', field_path='feature', producer=None, channel='antares'),) [unsupported_capability] |
| lsst_170587117485817955 | multi_classification | ok | 1 | classification@cats:fink ×16, classification@fink ×2, classification@headline:alerce ×1, classification@headline:antares ×1, classification@headline:fink ×1, classification@headline:lasair ×1, classification@r0b_lvra:lasair ×2, classification@sherlock:lasair ×2, classification@snn:fink ×16, classifi |  |
| lsst_170587117485817955 | multi_crossmatch | not_runnable |  |  | 1 validation error for RequirementClause   Value error, with broker lists currently require classification [type=value_error, input_value={'product': 'crossmatch',...tares'), 'method': None}, input_type=dict]     For fur |
| lsst_170587117485817955 | multi_confirm_supernova | ok | 1 | classification@cats:fink ×16, classification@fink ×2, classification@headline:alerce ×1, classification@headline:fink ×1, classification@headline:lasair ×1, classification@r0b_lvra:lasair ×2, classification@sherlock:lasair ×2, classification@snn:fink ×16, classification@stamp_classifier_rubin_beta:a |  |
