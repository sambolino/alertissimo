"""Streamlit prototype for starting a transient investigation.

This page models three ways an astronomer may begin work: resolving a known
object identifier, searching around sky coordinates, or executing an
Alertissimo DSL request against broker services. The ID and basic cone-search
views remain local demos; DSL execution is live and uses provider credentials.
"""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import is_cone

import json
from pathlib import Path
from typing import Any

import streamlit as st
from dotenv import load_dotenv

from alertissimo.api import DSLExecutionResult, IncrementalExecutionError, execute_dsl, validate_dsl
from alertissimo.orchestration.results import apply_result_view
from alertissimo.app_plot import load_lightcurve_document, render_object_portfolio
from alertissimo.data_layer.execution import MissingEndpointCredentialError
from alertissimo.data_layer.runtime.serialization import portfolio_to_dict
from alertissimo.dsl_block_canvas import render_dsl_block_canvas
from alertissimo.dsl import (
    DSLParseError,
    SurfaceCapabilityStatus,
    SurfaceCapabilityValidationError,
    SurfaceLoweringError,
    compile_surface,
    parse_surface_script,
    validate_surface_capabilities,
)
from alertissimo.dsl.blocks import BlockRequirement, render_block_dsl
from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraph,
    build_capability_graph,
)
from alertissimo.orchestration.ir.steps import RetrievePopulationStep
from alertissimo.orchestration.planner import PlanningError
from alertissimo.orchestration.runtime import WorkflowExecutionError
from alertissimo.ui_workflow_results import (
    is_event_workflow,
    render_composite_curve,
    render_events,
    render_named_pairs,
    render_run_citations,
    render_step_notes,
)
from alertissimo.ui_portfolios import (
    SEARCH_PORTFOLIOS,
    classification_card_summary,
    latest_magnitude,
    load_antares_ztf_cone_portfolios,
    load_ui_portfolio,
    loaded_photometry_counts,
    portfolio_to_display,
    reported_detection_counts,
)


# The local Streamlit entry point is often run directly rather than through
# ``alertissimo.app``.  Load repository-local credentials for live provider calls
# without overriding credentials supplied by the deployment environment.
load_dotenv(Path(__file__).parents[1] / ".env", override=False)


