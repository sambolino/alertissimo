"""Reduce a complete normalized candidate universe using canonical selection."""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import is_search, endpoint_time_context

import math
from collections.abc import Mapping
from dataclasses import replace

from alertissimo.orchestration.ir.steps import RetrievePopulationStep, RetrievePopulationStep, Step
from alertissimo.orchestration.ir.models import WorkflowIR
from alertissimo.orchestration.runtime.models import StepRun

from .models import StepPortfolioResult, summary_object_identity


def active_step_execution(step_run, result=None):
    """Exclude discarded receipts from semantic inputs or metadata-only checks."""
    receipt = step_run.latest_walk
    if receipt is None or not receipt.discarded_execution_ids:
        return step_run, result
    discarded = set(receipt.discarded_execution_ids)
    indexes = step_run.execution_plan_indexes or tuple(range(len(step_run.execution_ids)))
    retained = [(index, execution_id) for index, execution_id in zip(indexes, step_run.execution_ids)
                if execution_id not in discarded]
    owner = step_run.model_copy(update={
        "execution_ids": tuple(execution_id for _, execution_id in retained),
        "execution_plan_indexes": tuple(index for index, _ in retained), "latest_walk": None,
    })
    active_result = (replace(result, executions=tuple(execution for execution in result.executions
                        if execution.internal_execution_id.value not in discarded))
                     if result is not None else None)
    return owner, active_result


def _recency_mjd(record, step_run=None, time_scale=None):
    from alertissimo.data_layer.transforms.temporal import mjd_to_utc
    if time_scale is None:
        # Only discovery owners declare recency. Required history/top-up plans
        # do not overwrite their root's clock with a default UTC value.
        scales = {plan.recency_time_scale for plan in step_run.endpoint_plans
                  if plan.candidate_input_from_plan is None
                  and record.semantic_type == f"summary@{plan.origin}:{plan.broker}"} if step_run is not None else set()
        if len(scales) > 1:
            raise SearchSelectionError("conflicting declared recency time scales")
        time_scale = next(iter(scales), "utc")
    return mjd_to_utc(record.get("time.last_mjd"), time_scale)


def walk_position(portfolio, step_run=None, *, time_scale=None):
    identity = summary_object_identity(portfolio)
    if identity is None:
        raise SearchSelectionError("walk candidate lacks an unambiguous survey/object ID")
    origin, oid = identity
    values = [_recency_mjd(record, step_run, time_scale) for record in portfolio.records
              if record.semantic_type.startswith(f"summary@{origin}:")
              and str(record.get("identity.object_id")) == oid and record.get("time.last_mjd") is not None]
    if not values or any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
        raise SearchSelectionError("walk candidate lacks finite mapped recency")
    return -max(values), origin, oid


def apply_walk_cutoff(step_run, view):
    receipt = step_run.latest_walk
    if receipt is None:
        return view
    if receipt.cutoff is None:
        return replace(view, materialized_portfolios=()) if receipt.status == "budget_exhausted" else view
    cutoff = receipt.cutoff
    position = (-cutoff.mjd, cutoff.origin, cutoff.object_id)
    return StepPortfolioResult(step_index=view.step_index, executions=view.executions,
                               materialized_portfolios=tuple(portfolio for portfolio in view.portfolios
                                   if walk_position(portfolio, step_run) <= position))


class SearchSelectionError(ValueError):
    """A candidate has no trustworthy identity or numeric recency value."""


