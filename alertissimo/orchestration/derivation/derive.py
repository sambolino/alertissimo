"""Apply local DeriveStep operations after provider normalization."""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import is_cone, endpoint_time_context, retrieval_sources

from alertissimo.orchestration.ir.models import LIGHTCURVE_DERIVATION_METHOD

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import hypot, isfinite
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
                time_mjd = _finite_float(item.get("time.mjd"))
                value = item.get(value_path)
                if time_mjd is None or _finite_float(value) is None:
                    continue
                error = item.get(error_path) if error_path else None
                if error is not None and _finite_float(error) is None:
                    error = None
                found.append(_TimedValue(time_mjd, value, error, ordinal))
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
            if index not in used_right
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
    records = tuple(
        record for record in portfolio.records if record.internal_record_id != record_id
    ) + (derived,)
    complemented = Portfolio(
        internal_portfolio_id=portfolio.internal_portfolio_id,
        records=records,
        edges=portfolio.edges,
        executions=portfolio.executions,
    )
    validate_portfolio_against_semantic_model(complemented)
    return complemented


def _derive_color_magnitude(
    step: DeriveColorMagnitudeStep, portfolio: Portfolio, step_index: int
) -> Portfolio:
    color_path = f"color.{step.color}.diff"
    colors = _timed_values(portfolio, color_path, f"color.{step.color}.error")
    magnitudes = _timed_values(
        portfolio, step.magnitude_field, f"{step.magnitude_field}.error"
    )
    tolerance = step.max_time_delta.total_seconds() / 86400.0
    points = []
    for color, magnitude in _match_nearest(colors, magnitudes, tolerance):
        point: dict[str, Any] = {
            color_path: color.value,
            step.magnitude_field: magnitude.value,
        }
        if color.error is not None:
            point[f"color.{step.color}.error"] = color.error
        if magnitude.error is not None:
            point[f"{step.magnitude_field}.error"] = magnitude.error
        points.append(point)
    return _replace_derived_record(
        portfolio,
        step_index=step_index,
        semantic_type="color_magnitude@alertissimo",
        points=tuple(points),
    )


def _derive_color_color(
    step: DeriveColorColorStep, portfolio: Portfolio, step_index: int
) -> Portfolio:
    x_path = f"color.{step.color_x}.diff"
    y_path = f"color.{step.color_y}.diff"
    xs = _timed_values(portfolio, x_path, f"color.{step.color_x}.error")
    ys = _timed_values(portfolio, y_path, f"color.{step.color_y}.error")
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
        semantic_type="color_color@alertissimo",
        points=tuple(points),
    )


# Fixed method window, following Fink's extract_color tolerance.
PHOTOMETRY_V1_COLOR_WINDOW_DAYS = 0.3


def _photometry_number(value):
    return value if type(value) in (int, float) and isfinite(value) else None


def _lightcurve_broker(record, portfolio):
    _, _, qualifier = record.semantic_type.partition("@")
    producer, colon, channel = qualifier.partition(":")
    if producer == "alertissimo":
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


def _photometry_features(points):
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
            rates.append(point)
    colors = []
    if not {"g", "r"} & invalid:
        for g in detections.get("g", ()):
            candidates = [(abs(r[0] - g[0]), r[0], r[1], r) for r in detections.get("r", ())
                          if abs(r[0] - g[0]) <= PHOTOMETRY_V1_COLOR_WINDOW_DAYS]
            if not candidates:
                continue
            r = min(candidates)[-1]
            difference = g[2] - r[2]
            if not isfinite(difference):
                continue
            color = {"time.mjd": g[0], "time.delta": r[0] - g[0], "color.g-r.diff": difference}
            a = _photometry_number(g[4].get("photometry.g.psf.mag.error"))
            b = _photometry_number(r[4].get("photometry.r.psf.mag.error"))
            if a is not None and b is not None and a >= 0 and b >= 0:
                uncertainty = hypot(a, b)
                if isfinite(uncertainty):
                    color["color.g-r.error"] = uncertainty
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


