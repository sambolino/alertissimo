"""Astropy-backed physical request-value constructors.

Astropy is imported lazily so planning and focused orchestration paths do not
acquire the optional dependency merely by importing Alertissimo's transform layer.
"""

from __future__ import annotations

from math import degrees, radians, remainder


def skycoord_icrs_degrees(*, ra, dec):
    """Build an ICRS ``SkyCoord`` from canonical decimal-degree coordinates."""

    from astropy import units as u
    from astropy.coordinates import SkyCoord

    return SkyCoord(ra=float(ra) * u.deg, dec=float(dec) * u.deg, frame="icrs")


def angle_arcsec(*, radius):
    """Build an Astropy ``Angle`` from a canonical arcsecond radius."""

    from astropy import units as u
    from astropy.coordinates import Angle

    return Angle(float(radius), unit=u.arcsec)



def angular_separation_arcsec(left, right):
    """Use Astropy's stable Vincenty form for ICRS coordinate pairs in degrees."""
    from astropy.coordinates import angular_separation

    ra1, dec1 = left
    ra2, dec2 = right
    delta_ra = radians(remainder(ra2 - ra1, 360))
    return float(degrees(angular_separation(0, radians(dec1), delta_ra, radians(dec2))) * 3600)


__all__ = ["angle_arcsec", "angular_separation_arcsec", "skycoord_icrs_degrees"]
