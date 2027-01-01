# Classification diversity

*What is it? Classifications across brokers and surveys.*

A new point of light is only interesting once you have some idea of what it is: an exploding star, a flaring dwarf, a black hole swallowing gas, an asteroid passing by, or a flaw in the image. Brokers try to answer that question for every alert, automatically, within minutes. Their answers are **classifications**, and the programs that make them are **classifiers**.

All four brokers classify, with different methods, training, inputs and timing, and they often disagree. This document shows what each broker/survey pair delivers, how Alertissimo translates the answers into one vocabulary while keeping them separate, and how you can ask whether brokers agree. Its examples run over the [documentation sets](index.md#documentation-sets): five ZTF objects and four Rubin objects, among them SN 2023ixf, SN 2026gzf (seen by both surveys) and the quasar 3C 273. Results are from the 12 December 2026 capture unless stated otherwise. Terms are defined in the [glossary](glossary.md#classification).

## 1. Why classify, and why brokers disagree

An astronomer who wants to know for certain what a transient is takes its **spectrum**: the light split into its colours, in which chemical elements leave fingerprints. Spectra are slow and expensive, and there are far more transients than telescopes to take them. So brokers guess from what they have:

- **The light curve:** how the brightness rises and falls over days and weeks, and in which colours. A supernova rises over a couple of weeks and fades over months; a pulsating star repeats; a flaring dwarf star brightens for minutes.
- **The image:** small cut-outs ("stamps") around the alert. A real source looks like a point of light; an artefact may look like a streak or a cosmic-ray hit.
- **The context:** what is at the position. A transient offset from the centre of a galaxy is probably a supernova; one exactly on a catalogued star is probably that star (see the [crossmatch document](crossmatch.md#5-what-the-source-is-and-what-the-transient-would-be)).
- **Reports:** once someone has taken a spectrum, the class is registered with the Transient Name Server (TNS), and brokers repeat it.

Machine-learned classifiers learn from examples. Each broker trains on different examples (real objects with spectra, simulations, or both), so each learns slightly different habits. A classifier also only sees what has happened so far: after two observations a supernova and a flaring star can look alike. Disagreement is therefore normal and useful: an object on which every method agrees is a safer bet than one on which they split.

SN 2023ixf is a Type II supernova: TNS records the spectroscopic class "SN II". The brokers said the following, according to the captures of 9 December 2026:

| Broker | What it said |
|---|---|
| TNS, through Fink and Lasair | **SN II**, from a spectrum |
| Lasair | **SN**: Sherlock, its contextual classifier, places the transient in M101 |
| ALeRCE | no single answer: its light-curve classifier's two versions disagree (a long-period variable star at 0.22, a Type II supernova at 0.21); a newer image classifier says a supernova (about 0.99, in each of three versions); the original image classifier said "bogus" at 0.43 |
| Fink | early on, its own label "SN candidate", and SuperNNova's 0.74–0.83 for a Type Ia among supernovae; later, the catalogue type "SN", then "Supernova" |
| ANTARES | no headline; an anomaly score of 0.62 |

Fink's classifications are made per alert, so they can be put on a timeline:

| Alerts (UTC) | Fink's label | SuperNNova: Ia among supernovae |
|---|---|---|
| 19 May and 23 June 2023 | none | unknown |
| 27 June 2023 | none | 0.74 |
| 8 to 16 July 2023 | SN candidate | 0.78 to 0.82 |
| 5 and 7 August 2023 | SN | 0.83 |
| 1 September 2023 | none | unknown |
| 11 December 2023 to 4 August 2024 | SN | unknown |
| 6 December 2024 to 5 February 2026 | Supernova | unknown |

The timeline shows two things. A confident score is still a model's estimate: SuperNNova leaned towards a Type Ia, and the spectrum shows a Type II. A label can also change meaning over time: Fink's early "SN candidate" is its own judgement, while the later "SN" and "Supernova" are catalogue types it repeats. Alertissimo records that difference (chapter 6).

> **For astronomers**
> The timeline joins each Fink classification record to its alert through the record's `--derived_from-->` edge to the alert's measurement (chapter 9). In fink-science 7.4.0, SuperNNova scores alerts passing `apply_selection_cuts_ztf` (at least two valid magnitudes, at most 90 days since the first detection, no known solar-system object, and a SIMBAD type on its host list). The six scored alerts lie between days 39 and 80 after the first detection. Fink's API returned `0.0` for the unscored alert on day 105, which Alertissimo now treats as unknown. The original capture records the raw fill value. ALeRCE's values are `lc_classifier` versions `hierarchical_rf_1.1.0` (LPV 0.2232) and `lc_classifier_1.1.13` (SNII 0.21216), `stamp_classifier_2025_beta` 2.0.0, 2.1.0 and 2.1.1 (SN 0.99998, 0.99623, 0.98635) and `stamp_classifier` 1.0.4 (bogus 0.42688). See [chapter 11](#11-limitations) and the [9 December capture](evidence/2026-12-09-classification.json).

## 2. Kinds of classifier output

"A classification" covers several quite different things. Alertissimo keeps them apart, because they answer different questions and can't be compared directly.

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 420}}}%%
flowchart LR
  Q["What does the broker deliver?"] --> V["A class vector<br/>probabilities over a fixed list of classes<br/><i>ALeRCE's light-curve classifier</i>"]
  Q --> C["A contest<br/>one class against the others, within a stated group<br/><i>SuperNNova: Ia among supernovae</i>"]
  Q --> S["A one-sided score<br/>how much something looks like one class<br/><i>microlensing, superluminous, anomaly</i>"]
  Q --> R["A reported label<br/>an external, usually spectroscopic, class<br/><i>TNS</i>"]
  Q --> X["A contextual label<br/>reasoned from what is nearby<br/><i>Sherlock</i>"]
  Q --> K["A catalogue label<br/>what a catalogue says a source is<br/><i>SIMBAD, Gaia, Pan-STARRS</i>"]
  Q --> T["A tag<br/>membership of a broker's filter<br/><i>ANTARES tags</i>"]
```

- **A class vector** gives a probability for each class on a fixed list. ALeRCE's light-curve classifier, for SN 2023ixf, spread its probability over fifteen classes; the four supernova classes together received 0.68 in its current version, but no single class more than 0.22.
- **A contest** asks one question: how likely is this class, *among* a stated group? SuperNNova's 0.83 for SN 2023ixf means "a Type Ia, if it is a supernova at all". Chapter 5 explains why that matters.
- **A one-sided score** measures resemblance to one class, without a list of alternatives: Fink's microlensing and superluminous-supernova scores, and the anomaly scores of Fink and ANTARES (chapter 8).
- **A reported label** is somebody else's classification, usually from a spectrum: the TNS class "SN II".
- **A contextual label** comes from the surroundings rather than the light: Sherlock's "SN" means "in or near a galaxy, so probably a supernova".
- **A catalogue label** says what a catalogue thinks a *source* is: SIMBAD's "Supernova", Pan-STARRS's star/galaxy score. It describes the matched source, which may or may not be the transient.
- **A tag** says that an object passed one of the broker's filters, for example ANTARES's `high_amplitude_transient_candidate`. It records membership of the filter and has no class.

> **For astronomers**
> Record paths: class vectors are `classification@<producer>:<broker>.assessment.<{output}>` with `.class`, `.probability`, `.rank` and, for reviewed labels, `.taxon`; contests are `contest.<{positive}>.<{reference}>` with `.probability` or `.score`, and `contest.<{positive}>.taxon`; one-sided scores are `assessment.<{output}>.score`; catalogue labels on matched sources are `crossmatch@<catalogue>:<broker>.classification.assessment.catalogue.class`. A broker's own selection, where it supplies one, is `best.class`. Each pair's inventory (`classifiers.yaml`) declares every classifier's kind, reviewed vocabulary and sentinels; the full contract is in [Classifier inventory and confirmation policy](../classification_headline_policy.md).

## 3. One vocabulary: the taxonomy

Each broker names classes its own way: "SNII", "SN II", "SN IIn", "II", "11". To compare them, Alertissimo translates every reviewed label into a shared **taxonomy**: a family tree of classes, each with a number (its **code**) and readable names (its **aliases**). The tree comes from ELAsTiCC, a classification challenge run for Rubin, with a few local additions:

<!-- generated:taxonomy-tree -->
```mermaid
flowchart LR
  n0["0 Meta"]
  n200["200 Residual"]
  n300["300 NotClassified"]
  n1000["1000 Static"]
  n1200["1200 Star"]
  n1300["1300 Galaxy"]
  n2000["2000 Variable"]
  n2200["2200 Non-Recurring"]
  n2220["2220 SN-like"]
  n2222["2222 Ia"]
  n2223["2223 Ib/c"]
  n2224["2224 II"]
  n2225["2225 Iax"]
  n2226["2226 91bg"]
  n2230["2230 Fast"]
  n2231["2231 Fast/Other"]
  n2232["2232 KN"]
  n2233["2233 M-dwarf Flare"]
  n2234["2234 Dwarf Novae"]
  n2235["2235 uLens"]
  n2240["2240 Long"]
  n2242["2242 SLSN"]
  n2243["2243 TDE"]
  n2244["2244 ILOT"]
  n2245["2245 CART"]
  n2246["2246 PISN"]
  n2300["2300 Recurring"]
  n2320["2320 Periodic"]
  n2321["2321 Periodic/Other"]
  n2322["2322 Cepheid"]
  n2323["2323 RR Lyrae"]
  n2324["2324 Delta Scuti"]
  n2325["2325 EB"]
  n2326["2326 LPV/Mira"]
  n2330["2330 Non-Periodic"]
  n2331["2331 Non-Periodic/Other"]
  n2332["2332 AGN"]
  n9000["9000 Moving (non-sidereal)"]
  n9200["9200 Solar System"]
  n9220["9220 Asteroid"]
  n9300["9300 Artificial (satellite glint, debris)"]
  n0 --> n200
  n0 --> n300
  n1000 --> n1200
  n1000 --> n1300
  n2000 --> n2200
  n2200 --> n2220
  n2220 --> n2222
  n2220 --> n2223
  n2220 --> n2224
  n2220 --> n2225
  n2220 --> n2226
  n2200 --> n2230
  n2230 --> n2231
  n2230 --> n2232
  n2230 --> n2233
  n2230 --> n2234
  n2230 --> n2235
  n2200 --> n2240
  n2240 --> n2242
  n2240 --> n2243
  n2240 --> n2244
  n2240 --> n2245
  n2240 --> n2246
  n2000 --> n2300
  n2300 --> n2320
  n2320 --> n2321
  n2320 --> n2322
  n2320 --> n2323
  n2320 --> n2324
  n2320 --> n2325
  n2320 --> n2326
  n2300 --> n2330
  n2330 --> n2331
  n2330 --> n2332
  n9000 --> n9200
  n9200 --> n9220
  n9000 --> n9300
  classDef local stroke-dasharray: 5 3
  class n1200,n1300,n9000,n9200,n9220,n9300 local
```

Dashed boxes are Alertissimo's local extensions; the rest are ELAsTiCC codes. Unused `/Other` nodes (100, 1100, 2100, 2210, 2221, 2241, 2310, 9100, 9210) are not drawn.
<!-- /generated:taxonomy-tree -->

You can write a class as its code (`2224`) or an alias (`"snii"`, `"ii"`). Some aliases stand for several branches at once, because the tree puts related classes in different places:

<!-- generated:taxonomy-unions -->
| Alias | Codes |
|---|---|
| `"supernova"` | 2220 SN-like, 2242 SLSN, 2246 PISN |
| `"cataclysmic_variable"` | 2231 Fast/Other, 2234 Dwarf Novae |
| `"variable_star"` | 2231 Fast/Other, 2233 M-dwarf Flare, 2234 Dwarf Novae, 2320 Periodic, 2331 Non-Periodic/Other |
<!-- /generated:taxonomy-unions -->

`"supernova"` includes superluminous and pair-instability supernovae, which ELAsTiCC files under long transients.

A comparison through the tree asks whether a label falls *inside* the class you asked about:

- **True** when the label is the class or one of its descendants. TNS's "SN II" (2224) is a supernova, so `= "supernova"` holds.
- **False** when the two branches don't overlap at all. "SN II" is not a Type Ia, so `= "snia"` is false.
- **Unknown** when the label is broader than the question. Sherlock's "SN" means "some supernova"; asked whether the object is a Type II, it can't say yes or no.

Unknown is never treated as false. A program that keeps objects "not of type Ia" will not keep an object merely because a broker said "some supernova". Sherlock's labels on the Rubin set show the third case:

```dsl
objects 170587117485817955, 170032917163016282, 314003014107006318, 170503521580875964 from lsst via lasair
fetch classification
filter classification@sherlock:lasair.best.taxon = "supernova"
```

This keeps AT 2026qhm, AT 2026ekf and AT 2026pab, where Sherlock says "SN". SN 2026gzf is unknown: Sherlock calls it "NT", a nuclear transient, because it lies close to its host galaxy's centre. "NT" covers SN-like transients, tidal disruption events and AGN, so it neither confirms nor rules out a supernova.

Code 0 stands for the whole tree. Wherever it appears in a set of classes, it means every class. Contests use it to say "against all other classes" (chapter 5).

> **For astronomers**
> The dictionary is `alertissimo/data_layer/semantic_model/classification_taxonomy.yaml` (`elasticc-818ae71+alertissimo-ext-v2`): ELAsTiCC nodes from [LSSTDESC/elasticc 818ae71](https://github.com/LSSTDESC/elasticc/blob/818ae71e78d20b6f41810d7d6d9108ba4c17bcb1/taxonomy/taxonomy.ipynb), plus 1200 Star (non-variable stellar source), 1300 Galaxy, and the 9xxx moving, Solar System and artificial nodes. Ancestry follows explicit `parent` links, never digit arithmetic. A record's taxon is a set of codes: Sherlock's "SN" maps to the `supernova` union (2220, 2242, 2246) and "NT" to 2220, 2243 and 2332; ALeRCE's "bogus" maps to 1000 Static, meaning no real astrophysical change. Comparison is set-wise: true if every record code descends from some query code, false if no pair overlaps by ancestry in either direction, unknown otherwise. Only `=` and `!=` apply to taxa. The tree is drawn by `scripts/diversity_tables.py` from the dictionary.

## 4. Who delivers what: the eight pairs

The table lists every classifier producer in the eight inventories, with its kind, and marks the sources of each pair's **headline**: the one classification Alertissimo selects as the broker's answer, by a reviewed policy.

<!-- generated:classifier-matrix -->
| Classifier producer | ALeRCE ZTF | ALeRCE LSST | Fink ZTF | Fink LSST | Lasair ZTF | Lasair LSST | ANTARES ZTF | ANTARES LSST |
|---|---|---|---|---|---|---|---|---|
| `anomaly_detection` |  |  | S |  |  |  |  |  |
| `anomaly_mask` |  |  |  |  |  |  | F |  |
| `anomaly_type` |  |  |  |  |  |  | F |  |
| `cats` |  |  |  | M |  |  |  |  |
| `crossmatch` |  |  |  | X |  |  |  |  |
| `desoto` |  |  |  |  |  |  | M | M |
| `early_snia_candidate` |  |  |  | F |  |  |  |  |
| `extragalactic_new_candidate` |  |  |  | F |  |  |  |  |
| `fink` |  |  | B★1 | B★1 |  |  |  |  |
| `gaia_dr3` |  |  |  |  |  |  | S | S |
| `isolation_forest` |  |  |  |  |  |  | S |  |
| `kilonova` |  |  | S |  |  |  |  |  |
| `lc_classifier` | M★1 |  |  |  |  |  |  |  |
| `lc_classifier_atat_forced_phot_beta` | M |  |  |  |  |  |  |  |
| `lc_classifier_bhrf_forced_phot` | M |  |  |  |  |  |  |  |
| `lc_classifier_bhrf_forced_phot_beta` | M |  |  |  |  |  |  |  |
| `lc_classifier_bhrf_forced_phot_periodic` | C |  |  |  |  |  |  |  |
| `lc_classifier_bhrf_forced_phot_stochastic` | C |  |  |  |  |  |  |  |
| `lc_classifier_bhrf_forced_phot_top` | M |  |  |  |  |  |  |  |
| `lc_classifier_bhrf_forced_phot_transient` | C |  |  |  |  |  |  |  |
| `lc_classifier_periodic` | C |  |  |  |  |  |  |  |
| `lc_classifier_stochastic` | C |  |  |  |  |  |  |  |
| `lc_classifier_top` | M |  |  |  |  |  |  |  |
| `lc_classifier_transient` | C |  |  |  |  |  |  |  |
| `lvra` |  |  |  |  |  | S |  |  |
| `microlensing` |  |  | S |  |  |  |  |  |
| `most_likely_sn` |  |  |  | F |  |  |  |  |
| `panstarrs_dr1` |  |  | S |  |  |  | S |  |
| `r0b_lvra` |  |  |  |  |  | S |  |  |
| `random_forest_snia` |  |  | S | S |  |  |  |  |
| `sdss_dr10` | R | R |  |  |  |  |  |  |
| `sextractor` |  |  | S |  |  |  | S |  |
| `sherlock` |  |  |  |  | X★1 | X★1 |  |  |
| `sn_near_galaxy_candidate` |  |  |  | F |  |  |  |  |
| `snn` |  |  | S | S |  |  |  |  |
| `stamp_classifier` | M★2 |  |  |  |  |  |  |  |
| `stamp_classifier_2025_beta` | M |  |  |  |  |  |  |  |
| `stamp_classifier_rubin_beta` |  | M |  |  |  |  |  |  |
| `stamp_classifier_rubin_beta_20260421` |  | M★1 |  |  |  |  |  |  |
| `stamp_sn_offnuclear_rubin_beta` |  | M |  |  |  |  |  |  |
| `superluminous` |  |  | S |  |  |  |  |  |
| `superphot_plus` |  |  |  |  |  |  | C | C |
| `tags` |  |  |  |  |  |  | F | F |
| `tns` |  |  | R | R | R | R |  |  |
| `ukidss_dr10` | S | S |  |  |  |  |  |  |

Kinds: **M** model; **C** conditional model (presupposes a class); **X** contextual (reasons from the surroundings); **B** broker composite; **S** score only (no categorical label); **R** reported (an external report, such as TNS); **F** filter tag (membership, not a class). **★n** marks a headline source and its place in the pair's headline order; a pair whose column has no ★ has no headline.
<!-- /generated:classifier-matrix -->

The four brokers have very different styles:

- **ALeRCE** runs many machine-learned models and reports results from several versions of each: light-curve classifiers (a hierarchical random forest, and newer ones on forced photometry), and image classifiers on the first alert's stamps. Several are **conditional**: the "transient", "periodic" and "stochastic" branches each choose among classes *within* their branch, and only mean something if the object belongs there. On Rubin, ALeRCE runs a stamp classifier, released in dated versions.
- **Fink** runs science modules on the alert stream (SuperNNova, a random forest for Type Ia supernovae, kilonova, microlensing and superluminous-supernova modules, anomaly detection) and combines them, with catalogue crossmatches, into one label per alert. On Rubin it adds CATS, a light-curve classifier with five broad classes.
- **Lasair** classifies by context: Sherlock looks at the catalogue sources near the transient and says what the transient probably is, given them. Lasair also repeats TNS.
- **ANTARES** runs filters and models submitted by its community and attaches tags, plus Superphot+ (supernova subtypes) and an isolation-forest anomaly score. No ANTARES classifier is a headline (see the end of this chapter).

The headlines for the ZTF set, with the TNS class for comparison:

| Object | TNS | ALeRCE | Fink | Lasair |
|---|---|---|---|---|
| SN 2023ixf | SN II | `conflict` | `recognized_no_proposition` | **SN** |
| SN 2026gzf | SN Ic-BL | **SNIbc** (0.45) | **SN candidate** | **NT** |
| AT 2026pab | SN Ia | **SN** (0.65) | **SN candidate** | **SN** |
| 3C 273 | none | **VS** (0.74 and 0.72) | no record | **AGN** |
| AT 2026ekf | SN Ia | **SNIa** (0.31) | **SN candidate** | **SN** |

and for the Rubin set:

| Object | TNS | ALeRCE | Fink | Lasair |
|---|---|---|---|---|
| AT 2026qhm | none yet | **SN** (0.77) | **SN-like** | **SN** |
| AT 2026ekf | SN Ia | **AGN** (0.67) | **SN-like** | **SN** |
| SN 2026gzf | SN Ic-BL | **bogus** (0.47) | **fast** | **NT** |
| AT 2026pab | SN Ia | **SN** (0.80) | **SN-like** | **SN** |

ANTARES has no headline for any of them (`headline_unresolved`, see the end of this chapter). On ZTF, ALeRCE's headline comes from its light-curve classifier where there is one (SN 2023ixf, SN 2026gzf, AT 2026ekf) and otherwise from its image classifier: AT 2026pab, and 3C 273, where two versions of the image classifier say VS, a variable star. On Rubin it comes from the image classifier, version 2.0.2. Fink's Rubin labels come from CATS (11 SN-like, 12 fast), and Lasair's from Sherlock, whose "NT" means a nuclear transient. Fink has no record of 3C 273.

A headline is either a class or the reason there is none. ALeRCE's `conflict` means that two equally official answers disagree, and Alertissimo doesn't choose between them. Fink's `recognized_no_proposition` means that the broker repeated what a catalogue says the object is. That is useful context, but it isn't Fink's own classification. The tables also show that the same object can get different headlines in the two surveys: AT 2026ekf is a Type Ia on ZTF and an AGN for ALeRCE's Rubin image classifier, and SN 2026gzf has no supernova headline on Rubin at all.

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
fetch classification
filter classification@headline:alerce.best.status = "conflict"
```

This keeps SN 2023ixf, the only object in the ZTF set on which ALeRCE's official answers conflict.

Conditional classifiers are never headlines. Superphot+ assigns a supernova subtype *assuming* the object is a supernova. Its "SN Ia" for a flaring star would be meaningless, so it can't speak for ANTARES about what the object is. You can still query it by name, and Alertissimo requires evidence of which survey's data it classified before it counts.

> **For astronomers**
> Headline selection per pair, from the inventories and [the policy](../classification_headline_policy.md#selection-and-attribution):
>
> | Pair | Headline source | Rule |
> |---|---|---|
> | ALeRCE ZTF | `lc_classifier`, then `stamp_classifier` | ALeRCE's selected summaries precede rank-1 probability rows; the stamp classifier only when the light-curve classifier has no selected or rank-1 output. Identical labels from different versions agree; different labels are `conflict`. |
> | ALeRCE LSST | `stamp_classifier_rubin_beta_20260421` | exact version `2.0.2` (or integer `202`); version `201` (`stamp_classifier_rubin_beta`, AGN 0.739 for AT 2026qhm) stays an alternative |
> | Fink ZTF | the native `v:classification` | latest alert exactly linked to its observation; catalogue-derived labels give `recognized_no_proposition` |
> | Fink LSST | the native `f:main_label_classifier` | numeric labels (11 SN-like, 12 fast, 13 long, 21 periodic, 22 non-periodic/AGN); CATS and crossmatch assessments stay alternatives |
> | Lasair (both) | Sherlock | contextual; reliability (1 synonym, 2 association, 3 annotation) is kept but never thresholded |
> | ANTARES (both) | none | `headline_unresolved` |
>
> ALeRCE's defaults here are Alertissimo's choices; ALeRCE hasn't endorsed them. Scores, probability magnitudes, version order and retrieval time never choose a winner.

## 5. Contests and conditionality

A **contest** pits one class against the rest of a stated group. The group matters as much as the class. SuperNNova, as Fink runs it on ZTF, asks two questions:

- **"Supernova or anything else?"** The group is everything (code 0); the positive side is the main supernova types.
- **"Type Ia or another supernova?"** The group is supernovae only.

```mermaid
flowchart LR
  subgraph W["within: supernovae (2220)"]
    P["positive: Type Ia (2222)"]
    R["reference: the other supernovae"]
  end
  O["everything else:<br/>stars, AGN, novae, …"] -.-|"not part of this question"| W
```

A probability of 0.83 for "Ia among supernovae" says: *if* this is a supernova, it is probably a Type Ia. It says nothing about whether it is a supernova. Comparing it with an unconditional probability, such as ALeRCE's 0.16 for SNIa out of fifteen classes, compares answers to different questions.

Alertissimo keeps the group with each contest, so a contest's positive side has a taxon you can test, and its probability stays attached to its question:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via fink
fetch classification
filter for any {positive}, {reference}: (
    classification@snn:fink.contest.{positive}.taxon = "snia"
    and classification@snn:fink.contest.{positive}.{reference}.probability >= 0.8
)
```

This keeps two objects. For AT 2026ekf, a Type Ia according to TNS, SuperNNova gave at least 0.8 on four of its eight scored alerts (at most 0.85). For SN 2023ixf it also gave at least 0.8 on four alerts, from 10 July to 7 August 2023, although the spectrum shows a Type II. AT 2026pab, also a Type Ia, never reached 0.3, and SN 2026gzf stayed below 0.76. 3C 273 is unknown, because Fink has no record of it. A score is the model's estimate for one object, and the examples show it can be wrong in either direction.

`for any` tries every contest the producer delivered; `{positive}` and `{reference}` take the names of each one's two sides. `for every` asks that all of a producer's contests satisfy the condition. It works with one named producer, and its answer depends on which questions that producer asks, so check the broker's documentation.

The same idea covers star/galaxy scores. Fink and ANTARES both pass on the ZTF pipeline's SExtractor score, which asks whether the *transient's own image* looks like a point (a star) or a smudge (a galaxy):

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via fink
fetch classification
filter classification@sextractor:fink.contest.star.galaxy.score > 0.9
```

This keeps all four objects Fink knows, with nearly every alert above 0.9. Supernovae are point sources too, so the score describes the shape of the transient's image and says nothing about what kind of source it is.

> **For astronomers**
> Contest rows in `classifiers.yaml` hold `positive` and `within` code sets; the reference side is `within` minus `positive`. Reviewed contests: Fink/ZTF `snn` `supernova.all` (positive 2222, 2223, 2224 within 0) and `SNIa.nonIa` (2222 within 2220); `sextractor` `star.galaxy` (1200 within 1200, 1300) on Fink/ZTF and ANTARES/ZTF; `panstarrs_dr1` `star.galaxy` as a catalogue association. Unreviewed: Fink/ZTF `random_forest_snia` (within 0, positive unresolved) and `kilonova` (positive 2232, background unresolved); Fink/LSST `snn` `supernova.others` and `random_forest_snia`; Lasair/LSST `r0b_lvra` real/bogus. An unreviewed positive has no taxon, so a taxon condition on it is unknown. Native scores are never recalibrated. A producer-qualified condition holds when some record of that producer satisfies it, assertion by assertion; for per-alert producers, that means some alert. Paired quantifiers arrived with DSL versions 31 (`any`) and 32 (`every`); see [Collection expressions](../dsl_collections.md).

## 6. Voices, headlines and agreement

The most common multi-broker question is: *do enough brokers agree?* Alertissimo answers it with `confirm`. Each broker is a **voice**: its headline either supports your condition, or it doesn't count.

```mermaid
sequenceDiagram
  participant U as Your program
  participant A as Alertissimo
  participant B as Each listed broker
  U->>A: where classification.best.taxon = "supernova"<br/>confirm by 2
  A->>B: classification for the candidate (fetched if missing)
  B-->>A: headline: a class, or a reason for none
  A->>A: support only when the headline's class is inside "supernova"
  A-->>U: keep the candidate if at least 2 voices support
```

Over the ZTF set:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce, fink, lasair, antares
fetch classification via alerce, fink, lasair, antares
confirm by 2 where classification.best.taxon = "supernova"
```

This confirms SN 2026gzf, AT 2026pab and AT 2026ekf. SN 2026gzf has two supporting voices, ALeRCE's SNIbc and Fink's "SN candidate"; Lasair's "NT" is broader than "supernova" and can't support. SN 2023ixf isn't confirmed: only Lasair's headline supports "supernova". ALeRCE's is `conflict`, Fink's is a catalogue type, and ANTARES has none. A catalogue type doesn't vote, because every broker that repeats SIMBAD would otherwise add a vote for the same piece of information. 3C 273 has no supporting voice.

Over the Rubin set:

```dsl
objects 170587117485817955, 170032917163016282, 314003014107006318, 170503521580875964 from lsst via alerce, fink, lasair, antares
fetch classification via alerce, fink, lasair, antares
confirm by 2 where classification.best.taxon = "supernova"
```

This confirms AT 2026qhm and AT 2026pab, each by three voices with three different methods: ALeRCE's image classifier, Fink's light-curve classifier and Lasair's host context. AT 2026ekf is confirmed by Fink and Lasair, while ALeRCE's image classifier says AGN. SN 2026gzf isn't confirmed on Rubin, although TNS lists it as a Type Ic-BL supernova: ALeRCE's image classifier says "bogus", Fink says "fast" and Lasair says "NT". TNS reports are not headline voices, so a spectroscopic class doesn't confirm an object by itself.

If the candidates come from one broker, `confirm … via` names the brokers to ask, and Alertissimo fetches what is missing:

```dsl
objects 170587117485817955, 170032917163016282, 314003014107006318, 170503521580875964 from lsst via lasair
fetch classification via alerce
fetch classification via fink
fetch classification via lasair
confirm by 2 via alerce, fink, lasair where classification.best.taxon = "supernova"
```

The result is the same three objects: Lasair's own headline counts, together with those fetched from ALeRCE and Fink.

A voice can also be one named classifier instead of a broker's headline:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce, fink, lasair, antares
fetch classification via lasair
fetch classification via alerce
confirm by 2 via lasair, stamp_classifier_2025_beta:alerce where classification.best.taxon = "supernova"
```

This confirms SN 2023ixf, AT 2026pab and AT 2026ekf: Lasair's context and ALeRCE's newer image classifier both say supernova. SN 2026gzf drops out, because Lasair's "NT" can't support and the image classifier's highest score is "bogus" (0.55). Choosing voices is a scientific decision, and the program states it openly. Several classifiers from the same broker can be named, but they are not independent opinions: they share the broker's data and often its training.

`count` over headline records answers a different question, for example how many brokers have an available headline at all:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce, fink, lasair, antares
fetch classification via alerce, fink, lasair, antares
filter count(classification@headline where best.status = "available") >= 3
```

This keeps SN 2026gzf, AT 2026pab and AT 2026ekf (ALeRCE, Fink and Lasair). For SN 2023ixf and 3C 273 the result is **unknown**: a count can show that *at least* so many records satisfy a condition, but it can't show that fewer do unless the material is known to be complete. Over the Rubin set, the same program keeps all four objects. Here the `with` clause is needed: `@headline` names no broker, so it says which brokers' headlines to fetch. The `@headline` qualifier matters: without it, `count(classification …)` counts every classification record, and Fink alone delivers one per alert per module, so counts of records are not counts of brokers.

> **For astronomers**
> A bare broker in `confirm` is its headline voice for unqualified taxon conditions; `producer:broker` is an explicit classifier voice (DSL version 7), which must have reviewed candidate rows on at least one candidate survey and abstains (unknown, never support) on a survey where it doesn't run. Support needs an `available` status and the condition on one native assertion. Catalogue-only assessments, unreviewed labels, missing evidence and unresolved conditional input scope can't support. Each voice counts at most once, whatever the number of rows, versions or executions. After multi-broker discovery, omitting `via` uses the discovery brokers. The policy is [Explicit classifier voices in confirmation](../classification_headline_policy.md#8-classifier-voices-in-confirmation).

## 7. Using several brokers

For AT 2026qhm and AT 2026pab, three brokers reached "supernova" from three kinds of evidence: the alert images (ALeRCE), the light curve (Fink's CATS) and the host galaxy (Lasair's Sherlock). Each method has its own blind spots, so agreement across them is stronger than any single score.

One broker can also answer where another can't. For SN 2023ixf, ALeRCE's headline is a conflict and ANTARES has none, but Lasair's context and the TNS report (through both Fink and Lasair) still answer the question. ALeRCE's alternatives add more: its newer image classifier says supernova with about 0.99, and its forced-photometry light-curve classifier puts a Type II first. Each piece is kept separately, with its source.

Disagreement shows which objects deserve a closer look. ALeRCE's two light-curve versions split SN 2023ixf between a long-period variable star and a Type II supernova, each with a probability near 0.2, SuperNNova favoured a Type Ia, and the spectrum shows a Type II. On Rubin, ALeRCE's image classifier versions also disagree. Version 2.0.1 said AGN for AT 2026qhm (0.74) and "bogus" for AT 2026pab (0.94); version 2.0.2, the headline source, says supernova for both. This program finds objects where the older version said AGN and the headline says supernova:

```dsl
objects 170587117485817955, 170032917163016282, 314003014107006318, 170503521580875964 from lsst via alerce
fetch classification
filter classification@stamp_classifier_rubin_beta:alerce.best.taxon = "agn" and classification@headline:alerce.best.taxon = "supernova"
```

It keeps AT 2026qhm. AT 2026ekf drops out because both versions say AGN (0.85 and 0.67).

> **For astronomers**
> ALeRCE/ZTF forced-photometry classifiers for SN 2023ixf: `lc_classifier_bhrf_forced_phot` 2.1.0 SNII 0.171 (top level: Transient 0.642; transient branch: SNII 0.266); `lc_classifier_atat_forced_phot_beta` 0.3.1 SNII 0.884, 0.3.4 SNIa 0.665, 1.0.0 SNIa 0.889. The hierarchical random forest's top level gives Periodic 0.600, its periodic branch LPV 0.372, and its transient branch SNIa 0.318. Every number here is a model output for one object; none of them is evidence about how well a model performs in general.

## 8. Anomaly

Some classifiers don't name a class at all. They look for objects that don't resemble anything they have seen: **anomalies**. Anomalies are where unknown kinds of object hide, but an anomaly score depends completely on its method: what features it looks at, what it was trained on, and in which direction its score runs.

- **Fink** (ZTF) tags alerts as anomalous with its own detection method. In Fink's score, *lower* means more anomalous, and Fink marks 0.0 as "not computed". Alertissimo can search Fink's tagged alerts directly:

```dsl
objects from ztf via fink
within 3d
fetch classification from anomaly_detection where classification@anomaly_detection:fink.assessment.anomaly.flag = true
```

This asks Fink for the alerts it tagged in the last three days. The flag is true only for alerts that came from Fink's anomaly list, and unknown everywhere else.

- **ANTARES** attaches an isolation-forest anomaly score to some of its loci; for SN 2023ixf it is 0.62, and the other objects in the ZTF set have none. Alertissimo records no threshold for it and doesn't calibrate it.

Alertissimo has no cross-broker anomaly vote. Anomaly scores from different methods measure different things, on different scales and in different directions, so they can't be counted as opinions on one question. `confirm` works on classes in the shared taxonomy, and anomaly scores have none.

> **For astronomers**
> Fink/ZTF anomaly discovery uses `/api/v1/anomaly` with inclusive UTC calendar dates; Alertissimo rechecks the closed interval against each tagged alert's observation time. A response that reaches `n` = 1000 fails rather than truncates. Global `latest` stays held, because tag order is not object recency. Fink/LSST has no anomaly route. ANTARES's `isolation_forest` is inventoried as `score_only`, and its `anomaly_mask` and `anomaly_type` as unreviewed tags. See [Discovery support](../discovery_integration.md).

## 9. Lineage: which alert a classification belongs to

Some brokers classify each alert, others classify the object as a whole. Alertissimo records the difference with **lineage**: a per-alert classification is linked to the measurement it was made from.

- **Fink** classifies every alert. For SN 2023ixf, each of its 71 alerts has its own module scores, and most have a label, each linked to that alert's measurement. That is what made the timeline in chapter 1 possible.
- **ANTARES** passes on the per-alert star/galaxy score, linked the same way. Lasair's Rubin real/bogus score is linked to its alert, and so are Fink's Rubin CATS and SuperNNova scores, per source.
- **ALeRCE** and **Lasair's Sherlock** classify the object. Their classifications have no link to a single alert, because they don't belong to one.

Lineage answers questions such as "what did the broker think after the first week?". It also keeps a classification made from two observations distinct from one made from two hundred.

> **For astronomers**
> Lineage is a `--derived_from-->` edge from the classification record to the alert's `measurement@<survey>:<broker>` record from the same payload row (DSL version 30). Lasair/Rubin's `r0b_lvra` score is linked through its explicit `blame_diaSourceId`; a missing, invalid or ambiguous source leaves it unlinked. Object-level labels (Fink's Rubin composite, TNS, Sherlock, ALeRCE's classifiers) carry no edge, and no edge is inferred from timing. In the SN 2023ixf capture, Fink's seven per-alert producers carry 427 such edges and ANTARES's SExtractor scores 111. Edges are part of the portfolio and survive serialization.

## 10. Worked examples

Each program below is checked against Alertissimo when the documentation is built. Results are from the 12 December 2026 capture: [`2026-12-12-classification.json`](evidence/2026-12-12-classification.json) holds every classification record, by object, and the objects each `confirm` program kept.

### The spectroscopic class

TNS's class, through Lasair:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via lasair
fetch classification
filter classification@tns:lasair.best.taxon = "snia"
```

This keeps AT 2026pab and AT 2026ekf. SN 2023ixf (SN II) and SN 2026gzf (SN Ic-BL) are dropped, and 3C 273 is unknown because it has no TNS class. To count the records instead, which works inside any classification count:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via lasair
fetch classification
filter count(classification@tns:lasair where best.taxon = "snii") >= 1
```

This keeps SN 2023ixf; the alias `snii` resolves to code 2224. The other four are unknown, as with every count.

### ALeRCE's light-curve classifier, version by version

ALeRCE returns one record per class and version, so count the records instead of asking about one:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
fetch classification
filter count(classification@lc_classifier:alerce where for any {output}: (
    assessment.{output}.taxon = "supernova"
    and assessment.{output}.probability > 0.2
)) >= 1
```

This keeps SN 2023ixf (version 1.1.13 gives SNII 0.21), SN 2026gzf and AT 2026ekf. AT 2026pab and 3C 273 have no light-curve classification and are unknown. A producer's selection can also be asked directly:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
fetch classification
filter classification@lc_classifier:alerce.best.taxon = "snii"
```

This keeps SN 2023ixf, where one of the two versions selects SNII. Asking ALeRCE's headline instead (`classification.best.taxon`) gives unknown for SN 2023ixf, because the versions conflict.

### SuperNNova's confident alerts

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via fink
fetch classification
filter count(classification@snn:fink where contest.SNIa.nonIa.probability >= 0.8) >= 1
```

This keeps SN 2023ixf and AT 2026ekf, with four such alerts each (chapter 5).

### CATS on Rubin

```dsl
objects 170587117485817955, 170032917163016282, 314003014107006318, 170503521580875964 from lsst via fink
fetch classification
filter classification@cats:fink.best.taxon = "supernova"
```

This keeps all four Rubin objects, because each has at least one source that CATS called "SN-like". The other sources differ: for SN 2026gzf, 94 of 128 sources were "fast", and for AT 2026ekf, 26 of 63 were "periodic".

### ANTARES's anomaly score

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via antares
fetch classification
filter classification@isolation_forest:antares.assessment.anomaly.score > 0.5
```

This keeps SN 2023ixf (0.62); the other objects have no score and are unknown. The threshold is the user's choice, and ANTARES's scale is its own.

## 11. Limitations

These gaps affect classifications today.

### Labels without a reviewed meaning

A label gets a taxon only after review against the broker's documentation. Until then it is kept verbatim, with status `unreviewed`, and it never supports a condition. Today that covers:

- Fink's Rubin SuperNNova question "supernova versus others" (the "others" aren't documented);
- Fink's random-forest Ia score (its positive side isn't established on ZTF, and neither side on Rubin);
- Fink's kilonova module (its background);
- Lasair's Rubin real/bogus score;
- ANTARES's tags;
- ten TNS class names.

### Abstentions

When a broker gives no usable answer, the record says why: `missing`, `sentinel`, `conflict`, `unsupported_version`, `input_scope_unresolved`, `headline_unresolved`, `recognized_no_proposition` or `unmapped_label`. Fink's Rubin TNS records for AT 2026qhm are `missing`: the object is registered at TNS but has no spectroscopic class yet.

### Held models

ANTARES's DeSoto interface is mapped, but no capture has shown an output, and its labels have no established definition. Superphot+ counts only with proof of which survey's data it classified, and the current captures lack that proof.

### Settled decisions

Four questions that were open are now settled and recorded in [the policy](../classification_headline_policy.md#9-settled-decisions). ALeRCE/ZTF keeps its headline before the freeze, and its forced-photometry classifier, which has a tidal-disruption class, is asked for by name. Fink's "Tracklet" means an artificial satellite or space debris. The `variable_star` union includes classical novae. A confirmation is restricted to one basis (model, context or report) by writing the basis into its condition.

### Scores that use zero for "not scored"

On Fink/ZTF, SuperNNova (both contests), the random-forest Ia model, the kilonova model and the microlensing model use `0.0` for alerts they do not score. Alertissimo treats exact zero as unknown, including a genuine zero score, because the native output cannot distinguish the two. The raw values stay in receipts. This follows the same rule as the anomaly score.

On Fink/Rubin, in fink-science 8.52.0, the SuperNNova binary processor can return zero for a batch whose formatted light curves are empty. The early-Ia random forest returns `-1` when it cannot fit the features. CATS fills unscored probability vectors with zeros, and Alertissimo already treats the resulting zero maximum as unknown. The score changes above apply to ZTF. See [SuperNNova](https://github.com/astrolabsoftware/fink-science/blob/8.52.0/fink_science/rubin/snn/processor.py), [early Ia](https://github.com/astrolabsoftware/fink-science/blob/8.52.0/fink_science/rubin/random_forest_snia/processor.py) and [CATS](https://github.com/astrolabsoftware/fink-science/blob/8.52.0/fink_science/rubin/cats/processor.py).

### SIMBAD lookup failures

Fink uses `Fail` for a failed SIMBAD lookup and ZTF can append an HTTP status. Alertissimo treats both forms as unknown on ZTF and Rubin. Rubin also treats `nan` as a missing type and applies the same rules to its embedded crossmatch assessment. Raw values stay in the receipts. The [12 December capture](evidence/2026-12-12-crossmatch.json) recorded `Fail 400`, `Fail 502` and `Fail 503` on ZTF.

### The weekly audit

A scheduled check compares every pair's live classifier outputs with its inventory and reports new labels, new producers, new versions and labels that disappeared, so that new vocabulary gets reviewed. It reports in a rolling issue and may open a draft pull request for safe additions; nothing is merged without a maintainer's review.

> **For astronomers**
> Fink-science 7.4.0 selection cuts (`apply_selection_cuts_ztf` and friends): SuperNNova needs at least 2 valid magnitudes and at most 90 days of history; the random forest at least 4 and `ndethist` ≤ 20; kilonova `ndethist` ≤ 20 and under 20 days; microlensing `ndethist` < 100 and at least 20 points. Fink delivers 0.0 for unscored alerts, and Alertissimo treats it as unknown. The audit is described in [Drift checks, weekly audit and review](../classification_headline_policy.md#10-drift-checks-weekly-audit-and-review).
