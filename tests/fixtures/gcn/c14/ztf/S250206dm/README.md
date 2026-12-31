# ALeRCE/ZTF capture for the end-to-end replay of S250206dm (C14)

Captured at **2026-12-31T01:50:10.574789+00:00** with `scripts/evidence/capture_gw_candidates.py` at commit `92a37a2c0043f91f8a71634ce57effaeeb502a68`, anonymously, through the ALeRCE client 2.4.0. The event's notices and sky maps come from the GraceDB capture next to this one and are not stored again; the script's docstring states the rules that chose the objects.

ZTF's published candidates (GCN 39228): ZTF25aaffzpx not found in ALeRCE, ZTF25aaffyzc not found in ALeRCE. A candidate found in ALeRCE joins the replay.

The merger time is MJD 60712.892713 (UTC). Credible levels are those of the first detection's position, in the pinned map `Bilby.multiorder.fits,1` and in the latest map `Bilby.offline1.multiorder.fits,0`; the map current as of 2025-02-07T02:47Z is the pinned map.

| Object | Role | First measurement | First detection | Detections | Limits | Level, pinned | Level, latest |
|---|---|---|---|---:|---:|---:|---:|
| ZTF17aaauuaw | first detected after the merger, inside the pinned map's region only | non-detection at MJD 60685.187 | MJD 60714.322 | 3 | 23 | 0.905 | 0.962 |
| ZTF25aaidavh | control: first detected after the merger, outside both regions | non-detection at MJD 60706.180 | MJD 60714.322 | 5 | 18 | 0.959 | 0.994 |

Pairs each program gave, and the pairs expected under each reading of `first optical.measurement` (D18 chose the first detection):

| Map | Pairs | Expected, first measurement of any kind | Expected, first detection |
|---|---|---|---|
| pin | ZTF17aaauuaw | none | ZTF17aaauuaw |
| latest | none | none | none |
| as_of | ZTF17aaauuaw | none | ZTF17aaauuaw |

No object qualified for: inside, before. The searches and light curves read for them are under selection/; an empty cone means ZTF's public data hold no object first detected there within 2 days after the merger.

Notes of the pinned run:

- first counts detections as alerce reports them; 41 upper limits skipped

The program, with the map pinned:

```dsl
objects ZTF17aaauuaw, ZTF25aaidavh from ztf via alerce as optical
event S250206dm from lvk via gcn as merger
match merger, first optical.measurement as a
  where a inside merger.skymap "Bilby.multiorder.fits,1" at 95%
    and a within 2d after merger
```

## Checksums (raw responses)

