import pytest
from dataclasses import replace

from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.dsl import (
    ConfirmClause,
    DSLParseError,
    SurfaceCapabilityStatus,
    compile_surface_to_ir,
    lower_surface,
    parse_surface_script,
    validate_surface_capabilities,
)
from alertissimo.orchestration.ir import ConfirmStep
from stored_ir_fixtures import stored_search as SemanticSearchStep
from alertissimo.orchestration.ir.steps import is_semantic_search
from alertissimo.orchestration.planner import plan_workflow
from alertissimo.orchestration.runtime import CandidateInputRef, MaterialInputRef
from alertissimo.orchestration.validation import validate_step_capabilities


def test_confirm_surface_requires_explicit_unique_broker_quorum():
    surface = parse_surface_script(
        "objects from ztf via alerce\n"
        "confirm by 2 via fink, alerce, antares\n"
    )

    clause = surface.clauses[0]
    assert isinstance(clause, ConfirmClause)
    assert clause.required_agreement == 2
    assert clause.brokers == ("fink", "alerce", "antares")

    with pytest.raises(DSLParseError, match="brokers must be unique"):
        parse_surface_script(
            "objects from ztf\nconfirm by 2 via fink, fink\n"
        )
    with pytest.raises(DSLParseError, match="quorum cannot exceed"):
        parse_surface_script(
            "objects from ztf\nconfirm by 3 via fink, alerce\n"
        )


def test_adjacent_where_attaches_its_canonical_predicate_to_confirm():
    surface = parse_surface_script(
        "objects from ztf via alerce\n"
        "fetch classification via fink\n"
        'confirm by 2 via fink, lasair where classification.best.class = "SN"\n'
    )
    workflow = lower_surface(surface).workflow

    assert [step.op for step in workflow.steps] == ["population", "get_classification", "confirm"]
    search = workflow.steps[0]
    assert is_semantic_search(search)
    confirm = next(step for step in workflow.steps if isinstance(step, ConfirmStep))
    assert search.condition is None
    assert confirm.where is not None
    assert confirm.required_agreement == 2
    assert {(source.origin, source.broker) for source in confirm.voices} == {
        ("ztf", "fink"),
        ("ztf", "lasair"),
    }


@pytest.mark.parametrize("constraint", [
    "latest 1", "within 7d", "first within 7d", "last within 7d", "inside (1, 2, 5arcsec)",
])
def test_initial_constraints_do_not_turn_proposition_confirmation_into_existence(constraint):
    surface = parse_surface_script(
        "objects from ztf via alerce\n"
        f"{constraint}\n"
        "fetch classification via fink\n"
        'confirm by 2 via fink, lasair where classification.best.class = "SN"\n'
    )
    workflow = lower_surface(surface).workflow

    expected = ["population", "latest", "get_classification", "confirm"] if constraint == "latest 1" else [
        "population", "get_classification", "confirm",
    ]
    assert [step.op for step in workflow.steps] == expected
    search = workflow.steps[0]
    confirm = next(step for step in workflow.steps if isinstance(step, ConfirmStep))
    assert search.condition is None
    assert confirm.where is not None
    if constraint == "latest 1":
        assert workflow.steps[1].count == 1


def test_predicate_confirm_requires_broker_endpoint_that_can_materialize_predicate():
    graph = build_capability_graph()
    workflow = lower_surface(
        parse_surface_script(
            "objects from ztf via alerce\n"
            "fetch classification via fink\n"
            'confirm by 2 via fink, lasair where classification.best.class = "SN"\n'
        )
    ).workflow
    confirm = next(step for step in workflow.steps if isinstance(step, ConfirmStep))

    result = validate_step_capabilities(confirm, graph)

    assert result.status == "supported"
    assert {item.source.broker for item in result.source_results} == {"fink", "lasair"}
    assert all(item.candidates for item in result.source_results)
    assert {
        (candidate.broker, candidate.endpoint)
        for candidate in result.candidates
    } == {("fink", "objects"), ("lasair", "objects")}


def test_surface_capability_validation_uses_the_adjacent_proposition_too():
    graph = build_capability_graph()
    surface = parse_surface_script(
        "objects from ztf via alerce\n"
        "fetch classification via fink\n"
        'confirm by 2 via fink, lasair where classification.best.class = "SN"\n'
    )

    report = validate_surface_capabilities(surface, graph=graph)
    checks = [check for check in report.checks if check.subject == "confirm"]

    assert len(checks) == 2
    assert all(check.status is SurfaceCapabilityStatus.SUPPORTED for check in checks)
    assert {
        (check.broker, check.evidence[0].endpoints)
        for check in checks
    } == {("fink", ("objects",)), ("lasair", ("objects",))}


def test_real_ztf_brokers_expose_confirmable_object_evidence():
    graph = build_capability_graph()
    surface = parse_surface_script(
        "objects from ztf via alerce\n"
        "inside (124.87996115142856, -6.0205001, 1arcsec)\n"
        "latest 1\n"
        "confirm by 3 via fink, alerce, lasair, antares\n"
    )

    report = validate_surface_capabilities(surface, graph=graph)
    confirm_checks = [check for check in report.checks if check.subject == "confirm"]

    assert report.status is SurfaceCapabilityStatus.SUPPORTED
    assert len(confirm_checks) == 4
    assert all(check.status is SurfaceCapabilityStatus.SUPPORTED for check in confirm_checks)
    assert {check.broker for check in confirm_checks} == {
        "fink",
        "alerce",
        "lasair",
        "antares",
    }


