"""Public JSON contract for the final semantic DSL result."""

from types import SimpleNamespace

from alertissimo.api import DSLExecutionResult
from alertissimo.orchestration.results import ResultViewSpec
from alertissimo.data_layer.representations import InternalPortfolioId, Portfolio


class _Dumpable:
    def __init__(self, payload):
        self.payload = payload

    def model_dump(self, **_kwargs):
        return self.payload


def test_public_json_exports_only_final_semantic_portfolios_as_primary_result():
    portfolio = Portfolio(
        internal_portfolio_id=InternalPortfolioId("portfolio:final")
    )
    run = _Dumpable({"steps": [{"step_index": 1, "state": "succeeded"}]})
    result = SimpleNamespace(
        run=run,
        steps=(
            SimpleNamespace(step_index=0, portfolios=()),
            SimpleNamespace(step_index=1, portfolios=(portfolio,)),
        ),
    )
    execution = DSLExecutionResult(
        source="objects from ztf via alerce",
        surface=_Dumpable({"candidates": {"kind": "objects"}}),
        compilation=SimpleNamespace(
            workflow=_Dumpable({"steps": []}),
            view=ResultViewSpec(),
        ),
        staged=object(),
        result=result,
    )

    payload = execution.to_dict()

    assert execution.result_step_index == 1
    assert execution.portfolios == (portfolio,)
    assert payload["result_step_index"] == 1
    assert "steps" not in payload
    assert payload["portfolios"] == [
        {
            "internal_portfolio_id": "portfolio:final",
            "executions": [],
            "records": [],
            "edges": [],
        }
    ]


def test_v46_definition_load_does_not_reindex_the_public_receipt():
    from alertissimo.orchestration.ir import LookupStep, SearchSelection, TargetSelector, WorkflowIR, WorkflowIRV46
    from alertissimo.orchestration.runtime.models import WorkflowRun

    workflow = WorkflowIR(steps=[LookupStep(
        target=TargetSelector(ids=["ZTF1"], kind="object"),
        selection=SearchSelection(latest=1),
    )])
    run = WorkflowRun.from_workflow(workflow)
    result = DSLExecutionResult(
        source="object ZTF1 latest 1",
        surface=_Dumpable({}),
        compilation=SimpleNamespace(workflow=workflow, view=ResultViewSpec()),
        staged=object(),
        result=SimpleNamespace(run=run, steps=()),
    )
    before = result.to_json()
    upgraded = WorkflowIRV46.model_validate(result.to_dict()["workflow"])
    assert [step.op for step in upgraded.steps] == ["population", "latest"]
    assert result.to_json() == before
    assert result.to_dict()["workflow"]["dsl_version"] == 45
    assert [step["step_index"] for step in result.to_dict()["run"]["steps"]] == [0]
