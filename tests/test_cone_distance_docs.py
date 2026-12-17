"""Contracts for docs/cone_distance.md.

The programs must validate, and every distance and position offset quoted in the
examples must follow from the committed evidence with Alertissimo's own formula.
"""

from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

import pytest

pytest.importorskip("lark")
pytest.importorskip("pydantic")
pytest.importorskip("astropy")

from alertissimo.api import validate_dsl  # noqa: E402
from alertissimo.data_layer.transforms.astropy import angular_separation_arcsec  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "cone_distance.md"
EVIDENCE = ROOT / "docs" / "evidence" / "cone-distance-2026-12-17.json"
BLOCK = re.compile(r"```dsl\n(?P<source>.*?)```", re.S)


def dsl_blocks():
    text = DOC.read_text(encoding="utf-8")
    return [match["source"] for match in BLOCK.finditer(text)]


@pytest.mark.parametrize("source", dsl_blocks())
def test_documented_programs_validate(source):
    validation = validate_dsl(source, continue_from=None)
    assert validation.is_runnable, validation.parse_error or validation.lowering_error or validation.semantic


def cones():
    return json.loads(EVIDENCE.read_text(encoding="utf-8"))["cones"]


def test_evidence_distances_follow_from_the_positions():
    for cone in cones():
        centre = (cone["centre"]["ra"], cone["centre"]["dec"])
        for rows in cone["brokers"].values():
            for row in rows:
                assert angular_separation_arcsec(centre, (row["ra"], row["dec"])) == pytest.approx(
                    row["separation_arcsec"], abs=1e-9)
                assert row["separation_arcsec"] <= cone["radius_arcsec"]


def test_example_tables_match_the_evidence():
    text = DOC.read_text(encoding="utf-8")
    for cone in cones():
        for broker, rows in cone["brokers"].items():
            column = {"alerce": "ALeRCE", "antares": "ANTARES", "fink": "Fink", "lasair": "Lasair"}[broker]
            for row in rows:
                line = next(line for line in text.splitlines() if line.startswith(f"| {row['object']}"))
                header = next(line for line in reversed(text[:text.index(line)].splitlines()) if line.startswith("| Object"))
                cells = [cell.strip() for cell in line.strip("|").split("|")]
                names = [cell.strip() for cell in header.strip("|").split("|")]
                assert cells[names.index(column)] == f"{row['separation_arcsec']:.3f}", (row["object"], broker)


def test_quoted_position_offsets_match_the_evidence():
    text = DOC.read_text(encoding="utf-8")
    offsets = {}
    for cone in cones():
        positions = {}
        for broker, rows in cone["brokers"].items():
            for row in rows:
                positions.setdefault(row["object"], {})[broker] = (row["ra"], row["dec"])
        for obj, by_broker in positions.items():
            for (left, a), (right, b) in itertools.combinations(sorted(by_broker.items()), 2):
                offsets[(obj, left, right)] = angular_separation_arcsec(a, b)
    quoted = {
        ("ZTF23aaklqou", "alerce", "antares"): "0.011″",
        ("ZTF23aaklqou", "alerce", "fink"): "0.155″",
        ("ZTF18aaksqum", "alerce", "antares"): "0.27″",
        ("ZTF18acvgvir", "alerce", "antares"): "0.13″",
        ("ZTF20aaywnna", "alerce", "antares"): "0.84″",
        ("ZTF20aaywnna", "alerce", "lasair"): "0.14″",
        ("ZTF20aaywnna", "antares", "lasair"): "0.97″",
    }
    for key, phrase in quoted.items():
        digits = len(phrase.rstrip("″").split(".")[1])
        assert f"{offsets[key]:.{digits}f}″" == phrase, key
        assert phrase in text, phrase
