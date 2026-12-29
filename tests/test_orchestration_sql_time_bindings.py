"""Synthetic SQL window declarations; production provider activation is separate.

SQLite independently evaluates compiled predicates and physical date conditions.
Detection-mode SQL is deliberately only a safe overlap prefilter in this file.
"""

from datetime import datetime, timedelta, timezone
import math
import shutil
import sqlite3

import pytest
import yaml

from alertissimo.api import validate_dsl
from alertissimo.data_layer.execution import EndpointRegistry
from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.runtime.capability_graph import CapabilityGraphError, build_capability_graph
from alertissimo.data_layer.transforms.sql import conjoin_ordered_conditions, time_window_condition
from alertissimo.data_layer.transforms.temporal import time_bound
from alertissimo.orchestration.binding import ParameterBindingError, UnsupportedParameterBindingError, bind_endpoint
from alertissimo.orchestration.ir import (
    BooleanPredicate,
    ComparisonPredicate,
    PredicateLiteral,
    SemanticReference,
    Source,
)
from alertissimo.orchestration.ir.steps import endpoint_time_context
from stored_ir_fixtures import stored_cone as ConeSearchStep
from stored_ir_fixtures import stored_search as SemanticSearchStep
from stored_ir_fixtures import stored_time_context as TimeContext
from alertissimo.orchestration.ir.steps import is_cone, is_semantic_search
from alertissimo.orchestration.planner import PlanningDeferredError, plan_step
from alertissimo.orchestration.runtime import EndpointPlan


NOW = datetime(2020, 6, 20, tzinfo=timezone.utc)  # UTC MJD 59020
ADAPTER = "alertissimo.data_layer.transforms.sql:time_window_condition"
OPTIONS = {"first_column": "objects.jdmin", "last_column": "objects.jdmax",
           "subtract": 2400000.5, "order_by": "objects.objectId"}
SOURCES = [Source(broker="lasair", origin="ztf")]
ROWS = [
    ("A", 7, 2459000.5, 2459030.5), ("B", 8, 2459000.5, 2459090.5),
    ("C", 3, 2459011.5, 2459050.5), ("D", 10, 2458990.5, 2459015.5),
    ("future", 9, 2459021.5, 2459060.5), ("old", 9, 2458980.5, 2459009.5),
]


def contract(tmp_path, mode="last"):
    root = tmp_path / "providers"
    dest = root / "lasair/ztf"
    shutil.copytree(PROVIDERS_ROOT / "lasair/ztf", dest)
    endpoints_path, recipes_path = dest / "endpoints.yaml", dest / "capabilities.yaml"
    mapping_path = dest / "mappings.yaml"
    mapping = yaml.safe_load(mapping_path.read_text())
    endpoints, recipes = yaml.safe_load(endpoints_path.read_text()), yaml.safe_load(recipes_path.read_text())
    # This synthetic schema has verified full-history SQL count and first epoch.
    mapping["mappings"]["summary@ztf:lasair.time.first_mjd"].append("query#jdmin")
    mapping["mappings"]["summary@ztf:lasair.detection_count"].append("query#ncand")
    mapping["transforms"]["summary@ztf:lasair.time.first_mjd"] = {"query#jdmin": {"type": "jd_to_mjd"}}
    mapping_path.write_text(yaml.safe_dump(mapping, sort_keys=False))
    for field, column, subtract in (("time.first_mjd", "jdmin", 2400000.5), ("detection_count", "ncand", 0)):
        for operator in (">=", "<="):
            recipes["predicate_bindings"]["query"].append({
                "path": f"summary.{field}", "operator": operator, "parameter": "conditions",
                "sql": {"column": f"objects.{column}", "subtract": subtract, "order_by": "objects.objectId"},
            })
    for item in recipes["recipes"]["semantic_search"]:
        item["calls"][0]["params"]["selected"]["value"] += ",objects.jdmin,objects.ncand"
    # Isolate this binding fixture from production temporal alternatives.
    recipes["recipes"]["semantic_search"] = [item for item in recipes["recipes"]["semantic_search"]
                                             if "time_selection" not in item]
    endpoints["endpoints"]["query"]["params"]["conditions"]["binding"]["time_context"] = {
        "adapter": ADAPTER, "adapter_options": OPTIONS,
    }
    recipe = recipes["recipes"]["semantic_search"][0]
    recipe["calls"][0]["params"]["conditions"] = {"from": "step.time_context"}
    if mode == "detection":
        recipe["calls"].append({"endpoint": "lightcurves", "params": {
            "objectIds": {"from": {"call": 0, "path": "summary.identity.object_id"}},
        }})
    recipe["time_selection"] = {
        "mode": mode, "method": "material" if mode == "detection" else "native",
        "call": 1 if mode == "detection" else 0,
        "payload": "lightcurve_candidates" if mode == "detection" else "query",
        "complete": True, "time_scale": "utc",
    }
    endpoints_path.write_text(yaml.safe_dump(endpoints, sort_keys=False))
    recipes_path.write_text(yaml.safe_dump(recipes, sort_keys=False))
    return root, dest


