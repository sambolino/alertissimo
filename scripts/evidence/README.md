# Broker evidence capture scripts

These entrypoints acquire raw broker evidence; `tests/fixtures/...` stores frozen,
audited evidence. Captures default to timestamped directories under `/tmp`. Passing a
fixture directory is an explicit user action, and every script refuses to overwrite a
non-empty directory. Raw captures are observations, not semantic truth until audited.
Credentials are used only for transport and are never persisted.

Capture JSON preserves non-finite Python floats with explicit capture-only tags:
`{"__capture_float__": "nan"}`, `{"__capture_float__": "+inf"}`, and
`{"__capture_float__": "-inf"}`. These tags retain provider/client evidence and are
serialization metadata, not semantic normalization; Python `None` remains JSON `null`.

| Broker | ZTF | LSST | Transport |
| --- | --- | --- | --- |
| ALeRCE | [`capture_alerce_ztf.py`](capture_alerce_ztf.py) | [`capture_alerce_lsst.py`](capture_alerce_lsst.py) | Python client |
| ANTARES | [`capture_antares_ztf.py`](capture_antares_ztf.py) | [`capture_antares_lsst.py`](capture_antares_lsst.py) | Python client |
| Fink | [`capture_fink_ztf.sh`](capture_fink_ztf.sh) | [`capture_fink_lsst.sh`](capture_fink_lsst.sh) | REST |
| Lasair | [`capture_lasair_ztf.sh`](capture_lasair_ztf.sh) | [`capture_lasair_lsst.sh`](capture_lasair_lsst.sh) | authenticated REST |

Searches by class and recency on LSST are captured across brokers by [`capture_lsst_class_search.py`](capture_lsst_class_search.py). It asks ALeRCE, Fink and Lasair for the newest supernovae in the way each one allows: ALeRCE's object search with a class and a classifier, Fink's tag search, and a Lasair query joining Sherlock's class to the objects table. For each answer it then reads the class Alertissimo uses for that broker. It then lists every ALeRCE object over the time span of the class search's answer, whatever its class, so that supernovae the class search did not return can be counted, and reads Fink's tag from before its quality cut was corrected. It also runs the same Sherlock query on Lasair/ZTF. ALeRCE and Fink are queried anonymously; Lasair reads `LASAIR_LSST_TOKEN` (or `LASAIR_TOKEN`) and `LASAIR_ZTF_TOKEN` from the shell or, as the application does, from the repository's `.env`; a survey whose token is unset is skipped with a note.

Gravitational-wave events (origin `lvk`, broker `gcn`) are captured from GraceDB's public REST API, anonymously, by [`capture_gracedb.py`](capture_gracedb.py): superevents, file lists, JSON notices with their embedded sky maps, VOEvents, the sky-map files the VOEvents name, and superevent searches.

The optical side of a gravitational-wave match is captured by [`capture_gw_candidates.py`](capture_gw_candidates.py) for the end-to-end replay, on two events whose public ZTF data complement each other. S230529ay (GW230529), observed by ZTF's public survey, gives an object to keep and a control first detected before the merger; S250206dm, followed up in targeted exposures the public brokers do not hold, gives a control outside its region. The notices and sky maps come from GraceDB captures made with `capture_gracedb.py`. The candidates ZTF published for both events are not held by the public brokers, so the replay uses public ZTF objects chosen by rules stated in the script; a role no object qualifies for is reported. Light curves come from ALeRCE, anonymously. The script then runs the example program for three ways of choosing the map and stores every ALeRCE answer the program received.

```bash
./scripts/evidence/capture_fink_ztf.sh
./scripts/evidence/capture_fink_ztf.sh tests/fixtures/fink/ztf
python scripts/evidence/capture_alerce_lsst.py
python scripts/evidence/capture_gracedb.py --out tests/fixtures/gcn/lvk
python scripts/evidence/capture_gracedb.py S230529ay --no-search --out tests/fixtures/gcn/c14/gracedb
PYTHONPATH=. python scripts/evidence/capture_gw_candidates.py --event S230529ay --gracedb tests/fixtures/gcn/c14/gracedb --out tests/fixtures/gcn/c14/ztf/S230529ay
PYTHONPATH=. python scripts/evidence/capture_gw_candidates.py --event S250206dm --gracedb tests/fixtures/gcn/lvk --out tests/fixtures/gcn/c14/ztf/S250206dm
python scripts/evidence/capture_lsst_class_search.py
LASAIR_TOKEN=... LASAIR_LSST_OID=... ./scripts/evidence/capture_lasair_lsst.sh
```

ALeRCE and ANTARES require their repository-supported clients. Lasair requires
`LASAIR_TOKEN`; LSST also requires `LASAIR_LSST_OID` because repository Lasair/LSST
fixtures do not establish an authoritative live default.
