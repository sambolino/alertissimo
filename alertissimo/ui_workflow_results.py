"""Streamlit views of executed named matches, LVK events and their retained maps."""

from collections import defaultdict
from datetime import datetime, timezone
from math import atan2, cos, degrees, hypot, radians, sin, tan

import altair as alt
import pandas as pd
import streamlit as st

from alertissimo.api import cite_run
from alertissimo.app_plot import lightcurve_chart, lightcurve_dataframe, load_lightcurve_document, render_object_portfolio
from alertissimo.data_layer.presentation.portfolio_lightcurve import composite_lightcurve_dataframe
from alertissimo.data_layer.runtime.serialization import portfolio_to_dict
from alertissimo.data_layer.transforms.skymap import credible_level, credible_region_boundaries
from alertissimo.orchestration.ir.operations import Cone, SkyMap, Subject
from alertissimo.orchestration.ir.predicates import SpatialRelation, TemporalRelation, predicate_children
from alertissimo.orchestration.ir.steps import MatchStep, RetrievePopulationStep
from alertissimo.orchestration.matching.match import _angular_separation_arcsec
from alertissimo.orchestration.matching.pairs import binding_epoch, binding_position, order_pairs, pair_binding_scopes
from alertissimo.orchestration.matching.skymap import selected_map
from alertissimo.orchestration.normalization.models import summary_object_identity
from alertissimo.orchestration.results import apply_result_view


def _nodes(predicate):
    yield predicate
    for child in predicate_children(predicate):
        yield from _nodes(child)


def render_step_notes(run):
    labels = {"population": "Population", "match": "Match", "prune": "Filter", "recency": "Latest"}
    step_notes = [(receipt, receipt.warnings) for receipt in run.steps if receipt.warnings]
    if not step_notes:
        return
    st.subheader("Execution notes")
    for receipt, notes in step_notes:
        step = run.workflow.steps[receipt.step_index]
        label = labels.get(step.op, step.op.replace("get_", "fetch ").replace("_", " ").capitalize())
        if getattr(step, "name", None):
            label += f" · {step.name}"
        st.markdown(f"**Step {receipt.step_index + 1} · {label}**")
        for note in notes:
            st.write("Evidence unavailable — " + note.partition(": ")[2] if note.startswith("evidence_unavailable: ") else note)


def render_run_citations(execution, *, key):
    with st.expander("Cite this run"):
        st.code(cite_run(execution), language=None, wrap_lines=True)
        st.download_button("Download BibTeX", cite_run(execution, format="bibtex"),
                           file_name="alertissimo-citations.bib", mime="application/x-bibtex",
                           key=f"{key}_citations_bibtex", on_click="ignore")
        st.download_button("Download JSON", cite_run(execution, format="json"),
                           file_name="alertissimo-citations.json", mime="application/json",
                           key=f"{key}_citations_json", on_click="ignore")


def _map_product(portfolio, relation):
    if portfolio is None:
        return None
    product = selected_map(portfolio, relation.region)
    if product is None or not isinstance(product.get("payload"), str):
        return None
    return product


def _relation_values(match, pair, reference_time):
    scopes = pair_binding_scopes(pair)
    values = {}
    for node in _nodes(match.where):
        if isinstance(node, SpatialRelation):
            position = binding_position(scopes[node.subject.set])
            if isinstance(node.region, Cone) and isinstance(node.region.center, Subject):
                centre = binding_position(scopes[node.region.center.set])
                values[f"Separation · {node.subject.set} / {node.region.center.set} (arcsec)"] = (
                    _angular_separation_arcsec(position, centre) if position is not None and centre is not None else None)
            elif isinstance(node.region, SkyMap):
                product = _map_product(scopes.get(node.region.of.set), node)
                level = credible_level(product.get("payload"), *position) if product and position else None
                values[f"Credible level · {node.subject.set} / {node.region.of.set} (%)"] = (
                    level * 100 if level is not None else None)
        elif isinstance(node, TemporalRelation):
            epoch = binding_epoch(scopes[node.subject.set])
            for bound in (node.start, node.end):
                if bound is None:
                    continue
                anchor = bound.anchor
                if anchor.kind == "of":
                    name, target = anchor.of.set, binding_epoch(scopes[anchor.of.set])
                else:
                    instant = anchor.at if anchor.kind == "at" else reference_time
                    name = anchor.at.isoformat() if anchor.at else anchor.kind
                    target = ((instant - datetime(1858, 11, 17, tzinfo=timezone.utc)).total_seconds() / 86400
                              if instant is not None else None)
                values[f"Time difference · {node.subject.set} − {name} (days)"] = (
                    epoch - target if epoch is not None and target is not None else None)
    return values