def validate_latest_selection_payloads(step_run: StepRun, result, *, graph=None) -> None:
    """Check exact coverage before a required summary can establish recency."""
    from alertissimo.data_layer.runtime.payload_paths import extract_raw_field, RawFieldMissing
    step_run, result = active_step_execution(step_run, result)
    indexes = step_run.execution_plan_indexes or tuple(range(len(step_run.endpoint_plans)))
    for owner, plan in enumerate(step_run.endpoint_plans):
        proof = plan.latest_selection
        if proof is None:
            continue
        if proof.evidence_plan_index >= len(step_run.endpoint_plans):
            raise SearchSelectionError("latest summary references unavailable evidence")
        evidence = step_run.endpoint_plans[proof.evidence_plan_index]
        if (not plan.required or not evidence.required
            or (plan.broker, plan.origin) != (evidence.broker, evidence.origin)
            or evidence.candidate_input_from_plan is None
            or evidence.candidate_input_from_plan.plan_index != owner):
            raise SearchSelectionError("latest summary must be required evidence owned by discovery")
        if len(indexes) != len(result.executions):
            raise SearchSelectionError("latest requires aligned physical execution groups")
        if owner not in indexes:
            raise SearchSelectionError("latest requires an executed discovery response")
        def identities(index, field, recency=False):
            values = []
            try:
                for current, execution in zip(indexes, result.executions):
                    if current != index:
                        continue
                    rows = execution.payload
                    if isinstance(rows, Mapping) and graph is not None:
                        current_plan = step_run.endpoint_plans[index]
                        paths = {item.payload_path for item in graph.fields_for_endpoint(
                            current_plan.broker, current_plan.origin, current_plan.endpoint)
                            if item.semantic_record_type == f"summary@{current_plan.origin}:{current_plan.broker}"
                            and item.relative_field_path == "identity.object_id" and item.raw_field == field}
                        if len(paths) != 1:
                            raise ValueError("latest discovery needs one declared identity collection")
                        path, = paths
                        if not path.endswith("[]") or path == "[]":
                            raise ValueError("latest discovery needs a declared object-array path")
                        rows = extract_raw_field(rows, path[:-2])
                    if not isinstance(rows, list):
                        raise ValueError("expected a complete array response")
                    for row in rows:
                        value = extract_raw_field(row, field)
                        if type(value) not in (str, int) or not str(value):
                            raise ValueError("invalid object identity")
                        values.append(str(value))
                        if recency:
                            date = extract_raw_field(row, proof.recency_field)
                            if type(date) not in (int, float) or not math.isfinite(date):
                                raise ValueError("missing or invalid recency")
            except (RawFieldMissing, KeyError, TypeError, ValueError) as error:
                raise SearchSelectionError("missing or malformed latest discovery/summary evidence") from error
            if len(values) != len(set(values)):
                raise SearchSelectionError("duplicate latest discovery/summary identity")
            return set(values)
        if proof.history is not None:
            if proof.history.evidence_plan_index != proof.evidence_plan_index:
                raise SearchSelectionError("latest history conflicts with its evidence plan")
            # Histories are requested after normalized root predicate pruning.
            # Raw per-request identity coverage is checked by the temporal guard;
            # normalized candidate coverage is checked before global ranking.
            partitions = {}
            try:
                if proof.discovery_partition is None or proof.evidence_partition is None:
                    raise ValueError("missing mapped partition identity")
                for index, execution in zip(indexes, result.executions):
                    if index != owner:
                        continue
                    if not isinstance(execution.payload, (list, tuple)):
                        raise ValueError("expected complete discovery collection")
                    for row in execution.payload:
                        try:
                            object_id = extract_raw_field(row, proof.discovery_identity)
                        except RawFieldMissing:
                            continue  # The source-qualified identity residual excludes foreign rows.
                        if object_id is None:
                            continue
                        partition = extract_raw_field(row, proof.discovery_partition)
                        if any(type(value) not in (str, int) or str(value) == "" for value in (object_id, partition)):
                            raise ValueError("invalid discovery object/partition identity")
                        previous = partitions.setdefault(str(object_id), str(partition))
                        if previous != str(partition):
                            raise ValueError("conflicting history partitions for one object")
                for index, execution in zip(indexes, result.executions):
                    if index != proof.evidence_plan_index:
                        continue
                    object_id = extract_raw_field(execution.payload, proof.evidence_identity)
                    partition = extract_raw_field(execution.payload, proof.evidence_partition)
                    if type(partition) not in (str, int) or str(partition) == "" or partitions[str(object_id)] != str(partition):
                        raise ValueError("history response does not match discovery partition")
            except (RawFieldMissing, KeyError, TypeError, ValueError) as error:
                raise SearchSelectionError(f"missing or conflicting latest history partition: {error}") from error
            continue
        expected = identities(owner, proof.discovery_identity)
        actual = identities(proof.evidence_plan_index, proof.evidence_identity, True)
        if expected != actual:
            raise SearchSelectionError("latest summary does not cover exactly the discovery identities")


