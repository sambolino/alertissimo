"""Existence- and proposition-quorum semantics for ``ConfirmStep``.

A Confirm occurrence owns real provider lookup/evidence executions, then evaluates a
local quorum over normalized execution-local Portfolios. Each explicit
(broker, classifier producer) voice contributes at most one vote per exact
(survey, object ID), regardless of returned rows, versions or repeated executions.
An unset producer retains the broker's existing headline/existence behavior.
"""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import endpoint_time_context, retrieval_sources

from collections import defaultdict
from dataclasses import replace

from alertissimo.data_layer.representations import Portfolio
from alertissimo.data_layer.runtime.classification_headline import (
    HeadlinePolicyError, derive_headline_fields, load_policy, materialize_headlines,
)
from alertissimo.orchestration.ir.steps import ConfirmStep
from alertissimo.orchestration.ir.operations import Source
from .capability import reviewed_classifier_voice, voice_predicate
from alertissimo.orchestration.normalization.models import (
    StepPortfolioResult,
    consolidate_portfolios,
    summary_object_identity,
)
from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate, prune_portfolios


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
    return frozenset(source.broker for source in retrieval_sources(step) if source.broker is not None)


def _portfolio_attests(step: ConfirmStep, portfolio: Portfolio) -> bool:
    if step.condition is None:
        return True
    return evaluate_portfolio_predicate(portfolio, step.condition)


def _voices_for_candidate(step, broker, origin):
    if not retrieval_sources(step):
        return (Source(broker=broker, origin=origin),)
    return tuple(source for source in retrieval_sources(step)
                 if source.broker in (None, broker) and source.origin in (None, origin))


def _voice_attests(step, portfolio, voice, identity):
    witness = portfolio
    if voice.producer is not None:
        if not reviewed_classifier_voice(voice.broker, identity[0], voice.producer):
            return False  # Unavailable in this survey, even when another survey admits it.
        # Evaluate the named producer's records while keeping the stored witness intact.
        records = tuple(record for record in portfolio.records
                        if record.semantic_type.partition("@")[0] != "classification"
                        or record.semantic_type.partition("@")[2].partition(":")[0] == voice.producer)
        removed = {record.internal_record_id for record in portfolio.records} - {
            record.internal_record_id for record in records
        }
        edges = tuple(edge for edge in portfolio.edges if edge.subject not in removed and edge.target not in removed)
        witness = replace(portfolio, records=records, edges=edges)
    question = voice_predicate(step.condition, voice)
    if question is None:
        return True
    # Complementary calls by the same voice can carry fields of its one summary.
    # Use the same transient completion and conflict handling as a Filter.
    sources = {execution.endpoint for execution in witness.executions}
    summary_evidence = (frozenset(execution.internal_execution_id.value for execution in witness.executions)
                        if len(sources) > 1 else frozenset())
    return bool(prune_portfolios((witness,), question, summary_evidence=summary_evidence))