def test_confirm_becomes_candidate_and_material_owner_for_downstream_steps():
    graph = build_capability_graph()
    workflow = compile_surface_to_ir(
        parse_surface_script(
            "objects from ztf via alerce\n"
            "inside (124.87996115142856, -6.0205001, 1arcsec)\n"
            "latest 1\n"
            "confirm by 3 via fink, alerce, lasair, antares\n"
            "fetch lightcurve via fink\n"
        ),
        graph=graph,
    )
    run = plan_workflow(workflow, graph)

    confirm = run.steps[2]
    assert isinstance(workflow.steps[2], ConfirmStep)
    assert len(confirm.endpoint_plans) == 4
    assert confirm.candidate_input_from is None
    assert confirm.material_input_from == MaterialInputRef(step_index=1)
    assert all(
        plan.candidate_input_from == CandidateInputRef(step_index=1)
        for plan in confirm.endpoint_plans
    )

    downstream = run.steps[3]
    assert downstream.endpoint_plans[0].candidate_input_from == CandidateInputRef(
        step_index=2
    )
    assert downstream.material_input_from == MaterialInputRef(step_index=2)


def test_singular_confirm_endpoint_uses_generic_runtime_fanout():
    graph = build_capability_graph()
    workflow = compile_surface_to_ir(
        parse_surface_script(
            "objects from ztf via alerce\n"
            "inside (124.87996115142856, -6.0205001, 5arcsec)\n"
            "confirm by 1 via antares\n"
        ),
        graph=graph,
    )

    run = plan_workflow(workflow, graph)

    assert [plan.endpoint for plan in run.steps[1].endpoint_plans] == [
        "get_by_ztf_object_id"
    ]
    assert run.steps[1].endpoint_plans[0].candidate_input_from == CandidateInputRef(
        step_index=0
    )


def test_surface_confirmation_cannot_use_an_infeasible_owned_recipe():
    graph = build_capability_graph()
    graph = replace(graph, recipe_capabilities=tuple(
        replace(recipe, calls=tuple(replace(call, params=()) for call in recipe.calls))
        if recipe.op == "confirm" and recipe.broker == "alerce" and recipe.origin == "ztf"
        else recipe for recipe in graph.recipe_capabilities
    ))
    report = validate_surface_capabilities(parse_surface_script(
        "objects from ztf via alerce\nconfirm by 1 via alerce\n"
    ), graph=graph)
    check, = [item for item in report.checks if item.subject == "confirm"]
    assert check.status is SurfaceCapabilityStatus.DEFERRED
    assert "does not bind the candidate identities" in check.reason


def test_producer_voice_syntax_keeps_candidate_origin_and_broker_separate():
    from alertissimo.api import validate_dsl

    result = validate_dsl(
        'object ZTF20aaaaaaa from ztf via fink\n'
        'confirm by 2 via alerce, lc_classifier_bhrf_forced_phot:alerce',
        continue_from=None,
    )
    assert result.is_runnable, result.lowering_error
    step = result.compilation.workflow.steps[-1]
    assert result.compilation.workflow.dsl_version == 49
    assert [(source.origin, source.broker, source.producer) for source in step.voices] == [
        ("ztf", "alerce", None), ("ztf", "alerce", "lc_classifier_bhrf_forced_phot"),
    ]
    assert len(result.plan.steps[-1].endpoint_plans) == 3


@pytest.mark.parametrize("voice,reason", [
    ("ztf:alerce", "alerce has no classifier named ztf"),
    ("missing_classifier:alerce", "alerce has no classifier named missing_classifier"),
    ("anomaly_detection:fink", "no reviewed candidate rows"),
    ("anomaly:fink", "fink has no classifier named anomaly"),
])
def test_invalid_or_unreviewed_classifier_voice_is_a_named_validation_error(voice, reason):
    from alertissimo.api import validate_dsl

    result = validate_dsl(f'object ZTF20aaaaaaa from ztf via fink\nconfirm by 1 via {voice}',
                          continue_from=None)
    assert not result.is_runnable
    message = str(result.lowering_error) + str(result.capabilities)
    assert reason in message
    assert voice in message


def test_superphot_explicit_voice_is_plannable_but_no_implicit_classifier_defaults_are_added():
    from alertissimo.api import validate_dsl

    result = validate_dsl(
        'object ZTF20aaaaaaa from ztf via fink\n'
        'fetch classification via fink\n'
        'confirm by 2 via alerce, superphot_plus:antares where classification.best.taxon = "supernova"',
        continue_from=None,
    )
    assert result.is_runnable, result.lowering_error
    sources = result.compilation.workflow.steps[-1].voices
    assert [(source.broker, source.producer) for source in sources] == [
        ("alerce", None), ("antares", "superphot_plus"),
    ]
    plain = validate_dsl('object ZTF20aaaaaaa from ztf via fink\nconfirm by 1 via alerce',
                         continue_from=None)
    assert plain.is_runnable, plain.lowering_error
    assert all(source.producer is None for source in plain.compilation.workflow.steps[-1].voices)


def test_survey_name_is_never_reinterpreted_as_classifier_or_prioritized_over_candidate_origin():
    from alertissimo.api import validate_dsl

    result = validate_dsl('object 123456 from lsst via alerce\nconfirm by 1 via ztf:alerce',
                          continue_from=None)
    assert not result.is_runnable
    assert "alerce has no classifier named ztf" in str(result.lowering_error) + str(result.capabilities)


def test_producer_voices_do_not_expand_requirement_broker_list_syntax():
    with pytest.raises(DSLParseError):
        parse_surface_script('object ZTF20aaaaaaa from ztf via alerce\n'
                             'fetch classification via lc_classifier:alerce')
