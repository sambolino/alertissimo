"""Offline Streamlit coverage of the v47–v50 workflow editor and result views."""

from functools import partial

import pytest
from streamlit.testing.v1 import AppTest

from alertissimo import app_search
from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.dsl_block_canvas import INSERTION_TEMPLATES, _keyword_list
from alertissimo.orchestration.derivation.derive import derive_portfolio
from alertissimo.orchestration.ir.steps import DeriveLightcurveStep

from test_dsl_named_pairs import BLOCKS, MEASUREMENT_MATCH, CapturedPair
from test_dsl_photometry import point, portfolio
from test_gcn_lvk_events import c14_capture


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


@pytest.mark.parametrize("template", INSERTION_TEMPLATES, ids=lambda item: item["label"])
def test_editor_template_validates(template, graph):
    source = "\n".join(part for part in (
        template.get("before"), template["text"].format(**template["example"]), template.get("after"),
    ) if part)
    result = validate_dsl(source, graph=graph, continue_from=None)
    assert result.is_runnable, result.parse_error or result.lowering_error or result.semantic


def test_editor_reuses_template_keywords_and_has_separate_event_choices():
    keywords = set(_keyword_list())
    assert {"fetch", "derive", "as", "first", "last", "event", "events", "confirm", "skymap"} <= keywords
    assert keywords.isdisjoint({"with", "ranked", "on"})
    event_templates = [item for item in INSERTION_TEMPLATES if item["group"] == "Events"]
    assert event_templates and all("lvk via gcn" in item["text"] for item in event_templates)


def _app(monkeypatch, executor):
    import streamlit as st

    def canvas(*, key, filter_only=False):
        if filter_only or key != "u1":
            return "", False
        return st.session_state.get("program", ""), st.session_state.pop("submit", False)

    monkeypatch.setattr(app_search, "render_dsl_block_input", canvas)
    monkeypatch.setattr(app_search, "execute_dsl", partial(execute_dsl, executor=executor))
    return AppTest.from_string(
        "from alertissimo.app_search import render_dsl_entry\nrender_dsl_entry([], key='u1')",
        default_timeout=45,
    )


def _submit(app, program):
    app.session_state["program"] = program
    app.session_state["submit"] = True
    app.run()
    assert not app.exception
    assert not app.error, [item.value for item in app.error]
    return app


def _table(app, column):
    return next(item.value for item in app.dataframe if column in item.value.columns)


def test_c14_event_card_and_credible_region(monkeypatch):
    capture, executor = c14_capture(monkeypatch, "S230529ay")
    app = _submit(_app(monkeypatch, executor), capture["programs"]["pin"]["dsl"])
    assert any("S230529ay" in item.value for item in app.markdown)
    assert any("MJD 60093.760425" in item.value and "UTC" in item.value for item in app.markdown)
    assert {"False alarm rate", "Significance"} <= {metric.label for metric in app.metric}
    assert any("One per" in metric.value for metric in app.metric if metric.label == "False alarm rate")
    assert any("Source classes" in item.value for item in app.markdown)
    assert any("Source properties" in item.value for item in app.markdown)
    panel, = [item for item in app.expander if item.label == "Cite this run"]
    text, = panel.get("code")
    assert "LIGO-Virgo-KAGRA Collaboration" in text.value
    assert "ashton2019bilby" in text.value
    assert {item.proto.label for item in panel.get("download_button")} == {"Download BibTeX", "Download JSON"}
    assert "preliminary" in set(_table(app, "Notice")["Type"])
    used = _table(app, "Used by")
    assert used.loc[used.Map == "Bilby.multiorder.fits,0", "Used by"].str.contains("pinned").any()
    level, = _table(app, "Member")["Credible level (%)"]
    assert level == pytest.approx(capture["objects"]["ZTF18aaeuutz"]["levels"]["Bilby.multiorder.fits,0"] * 100)
    assert [tab.label for tab in app.tabs] == ["All sky", "Around members"]
    charts = app.get("arrow_vega_lite_chart")
    assert len(charts) == 2
    assert all("Polygon" in chart.proto.spec or chart.proto.datasets for chart in charts)

    _submit(app, "event S230529ay from lvk via gcn")
    assert len(app.get("arrow_vega_lite_chart")) == 1
    assert any("Latest · preview" in item.value and "90% credible region" in item.value for item in app.markdown)