def search(mode="last", predicate=None, context=None):
    return SemanticSearchStep(sources=SOURCES, semantic_type="summary", predicate=predicate,
                              time_context=context or TimeContext(mode=mode, window=timedelta(days=10), relative_to="now"))


def count_predicate(operator=">=", value=5):
    return ComparisonPredicate(left=SemanticReference(semantic_type="summary", field_path="detection_count"),
                               operator=operator, right=PredicateLiteral(value=value))


def select_ids(conditions):
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE objects(objectId TEXT PRIMARY KEY, ncand INTEGER, jdmin REAL, jdmax REAL)")
        db.executemany("INSERT INTO objects VALUES (?,?,?,?)", ROWS)
        return [row[0] for row in db.execute("SELECT objectId FROM objects WHERE " + conditions)]


@pytest.mark.parametrize("mode", ["detection", "first", "last"])
@pytest.mark.parametrize("start", [
    datetime.min.replace(tzinfo=timezone.utc),
    NOW + timedelta(microseconds=123456),
    datetime.max.replace(tzinfo=timezone.utc) - timedelta(seconds=2),
])
def test_index_prefilter_preserves_exact_boundary_membership(mode, start):
    context = {"mode": mode, "start": start, "end": start + timedelta(seconds=2)}
    lo, hi = time_bound(time_context=context, bound="range", encoding="mjd", mode=mode)
    # Probe both adjacent representable values and values inside the one-second
    # guard but outside the exact window. Equal first/last dates isolate the
    # boundary arithmetic; the overlap fixture below exercises spanning objects.
    dates = sorted({value for bound in (lo + 2400000.5, hi + 2400000.5)
                    for value in (math.nextafter(bound, -math.inf), bound,
                                  math.nextafter(bound, math.inf),
                                  bound - 0.5 / 86400, bound + 0.5 / 86400)})
    rows = [(f"object-{i:02}", jd, jd) for i, jd in enumerate(dates)]
    expected = [object_id for object_id, jd, _ in rows if lo <= jd - 2400000.5 <= hi]
    assert expected and len(expected) < len(rows)
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE objects(objectId TEXT PRIMARY KEY, jdmin REAL, jdmax REAL)")
        db.executemany("INSERT INTO objects VALUES (?,?,?)", rows)
        sql = time_window_condition(time_context=context, **OPTIONS)
        actual = [r[0] for r in db.execute("SELECT objectId FROM objects WHERE " + sql)]
    assert actual == expected


