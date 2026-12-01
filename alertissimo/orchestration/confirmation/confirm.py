"""Existence- and proposition-quorum semantics for ``ConfirmStep``.

A Confirm occurrence owns real provider lookup/evidence executions, then evaluates a
local quorum over normalized execution-local Portfolios. Each explicit
(broker, classifier producer) voice contributes at most one vote per exact
(survey, object ID), regardless of returned rows, versions or repeated executions.
An unset producer retains the broker's existing headline/existence behavior.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

from alertissimo.data_layer.representations import Portfolio
from alertissimo.data_layer.runtime.classification_headline import classification_derived_reference, materialize_headlines
from alertissimo.orchestration.ir.predicates import iter_semantic_references
from alertissimo.orchestration.ir import ConfirmStep, Source
from .capability import reviewed_classifier_voice, voice_predicate
from alertissimo.orchestration.normalization.models import (
    StepPortfolioResult,
    consolidate_portfolios,
    summary_object_identity,
)
from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate


class ConfirmExecutionError(ValueError):
    """Raised when confirmation evidence cannot be attributed unambiguously."""


def _execution_broker(execution_id: str, portfolios: tuple[Portfolio, ...]) -> str:
    brokers = {
        provenance.broker
        for portfolio in portfolios
        for provenance in portfolio.executions
        if provenance.internal_execution_id.value == execution_id
    }
    if len(brokers) != 1:
        raise ConfirmExecutionError(
            "confirm execution must resolve to exactly one broker from normalized "
            f"provenance; execution_id={execution_id!r}, brokers={sorted(brokers)!r}"
        )
    return next(iter(brokers))


def _declared_brokers(step: ConfirmStep) -> frozenset[str]:
    return frozenset(source.broker for source in step.sources if source.broker is not None)


def _portfolio_attests(step: ConfirmStep, portfolio: Portfolio) -> bool:
    if step.predicate is None:
        return True
    return evaluate_portfolio_predicate(portfolio, step.predicate)


def _voices_for_candidate(step, broker, origin):
    if not step.sources:
        return (Source(broker=broker, origin=origin),)
    return tuple(source for source in step.sources
                 if source.broker in (None, broker) and source.origin in (None, origin))


def _voice_attests(step, portfolio, voice, identity):
    if voice.producer is None:
        return _portfolio_attests(step, portfolio)
    if not reviewed_classifier_voice(voice.broker, identity[0], voice.producer):
        return False  # Unavailable in this survey, even when another survey admits it.
    # Read-only witness projection. Keep every original assertion in stored output;
    # only this classifier's records may witness its vote. Status and condition
    # bind the same assertion through the existing scalar predicate evaluator.
    records = tuple(record for record in portfolio.records
                    if record.semantic_type.partition("@")[0] != "classification"
                    or record.semantic_type.partition("@")[2].partition(":")[0] == voice.producer)
    removed = {record.internal_record_id for record in portfolio.records} - {
        record.internal_record_id for record in records
    }
    edges = tuple(edge for edge in portfolio.edges
                  if not any(value in removed for value in (edge.subject, edge.target)))
    witness = replace(portfolio, records=records, edges=edges)
    return evaluate_portfolio_predicate(witness, voice_predicate(step.predicate, voice))


def confirm_step_portfolios(
    step: ConfirmStep,
    source: StepPortfolioResult,
    own: StepPortfolioResult,
    *,
    step_index: int,
) -> StepPortfolioResult:
    """Return the Confirm occurrence view after an explicit-voice quorum.

    ``source`` is the immutable candidate/material view entering Confirm. ``own``
    contains only this Confirm occurrence's normalized physical executions. For bare
    confirmation, a vote means that one execution produced the same exact
    ``(origin, object_id)`` identity as an entering candidate. For proposition
    confirmation, that execution-local Portfolio must additionally satisfy
    ``step.predicate``.

    The resulting Step keeps all of Confirm's occurrence-local physical execution
    groups for audit, while ``materialized_portfolios`` contains only candidates
    meeting the quorum plus the new evidence accumulated for those survivors.
    """

    if step.required_agreement < 1:  # IR validation normally guards this.
        raise ConfirmExecutionError("confirm required_agreement must be positive")

    candidate_identities = {
        identity
        for portfolio in source.portfolios
        for identity in [summary_object_identity(portfolio)]
        if identity is not None
    }
    declared_brokers = _declared_brokers(step)
    votes: dict[tuple[str, str], set[tuple[str, str | None]]] = defaultdict(set)
    normalized = any(source.producer is not None for source in step.sources) or (
        step.predicate is not None and any(
            classification_derived_reference(ref) for ref in iter_semantic_references(step.predicate)
        )
    )
    broker_material = defaultdict(list)

    for execution in own.executions:
        if not execution.portfolios:
            continue
        broker = _execution_broker(execution.execution_id, execution.portfolios)
        if declared_brokers and broker not in declared_brokers:
            raise ConfirmExecutionError(
                f"confirm execution broker {broker!r} is not one of the declared sources"
            )
        if normalized:
            broker_material[broker].extend(execution.portfolios)
            continue
        for portfolio in execution.portfolios:
            identity = summary_object_identity(portfolio)
            if (
                identity is not None
                and identity in candidate_identities
                and _portfolio_attests(step, portfolio)
            ):
                if _voices_for_candidate(step, broker, identity[0]):
                    votes[identity].add((broker, None))

    # Compose only this occurrence's evidence within one broker. Inherited
    # candidate assertions and another broker's methods cannot supply its vote.
    for broker, portfolios in broker_material.items():
        for portfolio in consolidate_portfolios(tuple(portfolios)):
            portfolio = materialize_headlines(portfolio)
            identity = summary_object_identity(portfolio)
            if identity in candidate_identities:
                for voice in _voices_for_candidate(step, broker, identity[0]):
                    if _voice_attests(step, portfolio, voice, identity):
                        votes[identity].add((broker, voice.producer))

    survivors = {
        identity
        for identity in candidate_identities
        if len(votes.get(identity, ())) >= step.required_agreement
    }

    accumulated = consolidate_portfolios(source.portfolios + own.portfolios)
    materialized = tuple(
        materialize_headlines(portfolio)
        for portfolio in accumulated
        if summary_object_identity(portfolio) in survivors
    )
    return StepPortfolioResult(
        step_index=step_index,
        executions=own.executions,
        materialized_portfolios=materialized,
    )
