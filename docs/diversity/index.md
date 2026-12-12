# Broker diversity: an introduction

Every night, telescopes that survey the sky report thousands of things that changed: a star that brightened, a new point of light in a galaxy, an asteroid that moved. Four public **alert brokers** read those reports, add what they know, and pass them on. They don't add the same things. Alertissimo is built on the idea that this diversity is valuable: seeing what every broker says, side by side and without blending their answers into one, tells you more than any single broker can.

This series explains that diversity concretely. It is written for two readers at once:

- **If you are new to astronomy,** read the plain text of each chapter. It assumes school physics (light, brightness, colour, distance) and defines every other term the first time it appears, with a link to the [glossary](glossary.md).
- **If you are an astronomer,** open the boxes titled *For astronomers*. They give exact field names, units, conventions, releases and sources, and they point to the evidence.

Everyone can use the worked examples. They are real Alertissimo programs, checked against the code every time the documentation is built.

## The documents

| Document | Question it answers | Status |
|---|---|---|
| [Crossmatch diversity](crossmatch.md) | What was already known at this position in the sky, and who tells you? | Available |
| [Classification diversity](classification.md) | What do the brokers think this object is, and how do their opinions combine? | Available |
| [Light, time and completeness](measurement.md) | How do brokers measure light, time and completeness differently? | Available |
| [Glossary](glossary.md) | The vocabulary shared by all three | Available |

## The journey of an alert

A **survey** telescope photographs the same patches of sky again and again. Software subtracts an older reference image from each new one, so that only what changed remains, and sends an **alert** for every significant change. **Brokers** receive the alert stream, compare each alert with catalogues and with earlier alerts, run classifiers, and make the results searchable. Alertissimo asks the brokers on your behalf and keeps their answers separate, so you can compare them.

```mermaid
flowchart LR
  T["Survey telescope<br/>(ZTF, Rubin)"] --> S["Alert stream<br/>(one alert per change)"]
  S --> A1["ALeRCE"]
  S --> A2["Fink"]
  S --> A3["Lasair"]
  S --> A4["ANTARES"]
  A1 --> X["Alertissimo<br/>asks, keeps answers apart"]
  A2 --> X
  A3 --> X
  A4 --> X
  X --> U["You<br/>one program, eight sources"]
```

## Four brokers, two surveys, eight pairs

The two surveys cover different skies with different instruments:

- **ZTF**, the Zwicky Transient Facility, observes the northern sky from Palomar Observatory in California in three colour filters (g, r and i), and has issued public alerts since 2018.
- **Rubin**, the Vera C. Rubin Observatory in Chile, observes the southern sky for its Legacy Survey of Space and Time (**LSST**) in six filters (u, g, r, i, z and y). It sees much fainter objects and produces far more alerts.

Each of the four brokers handles both surveys, but separately: the same broker can offer different things for ZTF and for Rubin. Alertissimo therefore treats each **broker/survey pair** as its own source, eight in all.

| Broker | Home | Character |
|---|---|---|
| ALeRCE | Chile | machine-learned classifiers for every object; a broad catalogue service (catsHTM) |
| Fink | France | many specialised science modules per alert; per-alert catalogue matches |
| Lasair | United Kingdom | Sherlock, a contextual classifier that reasons from nearby catalogue sources |
| ANTARES | United States (NOIRLab) | filters and tags; catalogue matches with per-catalogue radii |

> **For astronomers**
> Pairs are written `broker/survey` (for example `fink/lsst`). Each pair has its own declarations under `alertissimo/data_layer/providers/<broker>/<survey>/`: endpoints, capabilities, mappings, an unmapped-field ledger and a classifier inventory. What a pair can answer is decided by those files, not by the broker's name. [Provider field coverage](../provider_field_coverage.md) records the evidence for every mapping.

## What Alertissimo does with an answer

Alertissimo turns each broker response into **records**: small, typed sets of facts with a fixed vocabulary, so that the same kind of fact is in the same place whichever broker delivered it. Every record says what it is, who produced it and who delivered it:

```mermaid
flowchart LR
  N["crossmatch"] --- Q["@sdss_dr12"] --- C[":lasair"] --- P[".transient.classification.best.taxon"]
  N -.- n1["kind of record:<br/>a catalogue source near the transient"]
  Q -.- q1["producer:<br/>who made the facts (SDSS DR12)"]
  C -.- c1["channel:<br/>who delivered them (Lasair)"]
  P -.- p1["path:<br/>which fact (Sherlock's hypothesis, as a taxon)"]
```

All records about one object form its **portfolio**. Records from different brokers are never merged into one averaged record: if three brokers report the same galaxy, the portfolio holds three records, and their differences stay visible. That is the design choice this whole series illustrates.