def test_sherlock_time_join_can_use_date_index_without_changing_results():
    context = {"mode": "last", "start": NOW, "end": NOW + timedelta(hours=1)}
    lo, hi = time_bound(time_context=context, bound="range", encoding="mjd", mode="last")
    join = ('objects.objectId = sherlock_classifications.objectId AND '
            'sherlock_classifications.classification = "AGN"')
    query = ("SELECT objects.objectId FROM objects, sherlock_classifications WHERE "
             + join + " AND ")
    legacy = (f"(objects.jdmax - 2400000.5) >= {lo!r} AND "
              f"(objects.jdmax - 2400000.5) <= {hi!r} ORDER BY objects.objectId")
    guarded = time_window_condition(time_context=context, **OPTIONS)
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE objects(objectId TEXT PRIMARY KEY, jdmin REAL, jdmax REAL)")
        db.execute("CREATE INDEX idx_jdmax ON objects(jdmax)")
        db.execute("CREATE TABLE sherlock_classifications(objectId TEXT PRIMARY KEY, classification TEXT)")
        db.executemany("INSERT INTO objects VALUES (?,?,?)",
                       [(f"ZTF{i:07}", 2459000.5 + i / 100, 2459000.5 + i / 100) for i in range(5000)])
        db.executemany("INSERT INTO sherlock_classifications VALUES (?,?)",
                       [(f"ZTF{i:07}", "AGN" if i % 2 == 0 else "SN") for i in range(5000)])
        db.execute("ANALYZE")
        expected = db.execute(query + legacy).fetchall()
        assert expected
        assert db.execute(query + guarded).fetchall() == expected
        plan = db.execute("EXPLAIN QUERY PLAN " + query + guarded).fetchall()
    assert any("SEARCH objects USING INDEX idx_jdmax" in row[3] for row in plan), plan


def test_unshifted_time_columns_keep_their_existing_bare_comparisons():
    context = {"mode": "last", "start": NOW, "end": NOW + timedelta(days=1)}
    assert time_window_condition(time_context=context, **{**OPTIONS, "subtract": 0}) == (
        "(objects.jdmax >= 59020.0) AND (objects.jdmax <= 59021.0) ORDER BY objects.objectId")


@pytest.mark.parametrize("mode,unfiltered,filtered", [
    ("detection", ["A", "B", "C", "D"], ["A", "B", "D"]),
    ("first", ["C"], []), ("last", ["D"], ["D"]),
])
@pytest.mark.parametrize("with_predicate", [False, True])
def test_whole_window_and_numeric_predicate_form_one_ordered_condition(tmp_path, mode, unfiltered, filtered, with_predicate):
    root, _ = contract(tmp_path, mode)
    graph = build_capability_graph(root)
    step = search(mode, count_predicate() if with_predicate else None)
    plans = plan_step(step, graph)
    plan = EndpointPlan.model_validate_json(plans[0].model_dump_json())
    assert plan.parameter_sources["conditions"] == ("time_context",)
    assert "start_time" not in endpoint_time_context(step) and endpoint_time_context(step)["window"] == timedelta(days=10)
    assert (plan.predicate_realization is not None) == with_predicate
    if with_predicate:
        assert plan.predicate_realization.residual == step.condition
    call = bind_endpoint(step, plan, EndpointRegistry(root), reference_time=NOW)
    sql = call.params["conditions"]
    assert sql.count(" ORDER BY ") == 1 and sql.endswith("ORDER BY objects.objectId")
    assert select_ids(sql) == (filtered if with_predicate else unfiltered)
    # B has observations on both sides of the interval but no proven inside
    # witness here. SQL overlap must retain it for the separate history check.
    if mode == "detection":
        assert "B" in select_ids(sql)
        assert plan.time_selection.evidence_plan_index == 1
    assert call.endpoint_spec.params["conditions"]["bind"] == "target_id"


def test_absolute_and_relative_windows_share_the_same_utc_bounds(tmp_path):
    root, _ = contract(tmp_path)
    graph, registry = build_capability_graph(root), EndpointRegistry(root)
    relative = search()
    absolute = search(context=TimeContext(mode="last", start_time="2020-06-10T02:00:00+02:00",
                                         end_time="2020-06-20T02:00:00+02:00"))
    relative_plan, = plan_step(relative, graph)
    absolute_plan, = plan_step(absolute, graph)
    assert bind_endpoint(relative, relative_plan, registry, reference_time=NOW).params == bind_endpoint(
        absolute, absolute_plan, registry, reference_time=NOW + timedelta(days=99)).params