def render_composite_curve(portfolio, *, key):
    frame = composite_lightcurve_dataframe(portfolio)
    if frame.empty:
        return
    from alertissimo.data_layer.transforms.temporal import _offline_time, _require_leap_coverage

    frame["utc_mjd"] = frame["mjd"]
    rubin = frame["origin"] == "lsst"
    if rubin.any():
        with _offline_time() as (Time, expiry):
            epochs = Time(frame.loc[rubin, "mjd"].to_numpy(), format="mjd", scale="tai").utc.mjd
            _require_leap_coverage(float(max(epochs)), expiry)
            frame.loc[rubin, "utc_mjd"] = epochs
    frame["date"] = pd.to_datetime(frame["utc_mjd"], unit="D", origin="1858-11-17", utc=True)
    plot, _ = lightcurve_dataframe({"lightCurve": frame.to_dict("records")})
    st.subheader("Composite light curve")
    st.caption("Downward triangles mark upper limits. Filled from lists the brokers that supplied missing values.")
    for quantity, values in plot.groupby("quantity", sort=False):
        st.altair_chart(lightcurve_chart(values), use_container_width=True, key=f"{key}_{quantity}")
    st.dataframe(plot[["date", "origin", "band", "quantity", "value", "broker", "filled_from", "is_upper_limit"]].rename(
        columns={"date": "UTC", "origin": "Survey", "broker": "Primary broker", "filled_from": "Filled from",
                 "is_upper_limit": "Upper limit"}), hide_index=True)


def render_named_pairs(execution, *, key):
    """Render the ordered working set. Return whether a member page is open."""
    pairs = order_pairs(execution.pairs, execution.view)
    st.subheader("Matched pairs")
    if not pairs:
        st.info("No pairs satisfied the match.")
        return False
    match_index, match = next((index, step) for index, step in reversed(list(enumerate(execution.workflow.steps)))
                              if isinstance(step, MatchStep) and step.pairwise)
    reference = execution.run.steps[match_index].time_reference
    rows, options = [], {}
    for index, pair in enumerate(pairs, 1):
        row = {}
        for side, member in zip(("Left", "Right"), pair.members):
            survey, identifier = summary_object_identity(member.portfolio)
            row.update({f"{side} set": member.name, f"{side} survey": survey, f"{side} ID": identifier})
            options[f"{index} · {member.name} · {survey}/{identifier}"] = (member.portfolio, False)
        row.update(_relation_values(match, pair, reference))
        rows.append(row)
        if pair.material.records_of_type("lightcurve@composite:alertissimo"):
            options[f"{index} · Composite light curve"] = (pair.material, True)

    st.dataframe(pd.DataFrame(rows), hide_index=True)
    selection = st.selectbox("Open a pair member or its composite", list(options), index=None, key=f"{key}_pair_member")
    if selection is None:
        return False
    portfolio, composite = options[selection]
    if composite:
        render_composite_curve(portfolio, key=f"{key}_pair_curve")
    else:
        display = load_lightcurve_document(portfolio_to_dict(portfolio))
        display["evidenceLabel"] = "live broker execution"
        render_object_portfolio(display, widget_key=f"{key}_pair_portfolio")
    return True


def is_event_workflow(execution):
    return any(isinstance(step, RetrievePopulationStep) and (step.entity == "event"
               or (step.target is not None and step.target.kind == "event"))
               for step in getattr(getattr(execution, "workflow", None), "steps", ()))


def _event_inputs(execution):
    """Keep event anchors visible even when all proposed pairs were declined."""
    anchors = {}
    uses = defaultdict(list)
    steps = execution.workflow.steps
    for index, step in enumerate(steps):
        if not isinstance(step, MatchStep) or not step.pairwise:
            continue
        event_inputs = {}
        for binding, input_index in zip(step.bindings, execution.workflow.match_input_indices(index)):
            events = {identity: portfolio for portfolio in execution.result.steps[input_index].portfolios
                      if (identity := summary_object_identity(portfolio)) is not None and identity[0] == "lvk"}
            anchors.update(events)
            event_inputs[binding.set] = events
        for node in _nodes(step.where):
            if isinstance(node, SpatialRelation) and isinstance(node.region, SkyMap):
                for identity in event_inputs[node.region.of.set]:
                    uses[identity].append((index, node))
    portfolios = (apply_result_view(execution.portfolios, execution.view)
                  if execution.pairs is None else execution.portfolios)
    for portfolio in portfolios:
        identity = summary_object_identity(portfolio)
        if identity is not None and identity[0] == "lvk":
            anchors[identity] = portfolio
    return anchors, uses


