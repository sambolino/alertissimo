"""Attribution and native value checks for ANTARES locus-level statistics."""

from collections.abc import Mapping
from math import isfinite

from alertissimo.data_layer.runtime.payload_paths import RawFieldMissing, extract_raw_field


LOCUS_PAYLOADS = frozenset({"locus", "locus_by_id", "search_loci", "cone_loci"})
_COUNTS = frozenset({"num_alerts", "num_mag_values"})
_LOCUS_NUMBERS = frozenset({
    "oldest_alert_observation_time", "newest_alert_observation_time",
    "brightest_alert_observation_time", "oldest_alert_magnitude", "newest_alert_magnitude",
})


def _single_survey(properties, origin):
    surveys = properties.get("survey", {})
    if not isinstance(surveys, Mapping):
        return False
    for name, members in surveys.items():
        if not isinstance(members, Mapping):
            return False
        if name != origin and any(members.values()):
            return False

    members = surveys.get(origin, {})
    if origin == "ztf":
        object_id = properties.get("ztf_object_id")
        ids = members.get("id", ())
        return isinstance(object_id, str) and bool(object_id) and (
            isinstance(ids, (list, tuple)) and (not ids or tuple(ids) == (object_id,))
        )
    if origin == "lsst":
        ids = members.get("dia_object_id", ())
        if properties.get("ztf_object_id") or not isinstance(ids, (list, tuple)) or len(ids) != 1:
            return False
        object_id = ids[0]
        if isinstance(object_id, str) and object_id.isdecimal():
            object_id = int(object_id)
        return type(object_id) is int and object_id > 0
    return False


def excluded_locus_fields(row, origin):
    """Keep missing, malformed or unattributed locus statistics only in the receipt."""
    try:
        properties = extract_raw_field(row, "properties")
    except RawFieldMissing:
        return frozenset()
    try:
        locus_id = extract_raw_field(row, "locus_id")
    except RawFieldMissing:
        locus_id = None
    if not isinstance(properties, Mapping):
        return frozenset()
    attributable = isinstance(locus_id, str) and bool(locus_id) and _single_survey(properties, origin)
    excluded = set()
    for name, value in properties.items():
        if name in _COUNTS:
            valid = attributable and type(value) is int and value >= 0
        elif name in _LOCUS_NUMBERS or name.startswith("feature_"):
            valid = attributable and (type(value) is int or type(value) is float and isfinite(value))
        elif name == "anomaly_score":
            valid = type(value) is int or type(value) is float and isfinite(value)
        elif name in {"anomaly_type", "anomaly_mask"}:
            valid = isinstance(value, str)
        else:
            continue
        if not valid:
            excluded.add("properties." + name)
    return excluded
