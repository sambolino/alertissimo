# Glossary

Terms used across the diversity documents. Each entry starts with a plain explanation; where it helps, a second sentence gives the precise meaning in Alertissimo.

## Sky and surveys

**Alert**
: A message a survey sends when something at a position in the sky changed between a new image and an older reference image. One object usually produces many alerts over time.

**Survey**
: A telescope programme that images large areas of sky repeatedly. Alertissimo handles two: ZTF (northern sky, since 2018) and Rubin's LSST (southern sky). Their names appear as `ztf` and `lsst` in programs.

**Transient**
: Something that appears, brightens or fades on a human timescale: a supernova, a flaring star, a nova, a tidal disruption event. Loosely, anything that triggers alerts.

**Position** (right ascension and declination)
: Where an object is on the sky, given as two angles like longitude and latitude. Right ascension (RA) and declination (Dec) are in degrees in Alertissimo.

**Arcsecond** (″)
: A small angle: 1/3600 of a degree. The full Moon is about 1,800″ across; ZTF's images resolve about 2″; most crossmatches use radii of a few arcseconds.

**Epoch**
: The moment a position or measurement refers to. Stars move slightly across the sky, so a catalogue position is only exact at its epoch.

## Brokers and Alertissimo

**Broker**
: A service that receives a survey's alerts, enriches them (catalogue matches, classifications, light curves) and makes them searchable. Alertissimo uses ALeRCE, Fink, Lasair and ANTARES.

**Pair**
: One broker on one survey, such as Fink on ZTF (`fink/ztf`). Alertissimo treats the eight pairs separately, because a broker can offer different things on each survey.

**Candidate**
: An object a program found and is still considering. Each candidate gets a portfolio.

**Portfolio**
: Everything Alertissimo gathered about one candidate: a collection of records from every broker asked. Records from different brokers are kept side by side, never merged.

**Record**
: One typed set of facts, such as one catalogue match or one classifier's output. Written `kind@producer:channel`, for example `crossmatch@gaia_dr3:antares`.

**Producer**
: Who made the facts in a record: a catalogue (`gaia_dr3`), a classifier (`snn`) or a survey (`ztf`).

**Channel**
: Who delivered the record to Alertissimo: one of the brokers (`antares`), or `alertissimo` for values it derives itself.