def _derive_photometry(portfolio, step):
    if endpoint_time_context(step) is not None or step.bands is not None or retrieval_sources(step):
        raise UnsupportedDerivationError(f"{LIGHTCURVE_DERIVATION_METHOD} derives each existing broker product without extra source/band/time selection")
    records, edges = list(portfolio.records), list(portfolio.edges)
    for source in portfolio.records:
        if not source.semantic_type.startswith("lightcurve@"):
            continue
        broker = _lightcurve_broker(source, portfolio)
        if broker is None or not any(key in source.fields for key in ("points", "forced_photometry_points")):
            continue
        fields = {}
        for key, prefix in (("points", "photometry"), ("forced_photometry_points", "forced_photometry")):
            if key not in source.fields:
                continue
            if not _is_sequence(source.fields[key]):
                raise UnsupportedDerivationError(f"{LIGHTCURVE_DERIVATION_METHOD} requires array-valued source collections")
            fields[key] = _photometry_points(source.fields[key], prefix)
        rates, colors = _photometry_features(fields.get("points", ()))
        for key, values in (("magnitude_rate_points", rates), ("color_points", colors)):
            fields[key] = values
        digest = sha256(((LIGHTCURVE_DERIVATION_METHOD + "\0") + source.internal_record_id.value).encode()).hexdigest()[:24]
        identifier = InternalRecordId(("record:" + LIGHTCURVE_DERIVATION_METHOD + ":") + digest)
        derived = SemanticRecord(identifier, f"lightcurve@alertissimo:{broker}", fields)
        edge = SemanticEdge(InternalEdgeId(("edge:" + LIGHTCURVE_DERIVATION_METHOD + ":") + digest), "--derived_from-->",
                            identifier, source.internal_record_id, {"method": LIGHTCURVE_DERIVATION_METHOD})
        records = [record for record in records if record.internal_record_id != identifier] + [derived]
        edges = [item for item in edges if item.internal_edge_id != edge.internal_edge_id] + [edge]
    result = Portfolio(portfolio.internal_portfolio_id, executions=portfolio.executions,
                       records=tuple(records), edges=tuple(edges))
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


def derive_portfolio(
    step: DeriveStep, portfolio: Portfolio, *, step_index: int
) -> Portfolio:
    """Apply one local derivation to one already-normalized Portfolio."""

    if step.target is not None:
        raise UnsupportedDerivationError(
            "target-scoped derivation is deferred until Portfolio-to-target "
            "association is modeled explicitly"
        )
    if isinstance(step, DeriveColorMagnitudeStep):
        return _derive_color_magnitude(step, portfolio, step_index)
    if isinstance(step, DeriveColorColorStep):
        return _derive_color_color(step, portfolio, step_index)
    if isinstance(step, DeriveLightcurveStep):
        return _derive_photometry(portfolio, step)
    raise UnsupportedDerivationError(
        f"no derivation executor registered for {type(step).__name__}"
    )


def derive_step_portfolios(
    step: DeriveStep,
    source: StepPortfolioResult,
    *,
    step_index: int,
) -> StepPortfolioResult:
    """Create Derive's own material view without claiming physical executions.

    The input Step remains immutable. The output Portfolios retain the inherited
    records, edges, and real execution provenance contained in the semantic
    material, while the Derive occurrence itself owns zero physical executions.
    """

    return StepPortfolioResult(
        step_index=step_index,
        executions=(),
        materialized_portfolios=tuple(
            derive_portfolio(step, portfolio, step_index=step_index)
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
            step_index=step_index,
        )
        run = _mark_derive_succeeded(run, step_index)

    return WorkflowPortfolioResult(run=run, steps=tuple(steps))


__all__ = [
    "UnsupportedDerivationError",
    "derive_portfolio",
    "derive_step_portfolios",
    "derive_workflow_portfolios",
]
