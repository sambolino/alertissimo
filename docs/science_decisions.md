# Scientific decisions

Alertissimo puts questions to several alert brokers at once and combines their answers. Along the way it has to make choices a scientist would want to know about: how one broker's label is read as a class, when two measurements are the same detection, what counts as a non-detection, how a position is tested against a gravitational-wave sky map, which thresholds apply and why. This page lists those choices in one place, so that a reader can judge the results with them in view.

Each entry states the rule, the reason and the sources behind it, what was considered and set aside, and, where it applies, what Alertissimo would ideally do and why it does something simpler for now. Each entry also names the code or data that implements it and the page that explains it in more detail. When a change to Alertissimo makes or changes such a choice, the same change updates its entry here.

The entries are grouped by subject: classifications (1), light and time (2), positions (3), gravitational-wave events (4), searches and completeness (5), credit (6), and the data Alertissimo is tested on (7). Decision labels such as D17 refer to the project's decision record; they are given so that the history can be traced.

## 1. Classifications

### 1.1 One dictionary of classes, with every broker's label kept

Each broker classifies with its own models and its own labels. Alertissimo keeps every label exactly as the broker delivered it, and adds a reading of it in one dictionary of classes, so that the same question can be put to every broker in the same words. The dictionary is hierarchical: a supernova of type Ia is a supernova, which is an extragalactic transient. Each broker label is mapped, after review, to the narrowest class the broker's own documentation supports.

The reason for keeping the native label is that the reading is an interpretation, and a reader must be able to check it against what the broker said. Fusing labels into one value per object was set aside: the brokers' methods differ (a light-curve model, an image classifier, a catalogue association), and a fused value would hide that.

Code and data: `alertissimo/data_layer/semantic_model/classification_taxonomy.yaml`, `providers/<broker>/<survey>/classifiers.yaml`. Details: [Classifications, the headline and their policy](classification_headline_policy.md), sections 1 and 3.

### 1.2 The headline of each broker

