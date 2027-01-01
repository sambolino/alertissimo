# Distance from the cone centre

A search inside a radius (`inside`) asks what is near a position. The first thing to read in the answer is how far each object lies from that position: it separates the source being looked for from unrelated neighbours, and it is how a candidate is compared with a localization, such as a gamma-ray burst, neutrino or gravitational-wave error region, or with a host galaxy's position.

Only Fink returns such a distance itself, in degrees and from its own position. Alertissimo computes it for every broker, in one unit and with one formula, and keeps one value per broker, because the brokers report different positions for the same object. This chapter describes the computation, why it is done per broker, and how to read the result against positional uncertainty, with examples from the documentation captures. The [register of scientific decisions](science_decisions.md#31-distance-from-a-cone-centre) lists this choice beside the others.

## 1. What Alertissimo records

Each `inside` search adds, for every object and every broker that returned it, a record `summary@alertissimo:<broker>` with:

- `separation.total`: the angular distance in arcseconds from that broker's summary position of the object to the cone centre;
- `separation.reference`: the cone centre, as ICRS right ascension and declination in degrees;
- `separation.method`: which broker's position the distance starts from.

A `--derived_from-->` edge links the record to the broker summary whose position was used. The producer is `alertissimo` and the channel is the broker, as for Alertissimo's derived light curves: the number is Alertissimo's computation, from that broker's data.

The record exists only for cone searches. A program that looks objects up by ID has no cone centre: a `where` condition on the distance is refused when the program is checked, and a `filter` condition on it is unknown for every object. When a broker returns no position for an object, or conflicting ones, there is no distance for that broker.

The distance can be used like any other field:

```dsl
objects from ztf via alerce, antares, fink
inside (210.910674, 54.31165, 10arcsec)
order by summary@alertissimo:alerce.separation.total
```

```dsl
objects from ztf via alerce, antares
inside (187.27791596, 2.05238857, 5arcsec)
filter summary@alertissimo:alerce.separation.total < 0.5 and summary@alertissimo:antares.separation.total < 0.5
```

The second program keeps an object only if both ALeRCE's and ANTARES's positions put it within half an arcsecond of 3C 273. Choosing which broker's distance to test, or requiring several, is part of the question being asked.

## 2. How it is computed

The distance is the great-circle angle between two ICRS positions, computed with the Vincenty formula:

```text
θ = atan2( √[ (cos δ₂ sin Δα)² + (cos δ₁ sin δ₂ − sin δ₁ cos δ₂ cos Δα)² ],
           sin δ₁ sin δ₂ + cos δ₁ cos δ₂ cos Δα )
```

where (α₁, δ₁) is the cone centre, (α₂, δ₂) the broker's position and Δα = α₂ − α₁, reduced to the range −180° to 180°. The result is converted to arcseconds. Alertissimo uses Astropy's implementation (`astropy.coordinates.angular_separation`).

The more familiar forms are less suitable here. The spherical law of cosines takes the arccosine of a number very close to 1 when the angle is small, and loses precision exactly where cone searches work, below an arcsecond. The haversine form is accurate for small angles but degrades near the antipode. Vincenty's form is accurate at every separation and at the poles.

The positions are the ones each broker gives for the object as a whole:

| Broker | Position used |
|---|---|
| ALeRCE | Mean position over the object's detections (`meanra`, `meandec`) |
| ANTARES | The locus position |
| Fink | The position of the alert row the cone search returns for the object, marked in the record's provenance as a representative detection |
| Lasair | The mean ZTF object position, or the Rubin `diaObject` position, fetched for the cone's objects |

Fink's own `v:separation_degree` and Lasair's upstream separation stay in the receipts as the brokers delivered them. Alertissimo doesn't use them, because they start from positions the other brokers don't share.

## 3. Why one distance per broker

The brokers don't agree on where an object is. They hold different sets of detections, they average them differently, and some report a single detection rather than an average. Collapsing these into one distance would hide which position it came from and how much the brokers differ, and that difference is itself information about how well the position is known. Keeping each broker's distance follows the same principle as the rest of Alertissimo: broker outputs stay side by side, with their provenance.

## 4. Examples

Both examples come from the documentation capture of 17 December 2026, replayed on the current code. The positions and distances are in [`docs/evidence/cone-distance-2026-12-17.json`](evidence/cone-distance-2026-12-17.json).

**SN 2023ixf in M101**, cone of 10″ around RA 210.910674°, Dec +54.31165° (distances in arcseconds):

| Object | ALeRCE | ANTARES | Fink | Lasair |
|---|---|---|---|---|
| ZTF23aaklqou (SN 2023ixf) | 0.067 | 0.061 | 0.111 | 0.007 |
| ZTF18aaksqum | 8.161 | 8.256 | not returned | not returned |

All four brokers place the supernova within about a tenth of an arcsecond of the centre. ALeRCE's and ANTARES's positions for it, both averages over its 111 detections, are 0.011″ apart. Lasair's average is 0.07″ from both. Fink's, which is one detection, is 0.155″ from ALeRCE's. The difference between two distances is never larger than the distance between the two positions, and can be much smaller, so comparing positions directly says more: here 0.006″ between the ALeRCE and ANTARES distances, 0.011″ between their positions.

The second object lies about 8″ away. ALeRCE's and ANTARES's positions for it are 0.27″ apart, as expected for an object with two detections, while their distances differ by only 0.095″. Fink doesn't return it: both detections are from May 2018, before Fink began processing ZTF in late 2019. Lasair doesn't return it either.

**3C 273**, cone of 5″ around RA 187.27791596°, Dec +2.05238857° (distances in arcseconds):

| Object | ALeRCE | ANTARES | Lasair | Detections (ALeRCE / ANTARES) |
|---|---|---|---|---|
| ZTF18acvgvir | 0.329 | 0.203 | 0.386 | 598 / not reported |
| ZTF19aailyqo | 0.338 | not returned | 0.274 | 135 / — |
| ZTF20aaywnna | 0.948 | 1.778 | 0.833 | 4 / 2 |

ZTF has three object IDs within an arcsecond of this bright quasar. For the best-observed one, ALeRCE's and ANTARES's positions are 0.13″ apart. For ZTF20aaywnna they are 0.84″ apart: ALeRCE averages four detections and ANTARES two, so they are not averaging the same data. Lasair's position for it is 0.14″ from ALeRCE's and 0.97″ from ANTARES's. The filter at 0.5″ in the second program of section 1 keeps ZTF18acvgvir on both brokers' positions, drops ZTF20aaywnna on both, and leaves ZTF19aailyqo unknown, because ANTARES didn't return it and its ANTARES distance doesn't exist. Whether ZTF20aaywnna's detections belong to the quasar is a separate question, which its light curve answers better than its position.

## 5. Reading the distance against uncertainty

A distance on its own doesn't say whether an object is at the cone centre. It has to be compared with how well both positions are known: the object's position as the broker gives it, and the centre's, which may be a catalogue position good to milliarcseconds or a localization many arcminutes wide. As a rule of thumb, a distance well inside the combined uncertainty is consistent with the same source, and a distance several times larger is not.

What the brokers report about their positions' uncertainty differs:

- **ALeRCE** reports, for each object, the standard deviation of its detections' positions in right ascension and declination (`summary@ztf:alerce.position.ra.error` and `.dec.error`, in degrees, as ALeRCE documents them). This is the spread of the individual detections, not the uncertainty of the mean position, which is smaller by roughly the square root of the number of detections. For SN 2023ixf it is 40″ in right ascension and 23″ in declination over 111 detections, far more than the 0.16″ within which the four brokers' positions agree. Spreads like this are what a few outlying detections produce; Alertissimo passes them on as ALeRCE reports them.
- **ANTARES**, **Fink** and **Lasair** report no positional uncertainty for the objects in these examples.

So in practice the most direct check is often the brokers themselves. When several brokers' positions agree to a small fraction of the radius being tested, as for SN 2023ixf, the position is not what limits the conclusion. When they disagree by a large part of it, as for ZTF20aaywnna, the conclusion depends on which broker's position is trusted, and that is worth knowing before acting on it.

## 6. What the distance is not

The distance is geometry. It doesn't say that two sources are associated, that an object belongs to a host galaxy, or that a candidate is the counterpart of an alert from another messenger. Those questions use catalogue crossmatches (see [Crossmatch diversity](diversity/crossmatch.md)), host-association classifications such as Sherlock's, and, across surveys, `match … on position`. The distance from the cone centre is one input to them.