def load_demo_search_data() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build searchable rows exclusively from frozen, normalized Portfolios."""
    from scripts.build_ui_fixtures import corpus_fingerprint

    return _load_demo_search_data(corpus_fingerprint())


@st.cache_data
def _load_demo_search_data(corpus_revision: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    portfolios = _load_demo_candidate_portfolios(corpus_revision)
    candidates = []
    for object_id, portfolio in portfolios.items():
        points = portfolio["lightCurve"]
        if not points:
            continue
        label, probability = classification_card_summary(portfolio)
        brokers = sorted({str(row["broker"]) for row in portfolio["provenance"] if row.get("broker")})
        candidates.append({
            "object_id": object_id, "survey": portfolio["survey"],
            "ra_deg": portfolio["coordinates"]["ra"], "dec_deg": portfolio["coordinates"]["dec"],
            "first_detection": points[0]["date"], "last_detection": points[-1]["date"],
            "detections": len(points), "latest_mag": latest_magnitude(portfolio),
            "classification": label,
            "probability": probability, "brokers": brokers,
            "status": "Frozen broker evidence",
        })
    candidates = [candidate for candidate in candidates if isinstance(candidate["ra_deg"], (int, float)) and isinstance(candidate["dec_deg"], (int, float))]
    if not candidates:
        raise ValueError("The generated Portfolio fixtures contain no searchable detections")
    first = candidates[0]
    presets = {"id_lookup": {"survey": first["survey"], "object_id": first["object_id"]},
               "cone_search": {"ra_deg": first["ra_deg"], "dec_deg": first["dec_deg"], "radius_arcsec": 300.0}}
    return candidates, presets


def load_demo_candidate_portfolios() -> dict[str, dict[str, Any]]:
    """Project frozen Portfolios with every named classification output retained."""
    from scripts.build_ui_fixtures import corpus_fingerprint

    return _load_demo_candidate_portfolios(corpus_fingerprint())


@st.cache_data
def _load_demo_candidate_portfolios(corpus_revision: str) -> dict[str, dict[str, Any]]:
    """Include the frozen corpus revision in the Streamlit cache key."""
    portfolios = {}
    for name in SEARCH_PORTFOLIOS:
        display = portfolio_to_display(load_ui_portfolio(name))
        portfolios[display["diaObjectId"]] = display
    return portfolios


@st.cache_data
def load_frozen_cone_candidates() -> tuple[list[dict[str, Any]], dict[str, float]]:
    """Expose every locus in the captured four-result ANTARES cone response."""
    candidates = []
    for raw_portfolio in load_antares_ztf_cone_portfolios():
        display = portfolio_to_display(raw_portfolio)
        summary = next(record["fields"] for record in display["semantic_records"] if record["family"] == "summary")
        locus_id = str(summary["identity.antares_locus_id"])
        candidates.append({
            "candidate_id": locus_id, "object_id": display["diaObjectId"], "survey": "ZTF",
            "ra_deg": display["coordinates"]["ra"], "dec_deg": display["coordinates"]["dec"],
            "first_detection": "—", "last_detection": "—", "detections": 0, "latest_mag": None,
            "classification": "No classification", "probability": None,
            "brokers": ["antares"], "status": "Frozen cone result", "portfolio": display,
        })
    first = candidates[0]
    return candidates, {"ra_deg": first["ra_deg"], "dec_deg": first["dec_deg"], "radius_arcsec": 300.0}


def candidate_for_id(
    candidates: list[dict[str, Any]], object_id: str, survey: str
) -> dict[str, Any] | None:
    """Return a local demo candidate matching an ID and selected survey."""
    normalized = object_id.strip().casefold()
    for candidate in candidates:
        if candidate["survey"] == survey and candidate["object_id"].casefold() == normalized:
            return candidate
    return None


def cone_candidates(
    candidates: list[dict[str, Any]], ra_deg: float, dec_deg: float, radius_arcsec: float
) -> list[dict[str, Any]]:
    """Return demo candidates inside an approximate cone, for UI prototyping."""
    radius_deg = radius_arcsec / 3600
    matches = []
    for candidate in candidates:
        separation = ((candidate["ra_deg"] - ra_deg) ** 2 + (candidate["dec_deg"] - dec_deg) ** 2) ** 0.5
        if separation <= radius_deg:
            matches.append({**candidate, "separation_arcsec": round(separation * 3600, 1)})
    return sorted(matches, key=lambda candidate: candidate["separation_arcsec"])


def render_selected_candidate(candidate: dict[str, Any]) -> None:
    """Show a found candidate's portfolio and its DSL continuation option."""
    st.divider()
    st.caption(
        f'Selected search result: {candidate["object_id"]} · {candidate["survey"]} · '
        f'{" · ".join(candidate["brokers"])}. The portfolio below uses frozen broker evidence.'
    )
    portfolio_tab, dsl_tab = st.tabs(("Portfolio", "DSL"))
    with portfolio_tab:
        try:
            data = load_lightcurve_document(candidate.get("portfolio") or load_demo_candidate_portfolios()[candidate["object_id"]])
        except (KeyError, OSError, json.JSONDecodeError, ValueError) as error:
            st.error(f"Unable to load the local portfolio for this search result: {error}")
        else:
            render_object_portfolio(data, widget_key="search_result")
    with dsl_tab:
        render_dsl_entry(
            load_demo_search_data()[0],
            title="Start a live investigation",
            context=(
                f'This Portfolio uses frozen evidence for {candidate["object_id"]}. '
                "Enter a complete workflow to start a live investigation."
            ),
            key="survey_dsl_after_search_result",
        )


