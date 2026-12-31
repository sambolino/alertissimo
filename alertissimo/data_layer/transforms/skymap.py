"""Credible regions of equatorial multi-order HEALPix probability maps.

numpy, astropy and astropy-healpix are imported inside the functions, so
planning a match that involves no sky map works without them.
"""

from __future__ import annotations

from base64 import b64decode
from functools import lru_cache
from io import BytesIO


@lru_cache(maxsize=8)
def read_skymap(encoded: str):
    """Read immutable map bytes and index tiles on the order-29 NESTED grid."""
    import numpy as np  # loaded only when a sky map is read

    from astropy.io import fits
    from astropy_healpix import uniq_to_level_ipix

    with fits.open(BytesIO(b64decode(encoded, validate=True)), memmap=False) as file:
        hdu = file[1]
        if (hdu.header.get("ORDERING") != "NUNIQ" or hdu.header.get("COORDSYS") not in (None, "C")):
            raise ValueError("expected an equatorial NUNIQ HEALPix sky map")
        uniq = np.array(hdu.data["UNIQ"], dtype=np.int64)
        density = np.array(hdu.data["PROBDENSITY"], dtype=float)
    if not len(uniq) or not np.all(np.isfinite(density) & (density >= 0)):
        raise ValueError("invalid sky-map probability density")
    level, pixel = uniq_to_level_ipix(uniq)
    area = np.pi / 3 / np.exp2(2 * level)
    start = pixel << (2 * (29 - level))
    size = np.int64(1) << (2 * (29 - level))
    pixels = np.argsort(start)
    ends = start[pixels] + size[pixels]
    if np.any(start[pixels][1:] < ends[:-1]):
        raise ValueError("overlapping NUNIQ tiles")
    ranking = np.lexsort((uniq, -density))
    probability = area[ranking] * density[ranking]
    if not np.isclose(probability.sum(), 1, rtol=1e-5, atol=1e-8):
        raise ValueError("sky-map probabilities must sum to one")
    cumulative = np.cumsum(probability)
    # Clip round-off at unit mass without changing the relative ordering.
    cumulative = np.minimum(cumulative, 1.0)
    levels = np.empty_like(density)
    levels[ranking] = cumulative
    return (start[pixels], ends, levels[pixels],
            np.cumsum(area[ranking]) * (180 / np.pi) ** 2, cumulative)


def credible_area(encoded: str, level: float) -> float:
    """Total area of the tiles whose inclusive credible level is at most level."""
    import numpy as np  # loaded only when a sky map is read

    _, _, _, area, cumulative = read_skymap(encoded)
    index = np.searchsorted(cumulative, level, side="right")
    return float(area[index - 1]) if index else 0.0


def credible_level(encoded: str, ra: float, dec: float) -> float | None:
    """Return the inclusive mass for the tile containing an ICRS position."""
    import numpy as np  # loaded only when a sky map is read

    from astropy import units as u
    from astropy_healpix import lonlat_to_healpix

    start, ends, levels, _, _ = read_skymap(encoded)
    pixel = lonlat_to_healpix(ra * u.deg, dec * u.deg, nside=2**29, order="nested")
    index = np.searchsorted(start, pixel, side="right") - 1
    return float(levels[index]) if index >= 0 and pixel < ends[index] else None


