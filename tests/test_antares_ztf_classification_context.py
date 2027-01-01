"""Catalogue classification evidence stays on matched ANTARES/ZTF records."""

from copy import deepcopy
from itertools import count
import json
from pathlib import Path

import pytest
import yaml

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.data_layer.runtime.record_builder import build_portfolios_from_execution
from alertissimo.orchestration.ir import RetrieveClassificationStep, Source
from alertissimo.orchestration.normalization import summary_object_identity
from alertissimo.orchestration.validation import validate_step_capabilities


FIXTURES = Path(__file__).parent / "fixtures/antares/ztf"
OID = "ZTF20aafqubg"
GAIA = "crossmatch@gaia_dr3:antares"
VARIABILITY = "crossmatch@gaia_dr3_variability:antares"
PROBABILITIES = {
    f"classification.assessment.dsc_{label}.probability": f"classprob_dsc_combmod_{label}"
    for label in ("galaxy", "quasar", "star")
}


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def rich_locus():
    # Independently captured core and lazy relationships, assembled only in memory.
    payload = fixture("get_by_ztf_object_id")
    payload["alerts"] = fixture("alerts")
    payload["catalog_objects"] = fixture("catalog_objects")
    return payload


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


class Executor:
    def __init__(self, *, rich=True):
        self.calls, self.ids = [], count()
        self.rich = rich

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        assert (broker, origin, endpoint) == ("antares", "ztf", "get_by_ztf_object_id")
        assert dict(params or {}) == {"ztf_object_id": OID}
        self.calls.append((endpoint, dict(params or {})))
        return ExecutionResult(payload=deepcopy(rich_locus() if self.rich else fixture("get_by_ztf_object_id")),
            execution_provenance=InternalExecutionProvenance(
                internal_execution_id=InternalExecutionId(f"antares-context:{next(self.ids)}"),
                broker=broker, origin=origin, endpoint=endpoint, params=dict(params or {}),
            ))


def test_frozen_catalogue_fields_keep_values_identity_and_source_rows():
    execution = Executor().execute("antares", "ztf", "get_by_ztf_object_id", {"ztf_object_id": OID})
    portfolio, = build_portfolios_from_execution(execution, validate_semantic_model=True)
    gaia, = (r for r in portfolio.records if r.semantic_type == GAIA)
    variability, = (r for r in portfolio.records if r.semantic_type == VARIABILITY)
    catalogues = fixture("catalog_objects")
    gaia_row, = catalogues["gaia_dr3_gaia_source"]
    variability_row, = catalogues["gaia_dr3_variability"]
    assert gaia.get("identity.object_id") == gaia_row["source_id"]
    assert variability.get("identity.object_id") == variability_row["source"]
    for field, raw in PROBABILITIES.items():
        assert gaia.get(field) == gaia_row[raw]
    for name, code in (("star", 1200), ("galaxy", 1300), ("quasar", 2332)):
        assert gaia.get(f"classification.assessment.dsc_{name}.taxon") == (code,)
    assert not any(path.startswith("classification.best.") for path in gaia.fields)
    assert variability.get("classification.assessment.catalogue.class") == variability_row["class"] == "RS"
    assert variability.get("classification.assessment.catalogue.method") == variability_row["classifier"] == "nTransits:5+"
    assert gaia.internal_source.payload_key == "locus_catalog_gaia"
    assert variability.internal_source.payload_key == "locus_catalog_gaia_variability"
    assert gaia.internal_source.payload_index == variability.internal_source.payload_index == 0
    assert gaia.internal_source != variability.internal_source
    assert {r.semantic_type for r in portfolio.records if r.semantic_type.startswith("classification@")} == {
        "classification@isolation_forest:antares", "classification@sextractor:antares",
    }
    assert not any("classification" in field for r in portfolio.records
                   if r.semantic_type == "summary@ztf:antares" for field in r.fields)
    assert sum(r.semantic_type == "measurement@ztf:antares" for r in portfolio.records) == 316