def candidate_result_key(candidate: dict[str, Any]) -> str:
    """Return the stable key used to open one result from a cone-search page."""
    return str(candidate.get("candidate_id", candidate["object_id"]))


def reported_detection_metric(display: dict[str, Any]) -> str:
    """Format the latest dated provider counts without listing historical snapshots."""

    reported = reported_detection_counts(display)
    if not reported:
        return "—"
    return " · ".join(f"{broker}: {count}" for broker, count in reported)


def render_cone_result_cards(
    matches: list[dict[str, Any]], *, selection_state_key: str = "cone_search_selected"
) -> None:
    """Render the cone-search result page and let a card open one object."""
    st.subheader("Cone-search results")
    st.success(f"{len(matches)} object(s) found. Select an object to open its portfolio.")

    for index, candidate in enumerate(matches):
        if index:
            st.divider()
        summary, action = st.columns((5, 1), vertical_alignment="center")
        with summary:
            st.markdown(f"### {candidate['object_id']}")
            st.caption(
                f"{candidate['survey']} · {candidate['separation_arcsec']:.1f} arcsec away · "
                f"{' · '.join(candidate['brokers'])}"
            )
            metrics = st.columns(3)
            metrics[0].metric("Loaded points", candidate["detections"])
            metrics[1].metric("Latest mag", candidate["latest_mag"] or "—")
            probability = candidate.get("probability")
            metrics[2].metric(
                "Class labels",
                candidate["classification"],
                None if probability is None else f"{probability:.0%}",
            )
        with action:
            if st.button(
                "Open object",
                key=f"open-cone-result-{candidate_result_key(candidate)}",
                type="primary",
                use_container_width=True,
            ):
                st.session_state[selection_state_key] = candidate_result_key(candidate)
                st.rerun()


def render_cone_object_page(
    matches: list[dict[str, Any]],
    selected_key: str,
    *,
    selection_state_key: str = "cone_search_selected",
) -> None:
    """Render the one-object page reached from the cone-search result page."""
    candidate = next(
        (item for item in matches if candidate_result_key(item) == selected_key), None
    )
    if candidate is None:
        st.session_state.pop(selection_state_key, None)
        st.warning("The selected object is no longer in these cone-search results.")
        return
    if st.button(
        "← Back to cone-search results",
        key=f"back-to-cone-results-{selection_state_key}",
    ):
        st.session_state.pop(selection_state_key, None)
        st.rerun()
    render_selected_candidate(candidate)


def render_live_portfolio_cards(
    displays: list[dict[str, Any]], *, selection_state_key: str
) -> None:
    """Render live DSL results in the same card-and-detail pattern as cone search."""

    st.subheader("Live DSL results")
    st.success(f"{len(displays)} object(s) found. Select an object to open its portfolio.")
    for index, display in enumerate(displays):
        if index:
            st.divider()
        summary, action = st.columns((5, 1), vertical_alignment="center")
        lightcurve = display.get("lightCurve", [])
        latest = latest_magnitude(display)
        label, probability = classification_card_summary(display)
        brokers = [
            str(item.get("broker"))
            for item in display.get("brokerCoverage", [])
            if item.get("broker")
        ]
        with summary:
            st.markdown(f"### {display.get('diaObjectId', 'Object')}")
            st.caption(
                f"{display.get('survey', '—')} · "
                f"{' · '.join(dict.fromkeys(brokers)) or 'broker evidence'}"
            )
            loaded = loaded_photometry_counts(display)
            if loaded:
                st.caption("Loaded photometry by provider: " + " · ".join(
                    f"{broker}: {count}" for broker, count in loaded
                ))
            metrics = st.columns(3)
            metrics[0].metric(
                "Reported detections",
                reported_detection_metric(display),
                help=(
                    "Latest dated counts reported by each provider, not the number "
                    "of loaded or filtered points. Conflicting counts at the latest "
                    "time and undated counts are retained. Full history is in Provider "
                    "summaries; — means no count was reported."
                ),
            )
            metrics[1].metric(
                "Latest mag", "—" if latest is None else f"{float(latest):.2f}"
            )
            metrics[2].metric(
                "Class labels",
                label,
                f"{float(probability):.0%}"
                if isinstance(probability, (int, float))
                else None,
            )
        with action:
            if st.button(
                "Open object",
                key=f"open-live-result-{selection_state_key}-{index}",
                type="primary",
                use_container_width=True,
            ):
                st.session_state[selection_state_key] = index
                st.rerun()