def discovery_evidence(run, step_index, plan, views, results, registry):
    """Resolve pair-local decisions solely from stored plans and execution receipts.

    Presence is always locally verified. Exact absence may settle a miss; a
    complete earlier classification recipe may settle either truth or unknown.
    No invented execution or derived negative classification is stored.
    """
    from alertissimo.orchestration.ir.steps import RetrieveClassificationStep
    from alertissimo.orchestration.runtime import StepRunState
    from alertissimo.data_layer.runtime.record_builder import _bound_target_ids
    refs = plan.discovery_evidence_from
    if not refs or plan.candidate_input_from is None:
        return frozenset(), ()
    population = {summary_object_identity(portfolio)
                  for portfolio in views[plan.candidate_input_from.step_index].portfolios}
    population = {identity for identity in population if identity is not None and identity[0] == plan.origin}
    if not population:
        return frozenset(), ()
    step = run.workflow.steps[step_index]
    condition = (run.workflow.steps[step.evidence_for].condition
                 if isinstance(step, RetrieveClassificationStep) and step.evidence_for is not None
                 else step.condition)
    try:
        policy = load_policy(plan.broker, plan.origin)
        exact = (policy.get("discovery") or {}).get("status") == "exact"
    except HeadlinePolicyError:
        policy, exact = None, False

    seen, complete = set(), True
    delivered = []
    for reference in refs:
        owner = run.steps[reference.step_index]
        root = owner.endpoint_plans[reference.plan_index]
        indexes = owner.execution_plan_indexes or tuple(range(len(results[reference.step_index].executions)))
        receipts = {execution.internal_execution_id.value for index, execution in
                    zip(indexes, results[reference.step_index].executions) if index == reference.plan_index}
        if owner.latest_walk is not None:
            receipts.difference_update(owner.latest_walk.discarded_execution_ids)
            complete &= reference.plan_index in owner.latest_walk.exhausted_plan_indexes
        complete &= owner.state == StepRunState.SUCCEEDED and bool(receipts)
        realization = root.predicate_realization
        complete &= (realization is not None and realization.pushdown is not None and realization.residual is None)
        complete &= not bool({"page", "offset", "limit", "count"} & set(root.request_params))
        search = run.workflow.steps[reference.step_index]
        # A canonical population checks the whole headline after its own
        # evidence steps. Older separate-prune plans keep their top-up rules.
        reuse_delivered = (exact and search.condition == condition
                           and run.workflow.population_evidence_end(reference.step_index) > reference.step_index)
        if endpoint_time_context(search) is not None:
            complete &= (root.time_selection is not None and root.time_selection.complete
                         and root.time_selection.method == "native"
                         and root.time_selection.mode == endpoint_time_context(search)["mode"])
        for execution in views[reference.step_index].executions:
            if execution.execution_id not in receipts:
                continue
            for portfolio in execution.portfolios:
                identity = summary_object_identity(portfolio)
                seen.add(identity)
                if reuse_delivered and identity in population:
                    delivered.append(portfolio)
    settled = population - seen if complete else set()
    inherited = []
    for index, earlier in enumerate(run.workflow.steps[:step_index]):
        if not isinstance(earlier, RetrieveClassificationStep) or earlier.evidence_for is None:
            continue
        if run.workflow.steps[earlier.evidence_for].condition != condition:
            continue
        owner = run.steps[index]
        relevant = [(position, item) for position, item in enumerate(owner.endpoint_plans)
                    if item.required and (item.broker, item.origin) == (plan.broker, plan.origin)]
        if not relevant or any(item.discovery_evidence_from != refs for _, item in relevant):
            continue
        indexes = owner.execution_plan_indexes or tuple(range(len(results[index].executions)))
        covered = set(population)
        for position, item in relevant:
            received = {(plan.origin, str(oid)) for current, execution in zip(indexes, results[index].executions)
                        if current == position and (owner.latest_walk is None or execution.internal_execution_id.value not in owner.latest_walk.discarded_execution_ids)
                        for oid in _bound_target_ids(execution, providers_root=registry.root)}
            covered &= received
        settled.update(covered)
        inherited.extend(portfolio for execution in views[index].executions for portfolio in execution.portfolios
                         if summary_object_identity(portfolio) in covered
                         and all(provenance.broker == plan.broker and provenance.origin == plan.origin
                                 for provenance in portfolio.executions))
    # On replay, keep an acquisition that the saved receipt actually made.
    # In an unexecuted step the result does not yet exist.
    covered_now = set()
    if step_index < len(results):
        owner = run.steps[step_index]
        plan_index = owner.endpoint_plans.index(plan)
        indexes = owner.execution_plan_indexes or tuple(range(len(results[step_index].executions)))
        discarded = set(owner.latest_walk.discarded_execution_ids) if owner.latest_walk else set()
        covered_now = {(plan.origin, str(oid)) for index, execution in zip(indexes, results[step_index].executions)
                       if index == plan_index and execution.internal_execution_id.value not in discarded
                       for oid in _bound_target_ids(execution, providers_root=registry.root)}
    for portfolio in consolidate_portfolios(tuple(delivered)):
        identity = summary_object_identity(portfolio)
        if identity in settled or identity in covered_now:
            continue
        headline = derive_headline_fields(portfolio, broker=plan.broker, origin=plan.origin, policy=policy)
        # A lower-precedence label doesn't rule out an undelivered preferred one.
        if (headline["best.status"] == "available" and headline.get("best.taxon")
                and headline.get("best.source_method") == policy["headline"][0]):
            settled.add(identity)
            inherited.append(portfolio)
    return frozenset(settled), tuple(inherited)


def prior_confirmation_evidence(run, step_index, views, results, registry):
    material = []
    for plan in run.steps[step_index].endpoint_plans:
        if plan.discovery_evidence_from:
            settled, portfolios = discovery_evidence(run, step_index, plan, views, results, registry)
            if run.steps[step_index].endpoint_plans.index(plan) in run.steps[step_index].vacuous_plan_indexes:
                population = {summary_object_identity(portfolio) for portfolio in
                              views[plan.candidate_input_from.step_index].portfolios}
                if any(identity is not None and identity[0] == plan.origin and identity not in settled for identity in population):
                    raise ConfirmExecutionError("vacuous discovery evidence has unresolved candidate inputs")
            material.extend(portfolios)
    return tuple(material)


def confirm_step_portfolios(
    step: ConfirmStep,
    source: StepPortfolioResult,
    own: StepPortfolioResult,
    *,
    step_index: int,
    prior_evidence: tuple[Portfolio, ...] = (),
) -> StepPortfolioResult:
    """Return the Confirm occurrence view after an explicit-voice quorum.

    ``source`` is the immutable candidate/material view entering Confirm. ``own``
    contains only this Confirm occurrence's normalized physical executions. For bare
    confirmation, a vote means that one execution produced the same exact
    ``(origin, object_id)`` identity as an entering candidate. For proposition
    confirmation, that execution-local Portfolio must additionally satisfy
    ``step.condition``.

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
    composite = step.condition is not None or any(source.producer is not None for source in retrieval_sources(step))
    broker_material = defaultdict(list)
    for portfolio in prior_evidence:
        brokers = {execution.broker for execution in portfolio.executions}
        if len(brokers) != 1:
            raise ConfirmExecutionError("prior confirmation evidence must be broker-local")
        broker_material[next(iter(brokers))].append(portfolio)

    for execution in own.executions:
        if not execution.portfolios:
            continue
        broker = _execution_broker(execution.execution_id, execution.portfolios)
        if declared_brokers and broker not in declared_brokers:
            raise ConfirmExecutionError(
                f"confirm execution broker {broker!r} is not one of the declared sources"
            )
        if composite:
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
