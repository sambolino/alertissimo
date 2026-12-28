# GraceDB capture for P14 (events and sky maps)

Captured at **2026-12-28T14:39:55Z** from `https://gracedb.ligo.org/api/` with `scripts/evidence/capture_gracedb.py`, anonymously; GraceDB serves only publicly released data without authentication.
Notices and sky maps are gzip-compressed with a fixed timestamp; checksums and sizes are those of the raw responses, and `manifest.json` lists every request. A sky map identical to the map embedded in its notice is not stored twice.

| Superevent | Notice | Created | VOEvent | Sky map named | Embedded map is that file |
|---|---|---|---|---|---|
| S250206dm | preliminary,0 | 2025-02-06T21:26:02Z | S250206dm-1-Preliminary.xml,0 | bayestar.multiorder.fits,0 | yes |
| S250206dm | preliminary,1 | 2025-02-06T21:30:51Z | S250206dm-2-Preliminary.xml,0 | bayestar.multiorder.fits,1 | yes |
| S250206dm | initial,0 | 2025-02-06T21:49:20Z | S250206dm-3-Initial.xml,0 | bayestar.multiorder.fits,1 | yes |
| S250206dm | update,0 | 2025-02-06T23:39:40Z | S250206dm-4-Update.xml,0 | Bilby.multiorder.fits,0 | yes |
| S250206dm | update,1 | 2025-02-07T00:02:48Z | S250206dm-5-Update.xml,0 | Bilby.multiorder.fits,0 | yes |
| S250206dm | update,2 | 2025-02-07T02:46:08Z | S250206dm-6-Update.xml,0 | Bilby.multiorder.fits,1 | yes |
| S250206dm | update,3 | 2025-02-08T11:06:27Z | S250206dm-7-Update.xml,0 | Bilby.offline1.multiorder.fits,0 | yes |
| S251017di | earlywarning,0 | 2025-10-17T21:08:17Z | S251017di-1-EarlyWarning.xml,0 | bayestar.multiorder.fits,0 | yes |
| S251017di | retraction,0 | 2025-10-17T21:19:21Z | S251017di-2-Retraction.xml,0 | — | — |
| S251028cu | preliminary,0 | 2025-10-28T20:15:29Z | S251028cu-1-Preliminary.xml,0 | bayestar.multiorder.fits,0 | yes |
| S251028cu | preliminary,1 | 2025-10-28T20:20:03Z | S251028cu-2-Preliminary.xml,0 | bayestar.multiorder.fits,1 | yes |

| Search | Pages | Superevents |
|---|---:|---|
| `S250206*` | 1 | S250206ea, S250206dm, S250206dg, S250206ct, S250206cg, S250206bp, S250206ax, S250206aj, S250206z, S250206m, S250206i |
| `t_0: 1422826000 .. 1422999000` | 1 | S250207da, S250207cz, S250207bv, S250207bu, S250207bs, S250207bp, S250207bg, S250207bd, S250207bb, S250207az, S250207ao, S250207aa, S250207x, S250207r, S250207n, S250206ea, S250206dm, S250206dg, S250206ct, S250206cg, S250206bp, S250206ax, S250206aj, S250206z, S250206m, S250206i, S250205eq, S250205ee |

## Checksums (raw responses)