def render_live_portfolio_page(
    displays: list[dict[str, Any]], selected_index: int, *, selection_state_key: str, key: str
) -> None:
    """Render one live Portfolio selected from the live DSL result cards."""

    if not 0 <= selected_index < len(displays):
        st.session_state.pop(selection_state_key, None)
        st.warning("The selected object is no longer in these live DSL results.")
        return
    if st.button("← Back to live DSL results", key=f"back-to-live-results-{key}"):
        st.session_state.pop(selection_state_key, None)
        st.rerun()
    render_object_portfolio(
        displays[selected_index], widget_key=f"{key}_live_portfolio_{selected_index}"
    )


def render_id_lookup(candidates: list[dict[str, Any]], presets: dict[str, Any]) -> None:
    """Render the known-object-ID entry flow."""
    st.subheader("Look up a known object")
    st.write("Use an LSST `diaObjectId` or a ZTF object ID to begin a portfolio.")
    with st.form("object-id-lookup"):
        survey = st.selectbox("Survey", ("ZTF", "LSST"), index=("ZTF", "LSST").index(presets["id_lookup"]["survey"]))
        example = presets["id_lookup"]["object_id"]
        object_id = st.text_input("Object ID", value=example, help="Demo IDs are prefilled.")
        submitted = st.form_submit_button("Find candidate", type="primary")
    if submitted:
        candidate = candidate_for_id(candidates, object_id, survey)
        if candidate is None:
            st.session_state.pop("id_lookup_result", None)
            st.warning("No frozen fixture matches that survey and Object ID.")
            st.caption("Try the prefilled example, or use cone search to discover nearby fixture candidates.")
            return
        st.session_state["id_lookup_result"] = candidate["object_id"]

    selected_id = st.session_state.get("id_lookup_result")
    if selected_id is None:
        return
    candidate = next((item for item in candidates if item["object_id"] == selected_id), None)
    if candidate is not None:
        render_selected_candidate(candidate)


def render_cone_search(candidates: list[dict[str, Any]], presets: dict[str, Any]) -> None:
    """Render coordinate-based discovery using local demo candidates."""
    st.subheader("Search around sky coordinates")
    st.write("Find candidates within a cone around an RA/Dec position.")
    with st.form("cone-search"):
        left, middle, right = st.columns(3)
        ra_deg = left.number_input("RA (deg)", value=float(presets["cone_search"]["ra_deg"]), format="%.5f")
        dec_deg = middle.number_input("Dec (deg)", value=float(presets["cone_search"]["dec_deg"]), format="%.5f")
        radius_arcsec = right.number_input("Radius (arcsec)", min_value=1.0, value=float(presets["cone_search"]["radius_arcsec"]), step=10.0)
        submitted = st.form_submit_button("Search cone", type="primary")
    if submitted:
        cone_candidates_data, _ = load_frozen_cone_candidates()
        matches = cone_candidates(candidates + cone_candidates_data, ra_deg, dec_deg, radius_arcsec)
        st.session_state["cone_search_results"] = matches
        st.session_state.pop("cone_search_selected", None)

    matches = st.session_state.get("cone_search_results")
    if matches is None:
        return
    if not matches:
        st.warning("No frozen fixture candidates fall inside this cone.")
        st.caption("Increase the radius or use the prefilled coordinates.")
        return
    selected_key = st.session_state.get("cone_search_selected")
    if selected_key is None:
        render_cone_result_cards(matches)
    else:
        render_cone_object_page(matches, str(selected_key))