def _latest_history_scopes(step_run: StepRun, view: StepPortfolioResult):
    """Locate complete histories and the normalized population that owns them."""
    step_run, _ = active_step_execution(step_run)
    plans = tuple((i, p) for i, p in enumerate(step_run.endpoint_plans)
                  if p.latest_selection is not None and p.latest_selection.history is not None)
    if not plans:
        return ()
    indexes = step_run.execution_plan_indexes or tuple(range(len(step_run.endpoint_plans)))
    executions = {execution.execution_id: execution for execution in view.executions}
    if len(indexes) != len(step_run.execution_ids) or not set(step_run.execution_ids).issubset(executions):
        raise SearchSelectionError("latest history requires aligned normalized executions")
    def ids_for_plan(index):
        return {eid for eid, owner in zip(step_run.execution_ids, indexes) if owner == index}
    scopes = []
    for owner, plan in plans:
        proof = plan.latest_selection.history
        index = proof.evidence_plan_index
        if (proof.mode != "last" or proof.reduction != "max" or proof.method != "material"
            or not proof.complete or proof.time_scale not in {"utc", "tai"}
            or proof.detection_identity != "measurement.identity.source_id"
            or proof.response_identity is None or proof.target_parameter is None
            or proof.target_collection is not None or index >= len(step_run.endpoint_plans)):
            raise SearchSelectionError("latest requires complete identified detection history")
        evidence = step_run.endpoint_plans[index]
        if (not plan.required or not evidence.required
            or (plan.broker, plan.origin) != (evidence.broker, evidence.origin)
            or evidence.candidate_input_from_plan is None
            or evidence.candidate_input_from_plan.plan_index != owner):
            raise SearchSelectionError("latest history must belong to its required discovery")
        candidates = {summary_object_identity(portfolio) for eid in ids_for_plan(owner)
                      for portfolio in executions[eid].portfolios}
        scopes.append((plan, proof, candidates, ids_for_plan(index)))
    return tuple(scopes)


