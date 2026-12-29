from itertools import count

import pytest

from alertissimo.data_layer.execution import EndpointRegistry, ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.orchestration.local_semantics import finalize_local_semantics
from alertissimo.orchestration.pipeline import execute_staged_workflow_run
from scripts import live_dsl_confirm, live_dsl_confirm_predicate
from scripts.live_dsl_confirm import (
    DEFAULT_DEC,
    DEFAULT_QUORUM,
    DEFAULT_RA,
    DEFAULT_RADIUS_ARCSEC,
    assert_plan_contract,
    compile_and_plan,
)


def test_live_confirm_script_compile_and_plan_contract_without_provider_io():
    _dsl, workflow, run = compile_and_plan(
        ra=DEFAULT_RA,
        dec=DEFAULT_DEC,
        radius_arcsec=DEFAULT_RADIUS_ARCSEC,
        quorum=DEFAULT_QUORUM,
    )

    assert_plan_contract(workflow, run)


class _FixtureExecutor:
    def __init__(self, script):
        self._ids = count(1)
        oid = script.DEFAULT_EXPECTED_OBJECT_ID
        ra, dec = script.DEFAULT_RA, script.DEFAULT_DEC
        summary = {"oid": oid, "meanra": ra, "meandec": dec,
                   "ndet": 1, "firstmjd": 59000.0, "lastmjd": 59001.0}
        self.payloads = {
            ("alerce", "query_objects"): {"items": [summary], "has_next": False},
            ("alerce", "query_object"): summary,
            ("fink", "objects"): [{"i:objectId": oid, "i:candid": 1642249732315015013,
                                   "v:classification": "SN candidate"}],
            ("lasair", "objects"): [{"objectId": oid,
                                     "objectData": {"ncand": 1, "jdmin": 2459000.5, "jdmax": 2459001.5,
                                                    "ramean": ra, "decmean": dec},
                                     "sherlock": {"classification": "SN"}}],
            ("antares", "get_by_ztf_object_id"): {
                "locus_id": f"ANT{oid}", "ra": ra, "dec": dec,
                "properties": {"ztf_object_id": oid}, "alerts": [],
            },
        }

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        return ExecutionResult(
            self.payloads[broker, endpoint],
            InternalExecutionProvenance(
                InternalExecutionId(f"confirm-live-test:{next(self._ids)}"), broker, origin, endpoint, params,
            ),
        )


@pytest.mark.parametrize("script", [live_dsl_confirm, live_dsl_confirm_predicate],
                         ids=["existence", "proposition"])
def test_live_confirm_checks_downstream_binding_after_latest(script):
    _, workflow, run = script.compile_and_plan(
        ra=script.DEFAULT_RA, dec=script.DEFAULT_DEC,
        radius_arcsec=script.DEFAULT_RADIUS_ARCSEC, quorum=script.DEFAULT_QUORUM,
    )
    staged = execute_staged_workflow_run(run, EndpointRegistry(), _FixtureExecutor(script))
    finalized = finalize_local_semantics(staged.normalized)
    args = (workflow, staged, finalized) if script is live_dsl_confirm_predicate else (staged, finalized)

    confirmed, detail = script.assert_live_contract(
        *args, expected_object_id=script.DEFAULT_EXPECTED_OBJECT_ID, quorum=script.DEFAULT_QUORUM,
    )

    assert confirmed, detail