```text
09fb619ad9635a1cdb0e1c85a0dad72ccfb84254243f8a0c7dfb35d7b87184bb         98    0  selection/candidates/ZTF25aaffzpx.body
09fb619ad9635a1cdb0e1c85a0dad72ccfb84254243f8a0c7dfb35d7b87184bb         98    0  selection/candidates/ZTF25aaffyzc.body
2fcc0db3d4536117dd04fd556d8317e7fa145340f8879f5ba63949b5f62728ef     108996  200  selection/first_detected_after_merger_p1.json
141e0bbab16fa071b456889e4bd3f2484bc8e7a7f43746edd0dba17047ae56c6     109606  200  selection/first_detected_after_merger_p2.json
e657de054ea32ad5b2f46e0622143e2b2f0be560013b67d5c1806e0020d78321     108470  200  selection/first_detected_after_merger_p3.json
8dfe522432d23bf8915eb7e474396dd67d2e9840f0133272cf513406c392a61d     107086  200  selection/first_detected_after_merger_p4.json
e7023b3b04f6fbdef73b3d7676721c0244a85e261cc17ce6aad5a31ce91d732a     107443  200  selection/first_detected_after_merger_p5.json
33a26258f7ed30a95a59d71386598041c8d15c8030c3e1e157a9dd91faf6e06a     107922  200  selection/first_detected_after_merger_p6.json
4f571a823182e0aa5722e22917b58bbd04c2c02b5d54e9dc2b36357fd8fd6766     106738  200  selection/first_detected_after_merger_p7.json
14ae0178f1d2d1469f17668d8121e5b1e509a5178525984a65214a83abb672d7     107802  200  selection/first_detected_after_merger_p8.json
d9453fa74567afa8b7fa8e8cd162820b8d00fdff67ead5c718281ad4589dcbc0     107917  200  selection/first_detected_after_merger_p9.json
e7fb23c201daf137035bd9b6b2f1142b4aece6623eba69f03521159303b35091     106991  200  selection/first_detected_after_merger_p10.json
d29ec99840411a55ed8d5984edf8ba92f1df7203ca510dfe32c3fb7cb57e9058       3930  200  selection/lightcurves/ZTF17aaauuaw.json
b33f5cc6d44b2eb775f75087082cc5493cf85370c61dac53582b6a9aa5a06e9a       4986  200  selection/lightcurves/ZTF25aaidavh.json
84d59cc951853f0db5b4db16028edb7b4d05471844fc86d942f9dd6e6f960b66      14626  200  selection/before_r1800_p1.json
984252b1ffb30015de46bf712cfca2692a9fe345c6cd572373a93a96a95637b2       4840  200  selection/lightcurves/ZTF24abrckhm.json
5586e9943f03f1e660661782323bbd2c5fa1f6e70302af7e4f4bb49115a26b33      17098  200  selection/lightcurves/ZTF19abriseu.json
6e7548a0e8dcd4834217bccebf6d88a6d1af4715bcb9dc722906e8e281d15054      12240  200  selection/lightcurves/ZTF19adeffjd.json
f157c8a99b4571337fe3327b43a57dcef265e751a45bb5bee32ca4a081d6a056      35878  200  selection/before_r3600_p1.json
f7798e5172d873f9367f5346e33942d28e5870bca6db9dd438d64ef471e788b7      14709  200  selection/lightcurves/ZTF24abqvqad.json
83894061abd41dd04127e78bd2b3e297508c92bcb1a5d5b5ab65199f0426b1aa       8033  200  selection/lightcurves/ZTF24aarmcaq.json
5d263de7dfcd0bdb1e58381abaacb7294c9da23c83b0e03ebbb34af46db610a4       4836  200  selection/lightcurves/ZTF24aarlsqu.json
0b8e821c670715210868aa40ae203286363cd329066fa9416e3058e4f7d355bd       4116  200  selection/lightcurves/ZTF24aarlqyq.json
b605fcf7d2b6f36188bc9f4c4e27d853896666b8b8a86ea1fcb21915606ec36c       5572  200  selection/lightcurves/ZTF24aaggpka.json
162d214ccc340871214edf676b6481ee82612d3e7bd335b09d3f96c7eea1b098     111799  200  selection/before_r7200_p1.json
e88eeee9e829b880f4b67a3a53d936155da292601e54fcc5d09aadce52579dc6      71662  200  selection/before_r7200_p2.json
8739bb6bee3d73bf469ea86bf9308dd660e5a1e1e719f30373253a86ce505faf       5660  200  selection/lightcurves/ZTF20abedkde.json
bee6ba056eb85d410f22150962b9590bbae56e728e2620beb15ee8fe91e2ef7b       4398  200  selection/lightcurves/ZTF25aadazkq.json
d451db29303091f7d72d3806631ee6c036ab36e637a513a71062b53e159da235       2302  200  selection/lightcurves/ZTF25aabvdkr.json
f6861d3ca77facf135234779c19e15e096ba42c30ec630dc20e55189a5e4e7d0       4411  200  selection/lightcurves/ZTF25aacekcb.json
fdaf878912ab0de4e93b6e4e42618e7db39c7444704bf83b531cb3e5e46dcf35       3876  200  selection/lightcurves/ZTF24aatcsys.json
4a6b3c89c4d01777bab2677cd42cf1163005649e9ba2083b1955d216edade447       3952  200  selection/lightcurves/ZTF19acymowy.json
6f0405ab82cf97c869cd8584b022e2d8f66e11fd59b68b6b28dec7fd15736993       4241  200  selection/lightcurves/ZTF24abxplgi.json
782544da0df5b50ba536113b1f570f877146850723e5181bd0925cb10e5fd703       8034  200  selection/lightcurves/ZTF22abozsqp.json
51c4e4d5a2509aeb57bda0bc48049f2cd4fc8d5fbe76fb0988246e630a358a47       4884  200  selection/lightcurves/ZTF24aatcsyw.json
0311779c03dbd3c7ef2a6770a40aac49e706016c4c451bc916d4deec4ea9bf23       2389  200  selection/lightcurves/ZTF22abozsrf.json
5dcba704b47d8b0526f3a9e0b14085d447b09583c27914e7dff329bac0ecd7ec        498  200  alerce/query_object/ZTF17aaauuaw.json
bcc0850ca1facd596f0286388591f7444b1154971ea08dca7e78d9266a5bf02c        509  200  alerce/query_object/ZTF25aaidavh.json
d29ec99840411a55ed8d5984edf8ba92f1df7203ca510dfe32c3fb7cb57e9058       3930  200  alerce/query_lightcurve/ZTF17aaauuaw.json
b33f5cc6d44b2eb775f75087082cc5493cf85370c61dac53582b6a9aa5a06e9a       4986  200  alerce/query_lightcurve/ZTF25aaidavh.json
```
