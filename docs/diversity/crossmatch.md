# Crossmatch diversity

*What was already there? Catalogue crossmatches across brokers and surveys.*

When a survey reports a new point of light, the first and most useful question is what was at that position before. A galaxy suggests an explosion inside it. A catalogued star suggests the star itself flared. A known quasar suggests the black hole at its centre is active. A previous report means somebody has already seen it. Answering that question means comparing the position with **catalogues**, and that comparison is a **crossmatch**.

All four brokers crossmatch, each against different catalogues, in different ways, reporting different details. This document shows what each broker/survey pair delivers, why the answers differ, and how Alertissimo lets you use all of them at once. Its examples run over the [documentation sets](index.md#documentation-sets): five ZTF objects and four Rubin objects, among them SN 2023ixf in M101, SN 2026gzf, AT 2026qhm and the quasar 3C 273. Results are from the 17 December 2026 capture unless stated otherwise.

## 1. Why crossmatch at all

For more than a century, astronomers have catalogued the sky: positions, brightnesses and colours of billions of stars and galaxies, measured by surveys such as Gaia, the Sloan Digital Sky Survey and Pan-STARRS. A catalogue is a snapshot of what the sky looked like when that survey observed it.

A transient is a change against that snapshot. Placing the two side by side tells you much more than a bare position:

- **A galaxy at or near the position:** the transient is probably in that galaxy. If the galaxy's distance is known, so is the transient's, and therefore its true power.
- **A star exactly at the position:** the transient is probably that star varying.
- **A quasar or active galaxy at the position:** the variability probably comes from material falling onto a supermassive black hole.
- **An earlier report** (in the Transient Name Server, TNS, where discoveries are registered): someone has seen it before, and may already know what it is.

SN 2023ixf shows how much this matters. Its position falls inside M101, a spiral galaxy about 7 million parsecs (some 22 million light years) away, which made it one of the nearest supernovae in years.

## 2. How a crossmatch is made

A broker takes the transient's position, looks inside some **search radius** around it, and reports the catalogue sources it finds there, usually with their **separation** from the transient.

```mermaid
flowchart TD
  P["Transient position<br/>(RA, Dec, and its uncertainty)"] --> R{"Search inside a radius<br/>of each catalogue"}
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
> | ALeRCE (both) | catsHTM catalogues at the candidate's own summary position | nearest source per catalogue inside a 10″ radius (`crossmatch_all`, explicit `radius=10`) |
> | Fink ZTF | per-alert module matches (SIMBAD via the CDS xMatch service, GCVS, VSX, SPICY, 3HSP, 4LAC, TNS, Gaia DR3, Mangrove), plus the ZTF packet's own PS1 and Gaia DR1 neighbours | module-specific; packet neighbours as computed by the ZTF pipeline |
> | Fink LSST | per-source module matches (adds MILLIQUAS and Legacy Survey DR8) | module-specific |
> | Lasair (both) | Sherlock contextual matches over its catalogue library, plus TNS | per-catalogue radii, scaled by galaxy size where catalogued; ranked |
> | ANTARES ZTF | locus catalogue matches (Gaia DR3, Gaia variability, Bailer-Jones, AllWISE, 2MASS PSC and XSC, GSC, RC3, SDSS galaxies and stars, TNS, XMM DR8) plus the ZTF packet neighbours | per-catalogue radii |
> | ANTARES LSST | locus catalogue matches (NED, MILLIQUAS, Gaia DR3, Gaia variability, AllWISE, 2MASS XSC, GSC, SDSS galaxies and stars, TNS) | per-catalogue radii |

## 3. The catalogues, by what they tell you

Catalogues differ in what they measured. Grouped by the question they help answer:

**Is it a star in our Galaxy?** Astrometric catalogues measure positions so precisely that they detect the motion and parallax of stars. *Gaia* (releases DR1, DR2 and DR3) is the reference; *UCAC4* and the *Guide Star Catalog* (GSC) are older and shallower. A significant parallax means a nearby star, never a distant galaxy.

**What does it look like, in visible light?** Optical surveys measured brightness and colour, and often whether a source looks point-like (a star) or extended (a galaxy): *Pan-STARRS DR1*, *SDSS* (releases DR10 and DR12), *APASS*, *SkyMapper*, *DECaLS DR5*, *Legacy Survey DR8 and DR10*, and *DESI*'s targeting view of the Legacy Surveys.

**What does it look like in infrared?** *2MASS* (point sources, PSC, and extended sources, XSC), *WISE* (*All-Sky*, *AllWISE*, *unWISE*) and *UKIDSS DR10*. Dust-obscured galaxies, cool stars and active galactic nuclei stand out in the infrared.

**How far away is it?** *NED* collects redshifts and redshift-independent distances for galaxies; *MILLIQUAS* lists known quasars with redshifts; *Mangrove* lists host-galaxy candidates with distances; *Bailer-Jones* and Gaia's *GSP-Phot* give distances to stars.

**Is it already known?** *VSX* and *GCVS* list variable stars; *SIMBAD* is a general database of astronomical objects with a type for each; *TNS* registers transient discoveries and their spectroscopic classifications.

**Does it shine at other wavelengths?** *FIRST* and *NVSS* (radio), *ROSAT* and *XMM* (X-ray), and *GALEX* (ultraviolet). ALeRCE maps XMM positions and separations; the fluxes are not mapped yet ([chapter 9](#9-limitations)).

> **For astronomers**
> Alertissimo names catalogues as **family plus release** (`gaia_dr3`, `panstarrs_dr1`, `wise_allsky`, `decals_dr5`), with bare names for living databases (`simbad`, `tns`, `ned`, `vsx`). Releases are pinned only with evidence, never from a broker's display label: Pan-STARRS was confirmed as DR1 because DR1 coordinates reproduce the ZTF packet's separations to 0.0000005″ while DR2 misses by 0.137″; ALeRCE's WISE rows were confirmed as All-Sky because they match IRSA's All-Sky source exactly, while AllWISE differs by 0.66″. Lasair's composite Sherlock views keep their composite names (`sdss_2mass_ps1`, `sdss_milliquas_gaia_desi_ps1`). Details: [provider field coverage](../provider_field_coverage.md).

## 4. Who delivers what: the eight pairs

The matrix below lists every catalogue producer that at least one pair can deliver, and what kind of information each pair maps for it. It is generated from the provider mappings, so it describes what Alertissimo *can* receive, not what a particular object returned.

<!-- generated:crossmatch-matrix -->
| Catalogue producer | ALeRCE ZTF | ALeRCE LSST | Fink ZTF | Fink LSST | Lasair ZTF | Lasair LSST | ANTARES ZTF | ANTARES LSST |
|---|---|---|---|---|---|---|---|---|
| `2mass_ps1` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `3hsp` |  |  | I | L |  |  |  |  |
| `4lac` |  |  | I | L |  |  |  |  |
| `allwise` |  |  |  |  |  |  | IPML | IPML |
| `apass` | IPM | IPM |  |  |  |  |  |  |
| `bailer_jones_edr3` |  |  |  |  |  |  | IPZ |  |
| `cosmos` | PM | PM |  |  |  |  |  |  |
| `crts_periodic_variables` | P | P |  |  |  |  |  |  |
| `decals_dr5` | PM | PM |  |  |  |  |  |  |
| `desi` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `first` | P | P |  |  |  |  |  |  |
| `gaia_dr1` | PAM | PAM | M |  |  |  | M |  |
| `gaia_dr2` | PAM | PAM |  |  | IPMZLH | IPMZLH |  |  |
| `gaia_dr3` |  |  | IAL | IAL | IPMZLH | IPMZLH | IPAMZL | IPAMZL |
| `gaia_dr3_variability` |  |  | L |  |  |  | IPL | IPL |
| `galex_dr6plus7` | PM | PM |  |  |  |  |  |  |
| `gcvs` |  |  | L | L |  |  |  |  |
| `gsc` |  |  |  |  |  |  | IPAML | IPAML |
| `gsc_v2_3` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `hsc_v2` | IP | IP |  |  |  |  |  |  |
| `iphas_dr2` | PM | PM |  |  |  |  |  |  |
| `legacy_survey_dr10` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `legacy_survey_dr8` |  |  |  | ZL |  |  |  |  |
| `mangrove` |  |  | IZ | IZ |  |  |  |  |
| `milliquas` |  |  |  | L |  |  |  | IPMZL |
| `milliquas_v5_2` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `milliquas_v8` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `ned` | PZ | PZ |  |  | IPMZLH | IPMZLH |  | IPAMZL |
| `ned_d` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `ned_sdss_milliquas_gaia` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `ned_sdss_milliquas_gsc_gaia` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `ned_sdss_ps1` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `nvss` | P | P |  |  |  |  |  |  |
| `panstarrs_dr1` |  |  | IML |  | IPMZLH | IPMZLH | IML |  |
| `ptf_photometric_catalogue` | PM | PM |  |  |  |  |  |  |
| `rc3` |  |  |  |  |  |  | IP |  |
| `rosat_fsc` | P | P |  |  |  |  |  |  |
| `sdss` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `sdss_2mass_ps1` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `sdss_dr10` | PML | PML |  |  |  |  |  |  |
| `sdss_dr12` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `sdss_dr14_spectroscopic` | PM | PM |  |  |  |  |  |  |
| `sdss_gals` |  |  |  |  |  |  | IPM | IPM |
| `sdss_milliquas_gaia_desi_ps1` |  |  |  |  | IPMZLH | IPMZLH |  |  |
| `sdss_stars` |  |  |  |  |  |  | IPM | IPM |
| `simbad` |  |  | L | L |  |  |  |  |
| `skymapper` | P | P |  |  |  |  |  |  |
| `spicy` |  |  | IL | L |  |  |  |  |
| `spitzer_irac_gc` | PM | PM |  |  |  |  |  |  |
| `spitzer_sage` | PM | PM |  |  |  |  |  |  |
| `tns` |  |  | L | IZL | IPMZ | IP | IPM | IPM |
| `twomass_psc` | PAM | PAM |  |  | IPMZLH | IPMZLH | IPAML |  |
| `twomass_xsc` | PM | PM |  |  | IPMZLH | IPMZLH | IPM | IPM |
| `ucac4` | IP | IP |  |  |  |  |  |  |
| `ukidss_dr10` | PL | PL |  |  |  |  |  |  |
| `unwise` | PM | PM |  |  |  |  |  |  |
| `vista_viking` | PM | PM |  |  |  |  |  |  |
| `vst_atlas_dr3` | PM | PM |  |  |  |  |  |  |
| `vst_kids_dr3` | PM | PM |  |  |  |  |  |  |
| `vsx` | P | P | L | L |  |  |  |  |
| `wise_allsky` | PM | PM |  |  |  |  |  |  |
| `xmm_dr7` | P | P |  |  |  |  |  |  |
| `xmm_dr8` |  |  |  |  |  |  | IP |  |

Letters: **I** identity; **P** position; **A** astrometry and physical parameters; **M** photometry; **Z** redshift or distance; **L** the catalogue's own label or classifier output; **H** a broker hypothesis about the transient; **·** matched, with only separation or bookkeeping mapped.
<!-- /generated:crossmatch-matrix -->

Three patterns stand out:

- **ALeRCE has the widest catalogue list** (30 producers, identical on both surveys), but reports only the nearest source per catalogue and few fields for some of them.
- **Lasair reports the richest record per match:** identity, position, photometry, distance, the catalogue's own label and Sherlock's hypothesis about the transient. Sherlock's fields are shared across its catalogues, so its letters show what it can carry for whichever catalogue it matches.
- **Fink and ANTARES on ZTF repeat the ZTF packet's own neighbours** (Pan-STARRS and Gaia DR1), while each adds its own catalogues: Fink mostly as labels, ANTARES with deep Gaia astrometry, AllWISE and 2MASS.

> **For astronomers**
> Regenerate with `python scripts/diversity_tables.py`; the documentation test fails if the matrix drifts from the mappings. A cell lists depth letters for any mapped semantic path under that producer and pair. Lasair's `{producer}` template is expanded to every producer in its table-name map. Producers without a map entry fall back to `unknown` (not listed; see [chapter 9](#9-limitations)).

### 4.1 SN 2023ixf on four brokers

This is what each ZTF pair returned for SN 2023ixf in the 17 December 2026 capture, asked with the same kind of program:

```dsl
objects ZTF23aaklqou from ztf via alerce
with crossmatch via alerce
```

| Pair | Records | What they say |
|---|---|---|
| ALeRCE ZTF | 6 catalogue matches | a Hubble Source Catalog source 0.10″ away; Gaia DR1 and DR2 sources and an XMM source about 5.0–5.3″ away; unWISE and FIRST (radio) sources about 7.8″ away |
| Fink ZTF | 5 producers, repeated for each of 71 alerts | SIMBAD: "Supernova"; TNS: "SN II"; a Pan-STARRS DR1 neighbour at about 4″; a Gaia DR1 neighbour at about 5.3″; a Mangrove host candidate with distances |
| Lasair ZTF | 10 ranked Sherlock matches, plus TNS | rank 1: M101 itself, from NED's distance catalogue, 264″ from its core; ranks 2–10: Pan-STARRS sources in M101's disc; TNS: 2023ixf at 0.011″ |
| ANTARES ZTF | 4 producers | M101 as RC3's PGC 50063, 263″ away; TNS: 2023ixf at 0.06″; and, for each of 26 alerts, the same Pan-STARRS DR1 and Gaia DR1 neighbours as Fink, from the ZTF packet |

Each broker contributes something different. ALeRCE reports what lies inside a 10″ radius. Lasair and ANTARES both recognise the host galaxy, from different catalogues, and Lasair alone puts the supernova 8.7 kiloparsecs from its centre. Fink alone brings SIMBAD's and Mangrove's view. The brokers that read the ZTF packet agree on its neighbours to the last digit.

> **For astronomers**
> Values quoted from the evidence file (`set_ztf` programs, object `ZTF23aaklqou`):
>
> - **ALeRCE catsHTM:** `hsc_v2` ID 11065530 at 0.100″; `xmm_dr7` at 5.001″; `gaia_dr1` G = 20.444 ± 0.024 at 5.278″, astrometric excess noise 13.9 mas (significance 82); `gaia_dr2` G = 20.696 at 5.299″, epoch 2015.5; `unwise` W1 = 16.677 ± 0.005 (AB) at 7.778″; `first` at 7.746″. Search radius 10″ on every record.
> - **Fink packet and modules (71 alert rows):** `panstarrs_dr1` ID 173172109125834198 at 3.83–4.26″, i = 21.512, z = 20.995, star/galaxy score 0.643, 38–39 PS1 sources inside 30″; `gaia_dr1` G = 20.444 at 5.18–5.58″; `simbad` "SN" or "Supernova" (64 rows); `tns` "SN II" (taxon 2224) on 19 rows; `mangrove` host SDSSJ140339.83+541856.8 with D_L = 11.128 Mpc and D_A = 11.089 Mpc.
> - **Lasair Sherlock:** rank 1 MESSIER101 from table `NED D` (`ned_d`), 264.2″, projected 8.67 kpc, direct distance 6.77 Mpc (modulus 29.15, scale 0.0328 kpc/″), search radius 2073.6″, association SN; ranks 2–10 PS1 sources at 4.3–43.9″, associations SN or BS; TNS 2023ixf at 0.011″, z = 0.0008, discovery magnitude 14.9 (Clear).
> - **ANTARES:** `rc3` PGC50063 at 263.4″; `tns` 2023ixf at 0.057″; packet `panstarrs_dr1` ID 173172109125834198 at 3.83–4.35″, score 0.643, and `gaia_dr1` G = 20.444 at 5.13–5.58″ (26 alert rows).
>
> Separations vary between rows because packet neighbours are computed from each alert's position, while ALeRCE uses the object's summary position. On the other 52 Fink rows the TNS module reports "nan"; today that text is kept as the class ([chapter 9](#9-limitations)).

### 4.2 The ZTF set

Across the ZTF set, the brokers' views differ just as much. ALeRCE's nearest sources inside a 10″ radius and Lasair's top-ranked Sherlock match:

| Object | ALeRCE (nearest per catalogue) | Lasair (Sherlock rank 1, and TNS) |
|---|---|---|
| SN 2023ixf | 6 catalogues: HSC 0.10″, Gaia DR1 and DR2 5.3″, XMM 5.0″, FIRST and unWISE 7.8″ | M101, 264″, 8.7 kpc; TNS 2023ixf |
| SN 2026gzf | 9 catalogues: Gaia DR2 0.09″, NED 0.17″ (z = 0.0345), SDSS DR10 "star" 0.20″, PTF 2.5″, GALEX, WISE and others | a NED galaxy 0.19″ away, "NT"; TNS 2018mtl at 0.39″ |
| AT 2026pab | 9 catalogues from 5.0″: 2MASS point and extended sources, NED (z = 0.0265), SkyMapper, unWISE, WISE, APASS, and Gaia DR1 and DR2 (a star 7.0″ away) | the 2MASS/Pan-STARRS galaxy 5.2″ away, "SN"; TNS 2026pab |
| 3C 273 | 17 catalogues inside 1.3″, including XMM 0.14″, FIRST radio 0.71″, VISTA VIKING 0.84″, VSX 0.94″ and NED (z = 0.158), plus NVSS radio 6.3″ | 3C 273 itself, "AGN"; TNS 2019cgu at 0.5″ |
| AT 2026ekf | 5 catalogues: SDSS DR10 galaxy 0.39″, DECaLS 0.52″, UKIDSS, unWISE, WISE | an SDSS galaxy 0.23″ away, "SN"; TNS 2026ekf |

Fink adds SIMBAD, TNS, Mangrove and the ZTF packet's Pan-STARRS and Gaia DR1 neighbours for the four objects it knows; it has no record of 3C 273. ANTARES repeats the packet neighbours and adds its own catalogue matches: a TNS report for every object, RC3's entry for M101 at SN 2023ixf, an SDSS star 0.14″ from SN 2026gzf, an SDSS galaxy 0.33″ from AT 2026ekf, the 2MASS extended source 5.2″ from AT 2026pab, and, for 3C 273, the X-ray source 3XMM J122906.7+020308 and a 2MASS extended source 1.4″ away.

Two rows deserve a closer look. Lasair's TNS match for SN 2026gzf is 2018mtl, an earlier TNS report 0.39″ away, at the same galaxy nucleus; ANTARES reports both 2018mtl (0.42″) and 2026gzf (0.73″). For 3C 273 Lasair's is 2019cgu, a report 0.5″ from the quasar, and ANTARES's the same at 0.67″. A TNS crossmatch finds whatever was registered at the position, which need not be the event you are looking at.

> **For astronomers**
> Lasair's Sherlock matches in this table all carry a named producer, including composite catalogue views such as `ned_sdss_ps1` (`NED/SDSS/PS1`) and `ned_sdss_milliquas_gaia`; the native name stays in `provenance.producer.name`. Fink's packet Gaia DR1 neighbour is 57.7″ from SN 2026gzf and 21″ from AT 2026ekf; the ZTF packet records the nearest Gaia DR1 source whatever its distance. Evidence: [`2026-12-17-crossmatch.json`](evidence/2026-12-17-crossmatch.json).

### 4.3 The Rubin set

AT 2026qhm is much fainter and much farther away, and the Rubin pairs differ even more. From the 17 December 2026 capture:

| Pair | What came back for AT 2026qhm |
|---|---|
| ALeRCE LSST | two nearest sources: a GALEX ultraviolet source (NUV 21.7 ± 0.5) 7.3″ away and an unWISE infrared source (W1 21.4) 4.4″ away |
| Fink LSST | its TNS designation, AT 2026qhm, and a Legacy Survey DR8 photometric redshift of 0.51 ± 0.09 for the source at the position; the other catalogue modules ran but found nothing |
| Lasair LSST | a DESI Legacy Survey galaxy 0.75″ away (rank 1, Sherlock: a supernova in this galaxy), and a faint star 1.38″ away (rank 2, Sherlock: a variable star) |
| ANTARES LSST | no catalogue matches |

Only Lasair names a plausible host. Sherlock gives a *different hypothesis for each match*: if the galaxy is the host, the transient is a supernova; if the star is the source, it is a variable star. The ranking says the galaxy is more likely. This is why Alertissimo keeps the hypothesis on each match instead of one verdict per object (see [chapter 5](#5-what-the-source-is-and-what-the-transient-would-be)).

For the other Rubin objects, ALeRCE's nearest sources match its ZTF results for the same galaxies: SN 2026gzf has the same nine catalogues, with NED at 0.17″, and AT 2026pab the same nine, starting at 4.9″. AT 2026ekf has an SDSS DR10 galaxy 0.31″ away. Fink delivers Gaia DR3 variability flags, Legacy Survey DR8 photometric redshifts, Mangrove and TNS records for each source, and its TNS records give "SN Ia" for AT 2026ekf and "SN Ic-BL" for SN 2026gzf. Lasair's Rubin crossmatches agree with its ZTF ones for the same galaxies: SN 2026gzf lies 0.17″ from the nucleus of SDSS J095942.88+002506.2 (Sherlock: "NT", a nuclear transient, as on ZTF), AT 2026ekf 0.30″ from an SDSS galaxy and AT 2026pab 5.1″ from the 2MASS and Pan-STARRS galaxy (both "SN"). ANTARES gives each Rubin object exactly the catalogue matches, to the last digit, that it gives the object's ZTF counterpart: SN 2026gzf the SDSS star and both TNS reports, AT 2026ekf the SDSS galaxy, AT 2026pab the 2MASS extended source.

> **For astronomers**
> Lasair rank 1: `desi` ID `10000,83170,4789`, separation 0.749″ (N −0.43″, E +0.61″), search radius 20″, Tractor profile EXP, g = 22.91, r = 22.12, i = 21.87, z = 21.76; association SN, method `association`. Rank 2: `desi` ID `10000,83170,4758`, catalogued as a star, 1.376″, search radius 1.5″, r = 25.58; association VS. Lasair's three other rank-1 Rubin matches come from catalogue views Alertissimo doesn't name yet on Rubin (`SDSS/DESI/PS1`, `NED/GAIA`, `PS1/2MASS`) and appear under `crossmatch@unknown:lasair` ([chapter 9](#9-limitations)). The Fink LSST capture recorded empty and failed module results on these 16 sources. The current mappings retain 16 Gaia records with variability flag `"0"`, 12 Legacy Survey DR8 photometric-redshift records and 9 TNS name records. See [chapter 9](#9-limitations).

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

The two can point in opposite directions. In SN 2023ixf's portfolio, one Pan-STARRS source 33″ away is catalogued as a "galaxy" (it is a bright knot of M101's disc), yet Lasair's object summary gives Sherlock's relation to it as "BS", a bright star, probably because its catalogued brightness (r = 12.3) looks like one; Lasair's ranked list gives the same source as "SN" instead. Kept apart, each statement remains true about what it describes, and the disagreement stays visible.

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via lasair
where count(crossmatch where transient.classification.best.taxon = "supernova") >= 1
```

This keeps SN 2023ixf, AT 2026pab and AT 2026ekf, where some Sherlock match says "a supernova in this galaxy". The taxon comes from Lasair's reviewed Sherlock vocabulary, so `"supernova"` matches Sherlock's `SN`. SN 2026gzf and 3C 273 are unknown: Sherlock's "NT" and "AGN" don't settle whether the transient is a supernova, and a count can't show that no match says so. The catalogue's own label answers a different question:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via lasair
where count(crossmatch where classification.assessment.catalogue.class = "agn") >= 1
```

This keeps 3C 273, which NED and MILLIQUAS list as an AGN.

> **For astronomers**
> Sherlock's `association_type` maps to `crossmatch@<catalogue>:lasair.transient.classification.best.class`; `classificationReliability` maps to `best.method` as the native labels `synonym`, `association` or `annotation` (not a score); `best.taxon` is derived from Lasair's reviewed Sherlock rows (`SN` → 2220, 2242, 2246; `BS` → 1000, 2233, 2320). The catalogue's own type maps to `classification.assessment.catalogue.class`, whose `best` stays empty because no selection rule exists for catalogue labels. Edges such as `--host_of-->` are planned as mirrors of these record fields; the record fields stay the source.

## 6. What Alertissimo adds

### One shape for every catalogue

Whichever broker delivers it, a catalogue source's facts land at the same paths: `identity.object_id`, `position.ra`, `photometry.<band>.mag` and `.error`, `redshift`, `distance.estimate.<method>`, `separation.total`, `rank`, `search_radius`. A program written for one broker's crossmatches reads another's.

### Native band names

Each catalogue keeps its own bands: Gaia's `G`, `BP`, `RP`; WISE's `W1` to `W4`; 2MASS's `J`, `H`, `K`. Alertissimo knows which bands each catalogue has, so "every band" means that catalogue's bands:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
where for every {filter}: (crossmatch@unwise:alerce.photometry.{filter}.psf.mag < 18)
```

This keeps 3C 273 (W1 11.1, W2 10.8) and AT 2026pab, whose unWISE source is the host galaxy 5.2″ away (W1 13.4, W2 14.0). It drops SN 2026gzf and AT 2026ekf, whose unWISE sources are fainter than 19. SN 2023ixf is **unknown**: the capture mapped W1 (16.7) but not W2. Without a catalogue, "every band" has no meaning, and the program is rejected:

<!-- dsl-check: expect-error "qualify catalogue crossmatches by producer" -->
```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
where for every {filter}: (crossmatch.photometry.{filter}.mag < 18)
```

### Separate records for the same source

If three brokers report the same source, the portfolio holds three records. For SN 2023ixf, the same Gaia DR1 source (G = 20.444) arrives from ALeRCE's catalogue service and from Fink's and ANTARES's copies of the ZTF packet; the same Pan-STARRS source arrives from Fink, ANTARES and Lasair. Their separations differ slightly, because each broker measured from a different position.

### Names backed by evidence

`panstarrs_dr1` means DR1 because the evidence says so (see [chapter 3](#3-the-catalogues-by-what-they-tell-you)); a broker calling a table "PS1" or "PanSTARRS DR1" doesn't change what it is.

### Missing matches

A catalogue that returned nothing is not evidence that nothing is there: brokers search different catalogues, radii and depths. Conditions on a missing match are unknown, and unknown never counts as false.

> **For astronomers**
> Band domains are declared per producer in the ontology (`producer_domains`), so `for every {filter}` ranges over the referenced record's producer's bands; a producer with an empty domain (`vsx`, `ucac4`, radio and X-ray catalogues) fails validation with "declares no photometric bands". Packet-based crossmatches produce one record per alert; use `for any`, `count(…)` or a producer-qualified path to reason over them. Units are fixed by the ontology: degrees for positions and positional errors (Gaia's mas are scaled), arcseconds for separations and radii, Mpc or pc for distances as declared per estimate.

## 7. Using several brokers

The documentation sets show what each broker adds.

### Coverage

For SN 2023ixf, only Lasair identified M101 as the host, with a redshift-independent distance. Only ALeRCE reported the Hubble source almost exactly at the supernova's position, and the radio source nearby. Only Fink reported SIMBAD's and Mangrove's view. For AT 2026qhm, only Lasair found a host galaxy at all. For 3C 273, ALeRCE's catalogue service lists it in X-ray, radio and variable-star catalogues, while Lasair names it and Fink has no record of it.

### Agreement

When independent routes report the same source with the same values, you can trust it more:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce, fink
where crossmatch@gaia_dr1:alerce.photometry.G.mag < 21 and crossmatch@gaia_dr1:fink.photometry.G.mag < 21
```

This asks both routes about Gaia DR1 and keeps an object only if both report a source brighter than magnitude 21. It keeps SN 2023ixf (G = 20.444 from both) and AT 2026pab (G = 16.874 from both, a star 7″ away). The other three are unknown: ALeRCE has no Gaia DR1 match inside 10″ for SN 2026gzf and AT 2026ekf, and Fink has no record of 3C 273.

### Disagreement

Lasair's Sherlock places SN 2023ixf in M101 at 6.77 Mpc, from NED's redshift-independent distances. Fink's Mangrove host candidate is a smaller catalogue entry 18.5″ away, with a distance of 11.1 Mpc derived from its redshift. At such small distances, a galaxy's own motion distorts redshift-based distances badly, which is why a redshift-independent distance is preferred for M101. You only notice this if you see both.

### Recovering what one broker misses

In December 2026, live checks found Fink's Rubin cone searches missing objects in some fields without any error, even though Fink knew those objects by name. Asking several brokers at once found them through the others, and Fink's own data then arrived through name lookups, which aren't affected (see [Discovery support](../discovery_integration.md)).

> **For astronomers**
> The redshift implied by Mangrove's two distances, through D_L = (1 + z)² D_A, is z ≈ 0.0018 (D_L/D_A = 1.00357); TNS gives z = 0.0008 for SN 2023ixf, consistent with M101's systemic velocity. At these distances peculiar velocities of a few hundred km/s are comparable to the Hubble flow, so redshift distances are unreliable; NED-D collects Cepheid and other redshift-independent distances. The Mangrove entry's designation (RA 210.91596°, Dec +54.31578°) places it 18.5″ from the supernova, likely an HII region or knot catalogued as a separate object. The Fink/LSST evidence is recorded in [provider field coverage](../provider_field_coverage.md) (production cone comparisons, 3 December 2026).

## 8. Worked examples

Each program below is checked against Alertissimo when the documentation is built. Results are from the 17 December 2026 capture.

### Finding the object

A cone search around a position, through one broker:

```dsl
objects from ztf via alerce
inside (210.910674, 54.311650, 10arcsec)
```

For SN 2023ixf's position, ALeRCE returned two objects: `ZTF23aaklqou` (0.07″) and an older `ZTF18aaksqum` (8.2″).

### A galaxy at the position

A galaxy less than 2″ away in SDSS DR10, through ALeRCE:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
where count(crossmatch@sdss_dr10:alerce where separation.total < 2 and classification.assessment.catalogue.class = "galaxy") >= 1
```

This keeps AT 2026ekf (0.39″). SDSS DR10 calls the sources at SN 2026gzf and 3C 273 stars, because both are point-like in SDSS images: the bright nucleus of SN 2026gzf's host and the quasar. Those two are unknown, as are the objects with no SDSS match, because a count can't show that no record qualifies.

### A host closer than 20 kiloparsecs

Keep objects where some match is a plausible host closer than 20 kiloparsecs, according to Lasair:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via lasair
where count(crossmatch where transient.classification.best.taxon = "supernova" and separation.projected < 20) >= 1
```

This keeps SN 2023ixf (M101, 8.67 kpc), AT 2026pab and AT 2026ekf. SN 2026gzf is unknown: Sherlock's label for its host match, 0.13 kpc away, is "NT".

### A star in our Galaxy

A significant Gaia parallax means a star in our Galaxy:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
where crossmatch@gaia_dr2:alerce.astrometric_solution.parallax > 1 and crossmatch@gaia_dr2:alerce.astrometric_solution.parallax.error < 0.2
```

No object passes. 3C 273's Gaia DR2 parallax is 0.011 ± 0.041 mas, as expected for a quasar, and the star 7″ from AT 2026pab has 0.49 ± 0.10 mas, a star about 2 kpc away that happens to lie near the supernova's host. The other three are unknown: their Gaia DR2 sources have no parallax, or there is no Gaia DR2 match. Gaia's astrometric excess noise tells extended sources from clean points:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
where crossmatch@gaia_dr2:alerce.astrometric_solution.excess_noise.significance > 2
```

This keeps SN 2023ixf (significance 81, a knot in M101) and SN 2026gzf (20, its host's nucleus). It drops 3C 273 (0) and the star near AT 2026pab (1.2), which are clean point sources.

### Known variable stars and X-ray sources

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
where exists crossmatch@vsx:alerce.position.ra
```

This keeps 3C 273, listed in VSX 0.94″ away, and drops the others. `exists` asks whether ALeRCE returned a VSX match inside its 10″ radius, so a dropped object only means that this broker found no VSX star in this search. The same form with `xmm_dr7` keeps 3C 273 (0.14″) and SN 2023ixf, whose XMM source is 5.0″ away.

### The TNS type

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via fink
where crossmatch@tns:fink.classification.assessment.catalogue.taxon = "supernova"
```

This keeps SN 2023ixf ("SN II"), SN 2026gzf ("SN Ic-BL") and AT 2026ekf ("SN Ia"), each under "supernova" in the taxonomy. AT 2026pab is unknown because Fink has no TNS record for it, and 3C 273 because Fink has no record of it.

### Distance to the host

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via fink
where crossmatch@mangrove:fink.distance.estimate.cosmological.luminosity < 50
```

This keeps SN 2023ixf (11.1 Mpc) and drops SN 2026gzf (153 Mpc) and AT 2026pab (118 Mpc). Compare SN 2023ixf's value with Lasair's redshift-independent 6.77 Mpc in [chapter 7](#7-using-several-brokers).

### Several brokers in one clause

One `with` clause can request the same product from several of the candidates' brokers. Each broker's records keep their own channel and evidence:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce, fink, lasair, antares
with crossmatch via alerce, fink, lasair, antares
```

Inside a `count` condition, paths are relative to each counted record:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via lasair
with crossmatch from sdss_dr12 via lasair
filter count(crossmatch@sdss_dr12:lasair where separation.total < 2 and classification.assessment.catalogue.class = "galaxy") >= 1
```

This keeps AT 2026ekf, whose SDSS DR12 match 0.23″ away is a galaxy; `from sdss_dr12` asks Lasair only for that catalogue's matches.

## 9. Limitations

These are the gaps that affect crossmatches today.

### Catalogue fields not mapped yet

Each is recorded in the pair's ledger with a reason.

- **Radio, X-ray and isophotal shapes.** FIRST and NVSS fluxes, ROSAT count rates, XMM fluxes, hardness ratios and extent, and 2MASS XSC shapes wait for a shared representation for these measurements.
- **Two catsHTM catalogues** advertised by ALeRCE's service, AKARI and SWIRE, haven't returned a row in any probe or capture, so their fields are not mapped. The other ten that were waiting (CRTS, COSMOS, IPHAS, Spitzer IRAC and SAGE, PTF, SDSS spectroscopy, VISTA VIKING, VST ATLAS and KiDS) were mapped from verified probes; PTF and VISTA VIKING appear in the 17 December capture.
- **Specialist detail** (non-standard apertures, scan geometry, correlation coefficients and the like) is kept raw and mapped on request.

### Catalogue names not recognised yet

On ZTF, every catalogue view Lasair's Sherlock names now maps to a producer, including composite views such as `NED/SDSS/PS1`. On Rubin, three views don't yet: `SDSS/DESI/PS1`, `NED/GAIA` and `PS1/2MASS` (the reverse of ZTF's `2MASS/PS1`). Their matches appear under `crossmatch@unknown:lasair`, with the native name in `provenance.producer.name`, so a program that names the catalogue doesn't see them. In the 17 December capture they are the rank-1 matches for SN 2026gzf, AT 2026ekf and AT 2026pab. ANTARES's RC3, TNS, SDSS, 2MASS XSC and XMM matches are mapped; its GALEX matches are not yet.

### Placeholder text kept as a value

Fink's TNS module reports "nan" for alerts without a TNS classification, and on Rubin its Mangrove module does the same for missing HyperLEDA and 2MASS identifiers. Today that text is kept as the value; it should be unknown, as SIMBAD's failed lookups ("Fail" and "Fail 400") already are. Fink's Legacy Survey DR8 redshift, which is photometric, is recorded as `redshift` rather than `redshift.photometric`.

### Other gaps

- **Fink ZTF cone results use the representative alert position** for `summary@alertissimo:fink.separation.total`. Cross-survey matching requires an object-level position, so Fink/ZTF remains deferred as a counterpart source.

> **For astronomers**
> Each ledger entry carries one of four reasons: pipeline bookkeeping, redundancy with a mapped field, meaning genuinely unestablished, or specialist detail. The ledgers are `alertissimo/data_layer/providers/<broker>/<survey>/unmapped_fields.yaml`.
>
> Normalization details from these captures:
>
> - Lasair: Sherlock's `NED D` and `NED_D` aliases resolve to `ned_d`, the redshift-independent distance catalogue, and `PS1` resolves to `panstarrs_dr1`. The native table spelling remains in `provenance.producer.name`. M101's unclassified filter `unk` is carried as `photometry.unbanded.band_label`, with its 8.31 mag value at `photometry.unbanded.mag`. TNS discovery dates are normalised only when Lasair's display date agrees with its same-row MJD within one second (SN 2023ixf: `2023-05-19T17:27:15+00:00`). On Rubin, Alertissimo sends one Sherlock request per object, because Lasair's Rubin endpoint accepts a single integer `objectId` ([request serializer](https://github.com/lsst-uk/lasair-lsst/blob/b4c59a59bfe736a7b1294899f2dad983c46da894/webserver/lasairapi/serializers.py#L207)).
> - Fink/Rubin: a catalogue contributes a crossmatch record only when at least one mapped field has a value; SIMBAD's `Fail` and `nan` leave the catalogue class unknown, and raw values remain in the receipt.
> - ALeRCE catsHTM: the search is centred on the retrieving broker's own summary position, and when that is missing, on a single position the other summaries agree on; if they disagree, the call is skipped with `candidate_position_ambiguous` and the associations stay unknown. Every catsHTM catalogue with mapped positions and service separations must agree with the query centre to 0.01″; rows without verified geometry stay in the raw receipt. After ALeRCE repaired XMM coordinates and separations, 30″ probes at (255.654048°, 51.868080°) and NGC 4526 returned matches at 16.02″ and 1.87″ ([fresh capture](../../tests/fixtures/alerce/catshtm/xmm_repaired.json)). ALeRCE returns no XMM source ID. Unit-dependent values require a reviewed native unit label on the same row; WISE declination errors accept `arcsec` and the older `arcse`. HSC, UCAC4 and APASS integral numeric IDs are exposed as strings such as `"11065530"`.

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
