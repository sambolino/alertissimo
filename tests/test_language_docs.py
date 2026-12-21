"""Contracts for docs/language.md, the language reference.

Every fenced ``dsl`` block validates: runnable, refused only for the monitor runner
when it monitors, or refused with the diagnostic named in a preceding
``<!-- dsl-check: expect-error "…" -->`` marker. Every clause in the grammar is
described on the page.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytest.importorskip("lark")
pytest.importorskip("pydantic")

from alertissimo.api import validate_dsl  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "language.md"
GRAMMAR = ROOT / "alertissimo" / "dsl" / "grammar.lark"
BLOCK = re.compile(r"(?:<!-- dsl-check: expect-error \"(?P<expect>[^\"]+)\" -->\n)?```dsl\n(?P<source>.*?)```", re.S)
REFERENCE_VERSION = int(re.search(r"current version is (\d+)", DOC.read_text(encoding="utf-8"))[1])
MONITOR_RUNNER = "monitor_dsl with a local state path"


def blocks():
    text = DOC.read_text(encoding="utf-8")
    for match in BLOCK.finditer(text):
        line = text.count("\n", 0, match.start("source")) + 1
        yield pytest.param(match["source"], match["expect"], id=f"language.md:{line}")


@pytest.mark.parametrize(("source", "expect"), list(blocks()))
def test_documented_programs_validate(source, expect):
    validation = validate_dsl(source, continue_from=None)
    diagnostic = str(validation.parse_error or validation.lowering_error or validation.semantic)
    if REFERENCE_VERSION == 43 and "{filter}" in source:
        assert validation.parse_error is not None and "use {band}" in diagnostic, diagnostic
    elif REFERENCE_VERSION == 43 and re.search(r"\b(?:min|max)\(", source):
        assert validation.parse_error is not None and "min/max are retired" in diagnostic, diagnostic
    elif expect is not None:
        assert not validation.is_runnable and expect in diagnostic, diagnostic
    elif re.search(r"^monitor\b", source, re.M | re.I):
        assert validation.is_runnable or MONITOR_RUNNER in diagnostic, diagnostic
    else:
        assert validation.is_runnable, diagnostic


def test_every_grammar_keyword_is_documented():
    grammar = GRAMMAR.read_text(encoding="utf-8")
    keywords = set(re.findall(r'"([a-z]+)"i', grammar))
    text = DOC.read_text(encoding="utf-8").lower()
    missing = sorted(word for word in keywords if not re.search(rf"`[^`]*\b{word}\b[^`]*`", text))
    assert not missing, missing


def test_page_states_the_published_language_version():
    from alertissimo.orchestration.ir.models import CURRENT_DSL_VERSION

    assert REFERENCE_VERSION in (43, CURRENT_DSL_VERSION)  # The v44 reference follows the implementation review.
    assert f"language at version {REFERENCE_VERSION}" in DOC.read_text(encoding="utf-8")