def test_legacy_candidate_membership_uses_the_original_id_encoder(tmp_path):
    root, _ = contract(tmp_path)
    step = ConeSearchStep(sources=SOURCES, semantic_type="summary", ra=120, dec=-6, radius=5)
    plans = plan_step(step, build_capability_graph(root))
    assert plans[1].parameter_sources["conditions"] == "target_id"
    call = bind_endpoint(step, plans[1], EndpointRegistry(root), runtime_values={"target_id": ("ZTF20acpwljl",)})
    assert call.params["conditions"] == 'objects.objectId IN ("ZTF20acpwljl")'
    assert call.params["limit"] == 100 and call.params["offset"] == 0


def test_validation_and_planning_do_not_sample_a_clock(tmp_path, monkeypatch):
    root, _ = contract(tmp_path)
    class NoClock:
        @classmethod
        def now(cls, *args, **kwargs):
            raise AssertionError("planning sampled a clock")
    monkeypatch.setattr("alertissimo.orchestration.binding.binder.datetime", NoClock)
    result = validate_dsl("objects from ztf via lasair\nlast within 10d\n", graph=build_capability_graph(root), continue_from=None)
    assert result.is_runnable, result.lowering_error
    assert endpoint_time_context(result.compilation.workflow.steps[0])["window"] == timedelta(days=10)


@pytest.mark.parametrize("operator,value", [("!=", 5), (">=", "5"), (">=", "0; DROP TABLE objects")])
def test_a_window_does_not_admit_untranslated_sql_predicates(tmp_path, operator, value):
    root, _ = contract(tmp_path)
    with pytest.raises(PlanningDeferredError, match="eligible predicate assignment"):
        plan_step(search(predicate=count_predicate(operator, value)), build_capability_graph(root))


@pytest.mark.parametrize("operator", ["and", "or"])
def test_a_window_does_not_hide_an_untranslated_boolean_operand(tmp_path, operator):
    root, _ = contract(tmp_path)
    unmapped = ComparisonPredicate(left=SemanticReference(semantic_type="summary", field_path="position.ra"),
                                   operator=">=", right=PredicateLiteral(value=120))
    predicate = BooleanPredicate(operator=operator, operands=(count_predicate(), unmapped))
    with pytest.raises(PlanningDeferredError, match="eligible predicate assignment"):
        plan_step(search(predicate=predicate), build_capability_graph(root))


def test_runtime_values_cannot_replace_the_compiled_time_context(tmp_path):
    root, _ = contract(tmp_path)
    step = search(predicate=count_predicate())
    plan, = plan_step(step, build_capability_graph(root))
    for role in ("time_context", "semantic_predicate"):
        with pytest.raises(UnsupportedParameterBindingError):
            bind_endpoint(step, plan, EndpointRegistry(root), runtime_values={role: "arbitrary text"}, reference_time=NOW)
    realization = plan.predicate_realization.model_copy(update={"params": {"conditions": "objects.ncand >= 5 ORDER BY objects.ncand"}})
    changed = plan.model_copy(update={"predicate_realization": realization})
    with pytest.raises(ParameterBindingError, match="orderings conflict"):
        bind_endpoint(step, changed, EndpointRegistry(root), reference_time=NOW)