def test_ztf_uses_existing_lsst_semantic_paths_and_removes_only_mapped_debt():
    ztf = yaml.safe_load((PROVIDERS_ROOT / "antares/ztf/mappings.yaml").read_text())["mappings"]
    lsst = yaml.safe_load((PROVIDERS_ROOT / "antares/lsst/mappings.yaml").read_text())["mappings"]
    paths = [GAIA + "." + path for path in PROBABILITIES]
    paths += [VARIABILITY + ".classification.assessment.catalogue." + leaf for leaf in ("class", "method")]
    for path in paths:
        assert ztf[path] == lsst[path]
    debt = yaml.safe_load((PROVIDERS_ROOT / "antares/ztf/unmapped_fields.yaml").read_text())["unmapped"]
    remaining = {name for item in debt for name in item}
    assert not {raw for path in paths for raw in ztf[path]} & remaining
    assert "locus#catalogs.0" in remaining
    assert "locus#tags.0" in remaining


def test_public_crossmatch_retrieval_and_continuation_use_catalogue_predicate(graph):
    executor = Executor()
    first = execute_dsl(f"object {OID} from ztf via antares\nfetch crossmatch from gaia_dr3 via antares\n",
                        graph=graph, executor=executor, continue_from=None)
    snapshot = first.to_dict()
    selected = execute_dsl(
        "filter crossmatch@gaia_dr3:antares.classification.assessment.dsc_star.probability >= 0.99\n",
        graph=graph, executor=executor, continue_from=first,
    )
    assert {summary_object_identity(p) for p in selected.portfolios} == {("ztf", OID)}
    assert sum(r.semantic_type == "measurement@ztf:antares" for p in selected.portfolios for r in p.records) == 316
    rejected = execute_dsl(
        "filter crossmatch@gaia_dr3:antares.classification.assessment.dsc_star.probability >= 1\n",
        graph=graph, executor=executor, continue_from=selected,
    )
    assert rejected.portfolios == ()
    assert first.to_dict() == snapshot
    assert selected.workflow.steps[:len(first.workflow.steps)] == first.workflow.steps
    assert len(executor.calls) == 1


def test_missing_catalogue_relationship_supplies_no_invented_evidence(graph):
    result = execute_dsl(f"object {OID} from ztf via antares\nfetch crossmatch from gaia_dr3 via antares\n",
                         graph=graph, executor=Executor(rich=False), continue_from=None)
    assert {summary_object_identity(p) for p in result.portfolios} == {("ztf", OID)}
    assert {r.semantic_type for p in result.portfolios for r in p.records
            if r.semantic_type.startswith(("classification@", "crossmatch@"))} == {
        "classification@isolation_forest:antares", "classification@headline:antares",
    }
    headline, = result.portfolios[0].records_of_type("classification@headline:antares")
    assert headline.get("best.taxon") is None


def test_catalogue_taxon_filter_uses_the_same_source_as_the_probability(graph):
    executor = Executor()
    source = f"object {OID} from ztf via antares\nfetch crossmatch from gaia_dr3 via antares\n"
    prefix = GAIA + ".classification.assessment.dsc_star."
    condition = f'filter {prefix}taxon = "static" and {prefix}probability >= 0.99\n'
    selected = execute_dsl(source + condition, graph=graph, executor=executor, continue_from=None)
    assert {summary_object_identity(p) for p in selected.portfolios} == {("ztf", OID)}
    assert len(executor.calls) == 1
    assert all(plan.predicate_realization is None or plan.predicate_realization.pushdown is None
               for step in selected.run.steps for plan in step.endpoint_plans)
    rejected = execute_dsl(f'filter {prefix}taxon != 1200\n', graph=graph, executor=executor,
                           continue_from=selected)
    assert rejected.portfolios == () and len(executor.calls) == 1
    missing = execute_dsl(source + f'filter not ({prefix}taxon = "star")\n', graph=graph,
                          executor=Executor(rich=False), continue_from=None)
    assert missing.portfolios == ()