A broker often delivers several classifications of one object. For each broker and survey Alertissimo chooses one classifier whose answer stands for that broker by default, its headline, and `classification.best.taxon` reads it. Any other classifier can be named. Classifiers that answer only within a class chosen by another model (Superphot+, ALeRCE's child classifiers) are never headlines.

For ALeRCE on ZTF the headline stays the light-curve classifier, then the stamp classifier (D10). ALeRCE's forced-photometry classifier, which has a class for tidal disruption events, is reached by naming it. A different headline would cover more classes; it was set aside before the freeze because changing it changes the answers of every existing program, and it is to be revisited afterwards with a check of how many objects each classifier covers.

Details: [policy](classification_headline_policy.md), section 2 and section 9.

### 1.3 True, false and unknown

A condition on a class is true, false or unknown for each object. It is unknown when the evidence is missing, and also when the broker's class is broader than the question: a generic supernova, asked whether it is of type Ia, gives unknown, not false. Only a true answer keeps an object or counts as a vote.

The alternative, treating missing or broader evidence as false, would make an object fail a question that its broker never answered. The cost of the rule is that a question about a narrow class keeps fewer objects than a reader might expect from a broker with broad labels; the result's notes say how many answers were unknown.

Two label readings were settled on 28 December 2026. Fink's `Tracklet` reads as an artificial satellite (D11), following Fink's filter, which describes such alerts as likely space debris or satellite glint (fink-filters; Karpov & Peloton 2022). The union `variable_star` includes classical novae (D12), so that it contains `cataclysmic_variable`, and a broad variable-star label answers a question about a nova with unknown rather than false.

Details: [policy](classification_headline_policy.md), sections 3 to 5 and 9.

### 1.4 Anomaly scores are not classes

Fink's and ANTARES's anomaly scores say how unusual an object is to a model, not what it is. They are mapped as scores on their native scale and direction, are never read as a class and never vote. Translating them into a class such as "peculiar" was set aside, because the models define unusual differently and the scores have no common scale.

Details: [policy](classification_headline_policy.md), section 2.

### 1.5 Agreement between brokers

`confirm by N where …` keeps an object when at least N voices establish the condition, each from its own data. A voice is a broker or a classifier at a broker. A voice without the data casts no vote; Alertissimo fetches the evidence each voice needs and records it (D14, D16). Every basis of a classification counts by default; a reader who wants only model classifications, not catalogue associations, says so in the condition (D13).

Alertissimo does not test whether two voices are methodologically independent. Two classifiers trained on similar data may agree for the same reasons, and counting them as two votes overstates the agreement. Testing independence would need a model of each classifier's training and features that the brokers do not publish in a comparable form; the voices are therefore counted as written, and this page and the language reference say so.

A `confirm` without a condition asks whether each broker has a record of the object. Since every broker receives the full public ZTF and Rubin streams, that mostly shows that a broker has ingested the object, not that the brokers agree on what it is; the documentation shows both forms.

Details: [language reference](language.md#6-agreement-between-brokers-confirm), [policy](classification_headline_policy.md), section 8.

### 1.6 Searching by class

A class condition on a search is passed to a broker's search only where that search tests the same classification Alertissimo reads (D17). Alertissimo then reads each candidate's classification itself and keeps only those that meet the condition, so passing the condition changes how fast the objects are found and never which objects are kept. Where this holds was measured: ALeRCE on Rubin, with its headline classifier named, returned all 67 objects that its full listing showed with a supernova headline over the same nine exposures, and Lasair's Sherlock search on Rubin agreed with Sherlock's own answer for every object checked (captures of 28 and 29 December 2026). Lasair on ZTF needs a time window for such a search.

A broker whose search cannot test the classification is left out of the search, with a note, and still votes in `confirm` and can still be asked for data (D15). All brokers receive the same public stream, so the objects found are the same; the known cost is an object that only the left-out broker's class would have admitted. Fink on Rubin has no search by class: its tags are its own narrower selections (`most_likely_sn` requires a CATS supernova score of at least 0.9, a SuperNNova score of at least 0.7 and quality cuts), and they are offered as named producers, never used for a class condition.

Details: [policy](classification_headline_policy.md), section 6; [discovery](discovery_integration.md).

## 2. Light and time

### 2.1 The composite light curve

`derive lightcurve using composite` merges the light curves of one object from several brokers. Two points from different brokers are the same detection when their survey and band agree and their times differ by at most one second; points from different surveys are never merged (D5). When brokers disagree about the same detection, the order of `via` decides which broker's values the point takes, and later brokers fill only the values it lacks; each point records which broker supplied what.

Every point carries both flux density in nJy and AB magnitude, related by m = 31.4 − 2.5 log₁₀(f / nJy), with the magnitude error 1.0857 times the flux error divided by the flux (D6). A point with zero or negative flux has no magnitude. Values computed this way are marked in the point's provenance.

ZTF and Rubin bands are not the same filters, so a condition on a band of a curve that spans both surveys must name the survey (`points@ztf`), and is refused without it (D6). A condition on time alone can use both.

One second was chosen because it is far smaller than the exposure time of either survey, 30 seconds, so two separate exposures of one field cannot fall within it, while it absorbs the small differences in how brokers convert and round the same exposure's time. Averaging the brokers' values for a detection was set aside: it would produce a number no broker reported. Ideally the merge would also reconcile the brokers' photometric calibrations; they reprocess the same survey images, so the differences are small, and Alertissimo keeps each broker's values rather than adjusting them.

Details: [language reference](language.md#5-products-and-computation); code: `alertissimo/orchestration/` composite light curve.

### 2.2 Rubin forced photometry as upper limits

Rubin sends forced photometry at an object's position rather than upper limits. In the composite, a Rubin forced point with signal-to-noise below 5 becomes an upper limit with flux 5 times its flux error, and its measured flux stays on the point; a detection takes precedence over a forced point from the same visit. The 5σ level matches the depth at which Rubin detects sources and the limiting magnitude ZTF reports, so a Rubin limit means the same as a ZTF one.

Keeping the low-significance forced fluxes as measurements was considered; they are kept on the point, but a light curve that mixes them with ZTF's limits would compare unlike quantities.

Details: [language reference](language.md#5-products-and-computation).

### 2.3 First and last mean detections

`first optical.measurement` and `last optical.measurement` choose among the detections, as the broker reports them (D18, 30 December 2026). An upper limit is not a detection, and has no position. The rows counted are the same rows a broker's own first-detection time counts (ALeRCE's `firstmjd`, Lasair's `jdmin`), so the definition of a detection is the broker's, and the result notes how many upper limits `first` or `last` passed over. `any` and `every` range over all measurements, and a measurement takes part in a condition only where it has the field the condition reads.

The first version of the language let `first` choose the earliest measurement of any kind. On real data this emptied gravitational-wave matches: ZTF light curves carry upper limits from the nights before an object's first detection, so the earliest measurement of each candidate was a limit before the merger (in the C14 capture, 172 and 41 limits were passed over). Making the broker's definition explicit, rather than defining a detection by Alertissimo's own threshold, keeps `first` consistent with the time the broker itself reports as an object's first detection.

Details: [language reference](language.md#7-pairs-match).

### 2.4 Time scales

Rubin reports times in TAI and ZTF in UTC. Alertissimo aligns both to UTC when it subtracts epochs or compares them across surveys, and keeps each broker's times as reported in the records. The 37-second difference is small next to most questions, but large next to the one-second rule of the composite.

Details: [language reference](language.md#4-conditions).

## 3. Positions

### 3.1 Distance from a cone centre

A search inside a radius records, for every object and every broker that returned it, the angular distance from that broker's position of the object to the cone centre, in arcseconds. It is computed with the Vincenty formula (through Astropy), which is accurate at every separation, unlike the law of cosines below an arcsecond or the haversine form near the antipode. One value is kept per broker, because the brokers report different positions for the same object: ALeRCE a mean over the detections, ANTARES its locus position, Fink the position of the alert row its search returns, Lasair the mean ZTF position or Rubin's `diaObject` position. Fink's and Lasair's own separations stay in the receipts but are not used, since they start from positions the other brokers do not share.

Details: [Distance from the cone centre](cone_distance.md).

### 3.2 Searches at declination zero

ALeRCE answers a cone search whose declination is exactly 0 with the whole sky. The C14 capture found this: cells centred at declination 0.0 returned the global listing byte for byte, while cells at 2.4° and 4.8° were answered normally. Alertissimo therefore never sends a coordinate of exactly 0 to ALeRCE (it sends 10⁻⁶ degrees, about 4 milliarcseconds), and it refuses any cone answer that holds a row beyond the radius, so that such an answer cannot pass for a result.

Code: `alertissimo/data_layer/execution/executor.py`.

## 4. Gravitational-wave events

### 4.1 Credible regions are computed by Alertissimo

A position is inside the 90% credible region of an LVK sky map when it lies in the smallest set of map tiles that together hold 90% of the probability; its credible level is the probability held by the smallest such region that contains it. Alertissimo computes credible levels itself, with astropy-healpix on the multi-order map bytes retained with each notice. A tile's credible level counts the tile itself and every tile at least as dense, so a tile at the edge of the region is included whole and tiles of equal density are treated alike. The program states the level (`at 90%`, R2); no default is assumed.

Relying on a broker's own sky-map handling was set aside: brokers differ in how they read the maps and at which level, and the result would then depend on the broker. Fink on Rubin, which offers a search by sky map, has its answers tested again locally.

GCN 39228 states that the two candidates ZTF published for S250206dm lie inside the 95% region of the map ZTF used. Alertissimo's levels agree: 0.936 and 0.308 in that map, and 0.976 and 0.686 in the later offline map, which puts the first candidate outside. The tests fix these levels to three decimals.

Code: `alertissimo/data_layer/transforms/skymap.py`. Details: [language reference](language.md#8-gravitational-wave-events-and-sky-maps).

### 4.2 Which map, and retracted events

An event's map is revised as LVK's analyses progress. Without a file name, a match uses the latest map; a program can pin one map by file name and version, or take the map current at a given time with `as of`, which repeats a search as it would have run on the night (R3). The receipt records the version and checksum of the map used. The choice changes results: for S250206dm, ZTF17aaauuaw lies at credible level 0.905 in the map ZTF used and 0.962 in the later offline map, so it is kept by a 95% match on the first and dropped on the second.

A retracted event is left out, with a note (R4).

### 4.3 Searching a region for counterparts

When the optical side of a match is open, Alertissimo chooses a route per broker. A broker that declares a search by sky map receives the map (today Fink on Rubin). Otherwise the region is covered with the broker's cone searches, provided at most 50 cones of the broker's largest radius suffice (R6). Otherwise Alertissimo asks for the objects detected in the time window and tests their credible levels itself. The result names the route.

The cover is greedy: on a grid of HEALPix cells at order 7, it repeatedly places the cone that covers the most uncovered cells, and counts a cell only when the whole cell lies inside a cone, so that no part of the region is missed. The first version put one cone on every cell at an order chosen with a loose bound, and needed about ten times as many cones; on S250206dm's 90% region at a 5° radius the greedy cover needs 23 cones for the offline map, 38 for the map ZTF used and 57 to 90 for the earlier maps. The cap of 50 was set on these measurements: it admits the later maps of a well-localized event, where cones are efficient, and sends the early, wide maps to the time window, where many cones would cost more than a time-bounded search.

An optimal cover would need fewer cones still. An ideal packing of circles, which no real cover reaches, would need about 9 and 14 cones for the two later maps, so the greedy cover is within about three times that bound; it was chosen because it is simple and deterministic, and a better cover can replace it without changing any program.

Code: `alertissimo/orchestration/matching/skymap.py`, `alertissimo/data_layer/transforms/skymap.py`, `skymap_max_cones` in `policy.yaml`.

### 4.4 What is not used yet

LVK sky maps also give a distance for each direction. Conditions on distance, which would allow a three-dimensional test against a galaxy's redshift, are left for after the freeze (R7). `monitor live` on events, which needs credentials for GCN's streaming service, is also left for after the freeze (R5); `monitor batch` repeats an event search on a schedule.

### 4.5 Only what reaches the public brokers

Alertissimo reads the public brokers, which receive the public alert streams. It cannot see a survey's own targeted follow-up. The two candidates ZTF published for S250206dm (GCN 39228) were found in targeted 300-second exposures, and on 30 and 31 December 2026 neither ALeRCE (on both of its ZTF services), nor Fink, nor Lasair held them. Nor did they hold ZTF23aamnpce, the candidate ZTF published for GW230529 (GCN 33900), although ZTF observed part of that event's region in its public survey. A search through Alertissimo for counterparts of such events finds only objects from the public survey, and a result with none does not mean the region held none.

## 5. Searches and completeness

### 5.1 Searches that stop before they finish

A search that has to check objects one by one, newest first, until N of them pass a condition, can reach its call budget first. It then returns the objects it found, with a note such as "scanned the 1,000 newest objects; 4 passed" (D1), rather than failing or silently returning fewer. A run warns at 200 evidence calls and fails at 1,000. A search that stopped early never establishes that an object is absent.

Code and settings: `alertissimo/data_layer/execution/policy.yaml`.

### 5.2 Several brokers, one survey

A search across several brokers makes one call per broker and survey and merges the objects within each survey only. Values are never fused: each broker's records stay separate, and each object records which brokers found it. An evidence call that fails leaves that object's answer unknown, with a warning; if a route fails for every candidate, the run fails.

Details: [discovery](discovery_integration.md).

## 6. Credit

A run credits every source it relied on: every call that received an answer, including an empty answer, an error response and the calls made for candidates a later step removed; everything the answered route declares it delivers, whether or not the program read it; and local work recorded on the run, such as sky-map computations, which credit HEALPix, astropy-healpix and the map's producer. LVK runs credit the collaboration and the detectors named in the notices. Alertissimo prefers to credit too much rather than too little, because it cannot know which records a reader will rely on. Sources whose identity has not been established are recorded with the reason, not guessed.

Details: [Citing a run](citing.md).

## 7. The data Alertissimo is tested on

### 7.1 Captures from the brokers

Alertissimo's tests replay real answers captured from the brokers and from GraceDB, with the capture scripts, their dates and the checksums of every response kept beside the data. A test that depends on a broker's behaviour is written against such a capture, not against a hand-made answer, wherever a capture is possible.

Details: `scripts/evidence/README.md`.

### 7.2 Objects for the gravitational-wave replay

The end-to-end test of gravitational-wave matching (C14) needs objects that a match should keep and objects it should drop. ZTF's published candidates for S250206dm and GW230529 are not in the public brokers (4.5), so the objects are public ZTF objects chosen by rules stated in the capture script, so that anyone can repeat the choice: the earliest object first detected within 2 days after the merger inside the 95% region of both the pinned and the latest map; the earliest inside the pinned map's region only; the object outside both regions nearest the pinned map's boundary; and an object inside both regions first detected before the merger and detected again within 2 days after it. Each choice is confirmed on the object's light curve. The objects nearest a boundary were preferred, so that the test is as strict as the data allow.

For GW230529, ZTF's public survey had not observed the zones outside the region within 2 days, so the capture uses S250206dm for the objects outside and inside the pinned map only. The two events together give one object of each kind.

Code: `scripts/evidence/capture_gw_candidates.py`; data: `tests/fixtures/gcn/c14`.
