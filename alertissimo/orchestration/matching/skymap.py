"""Physical planning and input binding for a time-bounded sky-map match."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from alertissimo.data_layer.transforms.skymap import cone_cover
from alertissimo.orchestration.ir.operations import Bound, Instant, SkyMap, Source, Subject, TargetSelector
from alertissimo.orchestration.ir.predicates import (
    SpatialRelation, TemporalRelation, and_predicates, conjuncts, measurement_interval, temporal_relation,
)
from alertissimo.orchestration.ir.steps import (
    RetrieveMeasurementStep, RetrievePopulationStep, cone_population, retrieval_sources,
)
from alertissimo.orchestration.runtime.models import EndpointPlan

_EXAMPLE_EPOCH = datetime(2000, 1, 1, tzinfo=timezone.utc)
_MJD_EPOCH = datetime(1858, 11, 17, tzinfo=timezone.utc)


@dataclass(frozen=True)
class SkyProbe:
    region: SkyMap
    start: timedelta
    end: timedelta

    def time_search(self, source, epoch):
        start, end = (Bound(anchor=Instant(kind="at", at=epoch + delta)) for delta in (self.start, self.end))
        return RetrievePopulationStep(sources=[source], where=measurement_interval(
            TemporalRelation(subject=Subject(grain="measurement"), start=start, end=end),
        ))


def sky_probe(step):
    from .match import UnsupportedMatchError

    if not step.pairwise or step._counterpart is None:
        return None
    predicates = conjuncts(step.where)
    bindings = {binding.alias or binding.set: binding for binding in step.bindings}
    found = []
    for node in predicates:
        if isinstance(node, SpatialRelation) and isinstance(node.region, SkyMap):
            binding = bindings[node.subject.set]
            if binding.set == step._counterpart.name:
                found.append(node)
    if not found:
        return None
    if len(found) != 1:
        raise UnsupportedMatchError("sky-map discovery requires one credible region")
    relation = found[0]
    starts, ends = [], []
    for predicate in predicates:
        temporal = temporal_relation(predicate)
        if temporal is None or temporal.subject != relation.subject:
            continue
        for bound, values in ((temporal.start, starts), (temporal.end, ends)):
            if bound is not None and bound.anchor.kind == "of" and bound.anchor.of.set == relation.region.of.set:
                values.append(bound.offset)
    if not starts or not ends:
        raise UnsupportedMatchError("sky-map discovery requires a bounded time window or latest")
    start, end = max(starts), min(ends)
    if start > end:
        raise UnsupportedMatchError("the sky-map time window starts after it ends")
    return SkyProbe(relation.region, start, end)


def sky_probe_plans(step, probe, graph):
    from alertissimo.orchestration.planner.planner import PlanningError, plan_step

    plans = []
    binding = next(binding for binding in step.bindings if binding.set == step._counterpart.name)
    for source in retrieval_sources(step):
        start = len(plans)
        endpoints = graph.endpoints_for(source.broker, source.origin)
        native = [ep for ep in endpoints if "skymap_search" in ep.operation_types
                  and {"event_name", "credible_level", "n_day_before", "n_day_after"} <= set(ep.params)]
        if (len(native) == 1 and probe.region.version is None and probe.region.as_of is None
                and timedelta(days=-7) <= probe.start <= probe.end <= timedelta(days=14)):
            ep = native[0]
            plans.append(EndpointPlan(broker=ep.broker, origin=ep.origin, endpoint=ep.endpoint,
                                      acquisition="sky_map", parameter_sources={}))
        from alertissimo.data_layer.execution.registry import EndpointRegistry

        registry = EndpointRegistry()
        cone = cone_population(sources=[source], ra=0, dec=0, radius=1)
        timed_cone = cone.model_copy(update={"where": and_predicates((
            cone.where, probe.time_search(source, _EXAMPLE_EPOCH).where,
        ))})
        for candidate, strategy in ((timed_cone, "sky_cone"), (cone, "sky_spatial_cone")):
            if strategy == "sky_spatial_cone" and binding.grain != "measurement":
                continue
            try:
                cone_plans = plan_step(candidate, graph, plan_offset=len(plans))
            except PlanningError:
                continue
            spec = registry.resolve(source.broker, source.origin, cone_plans[0].endpoint)
            if not any(param.get("bind") == "radius" and param.get("max") is not None
                       for param in spec.params.values()):
                break
            plans.extend(plan.model_copy(update={"acquisition": strategy}) for plan in cone_plans)
            break
        try:
            time_plans = plan_step(probe.time_search(source, _EXAMPLE_EPOCH), graph, plan_offset=len(plans))
        except PlanningError:
            if len(plans) == start:
                raise
            time_plans = ()
        plans.extend(plan.model_copy(update={"acquisition": "sky_time"}) for plan in time_plans)
        if binding.grain == "measurement":
            # A broker search can return alerts from the window only. Bind the
            # full measurement lookup to the discovery IDs before first/last.
            template = RetrieveMeasurementStep(sources=[source], target=TargetSelector(kind="object", ids=["0"]))
            supplements = plan_step(template, graph, plan_offset=len(plans))
            plans.extend(plan.model_copy(update={"acquisition": "sky_history"}) for plan in supplements)
    return tuple(plans)


def selected_map(portfolio, region):
    candidates = []
    for record in portfolio.records:
        if not record.semantic_type.startswith("data_product@") or record.get("type") != "skymap":
            continue
        if region.version is not None:
            keep = record.get("archive_id") == region.version
        elif region.as_of is not None:
            keep = region.as_of.isoformat() in record.get("as_of", ())
        else:
            keep = record.get("current") is True
        if keep:
            candidates.append(record)
    if not candidates or len({record.get("checksum") for record in candidates}) != 1:
        return None
    return candidates[0]


def sky_probe_inputs(probe, portfolios, endpoint_plans, registry, policy, budget, warnings, *,
                     skymap_computations=None):
    from alertissimo.data_layer.execution.models import SkyMapComputation
    from alertissimo.orchestration.normalization.models import summary_object_identity

    inputs = {index: [] for index in range(len(endpoint_plans))}
    for portfolio in portfolios:
        identity = summary_object_identity(portfolio)
        records = [record for record in portfolio.records if record.semantic_type.startswith("measurement@")]
        product = selected_map(portfolio, probe.region)
        if identity is None or len(records) != 1 or product is None or not isinstance(product.get("payload"), str):
            continue
        mjd = records[0].get("time.mjd")
        if type(mjd) not in (int, float):
            continue
        epoch = _MJD_EPOCH + timedelta(days=mjd)
        for broker, origin in dict.fromkeys((plan.broker, plan.origin) for plan in endpoint_plans):
            route = Source(broker=broker, origin=origin)
            options = [(i, plan) for i, plan in enumerate(endpoint_plans)
                       if (plan.broker, plan.origin) == (broker, origin)]
            native = next(((i, p) for i, p in options if p.acquisition == "sky_map"), None)
            if native is not None:
                i, plan = native
                params = {
                    "event_name": identity[1], "credible_level": probe.region.level,
                    "n_day_before": max(0, -probe.start.total_seconds() / 86400),
                    "n_day_after": max(0, probe.end.total_seconds() / 86400),
                }
                inputs[i].append((RetrievePopulationStep(sources=[route]), params, identity))
                warnings.append(f"{broker}/{origin} sky-map search for {identity[1]} did not report a map version; "
                                f"local membership uses {product.get('archive_id')}")
                continue
            cone = next(((i, p) for i, p in options if p.acquisition in {"sky_cone", "sky_spatial_cone"}), None)
            if cone is not None:
                i, plan = cone
                spec = registry.resolve(broker, origin, plan.endpoint)
                radius = next((field.get("max") for field in spec.params.values() if field.get("bind") == "radius"), None)
                if radius is not None:
                    remaining = budget["limit"] - budget["calls"] if budget else policy.skymap_max_cones
                    count, centres = cone_cover(product.get("payload"), probe.region.level, radius,
                                                min(policy.skymap_max_cones, remaining))
                    if skymap_computations is not None:
                        computation = SkyMapComputation("cone_cover", product.get("archive_id"), product.get("checksum"))
                        skymap_computations[computation] = None
                    cover = f"{count} cones" if count is not None else "radius below the order-7 cell bound"
                    warnings.append(f"{broker}/{origin} sky-map cone cover for {identity[1]}: {cover}")
                    if centres:
                        for ra, dec in centres:
                            search = cone_population(sources=[route], ra=ra, dec=dec, radius=radius)
                            if plan.acquisition == "sky_cone":
                                search = search.model_copy(update={"where": and_predicates((search.where, probe.time_search(route, epoch).where))})
                            inputs[i].append((search, {}, identity))
                        continue
            for i, plan in options:
                if plan.acquisition == "sky_time" and plan.candidate_input_from_plan is None:
                    inputs[i].append((probe.time_search(route, epoch), {}, identity))
                    warnings.append(f"{broker}/{origin} used a time-bounded search for {identity[1]}; "
                                    "the sky map was applied locally")
            if not any(plan.acquisition == "sky_time" for _, plan in options):
                raise ValueError(f"{broker}/{origin} has no time-bounded fallback for this sky-map cover")
    return inputs
