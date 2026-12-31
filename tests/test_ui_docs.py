"""Run the programs shown in the Streamlit guide through public admission."""

from pathlib import Path
import re

import pytest

from alertissimo.api import validate_dsl


DOC = Path(__file__).resolve().parents[1] / "docs" / "ui" / "README.md"
PROGRAMS = re.findall(r"^```dsl\n(.*?)^```$", DOC.read_text(encoding="utf-8"), re.M | re.S)


def test_guide_contains_complete_programs():
    assert len(PROGRAMS) >= 5


@pytest.mark.parametrize("program", PROGRAMS, ids=lambda source: source.splitlines()[0])
def test_guide_program_is_runnable(program):
    result = validate_dsl(program, continue_from=None)
    assert result.is_runnable, result.parse_error or result.lowering_error or result.semantic