def test_candidate_get_does_not_promote_catalogue_classification_to_candidate_evidence(graph):
    step = RetrieveClassificationStep(sources=[Source(broker="antares", origin="ztf")])
    assert validate_step_capabilities(step, graph).status == "supported"
    source = f"object {OID} from ztf via antares\nfetch classification via antares\n"
    assert validate_dsl(source, graph=graph, continue_from=None).is_runnable
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert executor.calls == [("get_by_ztf_object_id", {"ztf_object_id": OID})]
    assert {r.semantic_type for p in result.portfolios for r in p.records
            if r.semantic_type.startswith("classification@")} == {
        "classification@isolation_forest:antares", "classification@headline:antares",
        "classification@sextractor:antares",
    }
    headline, = [r for p in result.portfolios for r in p.records
                 if r.semantic_type == "classification@headline:antares"]
    assert headline.get("best.taxon") is None


def test_bailer_jones_public_query_and_replay_use_stored_catalogue_distances(graph):
    from alertissimo.orchestration.normalization.normalize import normalize_workflow_execution
    executor = Executor()
    source = (f'objects {OID} from ztf via antares\nfetch crossmatch from bailer_jones_edr3 via antares\n'
              'filter crossmatch@bailer_jones_edr3:antares.distance.estimate.geometric > 1900\n'
              'order by crossmatch@bailer_jones_edr3:antares.distance.estimate.photogeometric asc')
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert {summary_object_identity(p) for p in result.portfolios} == {('ztf', OID)}
    assert len(executor.calls) == 1
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert {summary_object_identity(p) for p in replay.steps[-1].portfolios} == {('ztf', OID)}
    continued = execute_dsl('filter crossmatch@bailer_jones_edr3:antares.distance.flag = "10033"',
                            graph=graph, executor=executor, continue_from=result)
    assert len(continued.portfolios) == 1 and len(executor.calls) == 1


@pytest.mark.parametrize('clause,replacement', [
    ('where crossmatch@gaia_dr3:antares.classification.assessment.gaia_dsc_star.probability > 0.9', 'assessment.dsc_star.probability'),
    ('filter crossmatch@gaia_dr3:antares.classification.assessment.gaia_dsc_quasar.probability > 0.9', 'assessment.dsc_quasar.probability'),
    ('fetch crossmatch from gaia_dr3 via antares where crossmatch.classification.assessment.gaia_dsc_galaxy.probability > 0.9', 'assessment.dsc_galaxy.probability'),
    ('filter crossmatch@gaia_dr3_variability:antares.classification.assessment.gaia_variability.class = "RS"', 'assessment.catalogue.class'),
    ('fetch crossmatch from gaia_dr3_variability via antares where crossmatch.classification.assessment.gaia_variability.method = "nTransits:5+"', 'assessment.catalogue.method'),
    ('fetch crossmatch.classification.assessment.gaia_variability.class from gaia_dr3_variability via antares', 'assessment.catalogue.class'),
    ('order by crossmatch@gaia_dr3:antares.classification.assessment.gaia_dsc_star.probability desc', 'assessment.dsc_star.probability'),
])
def test_public_compiler_rejects_retired_outputs_with_the_current_spelling(graph, clause, replacement):
    source = f'objects {OID} from ztf via antares\n' + clause
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert not validation.is_valid and not validation.is_runnable
    diagnostic = str(validation.parse_error) + ' ' + str(validation.semantic)
    assert 'renamed to' in diagnostic and replacement in diagnostic


