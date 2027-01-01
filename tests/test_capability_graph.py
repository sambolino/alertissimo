"""Tests for the normalized-registry capability graph."""

from dataclasses import FrozenInstanceError, fields, is_dataclass, replace
import os
from shutil import copytree
from types import MappingProxyType

import pytest

import alertissimo.data_layer.runtime.capability_graph as capabilities
from alertissimo.data_layer.semantic_model import semantic_paths
from alertissimo.data_layer.runtime.capability_graph import (
    build_capability_graph,
    canonical_semantic_noun,
    semantic_record_noun_matches,
)


@pytest.fixture
def provider_tree(tmp_path):
    return copytree(capabilities.PROVIDERS_ROOT, tmp_path / "providers")


def test_unchanged_graph_is_reused_without_reparsing(provider_tree, monkeypatch):
    graph = build_capability_graph(provider_tree)

    def forbidden(*args, **kwargs):
        raise AssertionError("unchanged declarations must not be reparsed")

    monkeypatch.setattr(capabilities, "_load_mapping", forbidden)
    monkeypatch.setattr(capabilities, "load_provider_capabilities", forbidden)
    monkeypatch.setattr(semantic_paths.SemanticPathModel, "from_ontology", forbidden)
    assert build_capability_graph(str(provider_tree / ".")) is graph


