"""Execute conservative local MatchStep operations over normalized Portfolios."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
from math import acos, cos, isfinite, radians, sin
import re
from typing import Any

from alertissimo.data_layer.representations import (
    InternalEdgeId,
    InternalPortfolioId,
    Portfolio,
    SemanticEdge,
)
from alertissimo.data_layer.semantic_model import validate_portfolio_against_semantic_model
from alertissimo.orchestration.ir.operations import Binding, Cone, Subject
from alertissimo.orchestration.ir.predicates import SpatialRelation
from alertissimo.orchestration.ir.steps import MatchStep, cone_population, retrieval_sources
from alertissimo.orchestration.normalization.models import (
    ExecutionPortfolioResult,
    StepPortfolioResult,
    summary_object_identity,
)


class UnsupportedMatchError(ValueError):
    """Raised when MatchStep asks for semantics not yet implemented safely."""


class MatchInputError(ValueError):
    """Raised when normalized Portfolio evidence is ambiguous or contradictory."""


@dataclass(frozen=True)
class _ObjectGroup:
    """One harmonized matching entity identified by exact survey object identity."""

    identity: tuple[str, str]
    portfolio_ids: tuple[InternalPortfolioId, ...]
    position: tuple[float, float] | None


_POSITION_INSIDE_RE = re.compile(
    r"^\s*position\s+inside\s+"
    r"(?P<value>[+]?(?:\d+(?:\.\d*)?|\.\d+))\s*"
    r"(?P<unit>deg|arcmin|arcsec)\s*$",
    re.IGNORECASE,
)
_ANGLE_TO_ARCSEC = {
    "arcsec": 1.0,
    "arcmin": 60.0,
    "deg": 3600.0,
}


def _finite_coordinate(value: Any, *, name: str) -> float:
    if isinstance(value, bool):
        raise MatchInputError(f"summary {name} must be numeric")
    try:
        coordinate = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise MatchInputError(f"summary {name} must be numeric") from exc
    if not isfinite(coordinate):
        raise MatchInputError(f"summary {name} must be finite")
    return coordinate


def _summary_positions(portfolio: Portfolio) -> tuple[tuple[float, float], ...]:
    positions: list[tuple[float, float]] = []
    for record in portfolio.records:
        if (record.semantic_type.split("@", 1)[0] != "summary"
                or record.get("provenance.position_basis") == "representative_detection"):
            continue
        ra_value = record.get("position.ra")
        dec_value = record.get("position.dec")
        if ra_value is None or dec_value is None:
            continue
        ra = _finite_coordinate(ra_value, name="position.ra")
        dec = _finite_coordinate(dec_value, name="position.dec")
        if not 0.0 <= ra < 360.0:
            raise MatchInputError(f"summary position.ra is outside [0, 360): {ra!r}")
        if not -90.0 <= dec <= 90.0:
            raise MatchInputError(f"summary position.dec is outside [-90, 90]: {dec!r}")
        point = (ra, dec)
        if point not in positions:
            positions.append(point)
    return tuple(positions)


def _matching_portfolios(source: StepPortfolioResult) -> tuple[Portfolio, ...]:
    """Return the semantic objects Match is allowed to inspect.

    Legacy direct-normalization views retain their execution-local constituents so
    the established Match projection contract remains unchanged. Once a Step carries
    an explicit materialized snapshot, that snapshot is authoritative: it already
    harmonizes exact identities and may contain evidence inherited from earlier
    retrieval Steps that is absent from the current Step's own physical executions.
    """

    if source.materialized_portfolios is not None:
        return source.portfolios
    return tuple(
        portfolio
        for execution in source.executions
        for portfolio in execution.portfolios
    )


def _groups(source: StepPortfolioResult) -> tuple[_ObjectGroup, ...]:
    """Group exact ``(origin, object_id)`` identities before any matching."""

    grouped: dict[tuple[str, str], list[Portfolio]] = {}
    order: list[tuple[str, str]] = []
    for portfolio in _matching_portfolios(source):
        identity = summary_object_identity(portfolio)
        if identity is None:
            continue
        if identity not in grouped:
            grouped[identity] = []
            order.append(identity)
        if all(
            item.internal_portfolio_id != portfolio.internal_portfolio_id
            for item in grouped[identity]
        ):
            grouped[identity].append(portfolio)

    result: list[_ObjectGroup] = []
    for identity in order:
        portfolios = grouped[identity]
        positions: list[tuple[float, float]] = []
        for portfolio in portfolios:
            for position in _summary_positions(portfolio):
                if position not in positions:
                    positions.append(position)
        if len(positions) > 1:
            raise MatchInputError(
                "matching requires one unambiguous object-level summary position for "
                f"{identity!r}; found {positions!r}"
            )
        result.append(
            _ObjectGroup(
                identity=identity,
                portfolio_ids=tuple(
                    portfolio.internal_portfolio_id for portfolio in portfolios
                ),
                position=positions[0] if positions else None,
            )
        )
    return tuple(result)


def _angular_separation_arcsec(
    left: tuple[float, float], right: tuple[float, float]
) -> float:
    ra1, dec1 = map(radians, left)
    ra2, dec2 = map(radians, right)
    cosine = sin(dec1) * sin(dec2) + cos(dec1) * cos(dec2) * cos(ra1 - ra2)
    cosine = max(-1.0, min(1.0, cosine))
    return acos(cosine) * 206264.80624709636


def _edge_id(
    *, step_index: int, left: tuple[str, str], right: tuple[str, str]
) -> InternalEdgeId:
    endpoints = sorted((f"{left[0]}:{left[1]}", f"{right[0]}:{right[1]}"))
    material = "\0".join(("--spatially_near--", str(step_index), *endpoints))
    digest = sha256(material.encode("utf-8")).hexdigest()[:24]
    return InternalEdgeId(f"edge:match:{step_index}:{digest}")


def _append_edge(portfolio: Portfolio, edge: SemanticEdge) -> Portfolio:
    for existing in portfolio.edges:
        if existing.internal_edge_id != edge.internal_edge_id:
            continue
        if existing != edge:
            raise MatchInputError(
                "conflicting semantic edges share internal edge ID "
                f"{edge.internal_edge_id.value!r}"
            )
        return portfolio
    updated = Portfolio(
        internal_portfolio_id=portfolio.internal_portfolio_id,
        records=portfolio.records,
        edges=portfolio.edges + (edge,),
        executions=portfolio.executions,
    )
    validate_portfolio_against_semantic_model(updated)
    return updated


def position_match_radius(predicate: Any) -> float | None:
    """Read the semantic ``position inside <angle>`` Match predicate."""

    if not isinstance(predicate, str):
        return None
    match = _POSITION_INSIDE_RE.fullmatch(predicate)
    if match is None:
        return None
    threshold = float(match.group("value")) * _ANGLE_TO_ARCSEC[
        match.group("unit").lower()
    ]
    return threshold if threshold > 0.0 else None


def _named_probe_cone(step):
    from alertissimo.orchestration.ir.predicates import conjuncts

    probe = step._counterpart.name
    scopes = {binding.set: Binding(set=binding.set, grain="object") for binding in step.bindings}
    scopes.update({binding.alias: binding for binding in step.bindings if binding.alias})
    for relation in conjuncts(step.where):
        if not (isinstance(relation, SpatialRelation) and isinstance(relation.region, Cone)
                and isinstance(relation.region.center, Subject)):
            continue
        left = scopes.get(relation.subject.set)
        right = scopes.get(relation.region.center.set)
        if left is None or right is None or left.set == right.set:
            continue
        if left.set == probe and left.grain == "object":
            return relation.region, right
        if right.set == probe and right.grain == "object":
            return relation.region, left
    raise UnsupportedMatchError("an unbounded set needs an 'inside <radius> of' cone around the other set")


def _position_match_contract(step: MatchStep) -> tuple[tuple[str, ...], float]:
    if step.pairwise:
        region, _ = _named_probe_cone(step)
        return step._candidate_origins, region.radius.value * _ANGLE_TO_ARCSEC[region.radius.unit]
    relation = step.where
    if not isinstance(relation, SpatialRelation) or not isinstance(relation.region, Cone) or not isinstance(relation.region.center, Subject):
        raise UnsupportedMatchError("positional Match requires a cone centered on another binding")
    origins = step._candidate_origins
    if not origins:
        raise UnsupportedMatchError("positional Match requires at least one explicit candidate origin")
    sources = retrieval_sources(step)
    if sources and (len(sources) != 1 or sources[0].origin not in {"ztf", "lsst"}
                    or sources[0].origin in origins or sources[0].broker is None or not set(origins) <= {"ztf", "lsst"}):
        raise UnsupportedMatchError("external counterpart matching requires opposite ZTF/LSST surveys and one explicit broker")
    radius = relation.region.radius
    return origins, radius.value * _ANGLE_TO_ARCSEC[radius.unit]


def _counterpart_cone(step, *, ra=0.0, dec=0.0):
    _, radius = _position_match_contract(step)
    return cone_population(sources=retrieval_sources(step), ra=ra, dec=dec, radius=radius)


def match_step_portfolios(
    step: MatchStep,
    source: StepPortfolioResult,
    *,
    step_index: int,
    counterparts: StepPortfolioResult | None = None,
) -> StepPortfolioResult:
    """Return the relationally filtered MatchStep semantic view.

    Matching reads only the source Step's normalized semantic material. For a plain
    source this preserves the established execution-local projection contract. For
    an accumulated source, the explicit materialized Portfolio snapshot is
    authoritative, allowing Match to use evidence retrieved by earlier Steps even
    though those executions do not belong physically to the immediately preceding
    provider Step.

    Match remains a pairwise filter: only semantic objects participating in at least
    one accepted relation survive. Earlier Step views are never mutated.
    """

    origins, threshold = _position_match_contract(step)
    allowed_origins = frozenset(origins)
    candidate_ids = {group.identity for group in _groups(source) if group.identity[0] in allowed_origins}
    counterpart_ids = set()
    own_executions = ()
    if retrieval_sources(step):
        if counterparts is None:
            raise UnsupportedMatchError("external-counterpart MatchStep requires acquired counterpart evidence")
        from alertissimo.orchestration.normalization.models import consolidate_portfolios
        own_executions = counterparts.executions
        counterpart_ids = {group.identity for group in _groups(counterparts)
                           if group.identity[0] == retrieval_sources(step)[0].origin}
        combined = consolidate_portfolios((*source.portfolios, *counterparts.portfolios))
        source = StepPortfolioResult(step_index=source.step_index, executions=(),
                                     materialized_portfolios=combined)
        allowed_origins |= {retrieval_sources(step)[0].origin}
    groups = tuple(
        group
        for group in _groups(source)
        if group.identity[0] in allowed_origins and group.position is not None
    )

    matching_portfolios = _matching_portfolios(source)
    by_id: dict[InternalPortfolioId, Portfolio] = {}
    for portfolio in matching_portfolios:
        existing = by_id.get(portfolio.internal_portfolio_id)
        if existing is not None and existing != portfolio:
            raise MatchInputError(
                "conflicting Portfolio content shares internal portfolio ID "
                f"{portfolio.internal_portfolio_id.value!r}"
            )
        by_id[portfolio.internal_portfolio_id] = portfolio

    matched_portfolio_ids: set[InternalPortfolioId] = set()
    for left, right in combinations(groups, 2):
        if retrieval_sources(step) and not (
            left.identity in candidate_ids and right.identity in counterpart_ids
            or right.identity in candidate_ids and left.identity in counterpart_ids
        ):
            continue
        separation = _angular_separation_arcsec(left.position, right.position)
        if separation > threshold:
            continue
        matched_portfolio_ids.update(left.portfolio_ids)
        matched_portfolio_ids.update(right.portfolio_ids)
        edge_id = _edge_id(step_index=step_index, left=left.identity, right=right.identity)
        fields = {
            "angular_separation": separation,
            "basis": "summary.position",
        }
        left_remote = right.portfolio_ids[0]
        right_remote = left.portfolio_ids[0]

        for local_id in left.portfolio_ids:
            by_id[local_id] = _append_edge(
                by_id[local_id],
                SemanticEdge(
                    edge_id,
                    "--spatially_near--",
                    local_id,
                    left_remote,
                    fields,
                ),
            )
        for local_id in right.portfolio_ids:
            by_id[local_id] = _append_edge(
                by_id[local_id],
                SemanticEdge(
                    edge_id,
                    "--spatially_near--",
                    local_id,
                    right_remote,
                    fields,
                ),
            )

    if source.materialized_portfolios is not None:
        materialized = tuple(
            by_id[portfolio.internal_portfolio_id]
            for portfolio in source.portfolios
            if portfolio.internal_portfolio_id in matched_portfolio_ids
        )
        return StepPortfolioResult(
            step_index=step_index,
            executions=own_executions,
            materialized_portfolios=materialized,
        )

    return StepPortfolioResult(
        step_index=step_index,
        executions=tuple(
            ExecutionPortfolioResult(
                execution_id=execution.execution_id,
                portfolios=tuple(
                    by_id[portfolio.internal_portfolio_id]
                    for portfolio in execution.portfolios
                    if portfolio.internal_portfolio_id in matched_portfolio_ids
                ),
            )
            for execution in source.executions
        ),
    )


__all__ = [
    "MatchInputError",
    "UnsupportedMatchError",
    "match_step_portfolios",
]
