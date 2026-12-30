"""Apply local DeriveStep operations after provider normalization."""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import is_cone, endpoint_time_context, retrieval_sources

from alertissimo.orchestration.ir.models import LIGHTCURVE_DERIVATION_METHOD

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import hypot, isfinite, log10
from hashlib import sha256
from itertools import groupby
from typing import Any

from alertissimo.data_layer.representations import (
    InternalRecordId,
    InternalEdgeId,
    SemanticEdge,
    Portfolio,
    SemanticRecord,
)
from alertissimo.data_layer.semantic_model import validate_portfolio_against_semantic_model
from alertissimo.orchestration.ir.steps import (
    DeriveColorColorStep,
    DeriveColorMagnitudeStep,
    RetrievePopulationStep,
    DeriveStep,
    DeriveLightcurveStep,
)
from alertissimo.orchestration.normalization.models import (
    StepPortfolioResult,
    WorkflowPortfolioResult,
    summary_object_identity,
)
from alertissimo.orchestration.runtime import StepRunState


class UnsupportedDerivationError(ValueError):
    """Raised when a declared derivation cannot yet be applied safely."""


@dataclass(frozen=True)
class _TimedValue:
    time_mjd: float
    value: Any
    error: Any | None
    ordinal: int
    origin: str


def _is_sequence(value: Any) -> bool:
    return isinstance(value, Sequence) and not isinstance(
        value, (str, bytes, bytearray)
    )


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        converted = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return converted if isfinite(converted) else None


def _timed_values(
    portfolio: Portfolio,
    value_path: str,
    error_path: str | None = None,
    *, window=None, reference_time=None,
) -> tuple[_TimedValue, ...]:
    """Find time-tagged values inside intrinsic arrays of lightcurve records."""

    found: list[_TimedValue] = []
    ordinal = 0
    for record in portfolio.records:
        if record.semantic_type.split("@", 1)[0] != "lightcurve":
            continue
        for container in record.fields.values():
            if not _is_sequence(container):
                continue
            for item in container:
                if not isinstance(item, Mapping) or value_path not in item:
                    continue
                origin = item.get("provenance.origin") or _lightcurve_origin(record, portfolio)
                if not _in_derivation_window(item, origin, window, reference_time):
                    continue
                time_mjd = _finite_float(item.get("time.mjd"))
                value = item.get(value_path)
                if time_mjd is None or _finite_float(value) is None:
                    continue
                error = item.get(error_path) if error_path else None
                if error is not None and _finite_float(error) is None:
                    error = None
                found.append(_TimedValue(time_mjd, value, error, ordinal, origin))
                ordinal += 1
    return tuple(found)


def _match_nearest(
    left: tuple[_TimedValue, ...],
    right: tuple[_TimedValue, ...],
    tolerance_days: float,
) -> tuple[tuple[_TimedValue, _TimedValue], ...]:
    """Greedily form deterministic one-to-one nearest-time pairs."""

    used_right: set[int] = set()
    pairs: list[tuple[_TimedValue, _TimedValue]] = []
    for left_item in left:
        candidates = [
            (
                abs(left_item.time_mjd - right_item.time_mjd),
                right_item.time_mjd,
                right_item.ordinal,
                index,
                right_item,
            )
            for index, right_item in enumerate(right)
            if index not in used_right and left_item.origin == right_item.origin
            and abs(left_item.time_mjd - right_item.time_mjd) <= tolerance_days
        ]
        if not candidates:
            continue
        _, _, _, index, right_item = min(candidates)
        used_right.add(index)
        pairs.append((left_item, right_item))
    return tuple(pairs)


def _replace_derived_record(
    portfolio: Portfolio,
    *,
    step_index: int,
    semantic_type: str,
    points: tuple[Mapping[str, Any], ...],
) -> Portfolio:
    if not points:
        return portfolio

    base = semantic_type.split("@", 1)[0]
    record_id = InternalRecordId(f"record:derive:{step_index}:{base}")
    derived = SemanticRecord(
        internal_record_id=record_id,
        semantic_type=semantic_type,
        fields={"points": points},
        internal_source=None,
    )
    replaced = {record.internal_record_id for record in portfolio.records if record.semantic_type == semantic_type}
    records = tuple(record for record in portfolio.records if record.internal_record_id not in replaced) + (derived,)
    edges = tuple(edge for edge in portfolio.edges if edge.subject not in replaced and edge.target not in replaced)
    parents = tuple(record for record in portfolio.records if record.semantic_type.startswith("lightcurve@"))
    edges += tuple(SemanticEdge(InternalEdgeId(f"edge:derive:{step_index}:{base}:{index}"), "--derived_from-->",
                                record_id, parent.internal_record_id, {"method": "nearest_v1"})
                   for index, parent in enumerate(parents))
    complemented = Portfolio(
        internal_portfolio_id=portfolio.internal_portfolio_id, records=records, edges=edges,
        executions=portfolio.executions,
    )
    validate_portfolio_against_semantic_model(complemented)
    return complemented