def _map_points(pairs, step, relation, identity, encoded):
    subject = relation.subject.set
    member_name = next(binding.set for binding in step.bindings if subject in (binding.set, binding.alias))
    markers = {}
    for pair in pairs:
        scopes = pair_binding_scopes(pair)
        anchor, candidate = scopes.get(relation.region.of.set), scopes.get(relation.subject.set)
        if anchor is None or candidate is None or summary_object_identity(anchor) != identity:
            continue
        position = binding_position(candidate)
        if position is None:
            continue
        member = next(member for member in pair.members if member.name == member_name)
        identifier = "/".join(summary_object_identity(member.portfolio))
        ra, dec = position
        level = credible_level(encoded, ra, dec)
        markers[(identifier, ra, dec)] = {"member": identifier, "ra": ra, "dec": dec,
                                          "level": level * 100 if level is not None else None}
    return list(markers.values())


def _centre(markers):
    vectors = [(cos(radians(point["dec"])) * cos(radians(point["ra"])),
                cos(radians(point["dec"])) * sin(radians(point["ra"])), sin(radians(point["dec"])))
               for point in markers]
    x, y, z = map(sum, zip(*vectors))
    return degrees(atan2(y, x)), degrees(atan2(z, hypot(x, y)))


def render_sky_map(encoded, level, members, *, key):
    boundaries = credible_region_boundaries(encoded, level)
    if not boundaries:
        st.info(f"No complete HEALPix cells lie inside the {level:.0%} contour.")
    polygons = alt.Data(values=[{"type": "Feature", "properties": {},
                                 "geometry": {"type": "Polygon", "coordinates": [ring]}}
                                for ring in boundaries])
    grid = alt.Chart(alt.graticule(step=[30, 15])).mark_geoshape(stroke="#cbd5e1", strokeWidth=.5)
    region = alt.Chart(polygons).mark_geoshape(fill="#5377b7", stroke=None, opacity=.85)
    points = alt.Chart(alt.Data(values=[
        {**point, "longitude": (point["ra"] + 180) % 360 - 180} for point in members
    ])).mark_point(filled=True, color="#e8792d", stroke="white", strokeWidth=1, size=95).encode(
        longitude="longitude:Q", latitude="dec:Q",
        tooltip=[alt.Tooltip("member:N", title="Member"),
                 alt.Tooltip("ra:Q", title="RA (deg)", format=".5f"),
                 alt.Tooltip("dec:Q", title="Dec (deg)", format=".5f"),
                 alt.Tooltip("level:Q", title="Credible level (%)", format=".3f")],
    )
    sky = alt.layer(grid, region, points).properties(height=320)
    if not members:
        st.altair_chart(sky.project(type="equalEarth"), use_container_width=True, key=f"{key}_sky")
        return
    overview, zoom = st.tabs(["All sky", "Around members"])
    with overview:
        st.altair_chart(sky.project(type="equalEarth"), use_container_width=True, key=f"{key}_sky")
    with zoom:
        centre = _centre(members)
        max_distance = max(_angular_separation_arcsec(centre, (point["ra"], point["dec"]))
                           for point in members) / 3600
        if max_distance >= 80:
            projection = sky.project(type="equalEarth", rotate=[-centre[0], 0, 0])
        else:
            angle = min(80, max(6, max_distance * 1.4))
            projection = sky.project(type="gnomonic", rotate=[-centre[0], -centre[1], 0],
                                     clipAngle=angle, scale=148 / tan(radians(angle)))
        st.altair_chart(projection, use_container_width=True, key=f"{key}_zoom")
    st.dataframe(pd.DataFrame(members).rename(columns={"member": "Member", "ra": "RA (deg)",
                 "dec": "Dec (deg)", "level": "Credible level (%)"}), hide_index=True)