def apply_search_selection(
    step: Step, view: StepPortfolioResult, step_run: StepRun | None = None, *,
    recency_view: StepPortfolioResult | None = None,
) -> StepPortfolioResult:
    """Apply latest once, after residual pruning and object consolidation.

    Physical execution groups remain available for audit. The selected immutable
    material snapshot supplies downstream IDs and final semantic results. No
    per-page, per-source, or per-batch limits are imposed here.
    A deferred boundary supplies the owner's ``recency_view`` separately so
    enrichment changes retained material without changing the ranking evidence.
    """
    if not isinstance(step, RetrievePopulationStep) or step.recency is None:
        return view
    if step.recency.after is not None:
        if step_run is None:
            raise SearchSelectionError("deferred latest requires its discovery StepRun")
        if view.step_index != step.recency.after:
            if view.step_index != step_run.step_index:
                raise SearchSelectionError("deferred latest must run at discovery or its initial Filter/Confirm")
            return view
        if recency_view is None or recency_view.step_index != step_run.step_index:
            raise SearchSelectionError("deferred latest requires its original discovery recency view")
    if is_search(step) and step.semantic_type != "summary":
        raise SearchSelectionError("latest currently requires summary candidates")
    ranking_view = recency_view if recency_view is not None else view
    histories = _latest_history_scopes(step_run, ranking_view) if step_run is not None else ()
    history_sources = {(plan.origin, plan.broker) for plan, _, _, _ in histories}
    originals = {}
    if recency_view is not None:
        for portfolio in recency_view.portfolios:
            identity = summary_object_identity(portfolio)
            if identity is None or identity in originals:
                raise SearchSelectionError("latest discovery recency requires unique candidate identities")
            originals[identity] = portfolio
    ranked = []
    for portfolio in view.portfolios:
        identity = summary_object_identity(portfolio)
        if identity is None:
            raise SearchSelectionError("latest candidate lacks an unambiguous summary object identity")
        origin, object_id = identity
        original = portfolio
        if recency_view is not None:
            if identity not in originals:
                raise SearchSelectionError("latest survivor is outside its original discovery population")
            original = originals[identity]
        values = []
        for record in original.records:
            if (
                not record.semantic_type.startswith(f"summary@{origin}:")
                or (origin, record.semantic_type.partition(":")[2]) in history_sources
                or str(record.get("identity.object_id")) != object_id
            ):
                continue
            value = record.get("time.last_mjd")
            if value is None:
                continue
            if type(value) not in (int, float) or not math.isfinite(value):
                raise SearchSelectionError(f"latest candidate {identity!r} has a non-finite/non-numeric recency value")
            values.append(_recency_mjd(record, step_run))
        for plan, proof, candidates, evidence_ids in histories:
            if identity not in candidates:
                continue
            dates, invalid = _temporal_values(original, plan, proof, evidence_ids, "measurement", "time.mjd")
            if invalid or not dates or not evidence_ids:
                raise SearchSelectionError(f"latest candidate {identity!r} lacks complete valid detection recency")
            values.append(max(dates))
        if not values:
            raise SearchSelectionError(f"latest candidate {identity!r} lacks summary.time.last_mjd or proven detection recency")
        # Repeated provider records do not increase candidate cardinality. Keep
        # every record; choose the most recent known detection for this object.
        ranked.append((-max(values), identity, portfolio))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return replace(view, materialized_portfolios=tuple(item[2] for item in ranked[:step.recency.count]))


def apply_deferred_search_selection(
    workflow: WorkflowIR, view: StepPortfolioResult,
    earlier_views: Mapping[int, StepPortfolioResult], step_runs: tuple[StepRun, ...],
) -> StepPortfolioResult:
    """Rank an initial Filter/Confirm using its discovery owner's frozen recency."""
    for owner, step in enumerate(workflow.steps[:view.step_index]):
        if not isinstance(step, RetrievePopulationStep) or step.recency is None:
            continue
        if step.recency.after != view.step_index:
            continue
        if owner not in earlier_views:
            raise SearchSelectionError("deferred latest discovery view is unavailable")
        view = apply_search_selection(step, view, step_runs[owner], recency_view=earlier_views[owner])
    return view


class TimeSelectionError(SearchSelectionError):
    """Temporal membership lacks sufficient, source-aligned evidence."""