def _color_input(portfolio, step, reference_time, broker_order, colors):
    fields, _ = _composite_lightcurve(portfolio, step, reference_time, broker_order)
    points = () if fields is None else fields["points"]
    color_points = []
    for survey in sorted({p["provenance.origin"] for p in points}):
        _, values = _photometry_features(tuple(p for p in points if p["provenance.origin"] == survey), colors)
        color_points.extend(values)
    curve = SemanticRecord(
        InternalRecordId("record:derive-color-input"),
        "lightcurve@composite:alertissimo", {"points": points, "color_points": color_points},
    )
    return Portfolio(portfolio.internal_portfolio_id, records=(curve,))


def _color_values(source, portfolio, step, reference_time, color):
    path = f"color.{color}"
    values = _timed_values(source, f"{path}.diff", f"{path}.error")
    if values:
        return values
    # A retrieved curve can already carry measured colours from its broker.
    return _timed_values(portfolio, f"{path}.diff", f"{path}.error",
                         window=endpoint_time_context(step), reference_time=reference_time)


def _derive_color_magnitude(
    step: DeriveColorMagnitudeStep, portfolio: Portfolio, step_index: int, reference_time=None, broker_order=()
) -> Portfolio:
    color_path = f"color.{step.color}.diff"
    source = _color_input(portfolio, step, reference_time, broker_order, (step.color,))
    colors = _color_values(source, portfolio, step, reference_time, step.color)
    magnitude_field = step.magnitude_field
    if magnitude_field in {"u", "g", "r", "i", "z", "y"}:
        magnitude_field = f"photometry.{magnitude_field}.psf.mag"
    magnitudes = _timed_values(source, magnitude_field, f"{magnitude_field}.error")
    tolerance = step.max_time_delta.total_seconds() / 86400.0
    points = []
    for color, magnitude in _match_nearest(colors, magnitudes, tolerance):
        point: dict[str, Any] = {
            color_path: color.value,
            magnitude_field: magnitude.value,
        }
        if color.error is not None:
            point[f"color.{step.color}.error"] = color.error
        if magnitude.error is not None:
            point[f"{magnitude_field}.error"] = magnitude.error
        points.append(point)
    return _replace_derived_record(
        portfolio,
        step_index=step_index,
        semantic_type="color_magnitude@nearest_v1:alertissimo",
        points=tuple(points),
    )


def _derive_color_color(
    step: DeriveColorColorStep, portfolio: Portfolio, step_index: int, reference_time=None, broker_order=()
) -> Portfolio:
    x_path = f"color.{step.color_x}.diff"
    y_path = f"color.{step.color_y}.diff"
    source = _color_input(portfolio, step, reference_time, broker_order, (step.color_x, step.color_y))
    xs = _color_values(source, portfolio, step, reference_time, step.color_x)
    ys = _color_values(source, portfolio, step, reference_time, step.color_y)
    tolerance = step.max_time_delta.total_seconds() / 86400.0
    points = []
    for x_value, y_value in _match_nearest(xs, ys, tolerance):
        point: dict[str, Any] = {x_path: x_value.value, y_path: y_value.value}
        if x_value.error is not None:
            point[f"color.{step.color_x}.error"] = x_value.error
        if y_value.error is not None:
            point[f"color.{step.color_y}.error"] = y_value.error
        points.append(point)
    return _replace_derived_record(
        portfolio,
        step_index=step_index,
        semantic_type="color_color@nearest_v1:alertissimo",
        points=tuple(points),
    )


# Fixed method window, following Fink's extract_color tolerance.
PHOTOMETRY_V1_COLOR_WINDOW_DAYS = 0.3


def _photometry_number(value):
    return value if type(value) in (int, float) and isfinite(value) else None


