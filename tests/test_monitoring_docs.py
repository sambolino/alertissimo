"""Contracts for docs/monitoring.md.

Every fenced ``dsl`` block must validate. Monitors are runnable only through the
monitor runner, so for them the runner diagnostic is the expected result. The
measured delays in section 4 must match the committed probe evidence.
"""

from __future__ import annotations

import json
import re
import statistics
from pathlib import Path

import pytest

pytest.importorskip("lark")
pytest.importorskip("pydantic")

from alertissimo.api import validate_dsl  # noqa: E402
from alertissimo.data_layer.transforms.temporal import first_appearance_lags  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "monitoring.md"
BLOCK = re.compile(r"```dsl\n(?P<source>.*?)```", re.S)
MONITOR_RUNNER = "monitor_dsl with a local state path"

# Section 4.4 table rows and the probe routes they summarize.
NIGHTS = {
    "2026-12-15": {
        "lsst": {
            "ALeRCE, newest objects": ("alerce/lsst/query_objects",),
            "Lasair, newest objects": ("lasair/lsst/query",),
            "ANTARES, field search": ("antares/lsst/search", "antares/lsst/cone_search"),
            "Fink, newest \"most likely SN\" tags": ("fink/lsst/tags",),
            "Fink, field cone search": ("fink/lsst/conesearch",),
        },
        "ztf": {
            "ALeRCE, newest objects": ("alerce/ztf/query_objects",),
            "Lasair, newest objects": ("lasair/ztf/query",),
        },
    },
}


def dsl_blocks():
    text = DOC.read_text(encoding="utf-8")
    for match in BLOCK.finditer(text):
        line = text.count("\n", 0, match.start("source")) + 1
        yield pytest.param(match["source"], id=f"monitoring.md:{line}")


@pytest.mark.parametrize("source", list(dsl_blocks()))
def test_documented_programs_validate(source):
    validation = validate_dsl(source, continue_from=None)
    diagnostic = str(validation.parse_error or validation.lowering_error or validation.semantic)
    if "monitor" in source.lower().split():
        assert validation.is_runnable or MONITOR_RUNNER in diagnostic, diagnostic
    else:
        assert validation.is_runnable, diagnostic


def test_document_keeps_its_examples():
    assert len(list(dsl_blocks())) >= 6


def table_rows(section):
    rows = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[1].isdigit():
            rows[cells[0]] = cells[1:]
    return rows


@pytest.mark.parametrize("night", sorted(NIGHTS))
def test_measured_delays_match_the_committed_evidence(night):
    evidence = json.loads((ROOT / "docs" / "evidence" / f"data-availability-{night}.json").read_text())
    runs = evidence["data_availability"]
    text = DOC.read_text(encoding="utf-8")
    start = text.index(f"night of {_long_date(night)}")
    section = text[start:text.index("\n### ", start)]
    surveys = section.split("**ZTF**")
    for survey, part in (("lsst", surveys[0]), ("ztf", surveys[1])):
        assert runs[survey]["night"] == night
        rows = table_rows(part)
        assert set(rows) == set(NIGHTS[night][survey])
        for label, routes in NIGHTS[night][survey].items():
            # Routes sharing a row must agree to the table's precision.
            series = [[round(lag / 60, 1) for lag in first_appearance_lags(runs[survey]["routes"][route]["samples"])]
                      for route in routes]
            assert all(lags == series[0] for lags in series), label
            lags = series[0]
            expected = [str(len(lags)), f"{min(lags):.1f}", f"{statistics.median(lags):.1f}", f"{max(lags):.1f}"]
            assert rows[label] == expected, label


def _long_date(night):
    year, month, day = night.split("-")
    months = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
              "October", "November", "December"]
    return f"{int(day)} {months[int(month) - 1]} {year}"