def validate_time_selection_payloads(step_run: StepRun, result, *, graph=None) -> None:
    """Distinguish a present empty evidence collection from absent/bad data.

    Normal mapping paths tolerate absent branches. A completeness assertion must
    not turn that tolerance into a proven absence of detections. Inspect only the
    compiled evidence branch; do not validate unrelated optional provider fields.
    """
    from alertissimo.data_layer.runtime.payload_paths import RawFieldMissing, extract_raw_field
    step_run, result = active_step_execution(step_run, result)

    def require_path(value, path):
        if path.startswith("[]."):
            if not isinstance(value, (list, tuple)):
                raise ValueError("expected a root collection")
            for item in value:
                require_path(item, path[3:])
            return
        if path == ".":
            # Native clients return attribute-based records such as Locus,
            # already supported by the payload resolver. A null/scalar result
            # still cannot establish a required object response.
            if not isinstance(value, Mapping) and (not hasattr(value, "__dict__") or callable(value)):
                raise ValueError("expected an object")
            return
        if path == "[]":
            collection, kind = value, (list, tuple)
        elif path.endswith(("[]", "{}")):
            collection = extract_raw_field(value, path[:-2])
            kind = (list, tuple) if path.endswith("[]") else Mapping
        else:
            raise ValueError("missing compiled evidence path")
        if not isinstance(collection, kind):
            raise ValueError("expected an evidence collection")

    indexes = step_run.execution_plan_indexes or tuple(range(len(step_run.endpoint_plans)))
    proofs = tuple(plan.time_selection for plan in step_run.endpoint_plans if plan.time_selection is not None)
    proofs += tuple(plan.latest_selection.history for plan in step_run.endpoint_plans
                    if plan.latest_selection is not None and plan.latest_selection.history is not None)
    for proof in proofs:
        for index, execution in zip(indexes, result.executions):
            if index in proof.required_payload_paths:
                try:
                    require_path(execution.payload, proof.required_payload_paths[index])
                except (RawFieldMissing, ValueError, TypeError) as error:
                    raise TimeSelectionError("missing or malformed required temporal payload") from error
            if index != proof.evidence_plan_index:
                continue
            try:
                require_path(execution.payload, proof.payload_path)
                if proof.response_identity is not None:
                    raw = execution.execution_provenance.params[proof.target_parameter]
                    if proof.target_collection == "csv":
                        if not isinstance(raw, str):
                            raise ValueError("expected CSV target identities")
                        expected = raw.split(",")
                    else:
                        expected = [raw]
                    rows = execution.payload if proof.payload_path.startswith("[].") else (execution.payload,)
                    actual = [extract_raw_field(item, proof.response_identity) for item in rows]
                    if any(not isinstance(value, (str, int)) or isinstance(value, bool) or str(value) == ""
                           for value in expected + actual):
                        raise ValueError("invalid temporal response identity")
                    actual_ids = [str(value) for value in actual]
                    if len(actual_ids) != len(set(actual_ids)) or set(actual_ids) != {str(value) for value in expected}:
                        raise ValueError("missing, duplicate or unexpected temporal response identities")
                # A singular complete history may carry an independently reported
                # source count. Its own mapped count must agree before absence can
                # be trusted; a short history is not an empty/complete search.
                # A snapshot count is independent of the complete alert history.
                if (graph is not None and proof.complete and proof.detection_identity is not None
                    and proof.response_identity is not None and proof.target_collection is None):
                    evidence = step_run.endpoint_plans[index]
                    fields = graph.fields_for_endpoint(evidence.broker, evidence.origin, evidence.endpoint)
                    count_fields = [item.raw_field for item in fields
                                    if item.semantic_record_type == f"summary@{evidence.origin}:{evidence.broker}"
                                    and item.relative_field_path == "detection_count"
                                    and item.payload_path == "." and item.count_scope != "snapshot"]
                    if count_fields:
                        counts = []
                        for field in count_fields:
                            try:
                                value = extract_raw_field(execution.payload, field)
                            except RawFieldMissing:
                                continue
                            if type(value) is not int or value < 0:
                                raise ValueError("invalid reported detection count")
                            counts.append(value)
                        rows = extract_raw_field(execution.payload, proof.payload_path[:-2])
                        source_fields = {item.raw_field for item in fields
                                         if item.payload_key == proof.payload
                                         and item.relative_field_path == "identity.source_id"
                                         and item.semantic_record_type == f"measurement@{evidence.origin}:{evidence.broker}"}
                        if len(source_fields) != 1 or not counts:
                            raise ValueError("complete history needs a reported count and source identities")
                        source_field, = source_fields
                        source_ids = [extract_raw_field(row, source_field) for row in rows]
                        if (any(type(value) not in (str, int) or str(value) == "" for value in source_ids)
                            or len(source_ids) != len({str(value) for value in source_ids})
                            or any(value != len(source_ids) for value in counts)):
                            raise ValueError("reported detection count does not match the complete identified history")
            except (RawFieldMissing, KeyError, ValueError, TypeError) as error:
                raise TimeSelectionError(f"missing or malformed temporal evidence payload {proof.payload!r}: {error}") from error