def _lightcurve_origin(record, portfolio):
    producer, colon, _ = record.semantic_type.partition("@")[2].partition(":")
    if colon:
        return producer
    if record.internal_source is not None:
        execution = portfolio.execution(record.internal_source.internal_execution_id)
        if execution is not None:
            return execution.origin
    return producer


def _lightcurve_broker(record, portfolio):
    _, _, qualifier = record.semantic_type.partition("@")
    producer, colon, channel = qualifier.partition(":")
    if channel == "alertissimo" or producer == "alertissimo":
        return None
    if colon:
        return channel
    if record.internal_source is not None:
        execution = portfolio.execution(record.internal_source.internal_execution_id)
        return execution.broker if execution is not None else None
    return None


def _photometry_points(points, prefix):
    """Copy native points, adding signed SNR from supplied flux and uncertainty.

    Missing flux or uncertainty stays unknown. A limiting magnitude is never
    converted into measured flux or SNR. Forced fields retain their own noun.
    """
    result = []
    for original in points:
        if not isinstance(original, Mapping):
            raise UnsupportedDerivationError(f"{LIGHTCURVE_DERIVATION_METHOD} requires mapped point objects")
        point = dict(original)
        bands = {key.split(".")[1] for key in point if key.startswith(prefix + ".") and len(key.split(".")) >= 3}
        for band in bands:
            root = f"{prefix}.{band}"
            flux = _photometry_number(point.get(root + ".psf.flux"))
            error = _photometry_number(point.get(root + ".psf.flux.error"))
            limit = point.get(root + ".upper_limit")
            if flux is not None and error is not None and error > 0 and limit is not True:
                snr = flux / error
                if isfinite(snr):
                    point[root + ".psf.snr"] = snr
        result.append(point)
    return tuple(result)


def _photometry_features(points, colors_to_make=("g-r",)):
    """Use consecutive reported same-band epochs; duplicate epochs are barriers.

    Rate sign is (later magnitude - earlier magnitude)/elapsed days. The primary
    epoch is the later point, so time.delta to the earlier constraint is negative,
    following the ontology's signed secondary-minus-primary definition. Unknown
    epochs are never skipped to manufacture a supposedly consecutive interval.
    """
    by_band = {}
    invalid = set()
    for index, point in enumerate(points):
        for band in {key.split(".")[1] for key in point if key.startswith("photometry.")}:
            time = _photometry_number(point.get("time.mjd"))
            root = "photometry." + band
            upper = point.get(root + ".upper_limit")
            mag = _photometry_number(point.get(root + (".limit.mag" if upper is True else ".psf.mag")))
            if time is None or mag is None:
                invalid.add(band)
            else:
                by_band.setdefault(band, []).append((time, index, mag, upper is True, point))
    rates = []
    detections = {}
    for band, rows in sorted(by_band.items()):
        epochs = [tuple(group) for _, group in groupby(sorted(rows), key=lambda row: row[0])]
        detections[band] = tuple(epoch[0] for epoch in epochs if len(epoch) == 1 and not epoch[0][3])
        if band in invalid:
            continue
        for before, after in zip(epochs, epochs[1:]):
            if len(before) != 1 or len(after) != 1 or after[0][3]:
                continue
            earlier, later = before[0], after[0]
            dt = later[0] - earlier[0]
            point = {"time.mjd": later[0], "time.delta": -dt, "from_upper_limit": earlier[3],
                     f"photometry.{band}.mag.rate": None}
            if "identity.source_id" in later[4]:
                point["identity.source_id"] = later[4]["identity.source_id"]
            if not earlier[3]:
                rate = (later[2] - earlier[2]) / dt
                if isfinite(rate):
                    point[f"photometry.{band}.mag.rate"] = rate
                a = _photometry_number(earlier[4].get(f"photometry.{band}.psf.mag.error"))
                b = _photometry_number(later[4].get(f"photometry.{band}.psf.mag.error"))
                if a is not None and b is not None and a >= 0 and b >= 0:
                    uncertainty = hypot(a, b) / dt
                    if isfinite(uncertainty):
                        point[f"photometry.{band}.mag.rate.error"] = uncertainty
            point.update({key: later[4][key] for key in ("provenance.origin", "provenance.broker") if key in later[4]})
            rates.append(point)
    colors = []
    for name in colors_to_make:
        first, _, second = name.partition("-")
        if {first, second} & invalid:
            continue
        for left in detections.get(first, ()):
            candidates = [(abs(right[0] - left[0]), right[0], right[1], right) for right in detections.get(second, ())
                          if abs(right[0] - left[0]) <= PHOTOMETRY_V1_COLOR_WINDOW_DAYS]
            if not candidates:
                continue
            right = min(candidates)[-1]
            difference = left[2] - right[2]
            if not isfinite(difference):
                continue
            color = {"time.mjd": left[0], "time.delta": right[0] - left[0], f"color.{name}.diff": difference}
            a = _photometry_number(left[4].get(f"photometry.{first}.psf.mag.error"))
            b = _photometry_number(right[4].get(f"photometry.{second}.psf.mag.error"))
            if a is not None and b is not None and a >= 0 and b >= 0:
                uncertainty = hypot(a, b)
                if isfinite(uncertainty):
                    color[f"color.{name}.error"] = uncertainty
            color.update({key: left[4][key] for key in ("provenance.origin", "provenance.broker") if key in left[4]})
            colors.append(color)
    return tuple(rates), tuple(colors)