def _event_card(identifier, portfolio, catalogue):
    from astropy.time import Time

    records = portfolio.records_of_type("measurement@lvk:gcn") if portfolio else ()
    fields = records[0].fields if records else {}
    mjd = fields.get("time.mjd", catalogue.get("mjd"))
    far = fields.get("gravitational_wave.far", catalogue.get("far"))
    significant = fields.get("gravitational_wave.significant")
    st.markdown(f"### {identifier}")
    if mjd is not None:
        st.write(f"{Time(mjd, format='mjd', scale='utc').isot} UTC · MJD {mjd:.9f}")
    st.write("Retracted" if catalogue.get("retracted") else
             "Active" if "retracted" in catalogue else "Retraction state unavailable")
    metrics = st.columns(2)
    metrics[0].metric("False alarm rate", f"One per {1 / far / 31557600:,.4g} years"
                      if far is not None and far > 0 else "0 Hz reported" if far == 0 else "—")
    metrics[1].metric("Significance", {True: "Significant", False: "Subthreshold"}.get(significant, "—"))

    classification = portfolio.records_of_type("classification@lvk:gcn") if portfolio else ()
    if classification:
        classes = {"bns": "BNS", "nsbh": "NSBH", "bbh": "BBH", "terrestrial": "Terrestrial"}
        properties = {"hasns": "HasNS", "hasremnant": "HasRemnant", "hasmassgap": "HasMassGap", "hasssm": "HasSSM"}
        for title, names in (("Source classes", classes), ("Source properties", properties)):
            class_fields = classification[0].fields
            values = [f"{label} {class_fields[path]:.2%}" for name, label in names.items()
                      if isinstance(class_fields.get(path := f"assessment.{name}.probability"), (int, float))]
            if values:
                st.write(f"{title} · " + " · ".join(values))

    if notices := catalogue.get("notices"):
        with st.expander("Notice versions"):
            st.dataframe(pd.DataFrame(notices, columns=["Type", "Notice", "VOEvent"]), hide_index=True)
    elif fields.get("gravitational_wave.notice_type"):
        st.write(f"Notice type · {fields['gravitational_wave.notice_type']}")


def render_events(execution, *, key):
    anchors, uses = _event_inputs(execution)
    metadata = {
        detail["id"]: detail
        for step in execution.staged.execution.steps
        for item in step.executions
        if item.execution_provenance.broker == "gcn"
        for detail in item.execution_provenance.params.get("event_catalogue", ())
    }
    for identifier, detail in metadata.items():
        if detail["retracted"]:
            anchors.setdefault(("lvk", identifier), None)
    st.subheader("Events")
    if not anchors:
        st.info("No events matched the search.")
        return
    pairs = order_pairs(execution.pairs, execution.view) if execution.pairs is not None else ()
    for event_index, (identity, portfolio) in enumerate(anchors.items()):
        identifier = identity[1]
        catalogue = metadata.get(identifier, {})
        with st.container(border=True):
            _event_card(identifier, portfolio, catalogue)
            products = [record for record in portfolio.records_of_type("data_product@lvk:gcn")
                        if record.get("type") == "skymap"] if portfolio else []
            match_uses = []
            for step_index, relation in uses[identity]:
                region = relation.region
                product = _map_product(portfolio, relation)
                if product is not None:
                    selection = (f"as of {region.as_of.isoformat()}" if region.as_of is not None else
                                 "pinned" if region.version is not None else "latest")
                    match_uses.append((f"Step {step_index + 1} · {selection}", product, region.level, relation, step_index))
            names = dict.fromkeys((*catalogue.get("map_files", ()),
                                   *(product.get("archive_id") for product in products)))
            if names:
                with st.expander("Map versions"):
                    st.dataframe(pd.DataFrame([
                        {"Map": name or "Unversioned notice map",
                         "Used by": ", ".join(label for label, product, _, _, _ in match_uses
                                             if product.get("archive_id") == name)}
                        for name in names
                    ]), hide_index=True)
            if not uses[identity]:
                match_uses = [("Latest · preview", product, .9, None, None)
                              for product in products if product.get("current") is True]
            elif not match_uses:
                st.info("The match's requested sky map was unavailable.")
            for use_index, (label, product, level, relation, step_index) in enumerate(match_uses):
                st.write(f"{label} · {product.get('archive_id') or 'Unversioned notice map'} · {level:.0%} credible region")
                encoded = product.get("payload")
                if isinstance(encoded, str):
                    points = _map_points(pairs, execution.workflow.steps[step_index], relation, identity, encoded) if relation else []
                    render_sky_map(encoded, level, points, key=f"{key}_{event_index}_{use_index}")
