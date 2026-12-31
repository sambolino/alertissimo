# ALeRCE/ZTF capture for the end-to-end replay of S230529ay (C14)

Captured at **2026-12-31T01:48:10.871751+00:00** with `scripts/evidence/capture_gw_candidates.py` at commit `92a37a2c0043f91f8a71634ce57effaeeb502a68`, anonymously, through the ALeRCE client 2.4.0. The event's notices and sky maps come from the GraceDB capture next to this one and are not stored again; the script's docstring states the rules that chose the objects.

ZTF's published candidates (GCN 33900): ZTF23aamnpce not found in ALeRCE. A candidate found in ALeRCE joins the replay.

The merger time is MJD 60093.760425 (UTC). Credible levels are those of the first detection's position, in the pinned map `Bilby.multiorder.fits,0` and in the latest map `Bilby.offline0.multiorder.fits,0`; the map current as of 2023-05-29T19:52Z is the pinned map.

| Object | Role | First measurement | First detection | Detections | Limits | Level, pinned | Level, latest |
|---|---|---|---|---:|---:|---:|---:|
| ZTF18aaeuutz | first detected after the merger, inside both regions | non-detection at MJD 60065.228 | MJD 60094.181 | 19 | 161 | 0.846 | 0.834 |
| ZTF23aajgzkt | control: inside both regions, first detected before the merger | non-detection at MJD 60050.172 | MJD 60073.184 | 4 | 11 | 0.878 | 0.846 |

Pairs each program gave, and the pairs expected under each reading of `first optical.measurement` (D18 chose the first detection):

| Map | Pairs | Expected, first measurement of any kind | Expected, first detection |
|---|---|---|---|
| pin | ZTF18aaeuutz | none | ZTF18aaeuutz |
| latest | ZTF18aaeuutz | none | ZTF18aaeuutz |
| as_of | ZTF18aaeuutz | none | ZTF18aaeuutz |

No object qualified for: pin_only, outside. The searches and light curves read for them are under selection/; an empty cone means ZTF's public data hold no object first detected there within 2 days after the merger.

Notes of the pinned run:

- first counts detections as alerce reports them; 172 upper limits skipped

The program, with the map pinned:

```dsl
objects ZTF18aaeuutz, ZTF23aajgzkt from ztf via alerce as optical
event S230529ay from lvk via gcn as merger
match merger, first optical.measurement as a
  where a inside merger.skymap "Bilby.multiorder.fits,0" at 95%
    and a within 2d after merger
```

## Checksums (raw responses)

