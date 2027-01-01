"""Lower named population blocks through the established single-set compiler."""

from __future__ import annotations

import re

from alertissimo.orchestration.ir.models import WorkflowIR
from alertissimo.orchestration.ir.operations import Binding
from alertissimo.orchestration.ir.predicates import (
    AggregateOperand, BooleanPredicate, ComparisonPredicate, ElementReference,
    PredicateLiteral, and_predicates, iter_semantic_references, predicate_children,
)
from alertissimo.orchestration.ir.steps import (
    EnrichStep, MatchStep, PruneStep, RetrieveLightcurveStep, RetrieveMeasurementStep, retrieval_sources,
)
from alertissimo.orchestration.results import ResultViewSpec

from .expression import expression_grammar_text
from .parser import grammar_text
from .predicate_lowering import PredicateLoweringError, lower_expression_predicate
from .surface import FilterClause, MatchClause, OrderByClause, RequirementClause


def is_named_program(surface):
    return (surface.candidates.name is not None or bool(surface.additional_populations)
            or any(isinstance(clause, MatchClause) and clause.bindings for clause in surface.clauses))


def _local_conditions(block, name):
    if not name:
        return block
    # Only the enclosing set can be elided from a single-population expression.
    # Leave strings, native query text and comments byte-for-byte intact.
    prefix = re.compile(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|#[^\n]*|(?<![\w.@:-])''' + re.escape(name) + r"\.", re.I)

    def local(text):
        return prefix.sub(lambda match: match[0] if match[0][0] in "\"'#" else "", text)

    clauses = []
    for clause in block.clauses:
        if isinstance(clause, RequirementClause):
            clause = clause.model_copy(update={"predicates": tuple(local(text) for text in clause.predicates)})
        elif isinstance(clause, OrderByClause):
            clause = clause.model_copy(update={"keys": tuple(
                key.model_copy(update={"expression": local(key.expression)}) for key in clause.keys
            )})
        elif getattr(clause, "condition", None):
            clause = clause.model_copy(update={"condition": local(clause.condition)})
        clauses.append(clause)
    candidates = block.candidates.model_copy(update={"name": None})
    return block.model_copy(update={"candidates": candidates, "clauses": tuple(clauses), "additional_populations": ()})


def _parts(surface, model):
    authored = (surface, *surface.additional_populations)
    first_match = next((index for index, clause in enumerate(authored[-1].clauses)
                        if isinstance(clause, MatchClause) and clause.bindings), len(authored[-1].clauses))
    last = authored[-1].model_copy(update={"clauses": authored[-1].clauses[:first_match]})
    blocks = {}
    reserved = set(re.findall(r'"([a-z]+)"i', grammar_text() + expression_grammar_text()))
    reserved.update({"any", "every", "first", "last", "native", "topic", "count", "now"})
    reserved.update(model.record_types)
    for block in (*authored[:-1], last):
        name = block.candidates.name
        if name is None:
            raise PredicateLoweringError("each population in a named program needs 'as <name>'")
        if name.replace("-", "_") in reserved or name in blocks:
            raise PredicateLoweringError(f"set name {name!r} is reserved or already declared")
        if any(isinstance(clause, MatchClause) and clause.bindings for clause in block.clauses):
            raise PredicateLoweringError("declare populations before the named match that consumes them")
        blocks[name] = _local_conditions(block, name)
    return blocks, authored[-1].clauses[first_match:]


def match_predicate(clause, model, blocks):
    if len(clause.bindings) != 2:
        raise PredicateLoweringError("match requires two sets")
    left, right = clause.bindings
    if left.set == right.set or any(binding.set not in blocks for binding in clause.bindings):
        raise PredicateLoweringError("match requires two distinct, previously declared sets")
    def grain(item):
        candidate = blocks[item.set].candidates
        if candidate.kind == "events" or getattr(candidate, "target_kind", None) == "event":
            if item.mode is not None:
                raise PredicateLoweringError("bind an event directly; its measurement is unique")
            return "event"
        return "measurement" if item.mode else "object"

    bindings = tuple(Binding(
        set=item.set, grain=grain(item), alias=item.alias,
        element=item.mode if item.mode in {"first", "last"} else None,
        element_domain="detections" if item.mode in {"first", "last"} else None,
        quantifier=item.mode if item.mode in {"any", "every"} else None,
    ) for item in clause.bindings)
    scope = {binding.set: Binding(set=binding.set, grain="event" if binding.grain == "event" else "object")
             for binding in bindings}
    for binding in bindings:
        if binding.alias:
            if binding.alias in blocks or binding.alias in model.record_types or binding.alias in {
                "now", "any", "every", "first", "last", "match", "where", "inside", "within", "before", "after",
            }:
                raise PredicateLoweringError(f"binding name {binding.alias!r} is reserved or already declared")
            if binding.alias in scope:
                raise PredicateLoweringError(f"binding name {binding.alias!r} is already declared")
            scope[binding.alias] = binding
    predicate = (lower_expression_predicate(clause.condition, model.record_types,
                                            semantic_paths=model, bindings=scope, require_subjects=True)
                 if clause.condition else ComparisonPredicate(operator="=", left=PredicateLiteral(value=True),
                                                               right=PredicateLiteral(value=True)))
    _check_paths(predicate, model)
    return MatchStep(bindings=list(bindings), where=predicate, pairwise=True), scope


def _check_paths(predicate, model):
    for reference in iter_semantic_references(predicate):
        head = reference.qualified_record_type
        path = (head if "@" in head else head + "@dsl") + "." + reference.field_path
        if reference.field_path and not model.is_valid(path):
            raise PredicateLoweringError(f"unknown semantic path {reference.ontology_path!r}")


def _nodes(node):
    yield node
    for child in predicate_children(node):
        yield from _nodes(child)


def _survey_restricted(node):
    if isinstance(node, BooleanPredicate):
        parts = (_survey_restricted(child) for child in node.operands)
        return any(parts) if node.operator == "and" else all(parts)
    if isinstance(node, ComparisonPredicate) and node.operator == "=":
        return any(isinstance(ref, ElementReference) and ref.field_path == "provenance.origin"
                   and isinstance(value, PredicateLiteral) and value.value in ("ztf", "lsst")
                   for ref, value in ((node.left, node.right), (node.right, node.left)))
    return False


def pair_condition(text, model, scope, origins, *, scoped_noun=None):
    predicate = lower_expression_predicate(text, model.record_types, semantic_paths=model,
                                           bindings=scope, scoped_noun=scoped_noun)
    _check_paths(predicate, model)
    if len(origins) > 1:
        for node in _nodes(predicate):
            if (isinstance(node, AggregateOperand) and node.reference.semantic_type == "lightcurve"
                    and not node.reference.set_name and node.condition is not None
                    and any(isinstance(item, ElementReference) and item.field_path.startswith(("photometry.", "forced_photometry.", "color."))
                            for item in _nodes(node.condition))
                    and not _survey_restricted(node.condition)):
                raise PredicateLoweringError(
                    "a band condition on a cross-survey curve must name a survey, for example points@ztf"
                )
    return predicate


def validate_named(surface, model, graph):
    from .validation import SurfaceValidationIssue, SurfaceValidationReport, ValidationSeverity, validate_surface_semantics

    issues = []
    try:
        blocks, tail = _parts(surface, model)
        for block in blocks.values():
            issues.extend(validate_surface_semantics(block, semantic_paths=model, graph=graph).issues)
        scopes = {}
        origins = ()
        for clause in tail:
            if isinstance(clause, MatchClause) and clause.bindings:
                step, scopes = match_predicate(clause, model, blocks)
                origins = tuple({origin for binding in step.bindings for origin in blocks[binding.set].candidates.origins})
            elif isinstance(clause, FilterClause) and clause.condition:
                pair_condition(clause.condition, model, scopes, origins)
    except (ValueError, OverflowError) as error:
        issues.append(SurfaceValidationIssue(severity=ValidationSeverity.ERROR,
                                             code="invalid_named_population", message=str(error)))
    return SurfaceValidationReport(issues=tuple(issues))


def pair_context(workflow):
    """Recover the active named match from canonical intent for continuation."""
    from alertissimo.orchestration.ir.steps import RetrievePopulationStep

    for index in range(len(workflow.steps) - 1, -1, -1):
        step = workflow.steps[index]
        if isinstance(step, MatchStep) and step.pairwise:
            return index
        if isinstance(step, RetrievePopulationStep):
            return None
    return None


def _pair_scope(step):
    scope = {binding.set: Binding(set=binding.set, grain="event" if binding.grain == "event" else "object")
             for binding in step.bindings}
    scope.update({binding.alias: binding for binding in step.bindings if binding.alias})
    return scope


def _missing_pair_curves(steps, match_index, populations):
    after = [step for step in steps[match_index + 1:] if isinstance(step, RetrieveLightcurveStep)]
    missing = {}
    for binding in steps[match_index].bindings:
        population = populations[binding.set]
        owner = next(index for index, step in enumerate(steps[:match_index]) if step is population)
        end = next((index for index in range(owner + 1, match_index)
                    if type(steps[index]) is type(population) or isinstance(steps[index], MatchStep)), match_index)
        if any(isinstance(step, RetrieveLightcurveStep) for step in steps[owner + 1:end]):
            continue
        sources = retrieval_sources(population)
        if any(any(past.origin in (None, source.origin) and past.broker in (None, source.broker)
                   for step in after for past in retrieval_sources(step)) for source in sources):
            continue
        missing.update({(source.origin, source.broker): source for source in sources})
    return list(missing.values())


def _tail(steps, tail, blocks, populations, model, graph, *, match_index=None, view=None):
    from .lowering import _lower_delivery, _lower_requirements, resolve_record_type

    def context():
        active = tuple(blocks[binding.set] for binding in steps[match_index].bindings)
        return active, tuple({origin for block in active for origin in block.candidates.origins})

    view = view or ResultViewSpec()
    scope = _pair_scope(steps[match_index]) if match_index is not None else {}
    for index, clause in enumerate(tail):
        if isinstance(clause, MatchClause) and clause.bindings:
            step, scope = match_predicate(clause, model, blocks)
            match_index = len(steps)
            steps.append(step)
            continue
        active, origins = context()
        if getattr(clause, "provider_selection", None) is not None:
            raise PredicateLoweringError("native conditions require a single population")
        if isinstance(clause, RequirementClause):
            noun = resolve_record_type(clause.product, model.record_types)
            if clause.kind == "derive":
                operation, = _lower_requirements(active[0], clause, clause_index=index,
                                                 record_types=model.record_types, semantic_paths=model, graph=graph)
                if sources := _missing_pair_curves(steps, match_index, populations):
                    steps.append(RetrieveLightcurveStep(sources=sources, evidence_for=len(steps) + 1))
                steps.append(operation)
                continue
            retrieved = {}
            for block in active:
                requested = clause.brokers or ((clause.via,) if clause.via else ())
                provider_scope = block.candidates.effective_brokers
                chosen = tuple(broker for broker in requested if not provider_scope or broker in provider_scope)
                if requested and not chosen:
                    continue
                scoped = clause.model_copy(update={"via": chosen[0] if len(chosen) == 1 else None,
                                                  "brokers": chosen if len(chosen) > 1 else ()})
                for operation in _lower_requirements(block, scoped, clause_index=index,
                        record_types=model.record_types, semantic_paths=model, graph=graph):
                    key = operation.model_dump_json(exclude={"sources"})
                    if key in retrieved:
                        prior = retrieved[key]
                        sources = list({(source.origin, source.broker): source
                                        for source in (*prior.sources, *operation.sources)}.values())
                        operation = prior.model_copy(update={"sources": sources})
                    retrieved[key] = operation
            if not retrieved:
                raise PredicateLoweringError("fetch requires a broker in one of the matched sets")
            steps.extend(retrieved.values())
            if clause.predicates:
                steps.append(PruneStep(where=and_predicates(
                    pair_condition(text, model, scope, origins, scoped_noun=noun) for text in clause.predicates
                )))
        elif isinstance(clause, FilterClause) and clause.condition:
            steps.append(PruneStep(where=pair_condition(clause.condition, model, scope, origins)))
        elif isinstance(clause, OrderByClause):
            if any(key.reference.set_name is not None and key.reference.set_name not in scope for key in clause.keys):
                raise PredicateLoweringError("order by names an unknown match member")
            view = ResultViewSpec(order_by=clause.keys)
        else:
            delivery = _lower_delivery(active[0].model_copy(update={"clauses": (clause,)}))
            if not delivery:
                raise PredicateLoweringError(f"{clause.kind} is unavailable on pairs")
            steps.extend(delivery)
    return view


def lower_pair_fragment(fragment, workflow, model, graph, name=None):
    from alertissimo.orchestration.ir.steps import RetrievePopulationStep

    from .lowering import SurfaceCompilation, SurfaceLoweringError
    from .surface import CandidateSet, SurfaceScript

    populations = {step.name: step for step in workflow.steps if isinstance(step, RetrievePopulationStep) and step.name}
    blocks = {}
    for set_name, population in populations.items():
        sources = retrieval_sources(population)
        origins = tuple(dict.fromkeys(source.origin for source in sources if source.origin))
        brokers = tuple(dict.fromkeys(source.broker for source in sources if source.broker))
        candidates = CandidateSet(origins=origins, broker=brokers[0] if len(brokers) == 1 else None,
                                  brokers=brokers if len(brokers) > 1 else ())
        blocks[set_name] = SurfaceScript(candidates=candidates)
    steps = list(workflow.steps)
    try:
        view = _tail(steps, fragment.clauses, blocks, populations, model, graph,
                     match_index=pair_context(workflow))
        return SurfaceCompilation(workflow=WorkflowIR(steps=steps, name=name or workflow.name,
                                                       description=workflow.description), view=view)
    except SurfaceLoweringError:
        raise
    except (ValueError, OverflowError) as error:
        raise SurfaceLoweringError(str(error), code="invalid_named_population") from error


def lower_named(surface, model, graph, name):
    from .lowering import SurfaceCompilation, SurfaceLoweringError, _lower_surface_intent

    try:
        blocks, tail = _parts(surface, model)
        from alertissimo.orchestration.ir.operations import SkyMap
        from alertissimo.orchestration.ir.predicates import SpatialRelation

        sky_measurement_sets = set()
        for clause in tail:
            if isinstance(clause, MatchClause) and clause.bindings:
                match, _ = match_predicate(clause, model, blocks)
                if any(isinstance(node, SpatialRelation) and isinstance(node.region, SkyMap) for node in _nodes(match.where)):
                    sky_measurement_sets.update(binding.set for binding in match.bindings if binding.grain == "measurement")
        steps = []
        populations = {}
        view = ResultViewSpec()
        for set_name, block in blocks.items():
            compiled = _lower_surface_intent(block, record_types=model.record_types, name=None,
                                             semantic_paths=model, graph=graph)
            offset = len(steps)
            population, *following = compiled.workflow.steps
            population = population.model_copy(update={"name": set_name})
            populations[set_name] = population
            steps.append(population)
            for step in following:
                if isinstance(step, EnrichStep) and step.evidence_for is not None:
                    step = step.model_copy(update={"evidence_for": offset + step.evidence_for})
                steps.append(step)
            if (set_name in sky_measurement_sets and population.target is not None
                    and not any(isinstance(step, (RetrieveMeasurementStep, RetrieveLightcurveStep)) for step in following)):
                steps.append(RetrieveMeasurementStep(sources=population.sources))
            view = compiled.view
        view = _tail(steps, tail, blocks, populations, model, graph, view=view)
        return SurfaceCompilation(workflow=WorkflowIR(steps=steps, name=name), view=view)
    except SurfaceLoweringError:
        raise
    except (ValueError, OverflowError) as error:
        raise SurfaceLoweringError(str(error), code="invalid_named_population") from error