def test_c14_pair_table_switches_from_pinned_to_latest(monkeypatch):
    capture, executor = c14_capture(monkeypatch, "S250206dm")
    app = _submit(_app(monkeypatch, executor), capture["programs"]["pin"]["dsl"])
    pairs = _table(app, "Right ID")
    assert list(pairs["Left ID"]) == ["S250206dm"]
    assert list(pairs["Right ID"]) == ["ZTF17aaauuaw"]
    assert list(pairs["Right survey"]) == ["ztf"]
    assert any(col.startswith("Time difference") for col in pairs.columns)
    assert any("41 upper limits skipped" in item.value for item in app.markdown)

    _submit(app, capture["programs"]["latest"]["dsl"])
    assert any("No pairs satisfied the match" in item.value for item in app.info)
    assert any(item.label == "Cite this run" for item in app.expander)
    assert all("Right ID" not in item.value.columns for item in app.dataframe)
    assert any("Bilby.offline1.multiorder.fits,0" in item.value and "latest" in item.value for item in app.markdown)
    assert any("41 upper limits skipped" in item.value for item in app.markdown)


def test_named_pair_links_to_the_existing_member_portfolio(monkeypatch):
    app = _submit(_app(monkeypatch, CapturedPair()), BLOCKS + MEASUREMENT_MATCH)
    pairs = _table(app, "Right survey")
    assert list(pairs["Right survey"]) == ["lsst"]
    assert pairs.filter(like="Separation").iloc[0, 0] < 1
    selector = app.selectbox(key="u1_pair_member")
    selector.set_value(selector.options[0]).run()
    assert not app.exception
    assert any("object portfolio" in item.value for item in app.subheader)


def test_composite_view_shows_point_fill_sources_and_limits():
    winner = {key: value for key, value in point(60000.).items() if not key.endswith(".mag.error")}
    limit = {"time.mjd": 60001., "photometry.g.upper_limit": True, "photometry.g.limit.mag": 22.}
    source = portfolio(
        ("lightcurve@ztf:fink", {"points": (winner, limit)}),
        ("lightcurve@ztf:alerce", {"points": (point(60000., mag=19.),)}),
        ("lightcurve@ztf:lasair", {"points": ({**winner, "photometry.g.limit.mag": 22.},)}),
    )
    derived = derive_portfolio(DeriveLightcurveStep(method="composite"), source, step_index=2,
                               broker_order=("fink", "alerce", "lasair"))
    app = AppTest.from_string(
        "import streamlit as st\n"
        "from alertissimo.ui_workflow_results import render_composite_curve\n"
        "render_composite_curve(st.session_state['portfolio'], key='test')"
    )
    app.session_state["portfolio"] = derived
    app.run()
    assert not app.exception
    table = _table(app, "Filled from")
    assert set(table.loc[table["Filled from"] != "", "Filled from"]) == {"alerce, lasair"}
    assert table["Upper limit"].any()
    charts = app.get("arrow_vega_lite_chart")
    assert len(charts) == 2
    for chart in charts:
        assert "triangle-down" in chart.proto.spec
        assert "filled_from" in chart.proto.spec


def test_block_editor_runs_an_arithmetic_condition_offline(monkeypatch):
    _, executor = c14_capture(monkeypatch, "S230529ay")
    app = _submit(_app(monkeypatch, executor), "object ZTF18aaeuutz from ztf via alerce\n"
                  "filter summary.time.last_mjd - 2d > summary.time.first_mjd")
    assert any("ZTF18aaeuutz" in item.value for item in app.markdown)
