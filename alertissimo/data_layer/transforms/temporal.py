"""UTC intent, declared native scales and offline comparison conversions; no IR."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager, ExitStack
from functools import lru_cache
from threading import RLock
from datetime import datetime, timedelta, timezone
import math


_TIME_SCALE_LOCK = RLock()


def validate_time_scale(time_scale):
    if not isinstance(time_scale, str) or time_scale not in {"utc", "tai"}:
        raise ValueError("time_scale must be utc or tai")


@lru_cache(maxsize=1)
def _bundled_leap_seconds():
    from astropy.utils import iers
    # An explicit package path bypasses auto_open, system files and URL caches.
    return iers.LeapSeconds.open(iers.IERS_LEAP_SECOND_FILE)


@contextmanager
def _offline_time():
    """Use only bundled leap seconds; restore process-wide ERFA/config state.

    Downloads and both leap-second URLs are disabled even on Astropy versions
    that automatically initialize leap seconds. The bundled table replaces all
    post-1972 ERFA rows; ERFA's fixed pre-1972 adjustments are retained. Our own
    conversions are serialized because ERFA's leap-second table is global.
    It briefly replaces ERFA's process-wide table under a lock.
    """
    from astropy.time import Time
    from astropy.utils import iers
    import erfa
    import numpy as np

    with _TIME_SCALE_LOCK, ExitStack() as stack:
        for name, value in (("auto_download", False),
                            ("system_leap_second_file", iers.IERS_LEAP_SECOND_FILE),
                            ("iers_leap_second_auto_url", ""), ("ietf_leap_second_auto_url", "")):
            stack.enter_context(iers.conf.set_temp(name, value))
        original = iers.LeapSeconds.from_erfa()
        table = _bundled_leap_seconds()
        try:
            erfa.leap_seconds.set()
            pre = erfa.leap_seconds.get()
            pre = pre[pre["year"] < 1972]
            fixed = np.empty(len(pre) + len(table), dtype=pre.dtype)
            fixed[:len(pre)] = pre
            for column in fixed.dtype.names:
                fixed[column][len(pre):] = table[column]
            erfa.leap_seconds.set(fixed)
            yield Time, float(table.expires.mjd)
        finally:
            erfa.leap_seconds.set(original)


def _require_leap_coverage(utc_mjd, expiry):
    # Compare the represented instant, never wall-clock time: replay of a
    # previously covered observation remains valid after the package expires.
    if utc_mjd >= expiry:
        raise ValueError("bundled leap-second table does not cover this instant; "
                         "update astropy-iers-data and restart before using TAI selection")


def mjd_to_utc(value, time_scale="utc"):
    """Comparison value only; never alter a delivered/mapped MJD field."""
    validate_time_scale(time_scale)
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("time comparison requires a finite numeric MJD")
    if time_scale == "utc":
        return value
    with _offline_time() as (Time, expiry):
        result = float(Time(value, format="mjd", scale="tai").utc.mjd)
        _require_leap_coverage(result, expiry)
        return result


def _tai_mjd(value):
    with _offline_time() as (Time, expiry):
        instant = Time(utc_instant(value), scale="utc")
        _require_leap_coverage(float(instant.mjd), expiry)
        return float(instant.tai.mjd)


def utc_instant(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("time values must be timezone-aware datetimes")
    return value.astimezone(timezone.utc)



def first_appearance_lags(samples):
    """Measure lag when a route's newest observed detection advances."""
    frontier = None
    had_empty_sample = False
    delays = []
    for sample in samples:
        if sample.get("status") == "empty":
            had_empty_sample = True
        if sample.get("status") != "ok":
            continue
        epoch = sample.get("newest_detection_utc")
        if not isinstance(epoch, str):
            continue
        try:
            detected = utc_instant(datetime.fromisoformat(epoch))
        except ValueError:
            continue
        if frontier is not None and detected <= frontier:
            continue
        lag = sample.get("lag_seconds")
        if ((frontier is not None or had_empty_sample) and type(lag) in (int, float)
            and math.isfinite(lag) and lag >= 0):
            delays.append(lag)
        frontier = detected
    return delays


