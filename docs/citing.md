# Citing a run

A result from Alertissimo rests on the work of many others: the surveys that took the images, the brokers that processed the alerts, the classifiers and catalogues the brokers applied, and, for gravitational-wave events, the detectors and the codes that made the sky maps. When you publish a result, these deserve credit, and the list differs from run to run. Alertissimo keeps a record of every call a run made, so it can tell you whom that run relied on.

`cite_run` takes a completed run and returns its credits. It reads only the run's own records and the citation registry that ships with Alertissimo, and it makes no network call.

```python
from alertissimo.api import execute_dsl, cite_run

result = execute_dsl(program, continue_from=None)
print(cite_run(result))                    # readable text
bibtex = cite_run(result, format="bibtex")
report = cite_run(result, format="json")
```

In the search page, **Cite this run** below each result shows the same text and offers the BibTeX and JSON forms for download.

## An example

The program below matches two public ZTF objects with the gravitational-wave event GW230529 (it is the example of [section 8 of the language reference](language.md#8-gravitational-wave-events-and-sky-maps)):

```dsl
objects ZTF18aaeuutz, ZTF23aajgzkt from ztf via alerce as optical
event S230529ay from lvk via gcn as merger
match merger, first optical.measurement as a
  where a inside merger.skymap "Bilby.multiorder.fits,0" at 95%
    and a within 2d after merger
```

Its credits begin like this (the list of ALeRCE's classifiers is shortened):

```text
Citation registry SHA-256: e509d63cb2ff94c625006f36c1d08f593da6a36d1b9c9a7906616f5b2718f4cf

Alertissimo
- alertissimo: vujcic2026alertissimo

Surveys
- lvk: lvk_alerts
- ztf: bellm2019ztf, graham2019ztf, masci2019ztf

Brokers
- alerce: forster2021alerce
- gcn: ligo_gracedb

Services and software
- astropy_healpix: astropy2013, astropy2018, astropy2022
- gracedb: ligo_gracedb
- healpix: gorski2005healpix

Classifiers
- lc_classifier: sanchezsaez2021lightcurve
- stamp_classifier: carrascodavis2021stamp
- …

Gravitational-wave detectors
- L1: aasi2015advancedligo

Sky-map producers
- bilby: ashton2019bilby

References
- aasi2015advancedligo: Aasi et al. (2015). Advanced LIGO. Class. Quantum Grav. 32, 074001.
  arxiv: 1411.4547, doi: 10.1088/0264-9381/32/7/074001
- …
```

Each line names a source and the references to cite for it, and the references follow in full, with their identifiers and any acknowledgement text the source asks for. GW230529 was observed by one detector, LIGO Livingston, so only the Advanced LIGO paper appears; the map the match used was made by Bilby, so Bilby is credited; and the credible levels were computed with HEALPix through astropy-healpix, so both are credited too.

## What a run credits

Alertissimo's own paper comes first in every run.

Every call that received an answer is credited, including an answer with no objects, an error response from the service, and the calls made for candidates that a later step removed. The reasoning is simple: the run used those services, whatever it kept. A call that received no response at all, because it timed out or the connection failed, credits nothing.

For each answered call, the run credits the survey and the broker, and everything the registry says that route can deliver: the services behind it, and the classifiers and catalogues whose results it returns. This credits a classifier whose results the route returned even if the program never read them. Alertissimo prefers to credit too much rather than too little, and it cannot know which records a reader of the result will rely on.

Work done locally is credited when the run records it. A match with a sky map, or a search that covers a sky map with cones, stores what it computed on its step, with the map's name and checksum. The run then credits HEALPix and astropy-healpix (with the Astropy papers), and the code that produced the map, recognised from the map's file name: BAYESTAR for `bayestar.multiorder.fits`, Bilby for `Bilby…`. These records stay with the run when it is saved, so a saved run gives the same credits.

A run that reads LVK alerts credits the LIGO-Virgo-KAGRA collaboration, as the LVK asks, and the instrument paper of each detector named in the notices the run read: Advanced LIGO, Advanced Virgo or KAGRA.

A run made by `monitor batch` is cited the same way, over all its deliveries. Programs that used a broker's own query language, or a Kafka topic, list those routes at the top of the credits, because the registry cannot know what such a query reached.

## What it cannot credit

Some sources are not credited because nobody has yet established who they are. A broker may report a class from a model it does not name, or a catalogue under a native name with no published reference. The registry records such a source with the reason it is not credited, rather than guessing, and a test requires every classifier and catalogue a route can deliver to have either references or such a reason. When a reference has not yet been checked against its source, it is printed with the mark `[unverified]` in the text form and a note in the BibTeX form; at present 23 of the 113 references carry it.

Alertissimo credits what it called and what it computed. It does not credit the work behind a broker's own results, such as the catalogues a broker crossmatched against before answering, unless the broker's route declares them. If your result leans on such work, cite it from the broker's documentation.

## The forms

The text form is for reading, and its order is fixed: Alertissimo, surveys, brokers, services and software, catalogues, classifiers, detectors, sky-map producers, then the references.

The BibTeX form gives one entry per reference, grouped under comments in the same order, so it can go straight into a bibliography file.

The JSON form adds what a program needs to check the credits: the answered routes (broker, survey and endpoint), the recorded sky-map computations with their maps and checksums, the groups, and the full reference records.

Every form begins with the SHA-256 digest of the citation registry it was rendered from. The registry changes as references are verified and sources are added; the digest says exactly which version produced a given list.

## Citing Alertissimo itself

Cite the paper first: Vujčić, V., Srećković, V. A. & Babarogić, S. (2026), *Contributions of the Astronomical Observatory Skalnaté Pleso*, 56(1), 186–193, [doi:10.31577/caosp.2026.56.1.186](https://doi.org/10.31577/caosp.2026.56.1.186). As a second reference, cite the archived release you used; its Zenodo DOI will be added once the first release is archived. [`CITATION.cff`](../CITATION.cff) holds the same metadata for GitHub's **Cite this repository**.

## The registry

The credits come from `alertissimo/data_layer/semantic_model/citations.yaml`. It has a section for each kind of source (software, surveys, brokers, services, detectors, sky-map producers, and producers for classifiers and catalogues), each entry naming the references that credit it, and a `references` section with the references themselves: authors, year, title, journal, identifiers, any acknowledgement text, the page where the source says how to cite it, and whether the entry has been verified and when. A route's declaration in the provider files says which services it uses; its mappings say which classifiers and catalogues it returns.

To add a source, add its entry and its references, with `verified: true` only after checking them against the source's own citation page, and run `tests/test_run_citations.py`.
