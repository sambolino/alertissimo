"""Translate stored workflow intent into v46 steps at the load boundary."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from alertissimo.data_layer.transforms.temporal import utc_instant, validate_time_context

from . import legacy
from .operations import Binding, Bound, Cone, Instant, Position, Quantity, Source, Subject
from .predicates import NativeQuery, QuantifierPredicate, SpatialRelation, TemporalRelation, and_predicates

if TYPE_CHECKING:
    from .models import WorkflowIR


def _window(context: legacy.TimeContext) -> TemporalRelation:
    for field in ("offset", "sampling"):
        if getattr(context, field) is not None:
            raise ValueError(f"cannot migrate TimeContext.{field} to IR version 46")

    subject = Subject(grain="measurement", element=None if context.mode == "detection" else context.mode)
    if context.window is not None:
        validate_time_context(context.model_dump())
        anchor = Instant(kind="now")
        start = Bound(anchor=anchor, offset=-context.window)
        end = Bound(anchor=anchor)
    else:
        if context.relative_to is not None:
            raise ValueError("cannot migrate TimeContext.relative_to without a relative window")
        start = Bound(anchor=Instant(kind="at", at=utc_instant(context.start_time))) if context.start_time is not None else None
        end = Bound(anchor=Instant(kind="at", at=utc_instant(context.end_time))) if context.end_time is not None else None
    return TemporalRelation(subject=subject, start=start, end=end)


def _native(form: str, text: str, sources: list[Source], broker: str | None = None) -> NativeQuery:
    matches = [source for source in sources if broker is None or source.broker == broker]
    if not matches or any(source != matches[0] for source in matches):
        raise ValueError("cannot migrate native query without one unambiguous source")
    return NativeQuery(form=form, text=text, source=matches[0])


def _population(step: legacy.LookupStep | legacy.SearchStep) -> dict:
    population = {"op": "population", "sources": step.sources}
    if isinstance(step, legacy.LookupStep):
        return {**population, "target": step.target}

    if step.semantic_type != "summary":
        raise ValueError("cannot migrate a search with semantic_type other than summary")
    predicates = []
    if isinstance(step, legacy.ConeSearchStep):
        predicates.append(SpatialRelation(
            subject=Subject(grain="object"),
            region=Cone(center=Position(ra=step.ra, dec=step.dec),
                        radius=Quantity(value=step.radius, unit="arcsec")),
        ))
    if getattr(step, "time_context", None) is not None:
        time = _window(step.time_context)
        predicates.append(time if time.subject.element is not None else QuantifierPredicate(
            quantifier="any", subject=time.subject, operand=time,
        ))
    if isinstance(step, legacy.SqlQueryStep):
        if step.provider_selection is not None:
            raise ValueError("cannot migrate SqlQueryStep.query together with provider_selection")
        predicates.append(_native("query", step.query, step.sources))
    if (selection := step.provider_selection) is not None:
        predicates.append(_native(
            "topic" if selection.kind == "topic" else "query",
            selection.text, step.sources, selection.broker,
        ))
    if step.predicate is not None:
        predicates.append(step.predicate)
    return {**population, "where": and_predicates(predicates)}


def _match(step: legacy.MatchStep, *, working_set: str, counterpart_set: str) -> dict:
    # Use the same units and admission contract as the legacy positional match.
    from alertissimo.orchestration.matching.match import _position_match_contract

    unknown = step.params.keys() - {
        "candidate_origins", "counterpart_origin", "predicate", "max_angular_separation_arcsec",
        "max_time_delta",
    }
    if unknown:
        raise ValueError(f"cannot migrate MatchStep.params fields: {', '.join(sorted(unknown))}")
    _, radius = _position_match_contract(step)
    return {
        "op": "match",
        "bindings": [
            Binding(set=working_set, grain="object", alias="candidate"),
            Binding(set=counterpart_set, grain="object", alias="counterpart"),
        ],
        "where": SpatialRelation(
            subject=Subject(set="counterpart", grain="object"),
            region=Cone(center=Subject(set="candidate", grain="object"),
                        radius=Quantity(value=radius, unit="arcsec")),
        ),
    }


def _translate(step: legacy.Step) -> dict:
    for field in ("criteria", "magnitude_limit", "stream"):
        value = getattr(step, field, None)
        if value is not None and (field != "criteria" or value):
            raise ValueError(f"cannot migrate {type(step).__name__}.{field} to IR version 46")
    if isinstance(step, (legacy.LookupStep, legacy.SearchStep)):
        return _population(step)
    if isinstance(step, legacy.FilterStep):
        if step.sources:
            raise ValueError("cannot migrate FilterStep.sources to IR version 46")
        if step.provider_selection is not None:
            raise ValueError("cannot migrate FilterStep.provider_selection to IR version 46")
        if step.predicate is None:
            raise ValueError("cannot migrate FilterStep without a predicate")
        return {"op": "prune", "where": step.predicate}

    data = step.model_dump()
    sources = data.pop("sources")
    time = data.pop("time_context", None)
    data.pop("criteria", None)
    if isinstance(step, legacy.ConfirmStep):
        data["voices"] = sources
        data["where"] = data.pop("predicate")
    elif isinstance(step, (legacy.GetStep, legacy.MonitorStep)):
        if time is not None:
            raise ValueError(f"cannot migrate {type(step).__name__}.time_context to IR version 46")
        data["sources"] = sources
        data.pop("stream", None)
    elif sources:
        raise ValueError(f"cannot migrate {type(step).__name__}.sources to IR version 46")
    if isinstance(step, legacy.DeriveStep):
        from .models import LIGHTCURVE_DERIVATION_METHOD

        data["method"] = LIGHTCURVE_DERIVATION_METHOD if isinstance(step, legacy.LightcurveStep) else step.op
    if time is not None:
        data["window"] = _window(step.time_context)
    return data


def migrate_steps(workflow: WorkflowIR) -> list[dict]:
    """Keep step order and remap references when migration inserts new steps."""
    recency = defaultdict(list)
    for owner, step in enumerate(workflow.steps):
        if not isinstance(step, (legacy.LookupStep, legacy.SearchStep)) or step.selection is None:
            continue
        after = step.selection.after_step
        if after is not None and (
            not owner < after < len(workflow.steps)
            or not isinstance(workflow.steps[after], (legacy.FilterStep, legacy.ConfirmStep))
            or any(isinstance(item, (legacy.LookupStep, legacy.SearchStep))
                   or isinstance(item, (legacy.GetStep, legacy.ConfirmStep)) and item.target is not None
                   for item in workflow.steps[owner + 1:after + 1])
        ):
            raise ValueError("cannot migrate latest: after_step must reference a later selection in its population")
        recency[owner if after is None else after].append(step.selection.latest)

    migrated = []
    indices = {}
    working = None
    working_index = None
    for index, step in enumerate(workflow.steps):
        if isinstance(step, legacy.MatchStep):
            if working is None:
                raise ValueError("cannot migrate MatchStep without a preceding population")
            working_set = working.setdefault("name", f"set_{working_index}")
            counterpart_set = working_set
            if step.sources:
                counterpart_set = f"counterparts_{index}"
                migrated.append({"op": "population", "name": counterpart_set, "sources": step.sources})
            data = _match(step, working_set=working_set, counterpart_set=counterpart_set)
        else:
            data = _translate(step)
        if data["op"] in {"population", "match"}:
            working, working_index = data, index
        indices[index] = len(migrated)
        migrated.append(data)
        migrated.extend({"op": "latest", "count": count} for count in recency[index])

    for data in migrated:
        if data.get("evidence_for") is not None:
            data["evidence_for"] = indices[data["evidence_for"]]
    return migrated
