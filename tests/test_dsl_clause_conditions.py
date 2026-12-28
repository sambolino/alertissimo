"""DSL v45 clause ownership, ordered stages and summary completion."""

from datetime import datetime, timezone
from itertools import count

import pytest

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity


IDS = ("ZTF23aaklqou", "ZTF26aaonmha")
LOOKUP = "objects " + ", ".join(IDS) + " from ztf via "
MAG = "summary.photometry.g.psf.mag.mean < 19mag"


class Replay:
    def __init__(self):
        self.calls = []
        self.sequence = count()

    def execute(self, *, broker, origin, endpoint, params):
        self.calls.append((broker, endpoint, dict(params)))
        if broker == "alerce":
            oid = params["oid"]
            if endpoint == "query_object":
                data = {"oid": oid, "meanra": 10., "lastmjd": 61000. + IDS.index(oid)}
            else:
                assert endpoint == "query_magstats"
                data = [{"fid": 1, "magmean": 18. if oid == IDS[0] else 21.}]
        else:
            assert broker == "lasair"
            assert endpoint in {"objects", "query"}
            rows = IDS if endpoint == "objects" else IDS[:1]
            data = [{"objectId": oid, "ramean": 10., "decmean": 20., "jdmax": 2461000.5, "ncand": 7}
                    for oid in rows]
        return ExecutionResult(payload=data, execution_provenance=InternalExecutionProvenance(
            InternalExecutionId(f"p9:{next(self.sequence)}"), broker, origin, endpoint, params=params,
        ))


@pytest.mark.parametrize("suffix,expected,topups", [
    (f"latest 1 where {MAG}", IDS[:1], IDS),
    (f"latest 1\nwhere {MAG}", IDS[:1], IDS),
    (f"filter {MAG}\nlatest 1", IDS[:1], IDS),
    (f"latest 1\nfilter {MAG}", (), IDS[1:]),
])
def test_lookup_latest_has_an_ordered_boundary(suffix, expected, topups):
    executor = Replay()
    result = execute_dsl(LOOKUP + "alerce\n" + suffix, executor=executor, continue_from=None)
    assert result.workflow.dsl_version == 45
    assert tuple(summary_object_identity(p)[1] for p in result.portfolios) == expected
    assert tuple(params["oid"] for _, endpoint, params in executor.calls if endpoint == "query_magstats") == topups


def test_summary_completion_combines_fields_and_reuses_completed_material():
    executor = Replay()
    condition = f"{MAG} and summary.position.ra > 9"
    source = LOOKUP + f"alerce where {condition}\nfilter {MAG}"
    result = execute_dsl(source, executor=executor, continue_from=None)
    assert [endpoint for _, endpoint, _ in executor.calls] == [
        "query_object", "query_object", "query_magstats", "query_magstats",
    ]
    assert [summary_object_identity(p)[1] for p in result.portfolios] == [IDS[0]]
    replay = normalize_workflow_execution(result.staged.execution)
    assert [summary_object_identity(p)[1] for p in replay.steps[-1].portfolios] == [IDS[0]]
    assert any(r.get("photometry.g.psf.mag.mean") == 18 for r in result.portfolios[0].records)


def test_confirm_uses_its_where_and_bare_confirm_has_no_proposition():
    base = LOOKUP + "alerce, fink\nwith classification via alerce, fink\n"
    bare = validate_dsl(base + 'filter classification.best.taxon = "supernova"\nconfirm by 2',
                        continue_from=None)
    attached = validate_dsl(base + 'confirm by 2\nwhere classification.best.taxon = "supernova"',
                            continue_from=None)
    assert bare.is_runnable and attached.is_runnable
    assert bare.compilation.workflow.steps[-1].predicate is None
    assert attached.compilation.workflow.steps[-1].predicate is not None


@pytest.mark.parametrize("suffix", [
    "where any lightcurve.points.photometry.g.psf.mag < 19mag",
    "filter any lightcurve.points.photometry.g.psf.mag < 19mag\nwith lightcurve",
])
def test_conditions_cannot_implicitly_fetch_a_lightcurve(suffix):
    result = validate_dsl(LOOKUP + "alerce\n" + suffix, continue_from=None)
    assert not result.is_valid
    assert "add `with lightcurve` before this condition" in str(result.semantic.errors)


def test_with_where_attaches_on_either_line():
    source = LOOKUP + "alerce\nwith lightcurve"
    condition = "where any points.photometry.g.psf.mag < 19mag"
    inline = validate_dsl(source + " " + condition, continue_from=None)
    block = validate_dsl(source + "\n" + condition, continue_from=None)
    assert inline.is_runnable and block.is_runnable
    assert inline.compilation.workflow == block.compilation.workflow


@pytest.mark.parametrize("owner", ["filter summary.position.ra > 1", "order by summary.position.ra",
                                   "export as json", "match on position inside 1arcsec"])
def test_where_after_a_non_owner_explains_attachment(owner):
    result = validate_dsl(LOOKUP + f"alerce\n{owner}\nwhere summary.position.ra > 2", continue_from=None)
    assert "where belongs to a search, latest, confirm, or with clause" in str(result.parse_error)


def test_native_filter_preserves_source_text_and_bounds_the_lasair_call():
    executor = Replay()
    text = "objects.ncand > 3"
    result = execute_dsl(LOOKUP + f'lasair\nfilter native "{text}"', executor=executor, continue_from=None)
    assert [summary_object_identity(p)[1] for p in result.portfolios] == [IDS[0]]
    _, endpoint, params = executor.calls[-1]
    assert endpoint == "query"
    assert params["conditions"] == f'({text}) AND (objects.objectId IN ("{IDS[0]}","{IDS[1]}"))'
    receipt = result.staged.execution.steps[-1].executions[0].execution_provenance
    assert receipt.params["native_text"] == text
    replay = normalize_workflow_execution(result.staged.execution)
    assert [summary_object_identity(p)[1] for p in replay.steps[-1].portfolios] == [IDS[0]]


def test_native_search_on_first_line_uses_its_named_channel():
    result = validate_dsl('native via lasair "objects.ncand > 3" from ztf via lasair, alerce',
                          continue_from=None)
    assert result.is_runnable
    assert {(plan.origin, plan.broker) for plan in result.plan.steps[0].endpoint_plans} == {("ztf", "lasair")}


def test_bare_dates_close_the_window_at_the_end_of_the_final_utc_day():
    result = validate_dsl("objects from ztf via alerce\nwithin 2026-12-01, 2026-12-10", continue_from=None)
    assert result.is_runnable
    context = result.compilation.workflow.steps[0].time_context
    assert context.start_time == datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert context.end_time == datetime(2026, 12, 10, 23, 59, 59, 999999, tzinfo=timezone.utc)
    refused = validate_dsl('objects from ztf via alerce\nwithin ["2026-12-01", "2026-12-10"]',
                           continue_from=None)
    assert "without brackets" in str(refused.parse_error)