**Path**
: The address of one fact inside a record, written with dots, for example `photometry.G.mag` (the magnitude in Gaia's G band).

**Ledger**
: The list of fields a broker delivers that Alertissimo deliberately doesn't map yet, each with a reason: pipeline bookkeeping, redundancy, meaning not established, or specialist detail kept raw.

**Receipt**
: The stored evidence of a broker request: what was asked, when, and what came back. Completed runs can be replayed from receipts without asking the broker again.

**Unknown**
: Alertissimo's answer when the data doesn't settle a question. Unknown is never treated as false: a missing value never counts against a candidate.

## Catalogues and crossmatching

**Catalogue**
: A survey's inventory of sources it detected, with their positions and measurements, frozen into a numbered release such as Gaia DR3 (Data Release 3).

**Crossmatch**
: Finding the catalogue sources near a transient's position. In Alertissimo, each match is a `crossmatch` record describing the catalogue source.

**Separation**
: The angular distance between the transient and a matched source, in arcseconds. Some brokers also give the projected physical distance in kiloparsecs, using the host's distance.

**Search radius**
: How far from the transient a broker looked for matches. A 2″ match means more within a 2″ search than within a 35″ one.

**Host galaxy**
: The galaxy a transient happened in. Supernovae and other explosions have hosts; flaring stars in our own Galaxy don't.

**Redshift** (z)
: How much an object's light is stretched by the expansion of the Universe; larger means farther. A *photometric* redshift is estimated from colours rather than measured from a spectrum, and is less precise.

**Parsec** (pc), **megaparsec** (Mpc)
: Astronomical distance units. One parsec is about 3.26 light years; M101, SN 2023ixf's host, is about 7 Mpc away.

## Light and measurement

**Magnitude**
: A logarithmic brightness scale on which *smaller numbers are brighter*: each step of 5 magnitudes is a factor of 100 in brightness. The faintest stars visible to the eye are about magnitude 6; ZTF detects objects to about 20.5, Rubin to about 24.

**Band** (filter)
: A range of colours a measurement was taken in. Surveys and catalogues name their bands differently (ZTF's `g`, `r`, `i`; Gaia's `G`, `BP`, `RP`; WISE's `W1` to `W4`), and Alertissimo keeps each catalogue's own names.

**Flux**
: Brightness on a linear scale. Rubin reports fluxes in nanojanskys (nJy); a source of magnitude 23.9 on the AB scale has a flux of about 1,000 nJy.

**Photometry**
: Measuring brightness. A catalogue's photometry is its magnitudes or fluxes in each of its bands.

**Upper limit**
: The faintest brightness a measurement could have detected. "Fainter than 21" means nothing was seen, down to magnitude 21.

**Difference image**
: A new image minus a deep reference image of the same field, so that only what changed remains. Transients are found, and usually measured, on difference images; a measurement on the *science image* (the new image itself) also includes everything that was already there, such as a host galaxy.

**PSF photometry**
: Measuring a source by fitting the shape a point of light makes in that image (its point-spread function). The standard for transients; *aperture photometry* instead adds up the light inside a circle.

**Forced photometry**
: A measurement at a fixed position, made whether or not anything was detected there. Where nothing is there, the result is near zero and can be negative, because noise goes both ways.

**Light curve**
: An object's brightness over time: its detections, and its upper limits or forced measurements.

**Feature**
: A number computed from a light curve to describe its shape, such as its amplitude, rise time or period. Each broker computes its own, with its own software and names.

**Real/bogus score**
: A machine-learned estimate that a detection is a real astrophysical source rather than an artefact of image subtraction. Rubin calls its version *reliability*.

**Completeness**
: Whether a search returned everything it should have. A search cut off at a row limit is incomplete even if its answer looks normal; Alertissimo reports that as a failure, not as a result.

**Parallax**
: The tiny yearly wobble of a nearby star's position as the Earth orbits the Sun, measured in milliarcseconds (mas). A significant parallax means the source is a star in our Galaxy, not a distant galaxy.

## Classification

**Classifier**
: A method, often machine-learned, that assigns an object to classes such as "supernova" or "variable star", usually with a probability or a score.

**Class vector**
: A classifier output that gives a probability for every class on a fixed list, such as ALeRCE's fifteen light-curve classes.

**Contest**
: A classifier output that weighs one class against the others *within a stated group*: SuperNNova's "Type Ia among supernovae". Its probability is conditional on the group. Stored as `contest.<positive>.<reference>`.

**Score**
: A number that measures resemblance to one class, or how unusual an object is, without a list of alternatives. Scores are on each method's own scale and are never compared across methods.

**Conditional classifier**
: A classifier that presupposes a class, such as Superphot+, which assigns a supernova subtype assuming the object is a supernova. It is never a broker's headline.

**Reported classification**
: A class reported by someone else, usually from a spectrum, such as a TNS classification.

**Taxon**
: A class in Alertissimo's shared taxonomy (based on the ELAsTiCC challenge codes), used so different brokers' labels can be compared. Written as codes (`2222` for a type Ia supernova) or aliases (`"snia"`, `"supernova"`).

**Headline**
: A broker's single selected classification of an object, chosen by a reviewed policy. A headline can also be an explicit reason for no answer: `conflict` (the broker's own classifiers disagree), `recognized_no_proposition` (the broker repeated a catalogue's type), or unresolved.

**Voice**
: One broker's headline, or one named classifier, counted in `confirm`, which keeps candidates on which enough voices agree. Classifiers from the same broker are not independent voices.

**Anomaly score**
: A score from a method that looks for objects unlike anything it was trained on. Its scale and direction belong to that method (lower is more anomalous in Fink's), so anomaly scores never vote together.

**Lineage**
: The link from a classification to the alert it was made from, when a broker classifies each alert. Object-level classifications have no such link.

**Hypothesis about the transient**
: What a broker infers the transient is, *given* a particular catalogue match. Lasair's Sherlock, for example, says "a supernova in this galaxy" for one match and "a variable star" for another. Stored in `crossmatch.transient.classification`.

## Time

**MJD** (Modified Julian Date)
: A day count used in astronomy: MJD 60083.73 is 19 May 2023, 17:27 UTC. JD (Julian Date) is MJD + 2,400,000.5.

**UTC and TAI**
: Two time scales. They differ by leap seconds (37 s since 2017). ZTF times are UTC; Rubin's are TAI. Alertissimo keeps each as delivered and converts only to compare.
