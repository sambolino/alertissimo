# Crossmatch diversity

*What was already there? Catalogue crossmatches across brokers and surveys.*

When a survey reports a new point of light, the first and most useful question is what was at that position before. A galaxy suggests an explosion inside it. A catalogued star suggests the star itself flared. A known quasar suggests the black hole at its centre is restless. A previous report says somebody has already seen it. Answering that question means comparing the position with **catalogues**, and that comparison is a **crossmatch**.

All four brokers crossmatch, but each against different catalogues, in different ways, reporting different details. This document shows what each broker/survey pair delivers, why the answers differ, and how Alertissimo lets you use all of them at once. It follows two real objects: the supernova SN 2023ixf in the galaxy M101, and the faint Rubin transient AT 2026qhm (see the [introduction](index.md#running-examples)).

## 1. Why crossmatch at all

For more than a century, astronomers have catalogued the sky: positions, brightnesses and colours of billions of stars and galaxies, measured by surveys such as Gaia, the Sloan Digital Sky Survey and Pan-STARRS. A catalogue is a snapshot of what the sky looked like when that survey observed it.

A transient is a change against that snapshot. Placing the two side by side turns a bare position into a story:

- **A galaxy at or near the position:** the transient is probably in that galaxy, and if the galaxy's distance is known, so is the transient's, and therefore its true power.
- **A star exactly at the position:** the transient is probably that star varying, not a new object.
- **A quasar or active galaxy at the position:** the variability probably comes from material falling onto a supermassive black hole.
- **An earlier report** (in the Transient Name Server, TNS, where discoveries are registered): someone has seen it before, and may already know what it is.

SN 2023ixf shows how much this matters. Its position falls inside M101, a spiral galaxy about 7 million parsecs (some 22 million light years) away. That one fact makes it, instantly, one of the nearest supernovae in years.

## 2. How a crossmatch is made

A broker takes the transient's position, looks within some **search radius** around it, and reports the catalogue sources it finds there, usually with their **separation** from the transient.

```mermaid
flowchart TD
  P["Transient position<br/>(RA, Dec, and its uncertainty)"] --> R{"Search within a radius<br/>of each catalogue"}
  R --> N["Nearest source only<br/>(one per catalogue)"]
  R --> K["All sources, ranked<br/>by how plausible an association is"]
  N --> S["Separation in arcseconds,<br/>source facts as catalogued"]
  K --> H["Separation, physical distance,<br/>and a hypothesis about the transient"]
```

Even for the same position, brokers can disagree, for reasons that are all legitimate:

- **Different catalogues.** No broker searches them all.
- **Different radii.** A 2″ radius finds only what is almost on top of the transient; a radius scaled to a large galaxy can reach minutes of arc.
- **Nearest or ranked.** Some brokers report the single nearest source per catalogue; others rank every candidate and say which one is the most likely host.
- **Different positions.** One broker matches each alert's position, another the object's average position. Their separations differ by fractions of an arcsecond.
- **Different epochs.** Stars move; a catalogue position is exact only at its epoch.

> **For astronomers**
> The matching approach per pair, as declared in the provider recipes and mappings:
>
> | Pair | What is matched | Radius and rule |
> |---|---|---|
> | ALeRCE (both) | catsHTM catalogues at the candidate's own summary position | nearest source per catalogue within 10″ (`crossmatch_all`, explicit `radius=10`) |
> | Fink ZTF | per-alert module matches (SIMBAD via the CDS xMatch service, GCVS, VSX, SPICY, 3HSP, 4LAC, TNS, Gaia DR3, Mangrove), plus the ZTF packet's own PS1 and Gaia DR1 neighbours | module-specific; packet neighbours as computed by the ZTF pipeline |
> | Fink LSST | per-source module matches (adds MILLIQUAS and Legacy Survey DR8) | module-specific |
> | Lasair (both) | Sherlock contextual matches over its catalogue library, plus TNS | per-catalogue radii, scaled by galaxy size where catalogued; ranked |
> | ANTARES ZTF | locus catalogue matches (Gaia DR3, Gaia variability, Bailer-Jones, AllWISE, 2MASS PSC, GSC) plus the ZTF packet neighbours | per-catalogue radii |
> | ANTARES LSST | locus catalogue matches (NED, MILLIQUAS, Gaia DR3, Gaia variability, AllWISE, GSC) | per-catalogue radii |

## 3. The catalogues, by what they tell you

Catalogues differ in what they measured. Grouped by the question they help answer:

**Is it a star in our Galaxy?** Astrometric catalogues measure positions so precisely that they detect the motion and parallax of stars. *Gaia* (releases DR1, DR2 and DR3) is the reference; *UCAC4* and the *Guide Star Catalog* (GSC) are older and shallower. A significant parallax means a nearby star, never a distant galaxy.

**What does it look like, in visible light?** Optical surveys measured brightness and colour, and often whether a source looks point-like (a star) or extended (a galaxy): *Pan-STARRS DR1*, *SDSS* (releases DR10 and DR12), *APASS*, *SkyMapper*, *DECaLS DR5*, *Legacy Survey DR8 and DR10*, and *DESI*'s targeting view of the Legacy Surveys.

**What does it look like in infrared?** *2MASS* (point sources, PSC, and extended sources, XSC), *WISE* (*All-Sky*, *AllWISE*, *unWISE*) and *UKIDSS DR10*. Dust-obscured galaxies, cool stars and active galactic nuclei stand out in the infrared.

**How far away is it?** *NED* collects redshifts and redshift-independent distances for galaxies; *MILLIQUAS* lists known quasars with redshifts; *Mangrove* lists host-galaxy candidates with distances; *Bailer-Jones* and Gaia's *GSP-Phot* give distances to stars.

**Is it already known?** *VSX* and *GCVS* list variable stars; *SIMBAD* is a general database of astronomical objects with a type for each; *TNS* registers transient discoveries and their spectroscopic classifications.

**Does it shine at other wavelengths?** *FIRST* and *NVSS* (radio), *ROSAT* and *XMM* (X-ray), and *GALEX* (ultraviolet). ALeRCE maps XMM positions and separations. See [chapter 9](#9-what-is-not-there-and-why).

> **For astronomers**
> Alertissimo names catalogues as **family plus release** (`gaia_dr3`, `panstarrs_dr1`, `wise_allsky`, `decals_dr5`), with bare names for living databases (`simbad`, `tns`, `ned`, `vsx`). Releases are pinned only with evidence, never from a broker's display label: Pan-STARRS was confirmed as DR1 because DR1 coordinates reproduce the ZTF packet's separations to 0.0000005″ while DR2 misses by 0.137″; ALeRCE's WISE rows were confirmed as All-Sky because they match IRSA's All-Sky source exactly, while AllWISE differs by 0.66″. Lasair's composite Sherlock views keep their composite names (`sdss_2mass_ps1`, `sdss_milliquas_gaia_desi_ps1`). Details: [provider field coverage](../provider_field_coverage.md).

## 4. Who delivers what: the eight pairs

The matrix below lists every catalogue producer that at least one pair can deliver, and what kind of information each pair maps for it. It is generated from the provider mappings, so it describes what Alertissimo *can* receive, not what a particular object returned.

<!-- generated:crossmatch-matrix -->
| Catalogue producer | ALeRCE ZTF | ALeRCE LSST | Fink ZTF | Fink LSST | Lasair ZTF | Lasair LSST | ANTARES ZTF | ANTARES LSST |
|---|---|---|---|---|---|---|---|---|
| `3hsp` |  |  | I | L |  |  |  |  |
| `4lac` |  |  | I | L |  |  |  |  |
| `allwise` |  |  |  |  |  |  | IPML | IPML |
| `apass` | IPM | IPM |  |  |  |  |  |  |
| `bailer_jones_edr3` |  |  |  |  |  |  | IPZ |  |
| `decals_dr5` | PM | PM |  |  |  |  |  |  |
| `desi` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `first` | P | P |  |  |  |  |  |  |
| `gaia_dr1` | PAM | PAM | M |  |  |  | M |  |
| `gaia_dr2` | PAM | PAM |  |  |  |  |  |  |
| `gaia_dr3` |  |  | IAL | IAL | IPMZLH | IPMZLH | IPAMZL | IPAMZL |
| `gaia_dr3_variability` |  |  | L |  |  |  | IPL | IPL |
| `galex_dr6plus7` | PM | PM |  |  |  |  |  |  |
| `gcvs` |  |  | L | L |  |  |  |  |
| `gsc` |  |  |  |  |  |  | IPAML | IPAML |
| `hsc_v2` | IP | IP |  |  |  |  |  |  |
| `legacy_survey_dr10` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `legacy_survey_dr8` |  |  |  | ZL |  |  |  |  |
| `mangrove` |  |  | IZ | IZ |  |  |  |  |
| `milliquas` |  |  |  | L |  |  |  | IPMZL |
| `milliquas_v8` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `ned` | PZ | PZ |  |  |  |  |  | IPAMZL |
| `ned_d` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `nvss` | P | P |  |  |  |  |  |  |
| `panstarrs_dr1` |  |  | IML |  | IPMZLH | IPMZLH | IML |  |
| `rosat_fsc` | P | P |  |  |  |  |  |  |
| `sdss` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `sdss_2mass_ps1` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `sdss_dr10` | PML | PML |  |  |  |  |  |  |
| `sdss_dr12` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `sdss_milliquas_gaia_desi_ps1` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `simbad` |  |  | L | L |  |  |  |  |
| `skymapper` | P | P |  |  |  |  |  |  |
| `spicy` |  |  | IL | L |  |  |  |  |
| `tns` |  |  | L | IZL | IPMZ | IP |  |  |
| `twomass_psc` | PAM | PAM |  |  | IPMZLH | IPMZLH | IPAML |  |
| `twomass_xsc` | PM | PM |  |  |  |  |  |  |
| `ucac4` | IP | IP |  |  |  |  |  |  |
| `ukidss_dr10` | PL | PL |  |  |  |  |  |  |
| `unwise` | PM | PM |  |  |  |  |  |  |
| `vsx` | P | P | L | L |  |  |  |  |
| `wise_allsky` | PM | PM |  |  |  |  |  |  |
| `xmm_dr7` | P | P |  |  |  |  |  |  |

Letters: **I** identity; **P** position; **A** astrometry and physical parameters; **M** photometry; **Z** redshift or distance; **L** the catalogue's own label or classifier output; **H** a broker hypothesis about the transient; **·** matched, with only separation or bookkeeping mapped.
<!-- /generated:crossmatch-matrix -->

Three patterns stand out:

- **ALeRCE has the widest catalogue list** (19 producers, identical on both surveys), but reports only the nearest source per catalogue and few fields for some of them.
- **Lasair reports the richest record per match:** identity, position, photometry, distance, the catalogue's own label and Sherlock's hypothesis about the transient. Sherlock's fields are shared across its catalogues, so its letters show what it can carry for whichever catalogue it matches.
- **Fink and ANTARES on ZTF repeat the ZTF packet's own neighbours** (Pan-STARRS and Gaia DR1), while each adds its own catalogues: Fink mostly as labels, ANTARES with deep Gaia astrometry, AllWISE and 2MASS.

> **For astronomers**
> Regenerate with `python scripts/diversity_tables.py`; the documentation test fails if the matrix drifts from the mappings. A cell lists depth letters for any mapped semantic path under that producer and pair. Lasair's `{producer}` template is expanded to every producer in its table-name map. Producers without a map entry fall back to `unknown` (not listed; see [chapter 9](#9-what-is-not-there-and-why)).

### 4.1 One supernova, four brokers

Here is what each ZTF pair returned for SN 2023ixf, asked with the same kind of program:

```dsl
objects ZTF23aaklqou from ztf via alerce
with crossmatch via alerce
```

| Pair | Records | What they say |
|---|---|---|
| ALeRCE ZTF | 5 catalogue matches | a Hubble Source Catalog source 0.10″ away; Gaia DR1 and DR2 sources about 5.3″ away; unWISE and FIRST (radio) sources about 7.8″ away |
| Fink ZTF | 5 producers, repeated for each of 71 alerts | SIMBAD: "Supernova"; TNS: "SN II"; a Pan-STARRS DR1 neighbour at about 4.1″; a Gaia DR1 neighbour at about 5.3″; a Mangrove host candidate with distances |
| Lasair ZTF | 10 ranked Sherlock matches, plus TNS | rank 1: M101 itself, from NED's distance catalogue, 264″ from its core; ranks 2–10: Pan-STARRS sources in M101's disc; TNS: 2023ixf at 0.011″ |
| ANTARES ZTF | 2 producers, repeated for each of 26 alerts | the same Pan-STARRS DR1 and Gaia DR1 neighbours as Fink, from the ZTF packet |

Nobody is wrong, and nobody tells the whole story. ALeRCE sees what lies within 10″; Lasair alone recognises the host galaxy and puts the supernova 8.7 kiloparsecs from its centre; Fink alone brings SIMBAD's and Mangrove's view; and the brokers that read the ZTF packet agree on its neighbours to the last digit.

> **For astronomers**
> Values quoted from the evidence file (`sn2023ixf` programs):
>
> - **ALeRCE catsHTM:** `hsc_v2` ID 11065530 at 0.100″; `gaia_dr1` G = 20.444 ± 0.024 at 5.278″, astrometric excess noise 13.9 mas (significance 82); `gaia_dr2` G = 20.696 at 5.299″, epoch 2015.5; `unwise` W1 = 16.677 ± 0.005 (AB) at 7.778″; `first` at 7.746″. Search radius 10″ on every record.
> - **Fink packet and modules (71 alert rows):** `panstarrs_dr1` ID 173172109125834198 at 4.01–4.22″, i = 21.512, z = 20.995, star/galaxy score 0.643, 38–39 PS1 sources within 30″; `gaia_dr1` G = 20.444 at 5.26–5.47″; `simbad` "Supernova" (65 rows); `tns` "SN II" (taxon 2224); `mangrove` host SDSSJ140339.83+541856.8 with D_L = 11.128 Mpc and D_A = 11.089 Mpc.
> - **Lasair Sherlock:** rank 1 MESSIER101 from table `NED D` (`ned_d`), 264.2″, projected 8.67 kpc, direct distance 6.77 Mpc (modulus 29.15, scale 0.0328 kpc/″), search radius 2073.6″, association SN; ranks 2–10 PS1 sources at 4.3–43.9″, associations SN or BS; TNS 2023ixf at 0.011″, z = 0.0008, discovery magnitude 14.9 (Clear).
> - **ANTARES packet (26 alert rows):** `panstarrs_dr1` ID 173172109125834198 at 4.13–4.15″, score 0.643; `gaia_dr1` G = 20.444 at 5.26″.
>
> Separations vary between rows because packet neighbours are computed from each alert's position, while ALeRCE uses the object's summary position.

### 4.2 A faint Rubin transient

AT 2026qhm is much fainter and much farther away, and the Rubin pairs differ even more:

| Pair | What came back |
|---|---|
| ALeRCE LSST | two nearest sources: a GALEX ultraviolet source (NUV 21.7 ± 0.5) 7.3″ away and an unWISE infrared source (W1 21.4) 4.4″ away |
| Fink LSST | its TNS designation, AT 2026qhm; every other catalogue module ran but found nothing |
| Lasair LSST | a DESI Legacy Survey galaxy 0.75″ away (rank 1, Sherlock: a supernova in this galaxy), and a faint star 1.38″ away (rank 2, Sherlock: a variable star) |
| ANTARES LSST | no catalogue matches |

Only Lasair found a plausible host. Notice how Sherlock gives a *different hypothesis for each match*: if the galaxy is the host, the transient is a supernova; if the star is the source, it is a variable star. The ranking says the galaxy is more likely. That is exactly why Alertissimo keeps the hypothesis on each match rather than as one verdict (see [chapter 5](#5-what-the-source-is-and-what-the-transient-would-be)).

> **For astronomers**
> Lasair rank 1: `desi` ID `10000,83170,4789`, separation 0.749″ (N −0.43″, E +0.61″), search radius 20″, Tractor profile EXP, g = 22.91, r = 22.12, i = 21.87, z = 21.76; association SN, method `association`. Rank 2: `desi` ID `10000,83170,4758`, catalogued as a star, 1.376″, search radius 1.5″, r = 25.58; association VS. The Fink LSST capture recorded empty and failed module results on these 16 sources. The current mappings retain 16 Gaia records with variability flag `"0"`, 12 Legacy Survey DR8 photometric-redshift records and 9 TNS name records. See [chapter 9](#9-what-is-not-there-and-why).

## 5. What the source is, and what the transient would be

A crossmatch record describes a **catalogue source**, not the transient. Two kinds of label can appear in it, and Alertissimo keeps them apart:

- **What the source is,** according to its own catalogue: "galaxy", "star", "QSO". This is `classification.assessment.catalogue` in the record.
- **What the transient would be, if this match is the right one:** a broker's hypothesis, such as Sherlock's "a supernova in this galaxy" or "this variable star flaring". This is `transient.classification` in the record, with a taxon so it can be compared with other brokers.

```mermaid
flowchart LR
  subgraph rec["crossmatch@desi:lasair (one matched source)"]
    A["classification.assessment.catalogue.class<br/>= &quot;galaxy&quot;<br/><i>what DESI says this source is</i>"]
    B["transient.classification.best.class<br/>= &quot;SN&quot;<br/><i>what Sherlock says the transient would be</i>"]
    C["separation, rank,<br/>photometry, distance"]
    A ~~~ B ~~~ C
  end
```

The distinction matters because the two can point in opposite directions. In SN 2023ixf's portfolio, one Pan-STARRS source 33″ away is catalogued as a "galaxy" (it is a bright knot of M101's disc), yet Lasair's object summary gives Sherlock's relation to it as "BS", a bright star, probably because its catalogued brightness (r = 12.3) looks like one; Lasair's ranked list gives the same source as "SN" instead. Kept apart, each statement remains true about what it describes, and the disagreement stays visible.

```dsl
objects 170587117485817955 from lsst via lasair
with crossmatch via lasair
filter crossmatch@desi:lasair.transient.classification.best.taxon = "supernova"
```

This keeps the candidate when Lasair's DESI match says "a supernova in this galaxy". The taxon comes from Lasair's reviewed Sherlock vocabulary, so `"supernova"` matches Sherlock's `SN`. For AT 2026qhm it holds, through the rank-1 galaxy.

> **For astronomers**
> Sherlock's `association_type` maps to `crossmatch@<catalogue>:lasair.transient.classification.best.class`; `classificationReliability` maps to `best.method` as the native labels `synonym`, `association` or `annotation` (not a score); `best.taxon` is derived from Lasair's reviewed Sherlock rows (`SN` → 2220, 2242, 2246; `BS` → 1000, 2233, 2320). The catalogue's own type maps to `classification.assessment.catalogue.class`, whose `best` stays empty because no selection rule exists for catalogue labels. Edges such as `--host_of-->` are planned as mirrors of these record fields, not as a separate source of truth.

## 6. What Alertissimo adds

**One shape for every catalogue.** Whichever broker delivers it, a catalogue source's facts land at the same paths: `identity.object_id`, `position.ra`, `photometry.<band>.mag` and `.error`, `redshift`, `distance.estimate.<method>`, `separation.total`, `rank`, `search_radius`. A program written for one broker's crossmatches reads another's.

**Native band names.** Each catalogue keeps its own bands: Gaia's `G`, `BP`, `RP`; WISE's `W1` to `W4`; 2MASS's `J`, `H`, `K`. Alertissimo knows which bands each catalogue has, so "every band" means that catalogue's bands:

```dsl
objects ZTF23aaklqou from ztf via alerce
with crossmatch via alerce
filter for every {filter}: (crossmatch@unwise:alerce.photometry.{filter}.psf.mag < 18)
```

For SN 2023ixf this holds only if both unWISE bands are brighter than 18; the capture mapped W1 (16.7) but not W2, so the answer is **unknown**, never a guess. Without a catalogue, "every band" has no meaning, and the program is rejected:

<!-- dsl-check: expect-error "qualify catalogue crossmatches by producer" -->
```dsl
objects ZTF23aaklqou from ztf via alerce
with crossmatch via alerce
filter for every {filter}: (crossmatch.photometry.{filter}.mag < 18)
```

**Nothing fused.** If three brokers report the same source, the portfolio holds three records. For SN 2023ixf, the same Gaia DR1 source (G = 20.444) arrives from ALeRCE's catalogue service and from Fink's and ANTARES's copies of the ZTF packet; the same Pan-STARRS source arrives from Fink, ANTARES and Lasair. Their separations differ slightly, because each broker measured from a different position, and you can see that.

**Canonical, evidenced names.** `panstarrs_dr1` means DR1 because the evidence says so (see [chapter 3](#3-the-catalogues-by-what-they-tell-you)); a broker calling a table "PS1" or "PanSTARRS DR1" doesn't change what it is.

**Honest absence.** A catalogue that returned nothing is not evidence that nothing is there: brokers search different catalogues, radii and depths. Conditions on a missing match are unknown, and unknown never counts as false.

> **For astronomers**
> Band domains are declared per producer in the ontology (`producer_domains`), so `for every {filter}` ranges over the referenced record's producer's bands; a producer with an empty domain (`vsx`, `ucac4`, radio and X-ray catalogues) fails validation with "declares no photometric bands". Packet-based crossmatches produce one record per alert; use `for any`, `count(…)` or a producer-qualified path to reason over them. Units are fixed by the ontology: degrees for positions and positional errors (Gaia's mas are scaled), arcseconds for separations and radii, Mpc or pc for distances as declared per estimate.

## 7. Why several brokers are better than one

This is not a slogan; the two running examples show it.

**Coverage no single broker offers.** For SN 2023ixf, only Lasair identified M101 as the host, with a redshift-independent distance. Only ALeRCE reported the Hubble source almost exactly at the supernova's position, and the radio source nearby. Only Fink reported SIMBAD's and TNS's types. For AT 2026qhm, only Lasair found a host galaxy at all. A program asking one broker would have missed most of this.

**Agreement as confidence.** When independent routes report the same source with the same values, you can trust it. Gaia DR1's G = 20.444 for the source 5.3″ from SN 2023ixf arrives identically through ALeRCE's catalogue service and through the ZTF packet copies in Fink and ANTARES.

**Disagreement as information.** Lasair's Sherlock places SN 2023ixf in M101 at 6.77 Mpc, from NED's redshift-independent distances. Fink's Mangrove host candidate is a smaller catalogue entry 18.5″ away, with a distance of 11.1 Mpc derived from its redshift. At such small distances, a galaxy's own motion distorts redshift-based distances badly, which is exactly why a redshift-independent distance is preferred for M101. You only notice this if you see both.

**Recovering what one broker misses.** In December 2026, live checks found Fink's Rubin cone searches silently missing objects in some fields, even though Fink knew those objects by name. Asking several brokers at once found them through the others, and Fink's own data then arrived through name lookups, which aren't affected (see [Discovery support](../discovery_integration.md)).

```dsl
objects ZTF23aaklqou from ztf via alerce, fink
with crossmatch via alerce
with crossmatch via fink
filter crossmatch@gaia_dr1:alerce.photometry.G.mag < 21 and crossmatch@gaia_dr1:fink.photometry.G.mag < 21
```

This asks both routes about the same Gaia source and keeps the candidate only if both agree it is brighter than magnitude 21. For SN 2023ixf, both say 20.444.

> **For astronomers**
> The redshift implied by Mangrove's two distances, through D_L = (1 + z)² D_A, is z ≈ 0.0018 (D_L/D_A = 1.00357); TNS gives z = 0.0008 for SN 2023ixf, consistent with M101's systemic velocity. At these distances peculiar velocities of a few hundred km/s are comparable to the Hubble flow, so redshift distances are unreliable; NED-D collects Cepheid and other redshift-independent distances. The Mangrove entry's designation (RA 210.91596°, Dec +54.31578°) places it 18.5″ from the supernova, likely an HII region or knot catalogued as a separate object. The Fink/LSST evidence is recorded in [provider field coverage](../provider_field_coverage.md) (production cone comparisons, 3 December 2026).

## 8. Worked examples

Each program below is checked against Alertissimo when the documentation is built. Results are from the 9 December 2026 captures.

**Find the object first.** A cone search around a position, through one broker:

```dsl
objects from ztf via alerce
inside (210.910674, 54.311650, 10arcsec)
```

For SN 2023ixf's position, ALeRCE returned two objects: `ZTF23aaklqou` (0.07″) and an older `ZTF18aaksqum` (8.2″).

**Is there a galaxy right at the position?** A compact extended source within 2″ of AT 2026qhm, in the DESI Legacy Survey, through Lasair:

```dsl
objects 170587117485817955 from lsst via lasair
with crossmatch via lasair
filter count(crossmatch@desi:lasair where separation.total < 2 and morphology.type = "EXP") >= 1
```

Holds: the rank-1 DESI galaxy is 0.75″ away with an exponential (EXP) profile.

**Is the host close, physically?** Keep candidates where some match is a plausible host within 20 kiloparsecs, according to Lasair:

```dsl
objects ZTF23aaklqou from ztf via lasair
with crossmatch via lasair
filter count(crossmatch where transient.classification.best.taxon = "supernova" and separation.projected < 20) >= 1
```

Holds for SN 2023ixf: M101's rank-1 match has a projected separation of 8.67 kpc.

**Is it a nearby star?** A significant Gaia parallax means a star in our Galaxy:

```dsl
objects ZTF23aaklqou from ztf via alerce
with crossmatch via alerce
filter crossmatch@gaia_dr2:alerce.astrometric_solution.parallax > 1 and crossmatch@gaia_dr2:alerce.astrometric_solution.parallax.error < 0.2
```

Unknown for SN 2023ixf: the Gaia DR2 source 5.3″ away has no parallax in the capture. Gaia's astrometric excess noise is more telling here:

```dsl
objects ZTF23aaklqou from ztf via alerce
with crossmatch via alerce
filter crossmatch@gaia_dr2:alerce.astrometric_solution.excess_noise.significance > 2
```

Holds: a significance of 81 means the source is not a clean point, as expected for a knot in a galaxy.

**Is it a known variable star?**

```dsl
objects ZTF23aaklqou from ztf via alerce
with crossmatch via alerce
filter exists crossmatch@vsx:alerce.position.ra
```

False for SN 2023ixf: `exists` asks whether a VSX match came back, and ALeRCE returned none within its 10″. Read that narrowly: it says this broker found no VSX star in this search, not that no variable star is there.

**What did TNS say?**

```dsl
objects ZTF23aaklqou from ztf via fink
with crossmatch via fink
filter crossmatch@tns:fink.classification.assessment.catalogue.taxon = "supernova"
```

Holds: Fink reports TNS's type "SN II", taxon 2224, which lies under "supernova".

**How far away is the host?**

```dsl
objects ZTF23aaklqou from ztf via fink
with crossmatch via fink
filter crossmatch@mangrove:fink.distance.estimate.cosmological.luminosity < 50
```

Holds: Mangrove's luminosity distance is 11.1 Mpc. Compare it with Lasair's redshift-independent 6.77 Mpc from [chapter 7](#7-why-several-brokers-are-better-than-one).

**Packet neighbours on another broker.** ANTARES reads the same ZTF packet as Fink:

```dsl
objects ZTF23aaklqou from ztf via antares
with crossmatch via antares
filter crossmatch@panstarrs_dr1:antares.classification.contest.star.galaxy.score < 0.5
```

False for SN 2023ixf: the score is 0.643, leaning towards a star, which for a knot in a nearby galaxy is a reminder that point-like is not the same as stellar.

## 9. What is not there, and why

Honesty about limits is part of the case for multi-broker work. These are the gaps that affect crossmatches today.

One `with` clause can request the same product from several of the candidate's brokers. Each broker's records retain their own channel and evidence.

```dsl
objects ZTF23aaklqou from ztf via alerce, fink, lasair, antares
with crossmatch via alerce, fink, lasair, antares
```

The offline SN 2023ixf regression reconstructs inputs from the 9 December capture extract. The query returns one portfolio with all five captured ALeRCE associations and a representative record from each of Fink, Lasair and ANTARES. The catsHTM receipt keeps ALeRCE's own centre (210.91068550823377°, 54.31166731170613°). If the retrieving broker has no summary, a single position from the other summaries can supply the centre. Disagreement among the applicable summaries skips that candidate's call with `candidate_position_ambiguous` and leaves the associations unknown.

Inside a `count` condition, paths are relative to each counted record. This query keeps AT 2026qhm because a Lasair DESI match within 2″ carries a galaxy label on the same record.

```dsl
objects 170587117485817955 from lsst via lasair
with crossmatch from desi via lasair
filter count(crossmatch@desi:lasair where separation.total < 2 and classification.assessment.catalogue.class = "galaxy") >= 1
```

**Lasair/Rubin crossmatches for a set.**

```dsl
objects 170587117485817955, 170032917163016282, 314003014107006318, 170503521580875964 from lsst via lasair
with crossmatch via lasair
```

The 12 December capture stopped at the Sherlock request. Replaying that form through Lasair's upstream request handler reproduced HTTP 400 because `objectId` was a comma-separated string and the handler requires a single integer. Alertissimo now sends one full Sherlock request per object. The offline regression replays the four IDs with one request and one portfolio per ID, and checks that each portfolio retains only its own matches. [Lasair Rubin request serializer](https://github.com/lsst-uk/lasair-lsst/blob/b4c59a59bfe736a7b1294899f2dad983c46da894/webserver/lasairapi/serializers.py#L207)

**Catalogue fields still held**, each recorded in the pair's ledger with a reason.

- **Radio, X-ray and isophotal shapes.** FIRST and NVSS fluxes, ROSAT count rates, XMM fluxes, hardness ratios and extent, and 2MASS XSC shapes wait for a shared representation for these measurements.
- **Twelve catsHTM catalogues** advertised by ALeRCE's service (AKARI, CRTS, COSMOS, IPHAS, Spitzer IRAC and SAGE, PTF, SWIRE, SDSS spectroscopy, VISTA VIKING, VST ATLAS and KiDS) had no row in any capture yet.
- **Specialist detail** (non-standard apertures, scan geometry, correlation coefficients and the like) is kept raw and mapped on request.

**Lasair normalization updates from these captures**

- Sherlock's `NED D` and `NED_D` aliases resolve to `ned_d`, the
  redshift-independent distance catalogue. `PS1` resolves to `panstarrs_dr1`.
  The native table spelling remains in `provenance.producer.name`. M101's
  unclassified filter `unk` is carried as `photometry.unbanded.band_label`, with
  its 8.31 mag value at `photometry.unbanded.mag`.
- The SN 2023ixf TNS discovery date normalizes to
  `2023-05-19T17:27:15+00:00`. Lasair's native display date must agree with
  its same-row MJD within one second. A missing, invalid or disagreeing value
  leaves the normalized date unknown.

**Fink LSST module results.** On source and cone rows, a catalogue contributes a crossmatch record only when at least one mapped field has a value. SIMBAD's `Fail` marks a service failure and `nan` marks a missing type. Both leave the catalogue class unknown. Raw values remain in the receipt.

**ALeRCE catsHTM.** After ALeRCE repaired XMM coordinates and separations, 30″ probes at (255.654048°, 51.868080°) and NGC 4526 returned matches at 16.02″ and 1.87″. On both surveys, each catsHTM catalogue with mapped positions and service separations requires agreement with the original query centre within 0.01″. Rows without verified geometry stay in the raw receipt. ALeRCE returns no XMM source ID. Unit-dependent catsHTM values require a reviewed native unit label on the same row. WISE declination errors accept the current `arcsec` label and the older `arcse` spelling. HSC, UCAC4 and APASS integral numeric IDs are exposed as strings such as `"11065530"`. See the [fresh capture](../../tests/fixtures/alerce/catshtm/xmm_repaired.json).

**Known limitations found while writing this document**

- **Fink ZTF objects have no object-level position,** so Fink's cone results carry no separation from the search centre, and Fink/ZTF can't yet serve as a counterpart source for cross-survey matching.
- **No catalogue matches from ANTARES** for either running example, although its mappings cover many catalogues; whether that is coverage or radius was not established by these captures.

> **For astronomers**
> Each ledger entry carries one of four reasons: pipeline bookkeeping, redundancy with a mapped field, meaning genuinely unestablished, or specialist detail. The ledgers are `alertissimo/data_layer/providers/<broker>/<survey>/unmapped_fields.yaml`. The original capture predates the Lasair fixes. It shows `provenance.producer.name` = `NED D`, `NED_D` and `PS1` with `provenance.producer.id` = `unknown`.

## 10. For astronomers: conventions reference

| Quantity | Unit and convention in Alertissimo |
|---|---|
| Position (`position.ra`, `.dec`) | degrees, ICRS; epoch per `astrometric_solution.epoch` where given |
| Positional error (`position.ra.error`, `.dec.error`) | degrees; the RA error is σ(α cos δ) |
| Separation (`separation.total`, `.north`, `.east`) | arcseconds; `separation.projected` in kpc where the broker computes it |
| Search radius (`search_radius`) | arcseconds; unknown when the broker reports none or a composite marker |
| Proper motion (`astrometric_solution.proper_motion.ra`, `.dec`) | mas/yr; RA as μ_α\* (μ_α cos δ) |
| Parallax (`astrometric_solution.parallax`) | mas; negative values are kept |
| Magnitudes (`photometry.<band>.mag`) | each catalogue's own system and band names (Vega for 2MASS and WISE profile fits, AB for unWISE, GALEX and DECaLS, native for SDSS model magnitudes) |
| Native fluxes (`photometry.<band>.flux.native`) | the catalogue's own unit (e⁻/s for Gaia, DN for WISE), stated in `.unit` |
| Calibrated fluxes (`photometry.<band>.flux`) | nJy; DECaLS errors from inverse variances (σ = 3631 / √ivar) |
| Upper limits | `photometry.<band>.upper_limit`, from quality flags (2MASS and AllWISE `ph_qual`, AllWISE aperture bit 32) |
| Distances (`distance.estimate.<method>`) | unit stated per estimate (pc for Gaia and Bailer-Jones, Mpc for Sherlock and Mangrove); `cosmological` holds luminosity, comoving and angular-diameter distances, related by D_L = (1 + z)² D_A |
| Redshift | `redshift` (spectroscopic or unspecified) and `redshift.photometric`, with `.error` |
| Sentinels | catalogue fill values (−999, null strings) become unknown, never zero |