def _photometry_complete_array(source, name):
    """An input population proof cannot hide missing operands or tied epochs."""
    rows = source.get("points")
    if not _is_sequence(rows):
        return False
    seen = set()
    for point in rows:
        if not isinstance(point, Mapping) or _photometry_number(point.get("time.mjd")) is None:
            return False
        point_bands = {key.split(".")[1] for key in point if key.startswith("photometry.")}
        if len(point_bands) != 1:
            return False
        band = next(iter(point_bands))
        key = point["time.mjd"], band
        if key in seen:
            return False
        seen.add(key)
        root = "photometry." + band
        upper = point.get(root + ".upper_limit") is True
        if _photometry_number(point.get(root + (".limit.mag" if upper else ".psf.mag"))) is None:
            return False
    return True


def _in_derivation_window(point, survey, context, reference_time):
    if context is None:
        return True
    from alertissimo.data_layer.transforms.temporal import resolve_time_context, time_bound

    mjd = _photometry_number(point.get("time.mjd"))
    if mjd is None:
        return False
    start, end = time_bound(time_context=resolve_time_context(context, reference_time),
                            bound="range", encoding="mjd", mode=context["mode"],
                            time_scale="tai" if survey == "lsst" else "utc")
    return start <= mjd <= end


def _composite_point(source, band, *, survey, broker, forced):
    prefix = "forced_photometry" if forced else "photometry"
    point = {("photometry" + key[len(prefix):] if key.startswith(prefix + ".") else key): value
             for key, value in source.items()}
    point.update({"provenance.origin": survey, "provenance.broker": broker})
    root = f"photometry.{band}"
    flux = _photometry_number(point.get(root + ".psf.flux"))
    error = _photometry_number(point.get(root + ".psf.flux.error"))
    if survey == "lsst" and forced and flux is not None and error is not None and error > 0:
        upper = flux / error < 5
        point[root + ".upper_limit"] = upper
        point["provenance.derived"] = True
        if upper:
            point[root + ".limit.flux"] = 5 * error
    return point


def _convert_composite_photometry(point, root):
    for part in ("psf", "limit"):
        field = f"{root}.{part}"
        flux = _photometry_number(point.get(field + ".flux"))
        mag = _photometry_number(point.get(field + ".mag"))
        flux_error = _photometry_number(point.get(field + ".flux.error"))
        mag_error = _photometry_number(point.get(field + ".mag.error"))
        converted = {}
        if flux is not None and flux <= 0:
            point.pop(field + ".mag", None)
            point.pop(field + ".mag.error", None)
        if flux is not None and flux > 0 and mag is None:
            converted[field + ".mag"] = 31.4 - 2.5 * log10(flux)
        elif flux is None and mag is not None:
            try:
                flux = 10 ** ((31.4 - mag) / 2.5)
            except OverflowError:
                flux = None
            if flux is not None and isfinite(flux) and flux > 0:
                converted[field + ".flux"] = flux
        if flux is not None and flux > 0:
            if mag_error is None and flux_error is not None and flux_error >= 0:
                converted[field + ".mag.error"] = 1.0857 * (flux_error / flux)
            elif flux_error is None and mag_error is not None and mag_error >= 0:
                converted[field + ".flux.error"] = flux * mag_error / 1.0857
        converted = {key: value for key, value in converted.items() if isfinite(value)}
        if converted:
            point.update(converted)
            point["provenance.converted"] = True
    return point


