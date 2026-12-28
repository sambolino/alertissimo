# GraceDB capture for P14 (events and sky maps)

Captured at **2026-12-28T14:14:05Z** from `https://gracedb.ligo.org/api/` with `scripts/capture_gracedb.py`, anonymously; GraceDB serves only publicly released data without authentication.
Files above 256 KB, every notice and every sky map are gzip-compressed with a fixed timestamp; checksums and sizes are those of the raw responses. `manifest.json` has every request.

| Superevent | Notices | Sky maps |
|---|---|---|
| S250206dm | preliminary,0, preliminary,1, initial,0, update,0, update,1, update,2, update,3 | none |
| S251017di | earlywarning,0, retraction,0 | none |
| S251028cu | preliminary,0, preliminary,1 | none |

| Search | Pages | Superevents |
|---|---:|---|
| `S250206*` | 1 | S250206ea, S250206dm, S250206dg, S250206ct, S250206cg, S250206bp, S250206ax, S250206aj, S250206z, S250206m, S250206i |
| `t_0: 1422826000 .. 1422999000` | 1 | S250207da, S250207cz, S250207bv, S250207bu, S250207bs, S250207bp, S250207bg, S250207bd, S250207bb, S250207az, S250207ao, S250207aa, S250207x, S250207r, S250207n, S250206ea, S250206dm, S250206dg, S250206ct, S250206cg, S250206bp, S250206ax, S250206aj, S250206z, S250206m, S250206i, S250205eq, S250205ee |

## Checksums (raw responses)

```text
998cbee4c353f2f92f6e88112fc109c0804a99385aa9105aabfeafa91cee4a5f       2813  200  S250206dm/superevent.json
b1a851f4ffbc88a0b668860d7a7914b70eba5206507fbfb960f4fac6da6fd776      10454  200  S250206dm/files.json
aee11058a6c2229f5465fdf3a39a94ba1b001107cb1436721a7b88cb78fd538f    1037433  200  S250206dm/notices/S250206dm-preliminary.json_v0.gz
615db0e9c2ab068801881f29bbc36155c3ed901a659f6e38f2f051586b270c04    1037465  200  S250206dm/notices/S250206dm-preliminary.json_v1.gz
8962fdbd7c593761725ef33b9929360ba699dd045d73d2e97ca19a953a089de8    1037461  200  S250206dm/notices/S250206dm-initial.json_v0.gz
9255f5c0c21bdda5ff721cf81ec1b0404dba528d58b05e4c5d2173ad0bee3c92    1160340  200  S250206dm/notices/S250206dm-update.json_v0.gz
a24c4f69fc1a4309ff57b5d3b9d5dd321e34901f0afa36acc675dff6a4e1b49c    1160354  200  S250206dm/notices/S250206dm-update.json_v1.gz
dfe77f7fa1fc9ac4eb75c7706a4237d3fb4ab01e07851e5a3c1b9fe185e65cc1    1160354  200  S250206dm/notices/S250206dm-update.json_v2.gz
2eaa0c3ec190deb30a7560bbb18947d3ba26cf8d678f8ab550ebe87ddef4c8fe    1160355  200  S250206dm/notices/S250206dm-update.json_v3.gz
6658ccd17750e3a430d2160a9e1a3bdb4d3ea64b5a8e313e3bbb87ba37282e05       2324  200  S251017di/superevent.json
10ce36e8a2a61609e62f1307f55ce43ca7406199aeaedc560c7fe1a3c3ffdb43       3744  200  S251017di/files.json
732511305db37c9083131e7d15eb8ee48c8bd851858829aa67311d42de876c17    1037428  200  S251017di/notices/S251017di-earlywarning.json_v0.gz
ed76db355a707e0d188515f7aafbf89460f42285a3944ca3cd7662a88a405afd        214  200  S251017di/notices/S251017di-retraction.json_v0.gz
e9ee77a6c56a95cf44328383c78476e13ada7961e8238f8df84af9f731a1fb81       2349  200  S251028cu/superevent.json
217dcce56edd99cd0315a9ff9ea31d3f4bc7d3ee8589ce38dcb06f3f734ca9ad       4004  200  S251028cu/files.json
c6d3bbff82b1a48ebf3a15d58d08f345a040fb82637b0312efa0a58ae22bf0ba    1037427  200  S251028cu/notices/S251028cu-preliminary.json_v0.gz
774d364828dcf41bd7a3cf37ad2757d5faf8285c98326a37e4d1b16fdec5419d    1037427  200  S251028cu/notices/S251028cu-preliminary.json_v1.gz
a672f096c278466b3aabd24064bc9dc4fd3d8ff6c73a0996b6f6008d7420e52f      26963  200  searches/S250206__p1.json
eb1678979d65048d9b8015d389b26ba918ece921c459c86c348e4cf232638b53      68430  200  searches/t_0__1422826000_.._1422999000_p1.json
```