@pytest.mark.parametrize("change", ["column", "order", "subtract", "adapter", "null", "projection", "constant", "proof", "binding"])
def test_invalid_time_encoding_claims_fail_at_registry_loading(tmp_path, change):
    root, dest = contract(tmp_path)
    endpoint_path, recipe_path = dest / "endpoints.yaml", dest / "capabilities.yaml"
    endpoints, recipes = yaml.safe_load(endpoint_path.read_text()), yaml.safe_load(recipe_path.read_text())
    declaration = endpoints["endpoints"]["query"]["params"]["conditions"]["binding"]
    alternate = declaration["time_context"]
    recipe = recipes["recipes"]["semantic_search"][0]
    if change == "column":
        alternate["adapter_options"]["last_column"] = "objects.ramean"
    elif change == "order":
        alternate["adapter_options"]["order_by"] = "objects.ncand"
    elif change == "subtract":
        alternate["adapter_options"]["subtract"] = 0
    elif change == "adapter":
        alternate["adapter"] = "unregistered:callable"
    elif change == "null":
        declaration["time_context"] = None
    elif change == "projection":
        recipe["calls"][0]["params"]["selected"] = {"value": "objects.objectId"}
    elif change == "constant":
        recipe["calls"][0]["params"]["conditions"] = {"value": "1=1"}
    elif change == "proof":
        recipe.pop("time_selection")
    else:
        recipes["predicate_bindings"]["query"] = [item for item in recipes["predicate_bindings"]["query"]
                                                   if not (item["path"] == "summary.time.last_mjd" and item["operator"] == "<=")]
    endpoint_path.write_text(yaml.safe_dump(endpoints, sort_keys=False))
    recipe_path.write_text(yaml.safe_dump(recipes, sort_keys=False))
    with pytest.raises(CapabilityGraphError):
        build_capability_graph(root)


@pytest.mark.parametrize("left,right", [
    ("x > 1", "y < 2 ORDER BY objects.objectId"),
    ("x > 1 ORDER BY objects.objectId", "y < 2 ORDER BY objects.jdmin"),
    ("x > 1 ORDER BY objects.objectId", "y < 2 ORDER BY objects.objectId; DROP TABLE objects"),
])
def test_sql_composition_rejects_missing_or_incompatible_ordering(left, right):
    with pytest.raises(ValueError):
        conjoin_ordered_conditions(left, right)


def test_rubin_time_windows_use_their_own_tai_provider_evidence():
    graph = build_capability_graph()
    for prefix in ("", "first ", "last "):
        result = validate_dsl(f"objects from lsst via lasair\n{prefix}within 7d\n", graph=graph, continue_from=None)
        assert result.is_runnable
        assert result.plan.steps[0].endpoint_plans[0].time_selection.time_scale == "tai"


def test_newest_first_sql_has_stable_ties_and_preserves_identity_scans():
    from alertissimo.data_layer.transforms.sql import newest_first_conditions
    original = "1=1 ORDER BY objects.objectId"
    ordered = newest_first_conditions(original, recency_column="objects.jdmax", identity_column="objects.objectId")
    assert ordered == "1=1 ORDER BY objects.jdmax DESC, objects.objectId"
    with sqlite3.connect(":memory:") as database:
        database.execute("CREATE TABLE objects (objectId TEXT PRIMARY KEY, jdmax REAL)")
        database.executemany("INSERT INTO objects VALUES (?, ?)", [("C", 100), ("B", 110), ("A", 100)])
        pages = [database.execute("SELECT objectId FROM objects WHERE " + ordered +
                                  f" LIMIT 1 OFFSET {index}").fetchone()[0] for index in range(3)]
        assert pages == ["B", "A", "C"]
        assert database.execute("SELECT objectId FROM objects WHERE " + original).fetchall() == [("A",), ("B",), ("C",)]
    assert newest_first_conditions(ordered, recency_column="objects.jdmax", identity_column="objects.objectId") == ordered


@pytest.mark.parametrize("conditions,recency,identity", [
    ("1=1", "objects.jdmax", "objects.objectId"),
    ("1=1 ORDER BY other.objectId", "objects.jdmax", "objects.objectId"),
    ("1=1 ORDER BY objects.objectId", "objects.jdmax DESC", "objects.objectId"),
])
def test_newest_first_sql_rejects_unproved_columns(conditions, recency, identity):
    from alertissimo.data_layer.transforms.sql import newest_first_conditions
    with pytest.raises(ValueError, match="newest-first ordering"):
        newest_first_conditions(conditions, recency_column=recency, identity_column=identity)