def _composite_lightcurve(portfolio, step, reference_time, broker_order=()):
    """Merge independently sourced points within one survey and band."""
    context = endpoint_time_context(step)
    parents = []
    groups = {}
    forced_available = False
    for record in portfolio.records:
        if not record.semantic_type.startswith("lightcurve@"):
            continue
        broker = _lightcurve_broker(record, portfolio)
        if broker is None:
            continue
        survey = _lightcurve_origin(record, portfolio)
        if not any(name in record.fields for name in ("points", "forced_photometry_points")):
            continue
        parents.append(record.internal_record_id)
        for forced, name, prefix in (
            (False, "points", "photometry"), (True, "forced_photometry_points", "forced_photometry"),
        ):
            if name not in record.fields:
                continue
            forced_available |= forced
            rows = record.fields[name]
            if not _is_sequence(rows):
                raise UnsupportedDerivationError("derive lightcurve requires array-valued lightcurve points")
            for row in rows:
                if not isinstance(row, Mapping):
                    raise UnsupportedDerivationError("derive lightcurve requires mapped point objects")
                if not _in_derivation_window(row, survey, context, reference_time):
                    continue
                bands = {key.split(".")[1] for key in row if key.startswith(prefix + ".")}
                for band in sorted(bands):
                    # Each provider array normally carries one band per point.
                    point = {key: value for key, value in row.items()
                             if not key.startswith(prefix + ".") or key.startswith(f"{prefix}.{band}.")}
                    point = _composite_point(point, band, survey=survey, broker=broker, forced=forced)
                    groups.setdefault((survey, band, forced and survey != "lsst"), []).append((forced, point))

    if not parents:
        return None, ()
    if not broker_order:
        broker_order = tuple(dict.fromkeys(e.broker for e in portfolio.executions))
    precedence = {broker: index for index, broker in enumerate(broker_order)}
    points, forced_points = [], []
    for (_survey, band, _forced_series), items in groups.items():
        def epoch(item):
            return _photometry_number(item[1].get("time.mjd"))

        buckets = []
        for item in sorted(items, key=lambda item: (epoch(item) is None, epoch(item) or 0)):
            forced, point = item
            mjd = epoch(item)
            for bucket in reversed(buckets):
                anchor = epoch(bucket[0])
                if mjd is None or anchor is None or mjd - anchor > 1 / 86400 + 1e-11:
                    buckets.append([item])
                    break
                if all((prior[0], prior[1]["provenance.broker"]) != (forced, point["provenance.broker"])
                       for prior in bucket):
                    bucket.append(item)
                    break
            else:
                buckets.append([item])
        for bucket in buckets:
            ordered = sorted(bucket, key=lambda item: (item[0], precedence.get(item[1]["provenance.broker"], len(precedence))))
            forced, winner = ordered[0]
            merged = dict(winner)
            upper = f"photometry.{band}.upper_limit"
            root = f"photometry.{band}"
            _convert_composite_photometry(merged, root)
            contributing = {}
            for _, other in ordered[1:]:
                if (merged.get(upper) is True) != (other.get(upper) is True):
                    continue
                for key, value in other.items():
                    if key.startswith("photometry.") and value is not None and merged.get(key) is None:
                        merged[key] = value
                        broker = other["provenance.broker"]
                        if broker != winner["provenance.broker"]:
                            contributing[broker] = None
            if contributing:
                merged["provenance.filled_from"] = tuple(sorted(
                    contributing, key=lambda broker: precedence.get(broker, len(precedence)),
                ))
            _convert_composite_photometry(merged, root)
            if not forced or merged["provenance.origin"] == "lsst":
                points.append(merged)
            if forced:
                forced_points.append({("forced_photometry" + key[len("photometry"):] if key.startswith("photometry.") else key): value
                                      for key, value in merged.items()})
    def sorted_points(rows):
        return tuple(sorted(rows, key=lambda row: (_photometry_number(row.get("time.mjd")) is None,
                                                   _photometry_number(row.get("time.mjd")) or 0)))
    fields = {"points": sorted_points(points)}
    if forced_available:
        fields["forced_photometry_points"] = sorted_points(forced_points)
    return fields, tuple(dict.fromkeys(parents))