def cone_cover(encoded: str, level: float, radius_arcsec: float, cap: int):
    """Greedily cover the region on the order-7 NESTED grid.

    Return the measured count and centres if the cover fits the cap. A None
    count means the radius cannot certify a full cell on this grid.
    """
    from heapq import heapify, heappop, heappush
    from math import acos, cos, isfinite, pi, radians, sin, sqrt

    import numpy as np
    from astropy_healpix import healpix_to_lonlat, healpix_to_xyz

    if not isfinite(radius_arcsec) or radius_arcsec <= 0:
        raise ValueError("cone radius must be finite and positive")

    nside = 128
    shift = 2 * (29 - 7)
    start, ends, levels, _, _ = read_skymap(encoded)
    selected = levels <= level
    spans = []
    for left, right in zip(start[selected] >> shift, ((ends[selected] - 1) >> shift) + 1):
        left, right = int(left), int(right)
        if spans and left <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(right, spans[-1][1]))
        else:
            spans.append((left, right))
    if not spans:
        return 0, ()

    # The furthest HEALPix corner lies at the polar/equatorial transition.
    # z values are the sine of the centre and corner latitudes.
    z_centre = 2 / 3
    z_corner = 1 - (1 - 1 / nside) ** 2 / 3
    cell_radius = acos(z_centre * z_corner + cos(pi / (4 * nside))
                       * sqrt((1 - z_centre**2) * (1 - z_corner**2)))
    margin = radians(radius_arcsec / 3600) - cell_radius
    if margin < 0:
        return None, ()

    cells = np.concatenate([np.arange(begin, end) for begin, end in spans])
    lon, lat = healpix_to_lonlat(cells, nside, order="nested")
    ra, dec = lon.degree, lat.degree
    if margin >= pi:
        return 1, ((float(ra[0]), float(dec[0])),) if cap >= 1 else ()
    xyz = np.column_stack(healpix_to_xyz(cells, nside, order="nested"))
    # Two centres within the usable angular radius differ along every
    # Cartesian axis by at most its chord length. Search the widest axis
    # first, then test exact chord distance to build each neighbour list.
    chord = 2 * sin(margin / 2)
    axis = xyz[:, np.argmax(np.ptp(xyz, axis=0))]
    order = np.argsort(axis).astype(np.int32)
    sorted_axis = axis[order]
    lower = np.searchsorted(sorted_axis, axis - chord)
    upper = np.searchsorted(sorted_axis, axis + chord, side="right")
    neighbours = []
    for vector, first, last in zip(xyz, lower, upper):
        candidates = order[first:last]
        offsets = xyz[candidates] - vector
        squared = np.einsum("ij,ij->i", offsets, offsets)
        neighbours.append(candidates[squared <= chord**2])

    # Marginal coverage only decreases. Stale heap entries are upper bounds,
    # and local indices preserve the order of the NESTED cell IDs.
    queue = [(-len(candidates), index) for index, candidates in enumerate(neighbours)]
    heapify(queue)
    uncovered = np.ones(len(cells), dtype=bool)
    remaining = len(cells)
    centres = []
    while remaining:
        previous, index = heappop(queue)
        candidates = neighbours[index]
        active = candidates[uncovered[candidates]]
        if len(active) != -previous:
            heappush(queue, (-len(active), index))
            continue
        uncovered[active] = False
        remaining -= len(active)
        centres.append((float(ra[index]), float(dec[index])))
    return len(centres), tuple(centres) if len(centres) <= cap else ()


@lru_cache(maxsize=4)
def credible_region_boundaries(encoded: str, level: float):
    """Return boundaries of the selected cells, coalescing complete siblings."""
    from collections import defaultdict

    import numpy as np
    from astropy_healpix import boundaries_lonlat

    start, ends, levels, _, _ = read_skymap(encoded)
    selected = levels <= level
    spans = []
    for left, right in zip(start[selected], ends[selected]):
        left, right = int(left), int(right)
        if spans and left == spans[-1][1]:
            spans[-1] = (spans[-1][0], right)
        else:
            spans.append((left, right))
    cells = defaultdict(list)
    for left, right in spans:
        while left < right:
            # A NESTED HEALPix parent is an aligned range of four children.
            alignment = (left & -left).bit_length() - 1 if left else 58
            depth = min(29, alignment // 2, ((right - left).bit_length() - 1) // 2)
            cells[29 - depth].append(left >> (2 * depth))
            left += 1 << (2 * depth)

    rings = []
    for order, pixels in cells.items():
        lon, lat = boundaries_lonlat(np.array(pixels), step=2, nside=1 << order, order="nested")
        for ra, dec in zip(lon.degree, lat.degree):
            # Vega uses the clockwise spherical winding for small polygons.
            x = np.rad2deg(np.unwrap(np.deg2rad(ra)))
            ring = tuple((float((a + 180) % 360 - 180), float(d)) for a, d in zip(x, dec))
            if np.sum(x * np.roll(dec, -1) - np.roll(x, -1) * dec) > 0:
                ring = ring[::-1]
            rings.append((*ring, ring[0]))
    return tuple(rings)
