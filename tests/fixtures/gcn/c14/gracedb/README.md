# GraceDB capture for P14 (events and sky maps)

Captured at **2026-12-31T01:47:38Z** from `https://gracedb.ligo.org/api/` with `scripts/evidence/capture_gracedb.py`, anonymously; GraceDB serves only publicly released data without authentication.
Notices and sky maps are gzip-compressed with a fixed timestamp; checksums and sizes are those of the raw responses, and `manifest.json` lists every request. A sky map identical to the map embedded in its notice is not stored twice.

| Superevent | Notice | Created | VOEvent | Sky map named | Embedded map is that file |
|---|---|---|---|---|---|
| S230529ay | preliminary,0 | 2023-05-29T18:15:26Z | S230529ay-1-Preliminary.xml,0 | bayestar.multiorder.fits,0 | yes |
| S230529ay | preliminary,1 | 2023-05-29T18:20:15Z | S230529ay-2-Preliminary.xml,0 | bayestar.multiorder.fits,1 | yes |
| S230529ay | initial,0 | 2023-05-29T18:27:30Z | S230529ay-3-Initial.xml,0 | bayestar.multiorder.fits,1 | yes |
| S230529ay | update,0 | 2023-05-29T19:51:36Z | S230529ay-4-Update.xml,0 | Bilby.multiorder.fits,0 | yes |
| S230529ay | update,1 | 2023-07-06T14:09:33Z | S230529ay-5-Update.xml,0 | Bilby.offline0.multiorder.fits,0 | yes |

## Checksums (raw responses)

```text
d5d8528146213d4e11c829048a182207401a395697c8d22304f0446b39ce6c8e       2535  200  S230529ay/superevent.json
a7ebf45cf51fd5c88cb87e35960017c5ffadaa2c63492c11a2a534ced5b14163       8386  200  S230529ay/files.json
aa94df40f753dff3d568020c210a55cbbfdc24159bc8a85bd21b723ac502780e       6144  200  S230529ay/voevents/S230529ay-1-Preliminary.xml_v0
f2b58b8f2e88b8009e826b3158f7142dec55ccec25e321f75692eed76b943076       6343  200  S230529ay/voevents/S230529ay-2-Preliminary.xml_v0
7275dff38c2e67e310c538fc7200d1e32cdfef93937b47340b6cf3fd7f66c6e6       6404  200  S230529ay/voevents/S230529ay-3-Initial.xml_v0
10d9a5665d11da33eb3296b01ce6e6cae3a98981fc78c45435b650a048863f67       6497  200  S230529ay/voevents/S230529ay-4-Update.xml_v0
240f74d6e76e0d7eb807e04349987a22eeee580da15067e6cad1dd62b4565862       6586  200  S230529ay/voevents/S230529ay-5-Update.xml_v0
48c90a4779ab21950c9bc6612c10c7a63612f859bc864345b3d0159c7c698bdb    1037459  200  S230529ay/notices/S230529ay-preliminary.json_v0.gz
a4e4a3c90ce2a88fc7a3cc9932f088517a87b5c33dc62e64bf9c12123767631c    1037459  200  S230529ay/notices/S230529ay-preliminary.json_v1.gz
21af5cf07052542b1295fbde8d66152138a8220425103093f7a05cbf3a2bde36    1037455  200  S230529ay/notices/S230529ay-initial.json_v0.gz
f160699a358f257b49286deb474701d55fde7d6804f21b24c2cb4b94efb0d906     914590  200  S230529ay/notices/S230529ay-update.json_v0.gz
74b5e72a3bf02bbe7dbab4128295928365a6f652e9722371c7f8b1e04b023ca0     914588  200  S230529ay/notices/S230529ay-update.json_v1.gz
bbc3fccb365796a15288d84c8b5d0d9a624babd77bcf43ae78de52a2530e1ef6     685440  200  (not stored: https://gracedb.ligo.org/api/superevents/S230529ay/files/Bilby.multiorder.fits,0)
1f2fb1cf846ef969046a753cbc2b42511bad7293cb97643d6d72f382a995d257     685440  200  (not stored: https://gracedb.ligo.org/api/superevents/S230529ay/files/Bilby.offline0.multiorder.fits,0)
3dba55476128aeb3ad395ad6f8b194372a01a1b5767ad2fb322384e5faf21290     777600  200  (not stored: https://gracedb.ligo.org/api/superevents/S230529ay/files/bayestar.multiorder.fits,0)
3dba55476128aeb3ad395ad6f8b194372a01a1b5767ad2fb322384e5faf21290     777600  200  (not stored: https://gracedb.ligo.org/api/superevents/S230529ay/files/bayestar.multiorder.fits,1)
```
