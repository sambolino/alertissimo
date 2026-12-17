"""The NLP handoff trains only on complete, executable offline-planned targets."""

import re

import pytest

from alertissimo.api import validate_dsl
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from examples.prepare_finetune_dataset import _FROZEN_EXAMPLES, _is_training_target, _rows
from test_dsl_showcase import CASES


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def test_dataset_covers_runnable_showcases_and_frozen_examples_without_excluded_clauses(graph):
    rows = _rows(graph, seed=42)
    targets = {row["messages"][1]["content"] for row in rows}
    assert {case.source.strip() for case in CASES if case.deferred_reason is None} <= targets
    assert {source for _, source in _FROZEN_EXAMPLES} <= targets
    assert {case.source.strip() for case in CASES if case.deferred_reason is not None}.isdisjoint(targets)
    excluded = re.compile(r"(?im)^\s*(?:ranked\s+by|where\s+(?:native|topic)|monitor\s+live)\b")
    assert all(not excluded.search(target) for target in targets)


@pytest.mark.parametrize("source", (
    'objects from ztf via lasair\nwhere native "objects.ncand > 2"',
    'objects from lsst via lasair\nwhere topic "lasair_1234"\nmonitor batch 1h',
    'objects from lsst via lasair\nwhere topic "lasair_1234"\nmonitor live',
    'objects from ztf via alerce\nranked by chance coincidence',
    'objects from ztf via alerce\nmonitor batch 5min',
))
def test_runnable_filter_excludes_broker_text_custom_ranking_and_short_polls(source, graph):
    assert validate_dsl(source, graph=graph, continue_from=None).is_valid
    assert not _is_training_target(source, graph)


def test_batch_examples_use_the_monitor_runner_admission(graph):
    for _, source in _FROZEN_EXAMPLES:
        if "\nmonitor batch " not in source:
            continue
        validation = validate_dsl(source, graph=graph, continue_from=None)
        assert validation.lowering_error.code == "monitor_batch_runner"
        assert _is_training_target(source, graph)


def test_prompt_names_the_current_language_version():
    import re

    from alertissimo.nlp.prompt import NLP_TO_DSL_SYSTEM_PROMPT
    from alertissimo.orchestration.ir.models import CURRENT_DSL_VERSION

    assert re.findall(r"DSL v(\d+)", NLP_TO_DSL_SYSTEM_PROMPT) == [str(CURRENT_DSL_VERSION)]
