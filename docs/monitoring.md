# Monitoring, native queries and delivery

Most Alertissimo programs run once: they select objects, gather what the brokers know about them and return the result. This chapter covers what happens around that: selecting candidates with a broker's own query language or saved filter, repeating a program as new data arrives, writing the result to files and sending it by email. It ends with how quickly new data reaches each broker, which sets how fresh any monitor can be.

The programs below validate against the current language. Monitors (`monitor batch` and `monitor live`) run through the monitor runner described in section 7; everything else runs as an ordinary program.

## 1. Three ways to select candidates

**Structured conditions** are the ordinary language: positions, time windows and `where` conditions on records. Alertissimo translates them for each broker and can ask several brokers at once.

**Native queries** pass a broker's own query text through unchanged. Lasair takes SQL conditions over its tables; ANTARES takes an Elasticsearch query. Alertissimo doesn't interpret the text. It chooses the returned columns (it needs each object's ID and position to look the object up afterwards), pages through the answer and applies the row limit. The receipt keeps the text exactly as written, and the citation names the route that answered.

```dsl
objects from lsst via lasair
where native "objects.nDiaSources >= 3 and objects.lastDiaSourceMjdTai > 61390"
fetch classification via lasair
confirm by 2 via alerce, fink, lasair where classification.best.taxon = "supernova"
```

Lasair selects Rubin objects with at least three detections and a recent one. The classification condition and `confirm` are Alertissimo's own: each candidate needs two supporting voices among ALeRCE, Fink and Lasair, and Alertissimo fetches the classifications it doesn't have yet.

Every `table.column` prefix in Lasair text is passed on as a table to join, so any Lasair table works, including your watchlist and sky-area matches (`watchlist_hits`, `area_hits`). Lasair checks the table and column names and reports its own errors. The text must be conditions only: `select`, `limit`, comments and statement separators are refused, because Alertissimo owns the projection and the row limit.

ANTARES text is one JSON query object. Native text can be written in single quotes, which leaves the JSON's double quotes as they are:

```dsl
objects from ztf via antares
where native '{"query": {"range": {"properties.num_mag_values": {"gte": 10}}}}'
```

For ANTARES, the JSON may also use single quotes for its own keys and strings, as in `"{'query': {'range': …}}"`; Alertissimo converts them to standard JSON. Lasair text is never converted, because single quotes are string literals in SQL. Alertissimo checks only that ANTARES text is valid JSON forming one object, and the receipt keeps both the text as written and the JSON sent.

A native selection has three rules. It appears at most once, as a whole term joined by `and` (never under `or` or `not`). It names exactly one broker. And the position and time conditions go inside the native text, because both brokers can express them and two filters on the same quantity would be ambiguous; `inside` and `within` next to `native` are refused. Other `and` terms are evaluated by Alertissimo on what the broker returns.

**Topics** are a broker's saved filters, delivered as a stream. Alertissimo reads Lasair topics: save a filter on Lasair, include the object ID column in its output (`objects.objectId` for ZTF, `objects.diaObjectId` for Rubin) and use the topic name Lasair shows.

```dsl
objects from lsst via lasair
where topic "lasair_1234_fast_risers"
monitor live
fetch lightcurve via alerce
fetch classification via fink
notify email to me
```

A topic message only says which object matched. Alertissimo then looks the object up on Lasair and continues with the rest of the program, here a light curve from ALeRCE, Fink's classifications and an email. A topic needs `monitor batch` or `monitor live`, since a stream has no one-off answer.

Other brokers' streams are not read. Fink's filters publish topics too, but on Rubin Fink's databases are updated in real time, so a `monitor batch` reaches Fink's science-module results as quickly as a topic would, through ordinary `where` conditions. ALeRCE and ANTARES streams need credentials on request.

## 2. One-off runs and monitors

A program without `monitor` runs once. `monitor` makes it repeat:

- `monitor batch <duration>` repeats the program every period: `15min`, `1h`, `1d` and so on, at least 15 minutes. Each batch looks for objects with new detections since the previous batch and reports the ones not reported before.
- `monitor live` reads a topic as messages arrive and reports each matching object once. It requires `where topic`.

```dsl
objects from ztf via fink
fetch classification from anomaly_detection where classification@anomaly_detection:fink.assessment.anomaly.flag = true
monitor batch 1d
export as jsonl to "fink-anomalies.jsonl"
```

Once a day, this writes the ZTF objects Fink newly flags as anomalous to a JSON Lines file, one object per line, appended batch after batch. One batch a day matches Fink's ZTF database, which is updated after each night.

How each kind of selection behaves in a batch:

- **Structured conditions** get a time window from the previous batch to now, widened backwards by the broker's measured or declared delay (section 4.5), so detections that reach a broker late are still found. Objects already reported are skipped.
- **Native text** is run again as written each batch. It carries its own time condition, so write one that covers at least the batch period. Alertissimo warns when an answer reaches 90 percent of the broker's row ceiling.
- **Topics** are read up to the newest message present when the batch starts. A first batch starts one period back; earlier messages are not delivered. More than 3,000 waiting messages are read over several batches, with a warning.

Under `monitor`, `latest` and fixed `first` or `last` windows are refused, since a repeating program has no fixed end; `within` counts back from the end of each batch, and the batch window is narrowed to it.

A monitor keeps its progress in a local state file: the time of the last completed batch and the objects already reported. A failed batch, or a failed export or email, leaves the state file unchanged, so the next run repeats the batch instead of skipping it. Only one runner can use a state file at a time.

## 3. Watching known objects

A list of IDs with `monitor batch` watches those objects. Each batch looks them up again and reports every object with a detection newer than the last one reported, as often as new detections arrive:

```dsl
objects ZTF23aaklqou, ZTF26aaonmha, ZTF26abbrrpr, ZTF20aaywnna, ZTF26aahjpbx from ztf via alerce
monitor batch 1h
notify email to me
```

A program that continues an earlier result can watch that result's objects: `monitor batch 1h` as a fragment turns the objects found by the previous program into a watch list. A watch is limited to 100 objects.

Watching known objects live is not possible through Alertissimo. No broker has an interface for registering a watch on IDs or positions from outside, so a live watch has to be set up with the broker or service itself:

- **Lasair watchlists.** Upload positions on Lasair (one line each: RA, Dec, name and optionally a radius). Lasair matches every incoming alert against them. A Lasair filter on `watchlist_hits` gives a topic, which `where topic … monitor live` can read; the same table works in `where native` with `monitor batch`. Alertissimo's watchlist export (section 5) writes the upload file. Because the matching is by position, a watchlist also catches new transients at those positions, which a list of IDs can't.
- **ALeRCE watchlists** match your targets in real time and notify by email.
- **ANTARES watch lists** notify from ANTARES.
- **Pitt-Google** publishes the Rubin alert stream on Google Cloud Pub/Sub, where a subscription can filter messages, and keeps the alerts in BigQuery tables.
- **Babamul** publishes combined ZTF and Rubin topics, with each Rubin alert already matched against ZTF, and leaves further filtering to the user.

A possible direction after the freeze is to use Pitt-Google or Babamul only as a trigger, "this object has a new alert", and have Alertissimo continue with its ordinary lookups through the four brokers.

## 4. How fresh broker data is

A monitor can only report what the brokers' interfaces already return. The delay between an exposure and the moment its detections can be queried decides how fresh a batch can be, how far back each batch has to look, and how much a live topic gains over a batch. It also bears on any science that depends on reacting within the night. This section records what the surveys and brokers publish, how Alertissimo measures the delay itself, and what it found.

### 4.1 From exposure to query

A detection passes through several stages before Alertissimo can see it:

1. **The survey's pipeline** processes the image, subtracts a template, detects sources on the difference image and builds alert packets.
2. **The survey's distribution system** publishes the packets on Kafka to the brokers.
3. **The broker** ingests each packet, runs its classifiers and catalogue matching, and writes the result to its database.
4. **The broker's interface** (REST API, database query, cone search) starts returning it.

Alertissimo only sees the last stage. A measured delay is the sum of all four, and one broker's figure alone doesn't say where the time went. Comparing brokers that receive the same stream can help: a delay all brokers share must arise before them.

### 4.2 What the surveys and brokers publish

- **Rubin** requires that at least 98% of the alerts from each visit be distributed within 60 seconds of the end of image readout ([DMTN-102](https://dmtn-102.lsst.io/)). The Prompt Processing system that produces them is described as generating alerts within 60 to 120 seconds of shutter close ([Findeisen et al. 2026](https://arxiv.org/abs/2603.19541)).
- **ZTF**: alert packets became available for distribution within 13 minutes of observation for 95% of packets ([Masci et al. 2019](https://arxiv.org/abs/1902.01872)), and the distribution system then delivered each alert to consumers within about 10 seconds ([Patterson et al. 2019](https://arxiv.org/abs/1902.02227)). Both figures are from 2018.
- **Fink** states that its Rubin databases are updated in real time and its ZTF databases once a day, after the observing night.
- **ALeRCE**, **ANTARES** and **Lasair** publish no current figure for either survey.

### 4.3 How Alertissimo measures it

The probe (`scripts/probe_data_availability.py`, run by the "Probe provider data availability" workflow) asks each broker's discovery routes every 15 minutes, for six hours of one survey's night, which is the newest detection they return. A *route* is one way of asking one broker. Global routes ask for the newest objects anywhere (ALeRCE and Lasair: the 20 objects with the most recent detection; Fink: its newest tagged or latest alerts). Field routes (both ANTARES routes, and the Fink and Lasair cone searches) look inside one 5′ field, chosen at the first sample where Lasair has an object detected less than an hour earlier.

The quantity reported is the **delay at first appearance**: at each sample where a route returns a newer detection than at the previous sample, the time between that detection and the request. The newer detection became available at some moment during the preceding 15 minutes, so each figure is an upper bound, and the true delay lies between the figure minus 15 minutes and the figure itself. Samples where nothing newer appears are not delays at all. They are gaps in observing, or in the field, and they are left out. The first sample of each route is left out too, because there's nothing to compare it with.

The probe doesn't count alerts. A broker receives thousands in a night; the probe reads only the newest detection time per route and sample. The *number of first appearances* is the number of 15-minute intervals in which a newer exposure became visible, so a six-hour run has at most 23. A small number means new data arrived in few intervals, because of gaps in observing or, for field routes, because the field was rarely revisited.

Detection times are the ones the brokers report: the exposure start for ZTF and the exposure midpoint for Rubin (converted from TAI to UTC). The difference is under a minute and doesn't matter at this resolution. Requests are made from GitHub's hosted runners, so network time is included, but it's seconds against minutes. The raw samples are kept in the repository, and every figure in this section can be recomputed from them with `first_appearance_lags` in `alertissimo.data_layer.transforms.temporal`.

### 4.4 First measurement: night of 15 December 2026

Both probes started at 02:06 UTC on 16 December and ran for six hours. Raw samples: [`docs/evidence/data-availability-2026-12-15.json`](evidence/data-availability-2026-12-15.json).

**Rubin** (delay at first appearance, minutes):

| Route | First appearances | Shortest | Median | Longest |
|---|---|---|---|---|
| ALeRCE, newest objects | 10 | 3.0 | 5.6 | 11.3 |
| Lasair, newest objects | 10 | 4.0 | 6.3 | 11.3 |
| ANTARES, field search | 4 | 4.0 | 7.9 | 18.6 |
| Fink, newest "most likely SN" tags | 4 | 7.3 | 11.2 | 22.8 |
| Fink, field cone search | 2 | 14.6 | 15.1 | 15.6 |

**ZTF** (delay at first appearance, minutes):

| Route | First appearances | Shortest | Median | Longest |
|---|---|---|---|---|
| ALeRCE, newest objects | 18 | 28.7 | 56.0 | 101.0 |
| Lasair, newest objects | 15 | 31.0 | 66.2 | 103.0 |

What the night shows:

- Rubin detections reached ALeRCE and Lasair within minutes. Every first appearance at either broker came within 11 minutes of the exposure, and twice within 3 to 4 minutes. With 15-minute sampling, that is consistent with the whole chain, from shutter to a broker's query interface, taking a few minutes. ANTARES and Fink were within 4 to 23 minutes; their routes look at one field or at one class of alerts, which advances less often, so they have fewer and coarser measurements.
- ZTF detections took between half an hour and an hour and three-quarters, and the delay grew through the night. At both brokers it was about 30 minutes in the first hour (02:30 to 03:00 UTC) and 90 to 103 minutes in the last (07:00 to 07:40 UTC), with partial recoveries in between. The published figure from 2018 is 13 minutes for 95% of alerts.
- ALeRCE and Lasair moved together. They returned the same newest exposure in 15 of 24 ZTF samples and 21 of 24 Rubin samples. When they differed, ALeRCE was usually one exposure ahead, by a few minutes. Two independent brokers with the same delay point to its origin before the brokers, in the survey's alert production or distribution, but one night can't establish this.
- Rubin had two long stretches with no newer exposure at any broker (02:28 to 04:15 and 04:29 to 06:00 UTC). Those are gaps in the data reaching the brokers, from weather, scheduling or processing; the probe can't tell which, and they are not counted as delays.
- Fink's ZTF routes returned nothing newer than the previous night, as Fink documents. The ZTF cone routes and Lasair's Rubin cone search gave no measurement, because of two flaws in the first version of the probe: it chose its ZTF field before ZTF had started observing, and Lasair's cone route only looked at 25 objects in the field. Both were corrected before the second measurement.

This is one night, from one network location, sampled every 15 minutes. It establishes orders of magnitude (minutes for Rubin, about an hour for ZTF at these brokers), not a distribution. In particular, the growing ZTF delay needs to be seen on other nights before it is treated as typical.

### 4.5 Second measurement: night of 17 December 2026

The Rubin probe ran from 02:00 to 08:00 UTC on 18 December and the ZTF probe from 07:00 to 13:00 UTC. Raw samples: [`docs/evidence/data-availability-2026-12-17.json`](evidence/data-availability-2026-12-17.json).

**Rubin** (delay at first appearance, minutes):

| Route | First appearances | Shortest | Median | Longest |
|---|---|---|---|---|
| ALeRCE, newest objects | 5 | 3.6 | 7.4 | 11.4 |
| Lasair, newest objects | 4 | 5.5 | 8.2 | 11.4 |
| Fink, newest "most likely SN" tags | 2 | 13.5 | 16.1 | 18.6 |
| Fink, field cone search | 1 | 22.4 | 22.4 | 22.4 |

**ZTF** (delay at first appearance, minutes):

| Route | First appearances | Shortest | Median | Longest |
|---|---|---|---|---|
| ALeRCE, newest objects | 16 | 78.9 | 98.0 | 155.5 |

What the night shows:

- No route returned a new Rubin exposure until 04:53 UTC, nearly three hours into the run. From then on, each new exposure reached ALeRCE and Lasair within 3.6 to 11.4 minutes, as on the first night. New data came in bursts separated by gaps of more than an hour, so there were fewer first appearances.
- The probe chose its Rubin field at 05:00 UTC (RA 59.06°, Dec −49.11°), the first moment Lasair had a fresh object. No newer detection appeared in that field during the remaining three hours, so ANTARES on Rubin was not measured this night.
- ZTF detections reached ALeRCE between 79 and 156 minutes after the exposure. Between 07:16 and 11:16 UTC, the newest exposure ALeRCE returned advanced by 163 minutes while 240 minutes passed: data arrived at 68% of real time, and the delay grew from 79 to 155 minutes. After an exposure taken at 08:40 UTC nothing newer appeared before the run ended at 12:46 UTC, although Palomar was still dark. That is either weather or a stall in processing; the probe can't tell which.
- Lasair's ZTF query timed out on all 24 samples. Because the probe chooses its field from Lasair's newest object, no ZTF field was chosen, and none of the ZTF field routes ran. ANTARES on ZTF is therefore unmeasured on both nights.
- Fink's ZTF routes again returned nothing newer than the previous night, as Fink documents.

### 4.6 What the two nights show

- On Rubin, on both nights, every new exposure reached ALeRCE and Lasair within about 11 minutes (3.0 to 11.4), and Fink within 7 to 23 minutes. That fits Rubin's requirement of distributing alerts within a minute of readout, followed by a few minutes of broker processing.
- On ZTF, on both nights the delay was several times the published 13 minutes: 29 to 103 minutes on the first night and 79 to 156 on the second. It behaved differently on the two nights. On the first, it rose from about 30 to about 100 minutes and partly recovered, so over the whole run ALeRCE kept up with 92% of real time and Lasair with 79%. On the second, ALeRCE fell behind steadily, at 68%. On the first night ALeRCE and Lasair moved together, which places the delay before the brokers, in ZTF's alert production or distribution. The second night has no Lasair data to repeat that comparison.
- Not yet known: ANTARES's delay on ZTF; where exactly the ZTF delay arises; how the delays vary from night to night. Two nights give the scale, not a distribution.
- Probe changes before the next runs: choose the field from ALeRCE when Lasair doesn't answer; add a global ANTARES route, since both ANTARES routes are field routes today; and keep several nights in the published record, not only the latest.

The limits page publishes the newest measurement for every route, with its method, under [Measured data availability](limits.md). The monitor runner reads the same file: a batch looks back by the longest first-appearance delay measured for the broker and survey, plus one probe interval, or by the broker's declared delay, or by one hour when neither is known. After the second night, Lasair on ZTF has no measurement, so its lookback is the one-hour default, shorter than the delays measured at ALeRCE on the same survey.

### 4.7 What this means for monitoring

- On Rubin, batches of 15 to 30 minutes reach ALeRCE and Lasair data that is minutes old, and a live Lasair topic adds little over a 15-minute batch except for objects that must be acted on within minutes.
- On ZTF, a batch shorter than the delay mostly finds detections from earlier in the night. Batches of one to two hours match what the brokers return, and the lookback keeps late detections from being lost.
- For Fink on ZTF, one batch a day is enough.
- Live topics remove the batch wait but not the delay before the broker, which is the larger part on ZTF.

## 5. Export

`export as <format>` writes the result of a one-off run, or of each batch with new objects, to a file. `to "<path>"` chooses the file; otherwise it is written to the working directory under a default name.

| Format | Contents | Default file |
|---|---|---|
| `json` | The whole result: program, run, every final object with all its records, edges and provenance, and the citations. Raw broker responses are not included. | `alertissimo.json` |
| `jsonl` | One object per line, in result order. Monitor batches are appended. | `alertissimo.jsonl` |
| `csv` | A flat table, one row per object: survey, object ID, position, then one column for each record path the program names in `where`, `filter` and `order by`. | `alertissimo.csv` |
| `ecsv` | The same table with units from the ontology, readable by Astropy. | `alertissimo.ecsv` |
| `watchlist-csv` | RA, Dec, ID and a 2″ radius per object, the upload format of Lasair and ALeRCE watchlists. | `alertissimo-watchlist.csv` |

```dsl
objects from ztf via alerce, lasair
inside (210.910674, 54.31165, 600arcsec)
export as watchlist-csv to "m101-neighbours.csv"
export as ecsv to "m101-neighbours.ecsv"
```

Except for `jsonl`, a monitor replaces the file with each new batch. The format name is checked against a list of known formats, so new formats can be added without changing the language. Formats considered for later are VOTable, FITS, Parquet, MOC, SAMP, VOEvent, and target lists for TOM Toolkit and SkyPortal.

## 6. Email

`notify email to me` sends to the address in `ALERTISSIMO_EMAIL_TO`; `notify email to "<address>"` names the address. A one-off run sends one message with its result. A monitor sends one digest per batch that has new objects, and nothing for an empty batch.

A digest lists up to 25 objects in result order, with each object's survey, ID, position, the values the program tested and links to the object's pages at each broker that answered, then the number of objects left out and the citations for the run. Warnings, such as topic objects skipped after failed lookups, are included.

Email is the only notification channel. Other channels (chat webhooks, a generic HTTPS webhook, publishing to your own Kafka topic, TOM Toolkit or SkyPortal) are recorded for after the freeze.

## 7. Running a monitor

Monitors run from the command line or from Python. From the command line, put the program in a file:

```bash
python -m alertissimo.api fast-risers.dsl --state fast-risers-state.json
```

`--state` names the state file. `--dry-run --email-directory previews` writes each email as an `.eml` file instead of sending it. From Python, `alertissimo.api.monitor_dsl(program, state_path=…)` returns the batches one by one.

Email delivery needs `ALERTISSIMO_SMTP_SENDER` and `ALERTISSIMO_SMTP_HOST`, with `ALERTISSIMO_SMTP_PORT` (587 by default, with STARTTLS; 465 for implicit TLS) and `ALERTISSIMO_SMTP_USER` and `ALERTISSIMO_SMTP_PASSWORD` when the server requires a login. Lasair topics need the optional Kafka client: `pip install '.[kafka]'`.

The limits a monitor works within (the shortest batch, the largest watch list, the topic message ceiling and each broker's rate limits) are on the [limits page](limits.md).