@pytest.mark.parametrize("filename", [
    "mappings.yaml", "endpoints.yaml", "unmapped_fields.yaml", "capabilities.yaml", "classifiers.yaml",
])
def test_provider_bytes_invalidate_cache_even_with_same_size_and_mtime(provider_tree, filename):
    path = provider_tree / "alerce" / "ztf" / filename
    path.write_bytes(path.read_bytes() + b"\n# cache: one\n")
    graph = build_capability_graph(provider_tree)
    original_stat = path.stat()
    path.write_bytes(path.read_bytes().replace(b"# cache: one", b"# cache: two"))
    os.utime(path, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    assert path.stat().st_size == original_stat.st_size
    assert path.stat().st_mtime_ns == original_stat.st_mtime_ns
    rebuilt = build_capability_graph(provider_tree)
    assert rebuilt is not graph
    assert rebuilt == graph  # A comment changes the content key, not semantics.
    assert build_capability_graph(provider_tree) is rebuilt


def test_endpoint_edit_changes_the_cached_graph(provider_tree):
    import yaml

    path = provider_tree / "alerce" / "ztf" / "endpoints.yaml"
    graph = build_capability_graph(provider_tree)
    document = yaml.safe_load(path.read_text())
    endpoint, = [item for item in graph.endpoints_for("alerce", "ztf") if item.endpoint == "query_objects"]
    document["endpoints"]["query_objects"]["path"] = endpoint.path + "/cache-test"
    path.write_text(yaml.safe_dump(document))
    rebuilt = build_capability_graph(provider_tree)
    assert rebuilt is not graph
    assert next(item for item in rebuilt.endpoints_for("alerce", "ztf")
                if item.endpoint == "query_objects").path == endpoint.path + "/cache-test"
    assert endpoint in graph.endpoint_capabilities


def test_added_or_removed_provider_files_invalidate_cache(provider_tree):
    graph = build_capability_graph(provider_tree)
    retired = provider_tree / "alerce" / "ztf" / "request_mappings.yaml"
    retired.write_text("{}")
    with pytest.raises(capabilities.CapabilityGraphError, match="request_mappings.yaml is retired"):
        build_capability_graph(provider_tree)
    retired.unlink()
    assert build_capability_graph(provider_tree) is graph
    (provider_tree / "alerce" / "ztf" / "endpoints.yaml").unlink()
    with pytest.raises(capabilities.CapabilityGraphError, match="are required"):
        build_capability_graph(provider_tree)


def test_ontology_content_invalidates_graph_cache(provider_tree, tmp_path, monkeypatch):
    ontology = tmp_path / "ontology.yaml"
    ontology.write_bytes(semantic_paths.ONTOLOGY_PATH.read_bytes())
    monkeypatch.setattr(semantic_paths, "ONTOLOGY_PATH", ontology)
    graph = build_capability_graph(provider_tree)
    ontology.write_bytes(ontology.read_bytes() + b"\n# graph cache invalidation\n")
    rebuilt = build_capability_graph(provider_tree)
    assert rebuilt is not graph and rebuilt == graph


def test_cached_graph_is_deeply_immutable_and_replacements_do_not_leak():
    graph = build_capability_graph()
    seen = set()

    def immutable(value):
        if id(value) in seen:
            return
        seen.add(id(value))
        assert not isinstance(value, (dict, list, set))
        if is_dataclass(value):
            assert value.__dataclass_params__.frozen
            for field in fields(value):
                immutable(getattr(value, field.name))
        elif isinstance(value, MappingProxyType):
            for key, item in value.items():
                immutable(key)
                immutable(item)
        elif isinstance(value, (tuple, frozenset)):
            for item in value:
                immutable(item)

    immutable(graph)
    with pytest.raises(FrozenInstanceError):
        graph.endpoint_capabilities = ()
    transform = next(item for item in graph.transform_capabilities if item.transform_map)
    key = next(iter(transform.transform_map))
    with pytest.raises(TypeError):
        transform.transform_map[key] = "changed"
    changed = replace(graph, transform_capabilities=(), recipe_capabilities=())
    assert changed != graph
    assert build_capability_graph() is graph
    assert graph.transform_capabilities and graph.recipe_capabilities


def test_transform_maps_freeze_nested_containers_and_detach_from_caller():
    values = {1: {"nested": ["g", "r"], "bands": {"g", "r"}}}
    transform = capabilities.TransformCapability("test", "ztf", "path", "raw", "value_map", values)
    values[1]["nested"].append("i")
    assert transform.transform_map[1]["nested"] == ("g", "r")
    assert transform.transform_map[1]["bands"] == frozenset({"g", "r"})
    with pytest.raises(TypeError):
        transform.transform_map[1]["nested"] = ()


def test_graph_builds_for_all_normalized_registries():
    graph = build_capability_graph()
    assert graph.endpoint_capabilities
    assert graph.payload_capabilities
    assert graph.field_mapping_capabilities
    assert graph.semantic_record_capabilities
    assert {(item.broker, item.origin) for item in graph.endpoint_capabilities} == {
        (broker, origin)
        for broker in ("alerce", "antares", "fink", "lasair")
        for origin in ("lsst", "ztf")
    } | {("gcn", "lvk")}


def test_antares_cone_composite_binding_roles_are_visible_to_capabilities():
    graph = build_capability_graph()
    for origin in ("ztf", "lsst"):
        endpoint = next(
            item
            for item in graph.endpoints_for("antares", origin)
            if item.endpoint == "cone_search"
        )
        assert endpoint.binding_roles == ("dec", "ra", "radius")
        assert endpoint.collection_binding_roles == ()


def test_fink_lsst_skip_null_only_directives_are_not_transform_capabilities():
    graph = build_capability_graph()

    # Fink/LSST must still participate normally in the capability graph.
    assert graph.endpoints_for("fink", "lsst")

    # These mapping directives intentionally contain only skip_null=True.
    # They affect RecordBuilder behavior but are not value transforms and
    # therefore must not become TransformCapability entries.
    skip_null_only_refs = {
        (
            "summary@lsst:fink.time.first_mjd",
            "objects#r:firstDiaSourceMjdTai",
        ),
        (
            "summary@lsst:fink.time.first_mjd",
            "conesearch#r:firstDiaSourceMjdTai",
        ),
    }

    graph_transforms = {
        (item.semantic_path, item.raw_ref)
        for item in graph.transform_capabilities
        if item.broker == "fink" and item.origin == "lsst"
    }

    assert skip_null_only_refs.isdisjoint(graph_transforms)


def test_lasair_ztf_endpoint_capabilities_and_projection():
    graph = build_capability_graph()
    endpoints = {item.endpoint: item for item in graph.endpoints_for("lasair", "ztf")}
    assert {
        "object", "objects", "lightcurves", "cone", "query",
        "sherlock_objects", "sherlock_position",
    } <= endpoints.keys()
    assert endpoints["query"].supports_projection is True
    assert endpoints["query"].projection_param == "selected"
    assert endpoints["object"].supports_projection is False
    assert endpoints["object"].projection_param is None


def test_lasair_ztf_semantic_records():
    graph = build_capability_graph()
    semantic_types = {
        item.semantic_record_type
        for item in graph.semantic_record_capabilities
        if item.broker == "lasair" and item.origin == "ztf"
    }
    assert {
        "summary@ztf:lasair", "measurement@ztf:lasair",
        "classification@sherlock:lasair",
        "classification@tns:lasair", "crossmatch@tns:lasair",
        "crossmatch@{producer}:lasair",
    } <= semantic_types
    assert "crossmatch@{producer}:lasair" in semantic_types
    assert "crossmatch@unknown:lasair" not in semantic_types
    assert "crossmatch@sherlock:lasair" not in semantic_types


def test_endpoint_fields_do_not_inherit_other_endpoints_outputs():
    graph = build_capability_graph()
    cone = graph.fields_for_endpoint(
        "lasair", "ztf", "cone", semantic_record_noun="summary"
    )
    query = graph.fields_for_endpoint(
        "lasair", "ztf", "query", semantic_record_noun="summary"
    )
    assert {item.semantic_path for item in cone} == {
        "summary@ztf:lasair.identity.object_id"
    }
    assert {
        "summary@ztf:lasair.identity.object_id",
        "summary@ztf:lasair.position.ra",
        "summary@ztf:lasair.time.last_mjd",
    } <= {item.semantic_path for item in query}
    assert all(
        (item.broker, item.origin, item.endpoint) == ("lasair", "ztf", "query")
        for item in query
    )
    classification = graph.fields_for_endpoint(
        "lasair", "ztf", "query", semantic_record_noun="classification"
    )
    assert {item.semantic_path for item in classification} == {
        "classification@sherlock:lasair.best.class",
        "classification@sherlock:lasair.best.score",
        "classification@sherlock:lasair.best.description",
    }
    assert graph.fields_for_endpoint("lasair", "ztf", "missing") == ()
    assert graph.fields_for_endpoint("lasair", "missing", "query") == ()
    assert graph.fields_for_endpoint("missing", "ztf", "query") == ()


def test_semantic_paths_are_split_at_first_dot():
    graph = build_capability_graph()
    expected = {
        "measurement@ztf:lasair.photometry.{band}.psf.mag": (
            "measurement@ztf:lasair", "photometry.{band}.psf.mag"
        ),
        "classification@{producer}:alerce.assessment.{output}.probability": (
            "classification@{producer}:alerce", "assessment.{output}.probability"
        ),
    }
    for path, split in expected.items():
        matches = [item for item in graph.field_mapping_capabilities if item.semantic_path == path]
        assert matches
        assert {(item.semantic_record_type, item.relative_field_path) for item in matches} == {split}


def test_lasair_ztf_payload_and_raw_references():
    graph = build_capability_graph()
    mappings = {
        item.raw_ref: item.endpoint
        for item in graph.field_mapping_capabilities
        if item.broker == "lasair"
        and item.origin == "ztf"
        and item.semantic_path == "measurement@ztf:lasair.photometry.{band}.psf.mag"
    }
    assert mappings == {
        "candidates#magpsf": "object",
        "lightcurve_candidates#magpsf": "lightcurves",
        "objects_candidates#magpsf": "objects",
    }


def test_lasair_ztf_transforms():
    graph = build_capability_graph()
    mjd = graph.transforms_for("measurement@ztf:lasair.time.mjd")
    assert {(item.raw_ref, item.transform_type) for item in mjd} == {
        ("candidates#jd", "jd_to_mjd"),
        ("lightcurve_candidates#jd", "jd_to_mjd"),
        ("objects_candidates#jd", "jd_to_mjd"),
    }
    filters = graph.transforms_for("measurement@ztf:lasair.photometry.{band}")
    assert {(item.raw_ref, item.transform_type) for item in filters} == {
        ("candidates#fid", "value_map"),
        ("lightcurve_candidates#fid", "value_map"),
        ("objects_candidates#fid", "value_map"),
    }


def test_capability_graph_does_not_define_portfolio_records():
    graph = build_capability_graph()
    assert not hasattr(capabilities, "Portfolio")
    assert not hasattr(capabilities, "SemanticRecord")
    for capability_type in (
        capabilities.EndpointCapability,
        capabilities.PayloadCapability,
        capabilities.FieldMappingCapability,
        capabilities.TransformCapability,
        capabilities.SemanticRecordCapability,
        capabilities.CapabilityGraph,
    ):
        assert "record_id" not in {field.name for field in fields(capability_type)}
    assert not hasattr(graph, "record_id")


def test_canonical_semantic_nouns_preserve_qualified_graph_types():
    assert canonical_semantic_noun("summary@ztf:lasair") == "summary"
    assert canonical_semantic_noun("measurement@lsst:fink") == "measurement"
    assert canonical_semantic_noun("crossmatch@gaia_dr3:fink") == "crossmatch"
    assert semantic_record_noun_matches("crossmatch@gaia_dr3:fink", "crossmatch")
    assert not semantic_record_noun_matches("crossmatch@gaia_dr3:fink", "summary")


def test_generic_endpoint_query_combines_source_operation_and_semantics():
    # Compatibility-tag queries remain supported independently of which
    # production endpoints have migrated to recipes.
    endpoints = tuple(
        capabilities.EndpointCapability(
            broker=broker, origin=origin, endpoint="cone", path="/cone", method="GET",
            operation_types=("cone_search",), params=(), server_filters=(),
            projection_param=None, supports_projection=False, output_type="array",
        )
        for broker in ("lasair", "other") for origin in ("ztf", "lsst")
    )
    records = tuple(
        capabilities.SemanticRecordCapability(
            item.broker, item.origin, f"summary@{item.origin}:{item.broker}",
            ("cone",), ("identity.object_id",),
        )
        for item in endpoints
    )
    graph = capabilities.CapabilityGraph(endpoints, (), (), (), records)
    unconstrained = graph.query_endpoints(operation_type="cone_search")
    broker = graph.query_endpoints(broker="lasair", operation_type="cone_search")
    origin = graph.query_endpoints(origin="lsst", operation_type="cone_search")
    exact = graph.query_endpoints(
        broker="lasair", origin="ztf", operation_type="cone_search",
        semantic_record_noun="summary",
    )
    assert unconstrained
    assert broker and {item.broker for item in broker} == {"lasair"}
    assert origin and {item.origin for item in origin} == {"lsst"}
    assert [(item.broker, item.origin, item.endpoint) for item in exact] == [
        ("lasair", "ztf", "cone")
    ]