def test_retired_output_words_in_literal_values_are_not_path_renames(graph):
    validation = validate_dsl(f'objects {OID} from ztf via antares\nfetch crossmatch from gaia_dr3_variability via antares\n'
                             'filter crossmatch@gaia_dr3_variability:antares.classification.assessment.catalogue.class = "gaia_variability"',
                             graph=graph, continue_from=None)
    assert validation.is_runnable, validation


def test_catalogue_variability_label_filters_without_becoming_a_candidate_headline(graph):
    executor = Executor()
    source = (f'objects {OID} from ztf via antares\nfetch crossmatch from gaia_dr3_variability via antares\n'
              'filter crossmatch@gaia_dr3_variability:antares.classification.assessment.catalogue.class = "RS"')
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert len(result.portfolios) == 1 and len(executor.calls) == 1
    record, = result.portfolios[0].records_of_type(VARIABILITY)
    assert record.get('classification.best.class') is None
    assert record.get('classification.assessment.catalogue.probability') is None
    headline, = result.portfolios[0].records_of_type('classification@headline:antares')
    assert headline.get('best.native_class') is None and headline.get('best.taxon') is None


@pytest.mark.parametrize('producer', ['gaia_dr3_variability', 'bailer_jones_edr3'])
@pytest.mark.parametrize('quantifier', ['any', 'every'])
@pytest.mark.parametrize('restriction', ['', ' in [g]'])
def test_no_band_producers_fail_public_filter_validation_with_their_name(graph, producer, quantifier, restriction):
    source = (f'objects {OID} from ztf via antares\nfetch crossmatch from {producer} via antares\n'
              f'filter for {quantifier} {{band}}{restriction}: ('
              f'crossmatch@{producer}:antares.photometry.{{band}}.mag exists)')
    result = validate_dsl(source, graph=graph, continue_from=None)
    assert not result.is_valid and not result.is_runnable
    assert f'{producer} declares no photometric bands' in str(result.semantic)


def test_twomass_total_error_query_reuses_lookup_material_and_replays_without_calls(graph):
    from alertissimo.orchestration.normalization.normalize import normalize_workflow_execution
    executor = Executor()
    source = (f'objects {OID} from ztf via antares\nfetch crossmatch from twomass_psc via antares\n'
              'filter for every {band} in [J, H, K]: ('
              'crossmatch@twomass_psc:antares.photometry.{band}.mag.error < 0.1 and '
              'crossmatch@twomass_psc:antares.photometry.{band}.upper_limit = false)')
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert len(result.portfolios) == 1 and len(executor.calls) == 1
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert {summary_object_identity(p) for p in replay.steps[-1].portfolios} == {('ztf', OID)}
    continued = execute_dsl('filter crossmatch@twomass_psc:antares.astrometric_solution.error_ellipse.semi_major_axis < 1',
                            graph=graph, executor=executor, continue_from=result)
    assert len(continued.portfolios) == 1 and len(executor.calls) == 1
    unknown_band = source.replace('in [J, H, K]', 'in [W1]')
    assert not validate_dsl(unknown_band, graph=graph, continue_from=None).is_valid


def test_packet_scores_and_rank_one_source_can_be_queried_on_reused_antares_material(graph):
    executor = Executor()
    query = (
        f'objects {OID} from ztf via antares\n'
        'fetch classification from sextractor via antares\n'
        'fetch crossmatch from panstarrs_dr1 via antares\n'
        'filter classification@sextractor:antares.contest.star.galaxy.score > 0.5 '
        'and crossmatch@panstarrs_dr1:antares.separation.total < 1'
    )
    result = execute_dsl(query, graph=graph, executor=executor, continue_from=None)
    assert len(executor.calls) == 1
    portfolio, = result.portfolios
    assert portfolio.records_of_type('crossmatch@panstarrs_dr1:antares')
    assert portfolio.records_of_type('classification@sextractor:antares')
    assert len(portfolio.edges) == 70
    headline, = portfolio.records_of_type('classification@headline:antares')
    assert headline.get('best.taxon') is None