def validate_time_context(context: Mapping) -> None:
    """Check representability without reading a clock or resolving relative intent."""
    if not isinstance(context, Mapping):
        raise ValueError("time context must be a mapping")
    mode = context.get("mode", "detection")
    if not isinstance(mode, str) or mode not in {"detection", "first", "last"}:
        raise ValueError("time selection mode must be detection, first, or last")
    if context.get("offset") is not None or context.get("sampling") is not None:
        raise ValueError("time offset and sampling have no declared window translation")
    window = context.get("window")
    start, end = context.get("start_time"), context.get("end_time")
    offsets = context.get("now_offsets")
    if offsets is not None:
        if (not isinstance(offsets, tuple) or len(offsets) != 2 or any(not isinstance(x, timedelta) for x in offsets)
                or offsets[0] >= offsets[1] or start is not None or end is not None or window is not None
                or context.get("relative_to") != "now"):
            raise ValueError("relative time requires an increasing interval around now")
    elif window is not None:
        if not isinstance(window, timedelta) or window <= timedelta(0):
            raise ValueError("relative time window must be positive")
        if start is not None or end is not None or context.get("relative_to") != "now":
            raise ValueError("relative time requires only a window relative to now")
    else:
        if context.get("relative_to") is not None:
            raise ValueError("absolute time bounds cannot also be relative")
        if utc_instant(start) > utc_instant(end):
            raise ValueError("time start must not exceed time end")


def resolve_time_context(context: Mapping, reference_time: datetime | None) -> dict[str, datetime | str]:
    validate_time_context(context)
    if (offsets := context.get("now_offsets")) is not None:
        now = utc_instant(reference_time)
        bounds = {"start": now + offsets[0], "end": now + offsets[1]}
    elif context.get("window") is not None:
        end = utc_instant(reference_time)
        bounds = {"start": end - context["window"], "end": end}
    else:
        bounds = {"start": utc_instant(context["start_time"]), "end": utc_instant(context["end_time"])}
    return {**bounds, "mode": context.get("mode", "detection")}


def validate_time_encoding(bound: str, encoding: str, mode: str = "detection", *, padding_seconds: float = 0, time_scale: str = "utc") -> None:
    validate_time_scale(time_scale)
    if encoding in ("utc_iso", "utc_date") and time_scale != "utc":
        raise ValueError(f"{encoding} requires time_scale utc")
    if not isinstance(mode, str) or mode not in {"detection", "first", "last"}:
        raise ValueError("time encoding mode must be detection, first, or last")
    if not isinstance(bound, str) or bound not in {"start", "end", "range"}:
        raise ValueError("time bound must be start, end, or range")
    if not isinstance(encoding, str) or encoding not in {"utc_iso", "utc_date", "mjd", "jd"}:
        raise ValueError("time encoding must be utc_iso, utc_date, mjd, or jd")
    if type(padding_seconds) not in (int, float) or not math.isfinite(padding_seconds) or padding_seconds < 0:
        raise ValueError("time padding_seconds must be a finite nonnegative number")
    try:
        timedelta(seconds=padding_seconds)
    except OverflowError as error:
        raise ValueError("time padding_seconds exceeds datetime limits") from error


def time_bound(*, time_context: Mapping, bound: str, encoding: str, mode: str = "detection", padding_seconds: float = 0, time_scale: str = "utc"):
    """Encode resolved UTC bounds with optional outward physical padding.

    MJD/JD use the explicitly declared scale (UTC by default). TAI conversion
    uses only the bundled leap-second table and fails outside its coverage.
    Padding belongs to a declared candidate-superset request; exact scientific
    bounds must still be checked against returned evidence. The default is zero.
    """
    validate_time_encoding(bound, encoding, mode, padding_seconds=padding_seconds, time_scale=time_scale)
    if time_context.get("mode", "detection") != mode:
        raise ValueError("first/last within requires a declared candidate-time translation; time encoder mode does not match intent")

    def encode(value):
        value = utc_instant(value)
        if encoding == "utc_date":
            return value.date().isoformat()
        if encoding == "utc_iso":
            return value.isoformat(timespec="microseconds").replace("+00:00", "Z")
        mjd = (_tai_mjd(value) if time_scale == "tai" else
               (value - datetime(1858, 11, 17, tzinfo=timezone.utc)).total_seconds() / 86400)
        return mjd if encoding == "mjd" else mjd + 2400000.5

    def padded(edge):
        delta = timedelta(seconds=padding_seconds)
        value = utc_instant(time_context[edge])
        return encode(value - delta if edge == "start" else value + delta)

    if bound == "range":
        return [padded("start"), padded("end")]
    return padded(bound)


def interval_context(interval):
    """Project a temporal relation onto the existing endpoint time roles."""
    if interval is None:
        return None
    start, end = interval.start, interval.end
    context = {"mode": interval.subject.element or "detection"}
    if start is not None and end is not None and start.anchor.kind == end.anchor.kind == "now":
        if end.offset == timedelta(0) and start.offset < end.offset:
            return {**context, "window": -start.offset, "relative_to": "now"}
        return {**context, "now_offsets": (start.offset, end.offset), "relative_to": "now"}
    for key, bound in (("start_time", start), ("end_time", end)):
        if bound is not None:
            if bound.anchor.kind != "at":
                return None  # Batch instantiates its previous-run anchor before endpoint binding.
            context[key] = bound.anchor.at + bound.offset
    return context