A program then runs through a fixed pipeline:

```mermaid
flowchart LR
  D["Discovery<br/>find candidates"] --> E["Evidence<br/>fetch what the question needs"] --> L["Local evaluation<br/>check every condition"] --> C["confirm<br/>count agreeing brokers"] --> R["latest<br/>rank the survivors"]
```

## Running examples

The same objects appear throughout the series, so you can follow one transient through every broker.

| Object | What it is | Why it is useful |
|---|---|---|
| **SN 2023ixf** (`ZTF23aaklqou`) | A supernova, the explosion of a massive star, in the nearby spiral galaxy M101 (the Pinwheel Galaxy), discovered in May 2023 | One of the brightest and closest supernovae in years, well studied, in a famous host galaxy, and covered by all four brokers on ZTF |
| **AT 2026qhm** (`170587117485817955`) | A faint Rubin transient in a distant galaxy | Shows the Rubin side: fainter objects, different catalogues, different broker coverage |

Its ZTF identifier wasn't assumed: each broker was asked for objects within 10 arcseconds of the supernova's reported position. All four returned `ZTF23aaklqou`; ALeRCE and ANTARES also returned an older, unrelated object about 8 arcseconds away. Fink returned the right object but no position for it, because Fink's ZTF objects carry no object-level position (only their individual alerts do).

> **For astronomers**
> The examples come from read-only captures made on 9 December 2026 at commit `4dc8eaa` (DSL version 37), with `scripts/capture_doc_examples.py`. The committed [evidence file](evidence/2026-12-09-crossmatch.json) holds every crossmatch record the documents quote, deduplicated, with the requests that produced them; the [capture summary](evidence/2026-12-09-capture-summary.md) lists every program and its outcome. Raw provider payloads (41 MB) are kept outside the repository and can be regenerated with the script.
>
> SN 2023ixf: TNS position RA 210.910674°, Dec +54.311651°. AT 2026qhm: RA 62.457625°, Dec −48.481490° (TNS position as delivered by Lasair).

### Documentation sets

A filter or a `confirm` selects among candidates, so the documents show them working on **sets** of objects, one per survey, and report what each keeps and drops. A program about one named object is a plain retrieval, and the text says what came back.

| Object | ZTF | Rubin | What it is |
|---|---|---|---|
| **SN 2023ixf** | `ZTF23aaklqou` | | the running example above; too far north for Rubin |
| **SN 2026gzf** | `ZTF26aaonmha` | `314003014107006318` | a broad-lined Type Ic supernova at redshift 0.034, the optical counterpart of the X-ray transient EP 260321a, with ZTF and Rubin light curves and reported pre-explosion activity |
| **AT 2026pab** | `ZTF26abbrrpr` | `170503521580875964` | a supernova candidate first seen by Rubin in the z band and reported from ZTF a week later |
| **AT 2026ekf** | `ZTF26aahjpbx` | `170032917163016282` | a transient discovered by Rubin in February 2026 with a 25-day rise and a blue colour, later followed by ZTF |
| **AT 2026qhm** | | `170587117485817955` | the Rubin running example above; too far south for ZTF |
| **3C 273** | `ZTF20aaywnna` | | the first quasar ever identified; a steady, bright non-transient for contrast |

**The ZTF set** is `ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx`; **the Rubin set** is `170587117485817955, 170032917163016282, 314003014107006318, 170503521580875964`.

The pairs weren't assumed either. Each set was matched against the other survey by position, within 1 arcsecond, and the matches found exactly these three pairs. 3C 273 was found on ZTF by a 5-arcsecond cone through every broker; on Rubin no broker returned an object for it.

> **For astronomers**
> Captured on 12 December 2026 at commit `cf946ad` (DSL version 38) with `scripts/capture_doc_examples.py`; programs and outcomes are in the [capture summary](evidence/2026-12-12-capture-summary.md), and the records the documents quote are in [`2026-12-12-measurement.json`](evidence/2026-12-12-measurement.json). Sources for the objects: SN 2026gzf, arXiv:2606.10011 and arXiv:2606.10009; AT 2026pab, its TNS report; AT 2026ekf, TNS AstroNote 2026-67. 3C 273: RA 187.27791596°, Dec +2.05238857°.

## How to read the boxes

> **Note**
> A *Note* adds something useful that isn't essential.

> **Limitation**
> A *Limitation* says what a broker or Alertissimo cannot do yet, and why. Each document ends with a chapter that collects them.

> **For astronomers**
> These boxes hold the precise detail. They are closed by default in the HTML pages; click to open.