def _derive_photometry(portfolio, step, reference_time, broker_order):
    if step.bands is not None or retrieval_sources(step):
        raise UnsupportedDerivationError("derive lightcurve uses the broker curves in scope")
    fields, parents = _composite_lightcurve(portfolio, step, reference_time, broker_order)
    if fields is None:
        return portfolio
    if step.method == LIGHTCURVE_DERIVATION_METHOD:
        for key, prefix in (("points", "photometry"), ("forced_photometry_points", "forced_photometry")):
            if key in fields:
                fields[key] = _photometry_points(fields[key], prefix)
        rates, colors = [], []
        for survey in sorted({p["provenance.origin"] for p in fields["points"]}):
            survey_rates, survey_colors = _photometry_features(tuple(
                p for p in fields["points"] if p["provenance.origin"] == survey
            ))
            rates.extend(survey_rates)
            colors.extend(survey_colors)
        fields["magnitude_rate_points"], fields["color_points"] = tuple(rates), tuple(colors)
    elif step.method != "composite":
        raise UnsupportedDerivationError(f"unknown lightcurve derivation method {step.method!r}")
    semantic_type = f"lightcurve@{step.method}:alertissimo"
    digest = sha256("\0".join((step.method, *(parent.value for parent in parents))).encode()).hexdigest()[:24]
    identifier = InternalRecordId(f"record:{step.method}:{digest}")
    replaced = {record.internal_record_id for record in portfolio.records if record.semantic_type == semantic_type}
    records = tuple(record for record in portfolio.records if record.internal_record_id not in replaced)
    edges = tuple(edge for edge in portfolio.edges if edge.subject not in replaced and edge.target not in replaced)
    derived = SemanticRecord(identifier, semantic_type, fields)
    edges += tuple(SemanticEdge(InternalEdgeId(f"edge:{step.method}:{digest}:{index}"), "--derived_from-->",
                                identifier, parent, {"method": step.method})
                   for index, parent in enumerate(parents))
    result = Portfolio(portfolio.internal_portfolio_id, executions=portfolio.executions,
                       records=records + (derived,), edges=edges)
    validate_portfolio_against_semantic_model(result)
    return result


def _cone_separation_portfolio(portfolio, centre):
    from alertissimo.data_layer.transforms.astropy import angular_separation_arcsec

    identity = summary_object_identity(portfolio)
    if identity is None:
        return portfolio
    origin, oid = identity
    positions = {}
    prefix = f"summary@{origin}:"
    for record in portfolio.records:
        if not record.semantic_type.startswith(prefix) or str(record.get("identity.object_id")) != oid:
            continue
        ra = _finite_float(record.get("position.ra"))
        dec = _finite_float(record.get("position.dec"))
        if ra is not None and dec is not None and 0 <= ra < 360 and -90 <= dec <= 90:
            broker = record.semantic_type.removeprefix(prefix)
            positions.setdefault(broker, {}).setdefault((ra, dec), []).append(record.internal_record_id)
    records, edges = list(portfolio.records), list(portfolio.edges)
    existing = {record.internal_record_id for record in records}
    reference = f"ICRS (RA {centre[0]} deg, Dec {centre[1]} deg)"
    for broker, choices in positions.items():
        if len(choices) != 1:
            continue
        position, parents = next(iter(choices.items()))
        targets = sorted(parents, key=lambda item: item.value)
        material = "\0".join((reference, *(target.value for target in targets)))
        digest = sha256(material.encode()).hexdigest()[:24]
        record_id = InternalRecordId(f"record:cone_separation:{digest}")
        if record_id in existing:
            continue
        method = f"great-circle distance from the {broker} summary position"
        records.append(SemanticRecord(record_id, f"summary@alertissimo:{broker}", {
            "separation.total": angular_separation_arcsec(centre, position),
            "separation.reference": reference,
            "separation.method": method,
        }))
        edges.extend(SemanticEdge(InternalEdgeId(f"edge:cone_separation:{digest}:{index}"),
                                  "--derived_from-->", record_id, target, {"method": method})
                     for index, target in enumerate(targets))
    if len(records) == len(portfolio.records):
        return portfolio
    return Portfolio(portfolio.internal_portfolio_id, executions=portfolio.executions,
                     records=tuple(records), edges=tuple(edges))


def apply_cone_separation(step, view):
    """Add the cone's derived material before downstream predicates and ranking."""
    if not is_cone(step):
        return view
    centre = step.cone.center.ra, step.cone.center.dec
    return StepPortfolioResult(
        step_index=view.step_index, executions=view.executions,
        materialized_portfolios=tuple(_cone_separation_portfolio(portfolio, centre) for portfolio in view.portfolios),
    )