def compile_dsl_cone_preview(dsl_text: str) -> RetrievePopulationStep | None:
    """Compile a DSL script and expose its cone selector for the local demo UI.

    The search page intentionally does not plan endpoints or execute providers.
    It may only reuse its frozen cone-result view when the compiled candidate
    operation is a cone search.
    """

    compilation = compile_surface(parse_surface_script(dsl_text))
    candidate_step = compilation.workflow.steps[0]
    return candidate_step if is_cone(candidate_step) else None


@st.cache_resource
def load_block_capability_graph() -> CapabilityGraph:
    """Load the local registry used to constrain the visual DSL blocks."""
    return build_capability_graph()


def block_discovery_brokers(
    graph: CapabilityGraph, origins: tuple[str, ...]
) -> tuple[str, ...]:
    """Return only brokers that can run a spatial summary search for every origin.

    The editor composes object searches, so an origin the language refuses for
    objects (LVK takes events) offers no broker.
    """
    brokers = sorted({endpoint.broker for endpoint in graph.endpoint_capabilities})
    supported = []
    for broker in brokers:
        surface = parse_surface_script(
            render_block_dsl(
                origins=origins,
                broker=broker,
                ra_deg=0,
                dec_deg=0,
                radius=1,
                radius_unit="arcsec",
            )
        )
        try:
            report = validate_surface_capabilities(surface, graph=graph)
        except SurfaceCapabilityValidationError:
            continue
        if report.status is SurfaceCapabilityStatus.SUPPORTED:
            supported.append(broker)
    return tuple(supported)


def block_requirement_brokers(
    graph: CapabilityGraph,
    *,
    origins: tuple[str, ...],
    discovery_broker: str,
    product: str,
) -> tuple[str, ...]:
    """Offer a product/broker pair only when the registry supports it."""
    options = []
    for broker in sorted({endpoint.broker for endpoint in graph.endpoint_capabilities}):
        script = render_block_dsl(
            origins=origins,
            broker=discovery_broker,
            ra_deg=0,
            dec_deg=0,
            radius=1,
            radius_unit="arcsec",
            requirements=(BlockRequirement(product=product, broker=broker),),
        )
        surface = parse_surface_script(script)
        report = validate_surface_capabilities(surface, graph=graph)
        if report.status is SurfaceCapabilityStatus.SUPPORTED:
            options.append(broker)
    return tuple(options)


def render_dsl_block_input(*, key: str, filter_only: bool = False) -> tuple[str, bool]:
    """Render one syntax-highlighted DSL editor without external value controls."""
    text_state_key = f"{key}_block_dsl"
    submit_state_key = f"{key}_block_last_submit"
    graph = load_block_capability_graph()
    brokers_by_origin = {
        origin: brokers
        for origin in sorted({endpoint.origin for endpoint in graph.endpoint_capabilities})
        if (brokers := block_discovery_brokers(graph, (origin,)))
    }
    origins = list(brokers_by_origin)
    products = sorted(
        {
            record.semantic_record_type.partition("@")[0]
            for record in graph.semantic_record_capabilities
        }
    )
    brokers = sorted({endpoint.broker for endpoint in graph.endpoint_capabilities})
    event = render_dsl_block_canvas(
        key=f"{key}_block_canvas_component",
        dsl_text=str(st.session_state.get(text_state_key, "")),
        origins=origins,
        brokers_by_origin=brokers_by_origin,
        products=products,
        brokers=brokers,
        mode="filter" if filter_only else "workflow",
    )
    if event and event.get("submit") and isinstance(event.get("text"), str):
        nonce = event.get("nonce")
        if nonce != st.session_state.get(submit_state_key):
            st.session_state[submit_state_key] = nonce
            st.session_state[text_state_key] = event["text"]
            return event["text"], True
    dsl_text = str(st.session_state.get(text_state_key, ""))
    return dsl_text, False


