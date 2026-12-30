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
    """Cover the credible tiles with cones on one NESTED grid.

    Use a conservative angular bound of 2/nside radians per cell. A selected
    tile contributes its entire parent or all its child cells on that grid.
    Return the exact cell count even if it exceeds the requested cap.
    """
    import numpy as np  # loaded only when a sky map is read

    from math import ceil, log2, radians
    from astropy_healpix import healpix_to_lonlat

    order = max(0, ceil(log2(2 / radians(radius_arcsec / 3600))))
    if order > 29:
        raise ValueError("cone radius is below the supported HEALPix resolution")
    shift = 2 * (29 - order)
    start, ends, levels, _, _ = read_skymap(encoded)
    selected = levels <= level
    spans = []
    for left, right in zip(start[selected] >> shift, ((ends[selected] - 1) >> shift) + 1):
        left, right = int(left), int(right)
        if spans and left <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(right, spans[-1][1]))
        else:
            spans.append((left, right))
    count = sum(end - begin for begin, end in spans)
    if count > cap or not count:
        return count, ()
    cells = np.concatenate([np.arange(begin, end, dtype=np.int64) for begin, end in spans])
    ra, dec = healpix_to_lonlat(cells, 2**order, order="nested")
    return count, tuple(zip(ra.degree.tolist(), dec.degree.tolist()))
