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


def convert_comparison_quantity(value: float, source: str, target: str) -> float:
    """Convert to an ontology unit, interpreting a magnitude as AB for flux."""
    from astropy import units as u

    aliases = {"days": u.d, "sec": u.s, "dimensionless": u.dimensionless_unscaled}
    source_unit = u.Unit(source)
    target_unit = aliases[target] if target in aliases else u.Unit(target)
    if source_unit == u.mag and target_unit.is_equivalent(u.Jy):
        return float(u.Magnitude(value, u.ABmag).to_value(target_unit))
    if target_unit == u.mag and source_unit.is_equivalent(u.Jy):
        raise ValueError("a flux-density literal cannot be compared with a catalogue magnitude")
    return float(source_unit.to(target_unit, value))


__all__ = ["angle_arcsec", "angular_separation_arcsec", "convert_comparison_quantity", "skycoord_icrs_degrees"]