```text
998cbee4c353f2f92f6e88112fc109c0804a99385aa9105aabfeafa91cee4a5f       2813  200  S250206dm/superevent.json
b1a851f4ffbc88a0b668860d7a7914b70eba5206507fbfb960f4fac6da6fd776      10454  200  S250206dm/files.json
0ca4949c23052f4f90f1817bcf66da429a899fc9684ba02eb57dd1822d47aaf8       6203  200  S250206dm/voevents/S250206dm-1-Preliminary.xml_v0
27dd4740461fab02fdf4b59b478844a55747fc979aee2c6fb21b05b82a6c27e6       6434  200  S250206dm/voevents/S250206dm-2-Preliminary.xml_v0
859c71938764351d9e3b7822e6ca975d90f48cc2d6f799b57ecaa4cd12e52bc9       6495  200  S250206dm/voevents/S250206dm-3-Initial.xml_v0
db53948670785e6e4642ca4b7d3c5d89c92f242a96906c39e47a71b9bd389058       6572  200  S250206dm/voevents/S250206dm-4-Update.xml_v0
9fd9a7b70f884c1524e7d416570ba8337614cb8189c8f2d44590aa4e695882d6       6668  200  S250206dm/voevents/S250206dm-5-Update.xml_v0
d6408f114e8262091dc69c03affc0457c1983dc55fd1df91a6716c9005094003       6750  200  S250206dm/voevents/S250206dm-6-Update.xml_v0
dc7a656f3640e3a10c19a34d4eeea5ec7200a62571dbf77d20b453afc68fca99       6842  200  S250206dm/voevents/S250206dm-7-Update.xml_v0
aee11058a6c2229f5465fdf3a39a94ba1b001107cb1436721a7b88cb78fd538f    1037433  200  S250206dm/notices/S250206dm-preliminary.json_v0.gz
615db0e9c2ab068801881f29bbc36155c3ed901a659f6e38f2f051586b270c04    1037465  200  S250206dm/notices/S250206dm-preliminary.json_v1.gz
8962fdbd7c593761725ef33b9929360ba699dd045d73d2e97ca19a953a089de8    1037461  200  S250206dm/notices/S250206dm-initial.json_v0.gz
9255f5c0c21bdda5ff721cf81ec1b0404dba528d58b05e4c5d2173ad0bee3c92    1160340  200  S250206dm/notices/S250206dm-update.json_v0.gz
a24c4f69fc1a4309ff57b5d3b9d5dd321e34901f0afa36acc675dff6a4e1b49c    1160354  200  S250206dm/notices/S250206dm-update.json_v1.gz
dfe77f7fa1fc9ac4eb75c7706a4237d3fb4ab01e07851e5a3c1b9fe185e65cc1    1160354  200  S250206dm/notices/S250206dm-update.json_v2.gz
2eaa0c3ec190deb30a7560bbb18947d3ba26cf8d678f8ab550ebe87ddef4c8fe    1160355  200  S250206dm/notices/S250206dm-update.json_v3.gz
42af41f65296f7e60d2e4fd791fdb67c8add438be7270c1a3ce00cf362f24e4a     869760  200  (not stored: https://gracedb.ligo.org/api/superevents/S250206dm/files/Bilby.multiorder.fits,0)
8d5cd2ea241b1410cbb246a4d97ee131e5cde97cd7c8176350e186d8c4026f76     869760  200  (not stored: https://gracedb.ligo.org/api/superevents/S250206dm/files/Bilby.multiorder.fits,1)
01d55242e7a874418a1bdbed81ffe1f0e21dc5da4980e7eddb694513d76b5b15     869760  200  (not stored: https://gracedb.ligo.org/api/superevents/S250206dm/files/Bilby.offline1.multiorder.fits,0)
14e55e9626de9cbe103955a1235030b72c62aceb64a892fc9cab3a48414ff86b     777600  200  (not stored: https://gracedb.ligo.org/api/superevents/S250206dm/files/bayestar.multiorder.fits,0)
86e3cffb412d031ee45e729cdd6fe5605ea792a176c7a259084d9de24f5a37ad     777600  200  (not stored: https://gracedb.ligo.org/api/superevents/S250206dm/files/bayestar.multiorder.fits,1)
6658ccd17750e3a430d2160a9e1a3bdb4d3ea64b5a8e313e3bbb87ba37282e05       2324  200  S251017di/superevent.json
10ce36e8a2a61609e62f1307f55ce43ca7406199aeaedc560c7fe1a3c3ffdb43       3744  200  S251017di/files.json
f155943c00ef5b6476672fd46a3887124fa243fcec361ec1c88890a4fb678680       6215  200  S251017di/voevents/S251017di-1-EarlyWarning.xml_v0
b9e43bce04788fa9df8ca1041d925895f65f1aed8992c8f9121a0d8e48fdaf33       2656  200  S251017di/voevents/S251017di-2-Retraction.xml_v0
732511305db37c9083131e7d15eb8ee48c8bd851858829aa67311d42de876c17    1037428  200  S251017di/notices/S251017di-earlywarning.json_v0.gz
ed76db355a707e0d188515f7aafbf89460f42285a3944ca3cd7662a88a405afd        214  200  S251017di/notices/S251017di-retraction.json_v0.gz
a329d85b02c991e1eef8ddafce1b53afa3d5dbc31f1a9d1d069916143d5d4b85     777600  200  (not stored: https://gracedb.ligo.org/api/superevents/S251017di/files/bayestar.multiorder.fits,0)
e9ee77a6c56a95cf44328383c78476e13ada7961e8238f8df84af9f731a1fb81       2349  200  S251028cu/superevent.json
217dcce56edd99cd0315a9ff9ea31d3f4bc7d3ee8589ce38dcb06f3f734ca9ad       4004  200  S251028cu/files.json
95f5bc86e6d33f25ba6b1b7c362220c50ba1867b87212a7cc55e79e6bfca3295       6118  200  S251028cu/voevents/S251028cu-1-Preliminary.xml_v0
11138c40fdfdaaa1070cfd141bb3ae6fec8e0d3a04a93f32d0268e331231c935       6317  200  S251028cu/voevents/S251028cu-2-Preliminary.xml_v0
c6d3bbff82b1a48ebf3a15d58d08f345a040fb82637b0312efa0a58ae22bf0ba    1037427  200  S251028cu/notices/S251028cu-preliminary.json_v0.gz
774d364828dcf41bd7a3cf37ad2757d5faf8285c98326a37e4d1b16fdec5419d    1037427  200  S251028cu/notices/S251028cu-preliminary.json_v1.gz
d36549bbb28c95d07dd552ded5653bf7ddb340e0a8890bd9748079b93f9eb3af     777600  200  (not stored: https://gracedb.ligo.org/api/superevents/S251028cu/files/bayestar.multiorder.fits,0)
d36549bbb28c95d07dd552ded5653bf7ddb340e0a8890bd9748079b93f9eb3af     777600  200  (not stored: https://gracedb.ligo.org/api/superevents/S251028cu/files/bayestar.multiorder.fits,1)
a672f096c278466b3aabd24064bc9dc4fd3d8ff6c73a0996b6f6008d7420e52f      26963  200  searches/S250206__p1.json
eb1678979d65048d9b8015d389b26ba918ece921c459c86c348e4cf232638b53      68430  200  searches/t_0__1422826000_.._1422999000_p1.json
```