def _temporal_values(portfolio, plan, proof, evidence_ids, noun, field):
    """Read only mapped, source-aligned ordinary detections (or native summaries)."""
    values, invalid = [], False
    for record in portfolio.records:
        if record.semantic_type != f"{noun}@{plan.origin}:{plan.broker}":
            continue
        source = record.internal_source
        if source is None:
            # Normalization may add an identity-only summary without a
            # physical source; it says nothing about temporal evidence.
            invalid = invalid or noun == "measurement" or record.get(field) is not None
            continue
        if source.internal_execution_id.value not in evidence_ids or source.payload_key != proof.payload:
            continue
        if noun == "measurement":
            is_event = record.get("gravitational_wave.superevent_id") == record.get("identity.object_id")
            ordinary = [value for key, value in record.fields.items()
                        if key.startswith("photometry.") and key.endswith((".mag", ".flux"))
                        and "limit" not in key.split(".") and value is not None]
            if not (is_event and record.get("identity.object_id")) and not any(
                type(value) in (int, float) and math.isfinite(value) for value in ordinary
            ):
                # Mixed history arrays retain upper limits as records.
                # A limit-only row is not a positive detection witness.
                limits = [value for key, value in record.fields.items()
                          if key.startswith("photometry.") and ".limit." in key
                          and key.endswith((".mag", ".flux"))]
                invalid = invalid or bool(ordinary) or record.get("identity.source_id") is not None or not any(
                    type(value) in (int, float) and math.isfinite(value) for value in limits
                )
                continue
            if proof.detection_identity is not None:
                identifier = record.get(proof.detection_identity.removeprefix("measurement."))
                if type(identifier) not in (str, int) or str(identifier) == "":
                    # Photometry alone cannot establish this survey's
                    # witness in a broker's potentially mixed history.
                    invalid = True
                    continue
        value = record.get(field)
        if type(value) not in (int, float) or not math.isfinite(value):
            invalid = True
            continue
        from alertissimo.data_layer.transforms.temporal import mjd_to_utc
        values.append(mjd_to_utc(value, proof.time_scale))
    return values, invalid