def _render_dsl_result(execution, *, key: str, selection_state_key: str) -> bool:
    """Render the current result and report whether to offer continuation."""
    render_step_notes(execution.run)
    if getattr(execution, "pairs", None) is not None:
        if render_named_pairs(execution, key=key):
            return False
        if is_event_workflow(execution):
            render_events(execution, key=key)
        if not execution.pairs:
            return False
    elif is_event_workflow(execution):
        render_events(execution, key=key)
        if not execution.portfolios:
            return False
    else:
        if not execution.portfolios:
            st.info("The live query completed successfully but returned no objects.")
            return False
        portfolios = apply_result_view(execution.portfolios, execution.view)
        displays = []
        for portfolio in portfolios:
            display = load_lightcurve_document(portfolio_to_dict(portfolio))
            display["evidenceLabel"] = "live broker execution"
            displays.append(display)
        selected = st.session_state.get(selection_state_key)
        if selected is not None:
            selected = int(selected)
            render_live_portfolio_page(displays, selected, selection_state_key=selection_state_key, key=key)
            if 0 <= selected < len(portfolios):
                render_composite_curve(portfolios[selected], key=f"{key}_live_composite")
            return False
        render_live_portfolio_cards(displays, selection_state_key=selection_state_key)
    return True


def render_dsl_entry(
    candidates: list[dict[str, Any]],
    *,
    title: str = "Start with DSL",
    context: str | None = None,
    key: str = "survey_dsl",
    continue_from: DSLExecutionResult | None = None,
) -> None:
    """Execute a fresh DSL program or extend an already materialized result."""

    results_state_key = f"{key}_cone_results"
    selection_state_key = f"{key}_cone_selected"
    execution_state_key = f"{key}_dsl_execution"
    error_state_key = f"{key}_dsl_submission_errors"
    live_selection_state_key = f"{key}_live_portfolio_selected"

    st.subheader(title)
    if continue_from is None:
        st.write("Describe the survey in the Alertissimo DSL.")
    else:
        st.write(
            "Filter or enrich the portfolios above. Enter continuation clauses only; "
            "do not repeat `objects from ...`."
        )
        st.caption(
            "Filters select candidate objects using their recorded evidence. "
            "They do not remove low-scoring detections from a surviving object. "
            "Retrieval clauses can add measurements to the surviving objects. "
            "Use Display measurements in the object view to hide individual detections."
        )
    if context:
        st.caption(context)
    dsl_text, submitted = render_dsl_block_input(
        key=key,
        filter_only=continue_from is not None,
    )

    if submitted:
        st.session_state[error_state_key] = []

        def reject(message: str) -> None:
            st.session_state[error_state_key].append(message)

        try:
            graph = load_block_capability_graph()
            validation = validate_dsl(
                dsl_text, graph=graph, name=f"interactive DSL: {key}",
                continue_from=continue_from,
            )
            if validation.semantic is not None:
                for issue in validation.semantic.warnings:
                    st.warning(f"{issue.code}: {issue.message}")
            if validation.parse_error is not None:
                reject(f"DSL syntax error: {validation.parse_error}")
            elif not validation.is_valid:
                if validation.semantic is not None:
                    for issue in validation.semantic.errors:
                        reject(f"{issue.code}: {issue.message}")
                if not st.session_state[error_state_key]:
                    reject("This DSL request failed validation.")
            elif not validation.is_runnable:
                reject(f"This workflow cannot currently run: {validation.lowering_error}")
            else:
                with st.spinner("Executing DSL against broker services…"):
                    execution = execute_dsl(
                        dsl_text,
                        name=f"interactive DSL: {key}",
                        graph=graph,
                        continue_from=continue_from,
                    )
                # Invalidate old descendant views, but retain draft and nonce keys:
                # clearing a nonce could replay a cached component submission.
                # Failed validation/execution leaves the last successful view intact.
                for state_key in list(st.session_state):
                    if state_key.startswith(f"{key}_next_") and state_key.endswith((
                        "_dsl_execution", "_live_portfolio_selected", "_cone_results", "_cone_selected",
                        "_dsl_submission_errors", "_pair_member",
                    )):
                        st.session_state.pop(state_key)
                st.session_state[execution_state_key] = execution
                st.session_state.pop(results_state_key, None)
                st.session_state.pop(selection_state_key, None)
                st.session_state.pop(live_selection_state_key, None)
                st.session_state.pop(f"{key}_pair_member", None)
                st.session_state.pop(error_state_key, None)
        except DSLParseError as error:
            reject(f"DSL syntax error: {error}")
        except SurfaceLoweringError as error:
            reject(f"DSL cannot be compiled: {error}")
        except PlanningError as error:
            reject(f"This workflow cannot be planned: {error}")
        except IncrementalExecutionError as error:
            reject(f"This result cannot safely be continued: {error}")
        except MissingEndpointCredentialError as error:
            reject(f"DSL requires a broker credential: {error}")
        except WorkflowExecutionError as error:
            reject(f"A broker request failed: {error}")
        except Exception as error:
            reject(f"Live DSL execution failed: {type(error).__name__}: {error}")

    submission_errors = st.session_state.get(error_state_key, ())
    for message in submission_errors:
        st.error(message)

    execution = st.session_state.get(execution_state_key)
    if execution is not None:
        if submission_errors:
            st.warning(
                "The latest request was not applied. Showing the previous successful "
                f"result: {len(execution.portfolios)} semantic portfolio(s)."
            )
        else:
            st.success(
                f"Live DSL execution completed: {len(execution.portfolios)} semantic "
                "portfolio(s) returned."
            )
        st.caption(
            "Results are normalized through the provider mappings. Raw broker payloads "
            "are not displayed."
        )
        can_continue = _render_dsl_result(execution, key=key, selection_state_key=live_selection_state_key)
        render_run_citations(execution, key=key)
        if not can_continue:
            return
        st.divider()
        render_dsl_entry(
            candidates,
            title="Continue this investigation",
            context="Add a filter or fetch more material for these results.",
            key=f"{key}_next",
            continue_from=execution,
        )
        return

    matches = st.session_state.get(results_state_key)
    if matches is None:
        return
    st.caption(
        "Frozen cone preview: the compiled `inside (...)` selector is applied to "
        "local broker evidence. Provider execution and non-spatial predicates are "
        "not run on this page."
    )
    if not matches:
        st.warning("No frozen fixture candidates fall inside this DSL cone.")
        return
    selected_key = st.session_state.get(selection_state_key)
    if selected_key is None:
        render_cone_result_cards(matches, selection_state_key=selection_state_key)
    else:
        render_cone_object_page(
            matches,
            str(selected_key),
            selection_state_key=selection_state_key,
        )


def main() -> None:
    st.set_page_config(page_title="Alertissimo · Find a candidate", page_icon="🔭", layout="wide")
    st.title("Start a transient investigation")
    st.caption(
        "ID and cone-search views use frozen broker evidence. DSL runs execute live "
        "provider requests and return normalized semantic portfolios."
    )
    try:
        candidates, presets = load_demo_search_data()
    except (OSError, ValueError, json.JSONDecodeError) as error:
        st.error(f"Unable to load local search demo data: {error}")
        st.stop()
    mode = st.radio(
        "How would you like to begin?",
        ("Object ID", "Cone search", "DSL"),
        horizontal=True,
        label_visibility="collapsed",
    )
    st.divider()
    if mode == "Object ID":
        render_id_lookup(candidates, presets)
    elif mode == "Cone search":
        _, cone_presets = load_frozen_cone_candidates()
        render_cone_search(candidates, {**presets, "cone_search": cone_presets})
    else:
        render_dsl_entry(candidates)


if __name__ == "__main__":
    main()
