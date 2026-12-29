"""Build v46 steps from stored intents exercised by the recipe and replay tests."""

from alertissimo.orchestration.ir import WorkflowIR


def stored_cone(**fields):
    return _population("cone_search", fields)


def stored_search(**fields):
    return _population("semantic_search", fields)


def stored_sql(**fields):
    return _population("sql_query", fields)


def stored_match(*, candidate_origins=("lsst", "ztf"), method=None, **params):
    """Load a positional match together with its historical candidate population."""
    origins = list(candidate_origins)
    return WorkflowIR.model_validate({
        "dsl_version": 45,
        "steps": [
            {"op": "semantic_search", "semantic_type": "summary",
             "sources": [{"origin": origin} for origin in origins]},
            {"op": "match", "method": method, "params": {"candidate_origins": origins, **params}},
        ],
    }).steps[-1]


def stored_time_context(**fields):
    return fields


def stored_selection(**fields):
    return fields


def _population(op, fields):
    return WorkflowIR.model_validate({
        "dsl_version": 45,
        "steps": [{"op": op, **fields}],
    }).steps[0]


def identity_prune():
    from alertissimo.orchestration.ir import ExistsPredicate, PruneStep, SemanticReference

    return PruneStep(where=ExistsPredicate(reference=SemanticReference(
        semantic_type="summary", field_path="identity.object_id",
    )))


def v45_snapshot(workflow, version):
    """Make a historical serialized fixture from a v46 workflow's shared fields."""
    from datetime import timedelta
    from pydantic import TypeAdapter

    from alertissimo.orchestration.ir.steps import endpoint_time_context

    steps = []
    population = None
    for step in workflow.steps:
        raw = step.model_dump(mode="json")
        where = raw.pop("where", None)
        if step.op == "population":
            raw.pop("name", None)
            population = len(steps)
            if step.target is not None:
                raw["op"] = "lookup"
            else:
                raw.pop("target", None)
                raw["semantic_type"] = "summary"
                if step.cone is not None:
                    raw.update(op="cone_search", ra=step.cone.center.ra, dec=step.cone.center.dec,
                               radius=step.cone.radius.value)
                else:
                    raw["op"] = "semantic_search"
                if context := endpoint_time_context(step):
                    if "window" in context:
                        context["window"] = TypeAdapter(timedelta).dump_python(context["window"], mode="json")
                    raw["time_context"] = context
                if step.native_query is not None:
                    query = step.native_query
                    raw["provider_selection"] = {
                        "kind": "native" if query.form == "query" else "topic",
                        "text": query.text, "broker": query.source.broker,
                    }
                    where = step.condition.model_dump(mode="json") if step.condition is not None else None
                else:
                    if step.condition is not None:
                        raw["predicate"] = step.condition.model_dump(mode="json")
                    where = None
        elif step.op == "prune":
            raw["op"] = "filter"
            raw["predicate"] = where
            where = None
        elif step.op == "confirm":
            raw["sources"] = raw.pop("voices")
            raw["predicate"] = where
            where = None
        elif step.op == "latest":
            selection = {"latest": step.count}
            if len(steps) > population + 1:
                if steps[-1]["op"] not in {"filter", "confirm"}:
                    steps.append({"op": "filter"})
                selection["after_step"] = len(steps) - 1
            steps[population]["selection"] = selection
            continue
        if raw.get("evidence_for") is None:
            raw.pop("evidence_for", None)
        if not raw.get("required_components"):
            raw.pop("required_components", None)
        steps.append(raw)
        if where is not None:
            steps.append({"op": "filter", "predicate": where})
    return {"dsl_version": version, "steps": steps}