def apply_time_selection(step: Step, step_run: StepRun, view: StepPortfolioResult) -> StepPortfolioResult:
    """Select candidates before latest, retaining every survivor's record.

    A proof names one required call and one mapped payload branch. This excludes
    other brokers, forced photometry, and non-detections without treating a
    detection record's noun alone as scientific proof. Completeness is declared
    by the provider contract and guarded by the existing executor, not inferred
    from the number of returned rows or a summary history overlap.
    """
    from alertissimo.data_layer.transforms.temporal import resolve_time_context, time_bound
    step_run, _ = active_step_execution(step_run)

    proofs = tuple((index, plan) for index, plan in enumerate(step_run.endpoint_plans) if plan.time_selection is not None)
    if not proofs:
        return view  # Existing native contracts keep their established behavior.
    context = endpoint_time_context(step)
    if not is_search(step) or context is None:
        raise TimeSelectionError("time selection evidence requires a candidate time_context")
    try:
        resolved = resolve_time_context(context, step_run.time_reference)
        # Only the bound encoding is requested here; the declared mode is explicit.
        start, end = time_bound(time_context=resolved, bound="range", encoding="mjd", mode=context["mode"])
    except (ValueError, TypeError, OverflowError) as error:
        raise TimeSelectionError(f"cannot resolve pinned candidate time interval: {error}") from error
    indexes = step_run.execution_plan_indexes
    if not indexes:
        if len(step_run.execution_ids) != len(step_run.endpoint_plans):
            raise TimeSelectionError("time selection needs execution-plan alignment")
        indexes = tuple(range(len(step_run.endpoint_plans)))
    executions = {execution.execution_id: execution for execution in view.executions}
    if len(indexes) != len(step_run.execution_ids) or not set(step_run.execution_ids).issubset(executions):
        raise TimeSelectionError("time selection needs aligned normalized executions")

    def ids_for_plan(index):
        return {execution_id for execution_id, owner in zip(step_run.execution_ids, indexes) if owner == index}

    # Preserve already-admitted native detection windows while providers migrate
    # individually to explicit proofs. Their whole-context bindings establish
    # that these are discovery calls, not supplementary histories.
    legacy_candidates = set()
    if context["mode"] == "detection":
        for index, plan in enumerate(step_run.endpoint_plans):
            if plan.time_selection is not None or not plan.required or plan.candidate_input_from_plan is not None:
                continue
            paths = tuple(path for source in (plan.parameter_sources or {}).values()
                          for path in (source.values() if isinstance(source, dict) else (source,)))
            if ("time_context",) in paths:
                legacy_candidates.update(summary_object_identity(portfolio)
                                         for execution_id in ids_for_plan(index)
                                         for portfolio in executions[execution_id].portfolios)
    scoped = []
    for owner_index, plan in proofs:
        proof = plan.time_selection
        if proof.mode != context["mode"] or proof.time_scale not in {"utc", "tai"}:
            raise TimeSelectionError("time selection proof conflicts with canonical intent")
        if proof.reduction is not None and (
            (proof.mode, proof.reduction) not in (("first", "min"), ("last", "max"))
            or proof.method != "material" or not proof.complete
            or proof.detection_identity != "measurement.identity.source_id"
        ):
            raise TimeSelectionError("invalid complete detection reduction proof")
        evidence_index = proof.evidence_plan_index
        if evidence_index >= len(step_run.endpoint_plans):
            raise TimeSelectionError("time selection references an unavailable evidence plan")
        evidence_plan = step_run.endpoint_plans[evidence_index]
        if not evidence_plan.required or (evidence_plan.broker, evidence_plan.origin) != (plan.broker, plan.origin):
            raise TimeSelectionError("time selection requires same-source required evidence")
        dependency = evidence_plan.candidate_input_from_plan
        if evidence_index != owner_index and (dependency is None or dependency.plan_index != owner_index):
            raise TimeSelectionError("time evidence must depend on its discovery owner")
        if proof.method == "native" and (evidence_index != owner_index or not proof.complete):
            raise TimeSelectionError("native time evidence must be a complete discovery selector")
        candidates = {
            summary_object_identity(portfolio)
            for execution_id in ids_for_plan(owner_index)
            for portfolio in executions[execution_id].portfolios
        }
        scoped.append((plan, proof, candidates, ids_for_plan(evidence_index)))
    selected = []
    for portfolio in view.portfolios:
        identity = summary_object_identity(portfolio)
        if identity is None:
            raise TimeSelectionError("time selection candidate lacks an unambiguous identity")
        outcomes = [True] if identity in legacy_candidates else []
        for plan, proof, candidates, evidence_ids in scoped:
            if identity not in candidates:
                continue
            noun = "measurement" if context["mode"] == "detection" or proof.reduction else "summary"
            field = "time.mjd" if noun == "measurement" else f"time.{context['mode']}_mjd"
            values, invalid = _temporal_values(portfolio, plan, proof, evidence_ids, noun, field)
            if context["mode"] == "detection":
                if any(start <= value <= end for value in values):
                    outcomes.append(True)
                else:
                    outcomes.append(False if proof.complete and not invalid and evidence_ids else None)
            elif proof.reduction is not None:
                if not proof.complete or invalid or not evidence_ids:
                    outcomes.append(None)
                elif not values:
                    outcomes.append(False)
                else:
                    extremum = min(values) if proof.reduction == "min" else max(values)
                    outcomes.append(start <= extremum <= end)
            else:
                unique = set(values)
                outcomes.append(start <= values[0] <= end if len(unique) == 1 and not invalid else None)
        if True in outcomes:
            selected.append(portfolio)
        elif None in outcomes:
            raise TimeSelectionError(f"insufficient temporal evidence for candidate {identity!r}; no match is not proven")
        # An orphan supplementary row cannot create a new discovery candidate.
    return StepPortfolioResult(step_index=view.step_index, executions=view.executions,
                               materialized_portfolios=tuple(selected))
