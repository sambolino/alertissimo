"""Immutable named-match pairs and their receipt-backed material views."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
from itertools import product
from math import isfinite

from alertissimo.data_layer.execution.models import SkyMapComputation
from alertissimo.data_layer.representations import InternalPortfolioId, Portfolio
from alertissimo.data_layer.transforms.temporal import mjd_to_utc
from alertissimo.orchestration.ir.operations import Cone, SkyMap
from alertissimo.orchestration.ir.predicates import SpatialRelation, TemporalRelation
from alertissimo.orchestration.normalization.models import (
    StepPortfolioResult, consolidate_portfolios, qualified_record_type, summary_object_identity,
)
from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth

from .match import _angular_separation_arcsec, _ANGLE_TO_ARCSEC, _summary_positions


@dataclass(frozen=True)
class PairMember:
    name: str
    portfolio: Portfolio
    brokers: tuple[str | None, ...]


@dataclass(frozen=True)
class PortfolioPair:
    pair_id: str
    members: tuple[PairMember, PairMember]
    material: Portfolio
    bindings: tuple[tuple[str, Portfolio], ...] = ()

    def receipt(self):
        return tuple((member.name, *summary_object_identity(member.portfolio)) for member in self.members)


def order_pairs(pairs, view):
    from alertissimo.orchestration.results import apply_result_view

    def selected(pair, name):
        if name is None:
            return pair.material
        return next((member.portfolio for member in pair.members if member.name == name),
                    dict(pair.bindings).get(name))

    return apply_result_view(pairs, view, member_scope=selected, identity_key=lambda pair: pair.receipt())


def _time(record, portfolio):
    value = record.get("time.mjd")
    if type(value) not in (int, float) or not isfinite(value):
        return None
    origin = summary_object_identity(portfolio)[0]
    return mjd_to_utc(value, "tai" if origin == "lsst" else "utc")


def forced_measurement_payloads(graph):
    """Identify standalone forced rows from their declared measurement mappings."""
    forced, ordinary = set(), set()
    for field in graph.field_mapping_capabilities:
        if field.semantic_record_type.startswith("measurement@"):
            key = (field.semantic_record_type, field.payload_key)
            path = field.relative_field_path.split(".")
            if path[0] == "photometry":
                ordinary.add(key)
            elif "forced_photometry" in path:
                forced.add(key)
    return forced - ordinary


def _detections(records, binding, portfolio, forced_payloads, skipped_limits):
    for record in records:
        photometry = [path for path in record.fields if path.startswith("photometry.")]
        if any(path.endswith(".upper_limit") and record.get(path) is True for path in photometry):
            if skipped_limits is not None:
                _, _, broker = qualified_record_type(record, portfolio).partition(":")
                skipped_limits.setdefault((binding.element, broker), set()).add(record.internal_record_id)
            continue
        source = record.internal_source
        if source is not None:
            key = (qualified_record_type(record, portfolio), source.payload_key)
            if key in forced_payloads:
                continue
        elif not photometry and any("forced_photometry" in path.split(".") for path in record.fields):
            continue
        yield record


def skipped_limit_notes(skipped_limits):
    return tuple(
        f"{element} counts detections as {broker} reports them; "
        f"{len(records)} upper {'limit' if len(records) == 1 else 'limits'} skipped"
        for (element, broker), records in sorted(skipped_limits.items())
    )


def _bound_measurements(binding, portfolio, forced_payloads, skipped_limits):
    if binding.grain != "measurement":
        return (portfolio,)
    records = [record for record in portfolio.records if record.semantic_type.startswith("measurement@")]
    if binding.element:
        detections = _detections(records, binding, portfolio, forced_payloads, skipped_limits)
        dated = [(epoch, str(record.get("identity.source_id") or ""), index, record)
                 for index, record in enumerate(detections)
                 if (epoch := _time(record, portfolio)) is not None]
        if not dated:
            return ()
        select = min if binding.element == "first" else max
        records = [select(dated, key=lambda item: item[:3])[3]]
    return tuple(replace(portfolio, records=(record,), edges=()) for record in records)


def binding_position(portfolio):
    if summary_object_identity(portfolio) and any(record.semantic_type.startswith("summary@") for record in portfolio.records):
        positions = _summary_positions(portfolio)
    else:
        positions = tuple((record.get("position.ra"), record.get("position.dec")) for record in portfolio.records
                          if type(record.get("position.ra")) in (int, float)
                          and type(record.get("position.dec")) in (int, float))
    return positions[0] if len(positions) == 1 else None


def _union(pair):
    sources = (*[member.portfolio for member in pair.members], pair.material)
    return Portfolio(
        internal_portfolio_id=pair.material.internal_portfolio_id,
        records=tuple({record.internal_record_id: record for source in sources for record in source.records}.values()),
        executions=tuple({item.internal_execution_id: item for source in sources for item in source.executions}.values()),
    )


def probe_positions(step, source, *, forced_payloads, skipped_limits=None):
    from .match import _named_probe_cone

    _, binding = _named_probe_cone(step)
    for portfolio in source.portfolios:
        identity = summary_object_identity(portfolio)
        if identity is None:
            continue
        positions = tuple(dict.fromkeys(
            position for item in _bound_measurements(binding, portfolio, forced_payloads, skipped_limits)
            if (position := binding_position(item)) is not None
        ))
        yield from ((identity, position) for position in positions or (None,))


def binding_epoch(portfolio, origin=None):
    """The UTC MJD of a bound measurement or event."""
    records = [record for record in portfolio.records if record.semantic_type.startswith("measurement@")]
    if len(records) != 1:
        return None
    record, = records
    value = record.get("time.mjd")
    if type(value) not in (int, float) or not isfinite(value):
        return None
    if origin is None and record.internal_source is not None:
        execution = portfolio.execution(record.internal_source.internal_execution_id)
        origin = execution.origin if execution is not None else None
    if origin is None:
        origin = record.semantic_type.partition("@")[2].partition(":")[0]
    return mjd_to_utc(value, "tai" if origin == "lsst" else "utc")


def pair_binding_scopes(pair):
    return {**{member.name: member.portfolio for member in pair.members}, **dict(pair.bindings)}


def pair_truth(pair, predicate, *, reference_time=None, skymap_computations=None, **kwargs):
    scopes = pair_binding_scopes(pair)
    origins = {member.name: summary_object_identity(member.portfolio)[0] for member in pair.members}

    def epoch(name):
        return binding_epoch(scopes[name], origins.get(name))

    def relation(node):
        if isinstance(node, SpatialRelation) and isinstance(node.region, SkyMap):
            from alertissimo.data_layer.transforms.skymap import credible_level

            region = node.region
            position = binding_position(scopes[node.subject.set])
            if position is None:
                return None

            from .skymap import selected_map

            product = selected_map(scopes[region.of.set], region)
            if product is None or not isinstance(encoded := product.get("payload"), str):
                return None
            level = credible_level(encoded, *position)
            if skymap_computations is not None:
                computation = SkyMapComputation("credible_level", product.get("archive_id"), product.get("checksum"))
                skymap_computations[computation] = None
            return None if level is None else level <= region.level
        if isinstance(node, SpatialRelation) and isinstance(node.region, Cone):
            left, right = binding_position(scopes[node.subject.set]), binding_position(scopes[node.region.center.set])
            if left is None or right is None:
                return None
            return _angular_separation_arcsec(left, right) <= node.region.radius.value * _ANGLE_TO_ARCSEC[node.region.radius.unit]
        if isinstance(node, TemporalRelation):
            value = epoch(node.subject.set)
            if value is None:
                return None
            for operator, bound in (("after", node.start), ("before", node.end)):
                if bound is None:
                    continue
                anchor = bound.anchor
                if anchor.kind == "of":
                    target = epoch(anchor.of.set)
                else:
                    instant = anchor.at if anchor.kind == "at" else reference_time
                    target = ((instant - datetime(1858, 11, 17, tzinfo=timezone.utc)).total_seconds() / 86400
                              if instant is not None else None)
                if target is None:
                    return None
                limit = target + bound.offset.total_seconds() / 86400
                if (operator == "after" and value < limit) or (operator == "before" and value > limit):
                    return False
            return True
        return None

    if isinstance(predicate, (SpatialRelation, TemporalRelation)):
        return relation(predicate)
    return evaluate_portfolio_predicate_truth(
        _union(pair), predicate, scoped_portfolios=scopes, unqualified_portfolio=pair.material,
        evaluate_relation=relation, **kwargs,
    )


def match_named_portfolios(
    workflow, index, views, *, forced_payloads, probed=None, reference_time=None, skipped_limits=None,
    skymap_computations=None,
):
    step = workflow.steps[index]
    owners = workflow.match_population_indices(index)
    inputs = workflow.match_input_indices(index)
    populations = []
    for owner, input_index, binding in zip(owners, inputs, step.bindings):
        source = probed if step._counterpart is not None and step._counterpart.name == binding.set else views[input_index]
        brokers = tuple(dict.fromkeys(item.broker for item in workflow.steps[owner].sources))
        populations.append(tuple(PairMember(binding.set, portfolio, brokers)
                                 for portfolio in source.portfolios if summary_object_identity(portfolio) is not None))
    domains_by_member = [
        {member.portfolio.internal_portfolio_id: _bound_measurements(binding, member.portfolio, forced_payloads, skipped_limits)
         for member in population}
        for binding, population in zip(step.bindings, populations)
    ]
    pairs = []
    for left, right in product(*populations):
        identifier = sha256(repr((index, left.name, summary_object_identity(left.portfolio),
                                  right.name, summary_object_identity(right.portfolio))).encode()).hexdigest()[:24]
        identifier = f"pair:{identifier}"
        pair = PortfolioPair(identifier, (left, right), Portfolio(InternalPortfolioId(identifier)))
        domains = [known[member.portfolio.internal_portfolio_id] for known, member in zip(domains_by_member, pair.members)]
        if not all(domains):
            continue

        def witness(level, selected):
            if level == len(domains):
                candidate = replace(pair, bindings=tuple(selected))
                truth = pair_truth(candidate, step.where, reference_time=reference_time,
                                   skymap_computations=skymap_computations)
                return candidate if truth is True else None
            binding = step.bindings[level]
            accepted = None
            for item in domains[level]:
                candidate = witness(level + 1, (*selected, (binding.alias, item)) if binding.alias else selected)
                if candidate is not None:
                    accepted = accepted or candidate
                    if binding.quantifier != "every":
                        break
                elif binding.quantifier == "every":
                    return None
            return accepted

        accepted = witness(0, ())
        if accepted is not None:
            pairs.append(accepted)
    return StepPortfolioResult(index, probed.executions if probed is not None else (),
                               materialized_portfolios=(), pairs=tuple(pairs))


def enrich_pairs(source, own):
    incoming = own.portfolios
    output = []
    for pair in source.pairs:
        members = []
        for member in pair.members:
            identity = summary_object_identity(member.portfolio)
            matches = [item for execution in own.executions for item in execution.portfolios
                       if summary_object_identity(item) == identity
                       and any(None in member.brokers or provenance.broker in member.brokers
                               for provenance in item.executions)]
            portfolio, = consolidate_portfolios((member.portfolio, *(matches or [
                item for item in incoming if summary_object_identity(item) == identity and not item.executions
            ])))
            members.append(replace(member, portfolio=portfolio))
        output.append(replace(pair, members=tuple(members)))
    return replace(own, materialized_portfolios=(), pairs=tuple(output))


def pair_route_identities(view, origin, broker):
    return {identity for pair in view.pairs for member in pair.members
            if None in member.brokers or broker in member.brokers
            if (identity := summary_object_identity(member.portfolio))[0] == origin}


def filter_pairs(source, index, predicate, **kwargs):
    pairs = tuple(pair for pair in source.pairs
                  if predicate is None or pair_truth(pair, predicate, **kwargs) is True)
    return StepPortfolioResult(index, (), materialized_portfolios=(), pairs=pairs)


def derive_pairs(step, source, *, step_index, reference_time, broker_order):
    from alertissimo.orchestration.derivation.derive import derive_portfolio
    from alertissimo.orchestration.ir.steps import DeriveLightcurveStep

    output = []
    for pair in source.pairs:
        args = dict(step_index=step_index, reference_time=reference_time, broker_order=broker_order)
        members = pair.members
        material = pair.material
        if isinstance(step, DeriveLightcurveStep):
            combined = _union(pair)
            curves = tuple(record for record in combined.records if record.semantic_type.startswith("lightcurve@"))
            material = derive_portfolio(step, replace(combined, records=curves, edges=pair.material.edges), **args)
        if not isinstance(step, DeriveLightcurveStep) or step.method != "composite":
            members = tuple(replace(member, portfolio=derive_portfolio(step, member.portfolio, **args))
                            for member in members)
        output.append(replace(pair, members=members, material=material))
    return StepPortfolioResult(step_index, (), materialized_portfolios=(), pairs=tuple(output))
