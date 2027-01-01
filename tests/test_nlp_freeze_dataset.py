"""The NLP handoff trains only on complete, executable offline-planned targets."""

import json
import re

import pytest

from alertissimo.api import validate_dsl
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from examples.prepare_finetune_dataset import (
    COORDINATES,
    DEFAULT_OUTPUT,
    _FROZEN_EXAMPLES,
    _POST_V42_EXAMPLES,
    _SHOWCASE_EXAMPLES,
    _is_training_target,
    _rows,
    _skymap_examples,
    _variants,
)
from test_dsl_showcase import CASES


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


@pytest.fixture(scope="module")
def generated_rows(graph):
    return _rows(graph, seed=42)


def test_every_template_is_emitted_and_every_target_stays_in_scope(generated_rows):
    targets = {row["messages"][1]["content"] for row in generated_rows}
    curated = (*_SHOWCASE_EXAMPLES, *_FROZEN_EXAMPLES, *_POST_V42_EXAMPLES, *_skymap_examples())
    assert {source for _, source in curated} <= targets
    assert {
        variant.build_dsl(identifier, coordinate)
        for variant in _variants()
        for identifier in variant.ids
        for coordinate in (COORDINATES if variant.needs_coordinates else COORDINATES[:1])
    } <= targets
    excluded = re.compile(r"(?im)^\s*(?:with\b|ranked\s+by|(?:where|filter)\s+(?:native|topic)|monitor\s+live)\b")
    assert all(not excluded.search(target) for target in targets)


def test_training_retains_the_runnable_showcase_intents(generated_rows):
    targets = {row["messages"][1]["content"] for row in generated_rows}
    full_forms = {
        "05-summary-filter": (
            "objects ZTF18abbuksn from ztf via alerce\n"
            "fetch summary via alerce\nfilter summary.detection_count >= 1"
        ),
        "07-scoped-component-existence": (
            "objects ZTF18abbuksn from ztf via alerce\nfetch lightcurve via alerce\n"
            "filter lightcurve@ztf:alerce.forced_photometry_points exists"
        ),
        "21-cross-survey-counterpart": (
            "object ZTF18acurdih from ztf via alerce as optical\n"
            "objects from lsst via alerce as rubin\n"
            "match optical, rubin where optical inside 1arcsec of rubin"
        ),
    }
    assert {
        full_forms.get(case.name, case.source.strip()) for case in CASES if case.deferred_reason is None
    } <= targets
    assert {case.source.strip() for case in CASES if case.deferred_reason is not None}.isdisjoint(targets)


def test_checked_in_training_data_matches_the_validated_generator(generated_rows):
    with DEFAULT_OUTPUT.open(encoding="utf-8") as source:
        assert [json.loads(line) for line in source] == generated_rows


@pytest.mark.parametrize("source", (
    'objects from ztf via lasair\nwhere native "objects.ncand > 2"',
    'object ZTF18abbuksn from ztf via lasair\nfilter native via lasair "objects.ncand > 2"',
    'object ZTF18abbuksn from ztf via lasair\nfetch classification where native via lasair "objects.ncand > 2"',
    'objects from lsst via lasair\nwhere topic "lasair_1234"\nmonitor batch 1h',
    'objects from lsst via lasair\nwhere topic "lasair_1234"\nmonitor live',
    'object ZTF18abbuksn from ztf via lasair as optical\n'
    'objects from lsst via lasair as rubin\nwhere native "objects.nDiaSources > 2"\n'
    'match optical, rubin where optical inside 1arcsec of rubin',
    'objects from ztf via alerce\nranked by chance coincidence',
    'objects from ztf via alerce\nmonitor batch 5min',
))
def test_runnable_filter_excludes_broker_text_custom_ranking_and_short_polls(source, graph):
    assert validate_dsl(source, graph=graph, continue_from=None).is_valid
    assert not _is_training_target(source, graph)


def test_batch_examples_use_the_monitor_runner_admission(graph):
    for _, source in (*_FROZEN_EXAMPLES, *_POST_V42_EXAMPLES):
        if "\nmonitor batch " not in source:
            continue
        validation = validate_dsl(source, graph=graph, continue_from=None)
        assert validation.lowering_error.code == "monitor_batch_runner"
        assert _is_training_target(source, graph)


def test_prompts_name_the_current_language_version_and_agree():
    from alertissimo.nlp.prompt import NLP_TO_DSL_SYSTEM_PROMPT
    from alertissimo.orchestration.ir.models import CURRENT_DSL_VERSION

    assert re.findall(r"DSL v(\d+)", NLP_TO_DSL_SYSTEM_PROMPT) == [str(CURRENT_DSL_VERSION)]
    modelfile = DEFAULT_OUTPUT.parent.parent / "Modelfile.qlora"
    _, marker, system = modelfile.read_text(encoding="utf-8").partition('SYSTEM """')
    assert marker and system == NLP_TO_DSL_SYSTEM_PROMPT + '"""\n'