```text
09fb619ad9635a1cdb0e1c85a0dad72ccfb84254243f8a0c7dfb35d7b87184bb         98    0  selection/candidates/ZTF23aamnpce.body
d45d523831a70fed1f42fe1749326ba827927a3b78138f07c3f32435f50dcc53      95683  200  selection/first_detected_after_merger_p1.json
6079fa05c3142628e107512afa2c2ee6b6adad05ab5e1610493fdfa03c022aee      95884  200  selection/first_detected_after_merger_p2.json
76a5188c5333bb36894bf30f24424b29fca990520664a4a03567f6fb4513e4dc      95741  200  selection/first_detected_after_merger_p3.json
c99701ed9f944c946fde10c7cce90672737631dd8683eb7b2506967bc5704e76      96095  200  selection/first_detected_after_merger_p4.json
540527f0b10d81ddfc71744b6e0b4227dbbd784b520624bae9db16ffe6b87116      95918  200  selection/first_detected_after_merger_p5.json
d2af84f5a1ed7161fa6def56aa8e3653757cfe5eb1dfedab62db48181e81adc6      95730  200  selection/first_detected_after_merger_p6.json
123a59c61205151ddd233119b2a021ed102a6437722535db373a9f77be8c7eea      95819  200  selection/first_detected_after_merger_p7.json
436c27423711219595defc8a52ba5540fad39587f098a9a6ee5113c8832b043b      96170  200  selection/first_detected_after_merger_p8.json
046f47e12377890aa72f8f43442f90a3fddf004c6a29c42f9fe78c736e040292      96031  200  selection/first_detected_after_merger_p9.json
cdec82b153d6e1479dd0f5944cbf10148c380940144f18a531fea2e0e3168540      95836  200  selection/first_detected_after_merger_p10.json
2c262257176b48b8cc45167857b839f00efc3735bd51e9213209624bbba14d00      25878  200  selection/lightcurves/ZTF18aaeuutz.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/pin_only_cell257_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/pin_only_cell256_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/pin_only_cell1365_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/pin_only_cell1721_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/pin_only_cell1349_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/pin_only_cell2543_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/pin_only_cell1348_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/pin_only_cell2542_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/outside_cell1710_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/outside_cell1707_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/outside_cell1709_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/outside_cell1706_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/outside_cell1708_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/outside_cell1720_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/outside_cell1705_p1.json
31c30ea4acc860358cf840f997ed98cae5e8a25433956397f3f06fc4243d78c0        108  200  selection/outside_cell2559_p1.json
cb5fed7c01dffcff6c011ed9427ca5aae7d719a9534634b3d02ae675721f6d4a      30481  200  selection/before_r1800_p1.json
6bb8629ddac42a5fcb9fe565b5bf02b52f89a779d4c9217589ce5d62912602da       3930  200  selection/lightcurves/ZTF23aabjxym.json
ca70094cede6c668bfb6f814d6576af69f03038f245b1363690e0762b585c2cc       6818  200  selection/lightcurves/ZTF17aaayxtm.json
87ce0206926836403e0569aca7a9e5888feed2dd83bdea63607d93763bdd4c35       9992  200  selection/lightcurves/ZTF22abzzzyz.json
920c84f4995b48c76437cb2685c5a44097ee83e9e6e52ae4ea66000c89b55d66       4447  200  selection/lightcurves/ZTF18aaeuudc.json
36ecaf9a4b1f656b49957c0a35a10de4b7fec97a1e88826c70c9b715e7f5a012       8820  200  selection/lightcurves/ZTF17aaayxtv.json
8c451e9bdef566d043f66ca00a64a07406787fb42f346ad9eb9286f09d8e11e5     110938  200  selection/lightcurves/ZTF22abrphfb.json
a41ebcdbb6dc6a97c8cbfd3969e4b9dbb946431adc4cef63f4262e2bd9dcf743       6784  200  selection/lightcurves/ZTF22abpfjpu.json
c28449de47b426d1febddb128056870a08e9b19d5d7e4d3df51d78af16bffd80       5632  200  selection/lightcurves/ZTF17aaakvss.json
f50dbf0d2fef52adc4b0cd9a6bcce58eb08b36ffb0740b37bc1ffe84c6d7f497       8318  200  selection/lightcurves/ZTF18aaeuecg.json
e314e8f4c595ecc5cd1861123076b49d2d61b9541fdaf17956f5be51569c2c1e      15781  200  selection/lightcurves/ZTF18aaeutxo.json
a4eede709e8816e2ed983be552f68d5f6cc71af9629350c7281a1c40d75db51b      91225  200  selection/before_r3600_p1.json
2b92b69c1071dfd6dfb5c1c1a9ffa106a33b7f67bd900b9e0ee252bcac73c6d4       4450  200  selection/lightcurves/ZTF23aajgyzn.json
b3e8bf4e381a9ed2e3bb9363abec1882c315bc17a3a5681910a53f4504251e1d      29870  200  selection/lightcurves/ZTF23aaddhpd.json
8f00e82c5691a82f9ad0cd72b88ab9b1965d9cead5ba81e5c8254a0af2f348c2       5060  200  selection/lightcurves/ZTF23aackkao.json
216ba62ec8292a0da93aae0759bacc53d352b85f3af2208c1a10ccc4373213df       9086  200  selection/lightcurves/ZTF18aaeuejk.json
f96b18d6ae7a7ad01ee735fe7d29ba0c3cdf420e47ea053ecf7e43914cfaffcc       5035  200  selection/lightcurves/ZTF23aaauokd.json
8501a0db34d6d5f8dff5016e46c20741e97072313c44e4bae6419feb48a69db7       4225  200  selection/lightcurves/ZTF23aaauomt.json
a65b726300a2c309234a5aa82555a299b3a2932487b68a70e6031ffd69d41101       4476  200  selection/lightcurves/ZTF21achtrtu.json
4547351d95359f2f816eeb3a7f97f0af0644694fba5479a68ca20e8ed9c52e98       6812  200  selection/lightcurves/ZTF17aaayxud.json
682576a9be4c467a270eb1df6a6294266c049a24c9b3676b2056410a2f05c063     111303  200  selection/before_r7200_p1.json
95d300c82c3cb292c9fae329b01b3bfa071bd8d0a853c0149aa17d2740077bf8     110867  200  selection/before_r7200_p2.json
8d4649a3dcc715c35a15c5304c748c2d6c0af3054a2443f423b9a1d1864347e1      86968  200  selection/before_r7200_p3.json
85d56ac0655871a22250e29051e7bfccb8d9e944bedbcf7b76e0a7a0e338a4f6       3478  200  selection/lightcurves/ZTF23aajgzfe.json
3b2931217ec4402b6379b15da7bcfce3b37ff3dc2db7caf91c1aa9467c0478d4       3705  200  selection/lightcurves/ZTF23aaiybui.json
6ee3e5e61a91d62d99710a78fc1f473c82351d4be1b8fea96b6ca71d9f85b321       3684  200  selection/lightcurves/ZTF23aajgzkt.json
a7163703cc005775262d0b5e5acb7031b5795e6dc9d0925d5cf5633f2192a67c        510  200  alerce/query_object/ZTF18aaeuutz.json
6cac27219d94f226bb87f881c53d09afa185a12e5323dc4ec0d2d82763acf0af        480  200  alerce/query_object/ZTF23aajgzkt.json
2c262257176b48b8cc45167857b839f00efc3735bd51e9213209624bbba14d00      25878  200  alerce/query_lightcurve/ZTF18aaeuutz.json
6ee3e5e61a91d62d99710a78fc1f473c82351d4be1b8fea96b6ca71d9f85b321       3684  200  alerce/query_lightcurve/ZTF23aajgzkt.json
```