def derivation_broker_order(workflow, index):
    from alertissimo.orchestration.ir.steps import RetrieveLightcurveStep

    prefix = workflow.steps[:index]
    start = next((i for i in range(len(prefix) - 1, -1, -1)
                  if isinstance(prefix[i], RetrievePopulationStep)), -1)
    return tuple(dict.fromkeys(source.broker for item in prefix[start + 1:]
                              if isinstance(item, RetrieveLightcurveStep)
                              for source in item.sources if source.broker is not None))


def derive_portfolio(
    step: DeriveStep, portfolio: Portfolio, *, step_index: int, reference_time=None, broker_order=()
) -> Portfolio:
    """Apply one local derivation to one already-normalized Portfolio."""

    if step.target is not None:
        raise UnsupportedDerivationError(
            "target-scoped derivation is deferred until Portfolio-to-target "
            "association is modeled explicitly"
        )
    if isinstance(step, DeriveColorMagnitudeStep):
        return _derive_color_magnitude(step, portfolio, step_index, reference_time, broker_order)
    if isinstance(step, DeriveColorColorStep):
        return _derive_color_color(step, portfolio, step_index, reference_time, broker_order)
    if isinstance(step, DeriveLightcurveStep):
        return _derive_photometry(portfolio, step, reference_time, broker_order)
    raise UnsupportedDerivationError(
        f"no derivation executor registered for {type(step).__name__}"
    )


def derive_step_portfolios(
    step: DeriveStep,
    source: StepPortfolioResult,
    *,
    step_index: int,
    reference_time=None,
    broker_order=(),
) -> StepPortfolioResult:
    """Create Derive's own material view without claiming physical executions.

    The input Step remains immutable. The output Portfolios retain the inherited
    records, edges, and real execution provenance contained in the semantic
    material, while the Derive occurrence itself owns zero physical executions.
    """

    if source.pairs is not None:
        from alertissimo.orchestration.matching.pairs import derive_pairs
        return derive_pairs(step, source, step_index=step_index, reference_time=reference_time, broker_order=broker_order)

    return StepPortfolioResult(
        step_index=step_index,
        executions=(),
        materialized_portfolios=tuple(
            derive_portfolio(step, portfolio, step_index=step_index, reference_time=reference_time, broker_order=broker_order)
            for portfolio in source.portfolios
        ),
    )


def _mark_derive_succeeded(run, step_index: int):
    step_run = run.steps[step_index].model_copy(
        update={"state": StepRunState.SUCCEEDED, "execution_ids": (), "error": None}
    )
    steps = list(run.steps)
    steps[step_index] = step_run
    return run.model_copy(update={"steps": tuple(steps)})


def derive_workflow_portfolios(result: WorkflowPortfolioResult) -> WorkflowPortfolioResult:
    """Run DeriveSteps as occurrence-owned post-normalization material transforms.

    Physical execution provenance is never fabricated for a local derivation. Each
    DeriveStep consumes exactly the earlier semantic view declared by its
    ``material_input_from`` reference, produces a new immutable Step Portfolio view,
    and leaves every historical Step snapshot unchanged.
    """

    steps = list(result.steps)
    run = result.run

    for step_index, step in enumerate(run.workflow.steps):
        if not isinstance(step, DeriveStep):
            continue
        step_run = run.steps[step_index]
        if step_run.state is not StepRunState.PLANNED:
            raise UnsupportedDerivationError(
                f"derive step_index {step_index} must be planned before derivation"
            )
        reference = step_run.material_input_from
        if reference is None or reference.step_index >= step_index:
            raise UnsupportedDerivationError(
                f"derive step_index {step_index} must reference an earlier material Step"
            )
        try:
            source = steps[reference.step_index]
        except IndexError as exc:
            raise UnsupportedDerivationError(
                f"derive step_index {step_index} references unavailable material Step "
                f"{reference.step_index}"
            ) from exc

        steps[step_index] = derive_step_portfolios(
            step,
            source,
            step_index=step_index, reference_time=step_run.time_reference,
            broker_order=derivation_broker_order(run.workflow, step_index),
        )
        run = _mark_derive_succeeded(run, step_index)

    return WorkflowPortfolioResult(run=run, steps=tuple(steps))


__all__ = [
    "UnsupportedDerivationError",
    "derive_portfolio",
    "derive_step_portfolios",
    "derive_workflow_portfolios",
]
