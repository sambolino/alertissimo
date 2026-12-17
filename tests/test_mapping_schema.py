import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer import runtime
from alertissimo.data_layer.runtime import mapping_schema as schema
from alertissimo.data_layer.semantic_model import semantic_paths

from alertissimo.data_layer.runtime.mapping_schema import (
    InvalidSemanticPathError,
    MappingSchemaError,
    main,
    validate_mapping_file,
)


def write_yaml(path: Path, value) -> Path:
    path.write_text(yaml.safe_dump(value, sort_keys=False), encoding="utf-8")
    return path


@pytest.mark.parametrize('specification', [
    {'type': 'string_character'}, {'type': 'string_character', 'index': True},
    {'type': 'string_character', 'index': -1}, {'type': 'string_character', 'index': 1.0},
    {'type': 'string_character', 'index': '1'}, {'type': 'value_map', 'map': {}, 'index': 0},
])
def test_string_character_requires_its_own_nonnegative_integer_index(tmp_path, valid_mapping, specification):
    semantic = next(iter(valid_mapping['mappings']))
    valid_mapping['transforms'] = {semantic: {'objects#oid': specification}}
    with pytest.raises(MappingSchemaError, match='index'):
        validate_mapping_file(write_yaml(tmp_path / 'mappings.yaml', valid_mapping))


def test_string_character_accepts_value_map_options(tmp_path, valid_mapping):
    semantic = next(iter(valid_mapping['mappings']))
    valid_mapping['transforms'] = {semantic: {'objects#oid': {
        'type': 'string_character', 'index': 3, 'map': {'U': True, 'A': False},
        'default': None, 'skip_null': True,
    }}}
    validate_mapping_file(write_yaml(tmp_path / 'mappings.yaml', valid_mapping))


@pytest.fixture
def valid_mapping():
    return {
        "broker": "example",
        "origin": "ztf",
        "description": "Minimal example",
        "notes": "Human-authored",
        "payloads": {"objects": {"path": ".", "description": "Rows", "object_partition": {"mode": "single"}}},
        "mappings": {"measurement@ztf:example.identity.source_id": ["objects#oid"]},
    }


@pytest.mark.parametrize("tolerance", [None, True, "0.01", 0, -0.01, float("inf"), float("nan")])
def test_crossmatch_distance_tolerance_must_be_positive_and_finite(tmp_path, valid_mapping, tolerance):
    valid_mapping["payloads"]["objects"]["crossmatch_distance_tolerance_arcsec"] = tolerance
    with pytest.raises(MappingSchemaError, match="crossmatch_distance_tolerance_arcsec"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


YAML_SOURCES = sorted(PROVIDERS_ROOT.rglob("*.yaml")) + [
    PROVIDERS_ROOT.parent / "semantic_model" / "classification_taxonomy.yaml",
]


@pytest.mark.parametrize("path", YAML_SOURCES, ids=lambda path: "/".join(path.parts[-3:]))
def test_c_and_python_safe_parsers_agree_on_all_provider_yaml_and_taxonomy(path):
    c_loader = getattr(yaml, "CSafeLoader", None)
    if c_loader is None:
        pytest.skip("LibYAML is not installed")
    content = path.read_bytes()
    python = runtime.safe_load_yaml(content, loader=yaml.SafeLoader)
    native = runtime.safe_load_yaml(content, loader=c_loader)
    assert python == native
    # Equality alone would miss reordered mapping keys or changed alias sharing.
    assert yaml.safe_dump(python, sort_keys=False) == yaml.safe_dump(native, sort_keys=False)


def test_shared_yaml_parser_falls_back_to_python_safe_loader(monkeypatch):
    monkeypatch.setattr(runtime, "SAFE_YAML_LOADER", yaml.SafeLoader)
    assert runtime.safe_load_yaml("first: &row [1, true, null]\nsecond: *row") == {
        "first": [1, True, None], "second": [1, True, None],
    }


def test_mapping_loads_and_validation_reuse_content_without_leaking_mutations(tmp_path, valid_mapping, monkeypatch):
    path = write_yaml(tmp_path / "mappings.yaml", valid_mapping)
    validate_mapping_file(path)
    loaded = schema._load_yaml(path)
    loaded["mappings"]["measurement@ztf:example.identity.source_id"].append("objects#changed")

    def forbidden(*args, **kwargs):
        raise AssertionError("unchanged mapping dependencies must not be parsed/validated again")

    monkeypatch.setattr(schema, "safe_load_yaml", forbidden)
    monkeypatch.setattr(schema, "_validate_endpoints", forbidden)
    monkeypatch.setattr(schema.SemanticPathModel, "from_ontology", forbidden)
    assert validate_mapping_file(path) is None
    assert schema._load_yaml(path) == valid_mapping


def test_mapping_edits_invalidate_successful_validation(tmp_path, valid_mapping):
    path = write_yaml(tmp_path / "mappings.yaml", valid_mapping)
    validate_mapping_file(path)
    valid_mapping["mappings"] = {"measurement@ztf:example.no_such_field.child": ["objects#oid"]}
    write_yaml(path, valid_mapping)
    with pytest.raises(InvalidSemanticPathError, match="no_such_field"):
        validate_mapping_file(path)


def test_mapping_validation_tracks_optional_sibling_additions_edits_and_removals(tmp_path, valid_mapping):
    path = write_yaml(tmp_path / "mappings.yaml", valid_mapping)
    validate_mapping_file(path)
    endpoints = write_yaml(tmp_path / "endpoints.yaml", {"endpoints": {"objects": {}}})
    validate_mapping_file(path)
    write_yaml(endpoints, {"endpoints": {"other": {}}})
    with pytest.raises(MappingSchemaError, match="unknown endpoint"):
        validate_mapping_file(path)
    endpoints.unlink()
    validate_mapping_file(path)
    debt = write_yaml(tmp_path / "unmapped_fields.yaml", {
        "broker": "example", "origin": "ztf",
        "unmapped": [{"objects#oid": {"reason": "already mapped"}}],
    })
    with pytest.raises(MappingSchemaError, match="both mapped and unmapped"):
        validate_mapping_file(path)
    debt.unlink()
    validate_mapping_file(path)


def test_mapping_validation_tracks_ontology_content(tmp_path, valid_mapping, monkeypatch):
    ontology = tmp_path / "ontology.yaml"
    ontology.write_bytes(semantic_paths.ONTOLOGY_PATH.read_bytes())
    monkeypatch.setattr(semantic_paths, "ONTOLOGY_PATH", ontology)
    path = write_yaml(tmp_path / "mappings.yaml", valid_mapping)
    validate_mapping_file(path)
    ontology.write_text(ontology.read_text().replace("<measurement>:", "<removed_measurement>:"))
    with pytest.raises(InvalidSemanticPathError, match="source_id"):
        validate_mapping_file(path)


def test_valid_minimal_mapping_and_default_endpoint_pass(tmp_path, valid_mapping):
    write_yaml(tmp_path / "endpoints.yaml", {"endpoints": {"objects": {}}})
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_mapped_payload_requires_object_partition(tmp_path, valid_mapping):
    del valid_mapping["payloads"]["objects"]["object_partition"]
    with pytest.raises(MappingSchemaError, match="missing required key 'object_partition'"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_entirely_unmapped_payload_may_omit_object_partition(tmp_path, valid_mapping):
    valid_mapping["payloads"]["unused"] = {"path": "."}
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_reference_cannot_be_both_mapped_and_unmapped(tmp_path, valid_mapping):
    write_yaml(tmp_path / "endpoints.yaml", {"endpoints": {"objects": {}}})
    write_yaml(
        tmp_path / "unmapped_fields.yaml",
        {
            "broker": "example",
            "origin": "ztf",
            "unmapped": [{"objects#oid": {"reason": "unstable_semantics"}}],
        },
    )
    path = write_yaml(tmp_path / "mappings.yaml", valid_mapping)
    with pytest.raises(MappingSchemaError, match="both mapped and unmapped"):
        validate_mapping_file(path)


def test_mapped_non_object_payload_is_valid_and_rejects_field(tmp_path, valid_mapping):
    valid_mapping["payloads"]["objects"]["object_partition"] = {"mode": "none"}
    path = tmp_path / "mappings.yaml"
    path.write_text(yaml.safe_dump(valid_mapping))
    validate_mapping_file(path)

    valid_mapping["payloads"]["objects"]["object_partition"]["field"] = "oid"
    path.write_text(yaml.safe_dump(valid_mapping))
    with pytest.raises(MappingSchemaError, match="none object_partition must not define field"):
        validate_mapping_file(path)


def test_payload_with_explicit_endpoint_passes(tmp_path, valid_mapping):
    valid_mapping["payloads"] = {
        "query_object.detections": {"path": "detections[]", "endpoint": "query_object", "object_partition": {"mode": "single"}}
    }
    valid_mapping["mappings"] = {
        "measurement@ztf:example.time.mjd": ["query_object.detections#mjd"]
    }
    write_yaml(tmp_path / "endpoints.yaml", {"endpoints": {"query_object": {}}})
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_valid_unmapped_fields_passes(tmp_path, valid_mapping):
    write_yaml(tmp_path / "unmapped_fields.yaml", {
        "broker": "example", "origin": "ztf", "notes": "Deferred",
        "unmapped": [{"objects#r:diaObjectId": {
            "reason": "No catalog feature yet", "note": "Review later",
            "candidate_meaning": "Object identifier",
        }}],
    })
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize(("change", "match"), [
    (("pop", "broker"), "missing required key 'broker'"),
    (("set", "broker", ""), "broker must be a non-empty string"),
    (("pop", "origin"), "missing required key 'origin'"),
    (("set", "origin", "  "), "origin must be a non-empty string"),
    (("set", "sources", {}), "unsupported key"),
    (("set", "attribute_inventory", {}), "unsupported key"),
    (("set", "mapping_policy", {}), "unsupported key"),
    (("set", "description", []), "description must be a string"),
    (("set", "notes", {}), "notes must be a string"),
    (("pop", "payloads"), "missing required key 'payloads'"),
    (("set", "payloads", {}), "payloads must not be empty"),
])
def test_invalid_mapping_document_fails(tmp_path, valid_mapping, change, match):
    if change[0] == "pop":
        valid_mapping.pop(change[1])
    else:
        valid_mapping[change[1]] = change[2]
    with pytest.raises(MappingSchemaError, match=match):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize(("key", "definition", "match"), [
    ("bad#key", {"path": "."}, "valid payload key"),
    ("bad key", {"path": "."}, "valid payload key"),
    (".bad", {"path": "."}, "valid payload key"),
    ("bad.", {"path": "."}, "valid payload key"),
    ("objects", {"path": ".", "source_fields": []}, "unsupported key"),
    ("objects", {}, "missing required key 'path'"),
    ("objects", {"path": ""}, "path must be a non-empty string"),
])
def test_invalid_payload_fails(tmp_path, valid_mapping, key, definition, match):
    valid_mapping["payloads"] = {key: definition}
    valid_mapping["mappings"] = {}
    with pytest.raises(MappingSchemaError, match=match):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize(
    "path",
    [
        ".",
        "[]",
        "detections[]",
        "non_detections[]",
        "forced_photometry[]",
        "classifications{}",
        "[].classifications{}",
    ],
)
def test_supported_payload_paths_pass(tmp_path, valid_mapping, path):
    valid_mapping["payloads"]["objects"]["path"] = path
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize(
    "path", ["$", "", "   ", "detections", "{}", "a[].b[]", "[].a{}.b{}"]
)
def test_unsupported_payload_paths_fail(tmp_path, valid_mapping, path):
    valid_mapping["payloads"]["objects"]["path"] = path
    with pytest.raises(MappingSchemaError, match="non-empty|string|collection path"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_unknown_endpoint_fails_when_endpoints_file_present(tmp_path, valid_mapping):
    write_yaml(tmp_path / "endpoints.yaml", {"endpoints": {"other": {}}})
    with pytest.raises(MappingSchemaError, match="unknown endpoint"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize(("semantic", "references", "match"), [
    ("object.id", ["objects#oid"], "invalid semantic path"),
    ("measurement@ztf:example.identity.source_id", "objects#oid", "must be a non-empty list"),
    ("measurement@ztf:example.identity.source_id", [], "must be a non-empty list"),
    ("measurement@ztf:example.identity.source_id", ["missing#oid"], "unknown payload"),
    ("measurement@ztf:example.identity.source_id", ["objects#oid#extra"], "exactly one"),
    ("measurement@ztf:example.identity.source_id", ["objects #oid"], "whitespace around"),
    ("measurement@ztf:example.identity.source_id", ["objects# oid"], "whitespace around"),
    ("measurement@ztf:example.identity.source_id", ["objects#"], "non-empty payload and raw field"),
])
def test_invalid_mapping_entry_fails(tmp_path, valid_mapping, semantic, references, match):
    valid_mapping["mappings"] = {semantic: references}
    with pytest.raises(MappingSchemaError, match=match):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_all_ontology_invalid_mapping_keys_are_reported(tmp_path, valid_mapping):
    invalid_paths = (
        "measurement@ztf:example.not_in_the_ontology.child",
        "banana@ztf:example.identity.source_id",
    )
    valid_mapping["mappings"] = {
        path: ["objects#oid"] for path in invalid_paths
    }

    with pytest.raises(InvalidSemanticPathError) as exc_info:
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))

    assert all(path in str(exc_info.value) for path in invalid_paths)


@pytest.mark.parametrize(("document", "match"), [
    ({"broker": "example", "origin": "ztf", "unmapped": [{"objects#x": {}}]},
     "missing required key 'reason'"),
    ({"broker": "example", "origin": "ztf", "unmapped": [{"objects#x": "later"}]},
     "value must be a mapping"),
    ({"broker": "different", "origin": "ztf", "unmapped": []}, "broker does not match"),
    ({"broker": "example", "origin": "lsst", "unmapped": []}, "origin does not match"),
    ({"broker": "example", "origin": "ztf", "unmapped": [{"missing#x": {"reason": "later"}}]},
     "unknown payload"),
])
def test_invalid_unmapped_file_fails(tmp_path, valid_mapping, document, match):
    write_yaml(tmp_path / "unmapped_fields.yaml", document)
    with pytest.raises(MappingSchemaError, match=match):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_cli_succeeds_for_valid_fixture(tmp_path, valid_mapping):
    path = write_yaml(tmp_path / "mappings.yaml", valid_mapping)
    result = subprocess.run(
        [sys.executable, "-m", "alertissimo.data_layer.runtime.mapping_schema", str(path)],
        text=True, capture_output=True, check=False,
    )
    assert result.returncode == 0
    assert "PASSED" in result.stdout


def test_all_skips_legacy_files_without_payloads(tmp_path, monkeypatch, capsys):
    data_layer = tmp_path / "data_layer"
    providers = data_layer / "providers"
    path = providers / "broker" / "origin" / "mappings.yaml"
    path.parent.mkdir(parents=True)
    write_yaml(path, {"broker": "old", "origin": "ztf", "mappings": {}})
    monkeypatch.setattr(
        "alertissimo.data_layer.runtime.mapping_schema.__file__",
        str(data_layer / "runtime" / "mapping_schema.py"),
    )
    assert main(["--all"]) == 0
    output = capsys.readouterr().out
    assert "SKIPPED" in output
    assert "PASSED" not in output


def test_payload_row_filter_accepts_scalar_values(tmp_path, valid_mapping):
    valid_mapping["payloads"]["objects"]["row_filter"] = {
        "meta.catalog_name": "gaia", "rank": 1, "active": True, "missing": None,
    }
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize("value", [{"nested": "value"}, ["value"]])
def test_payload_row_filter_rejects_nested_values(tmp_path, valid_mapping, value):
    valid_mapping["payloads"]["objects"]["row_filter"] = {"meta": value}
    with pytest.raises(MappingSchemaError, match="row_filter values must be scalar"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_boolean_not_transform_without_map_passes(tmp_path, valid_mapping):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {semantic: {"objects#oid": {"type": "boolean_not"}}}
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize(
    "transform_type", ["to_string_strip", "to_float", "to_int", "jd_to_mjd"]
)
def test_new_transform_types_pass(tmp_path, valid_mapping, transform_type):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {
        semantic: {"objects#oid": {"type": transform_type}}
    }
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_skip_null_boolean_passes(tmp_path, valid_mapping):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {
        semantic: {"objects#oid": {"skip_null": True}}
    }
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_requires_accepts_a_declared_same_row_field(tmp_path, valid_mapping):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {semantic: {"objects#oid": {"requires": ["oid"]}}}
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_requires_accepts_a_same_row_field_in_the_unmapped_inventory(tmp_path, valid_mapping):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {semantic: {"objects#oid": {"requires": ["gate"]}}}
    write_yaml(tmp_path / "unmapped_fields.yaml", {
        "broker": "example", "origin": "ztf",
        "unmapped": [{"objects#gate": {"reason": "Guard metadata only"}}],
    })
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize("required", [
    None, "oid", [], [""], [" oid"], ["oid", "oid"], [False],
    [{"oid": True}], ["other#oid"],
])
def test_requires_rejects_non_field_list_forms(tmp_path, valid_mapping, required):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {semantic: {"objects#oid": {"requires": required}}}
    with pytest.raises(MappingSchemaError, match="requires must be"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize("required", ["missing", "oid != null", "not oid", "other.oid"])
def test_requires_rejects_unknown_row_fields_and_expressions(tmp_path, valid_mapping, required):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {semantic: {"objects#oid": {"requires": [required]}}}
    with pytest.raises(MappingSchemaError, match="requires unknown raw field"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_requires_cannot_borrow_a_field_from_another_payload(tmp_path, valid_mapping):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["payloads"]["other"] = {"path": ".", "object_partition": {"mode": "single"}}
    valid_mapping["mappings"]["measurement@ztf:example.quality.real_bogus"] = ["other#gate"]
    valid_mapping["transforms"] = {semantic: {"objects#oid": {"requires": ["gate"]}}}
    with pytest.raises(MappingSchemaError, match="same payload row 'objects'"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_requires_does_not_admit_other_option_names(tmp_path, valid_mapping):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {
        semantic: {"objects#oid": {"requires": ["oid"], "unless": ["oid"]}}
    }
    with pytest.raises(MappingSchemaError, match="unsupported key.*unless"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_object_key_is_orthogonal_to_scalar_transform(tmp_path, valid_mapping):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {
        semantic: {"objects#oid": {"type": "to_int", "object_key": "AGN"}}
    }
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_empty_object_key_fails(tmp_path, valid_mapping):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {semantic: {"objects#oid": {"object_key": ""}}}
    with pytest.raises(MappingSchemaError, match="object_key must be a non-empty string"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_scale_transform_with_numeric_factor_passes(tmp_path, valid_mapping):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {
        semantic: {"objects#oid": {"type": "scale", "factor": 3600}}
    }
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize("specification", [
    {"type": "scale"},
    {"type": "scale", "factor": True},
    {"type": "scale", "factor": "3600"},
])
def test_scale_transform_requires_non_boolean_numeric_factor(
    tmp_path, valid_mapping, specification
):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {semantic: {"objects#oid": specification}}
    with pytest.raises(MappingSchemaError, match="factor"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_skip_null_non_boolean_fails(tmp_path, valid_mapping):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {
        semantic: {"objects#oid": {"type": "to_float", "skip_null": "yes"}}
    }
    with pytest.raises(MappingSchemaError, match="skip_null must be boolean"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_value_map_default_passes(tmp_path, valid_mapping):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {semantic: {"objects#oid": {
        "type": "value_map", "map": {"A": "star"}, "default": "unknown",
    }}}
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize("default", [["unknown"], {"value": "unknown"}])
def test_default_non_scalar_fails(tmp_path, valid_mapping, default):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {semantic: {"objects#oid": {
        "type": "value_map", "map": {}, "default": default,
    }}}
    with pytest.raises(MappingSchemaError, match="default must be scalar or null"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_unknown_transform_type_fails(tmp_path, valid_mapping):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {
        semantic: {"objects#oid": {"type": "unknown"}}
    }
    with pytest.raises(MappingSchemaError, match="transform type"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize(("transforms", "match"), [
    ({"measurement@ztf:example.identity.missing": {"objects#oid": {"type": "boolean_not"}}}, "not in mappings"),
    ({"measurement@ztf:example.identity.source_id": {"objects#other": {"type": "boolean_not"}}}, "not mapped under"),
    ({"measurement@ztf:example.identity.source_id": {"objects#oid": {"type": "value_map"}}}, "requires 'map'"),
    ({"measurement@ztf:example.identity.source_id": {"objects#oid": {"type": "unknown"}}}, "transform type"),
])
def test_invalid_transform_fails(tmp_path, valid_mapping, transforms, match):
    valid_mapping["transforms"] = transforms
    with pytest.raises(MappingSchemaError, match=match):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize(("param", "match"), [
    ({"binding": {"collection": "csv"}}, "explicit canonical bind"),
    ({"bind": "target_id", "binding": {"collection": "json"}}, "unknown collection transform"),
    ({"bind": "target_id", "binding": {"collection": "adapter"}}, "requires an adapter"),
    ({"bind": "target_id", "binding": {"adapter_options": {"column": "objects.id"}}}, "requires an adapter"),
    ({"bind": "target_id", "binding": {"adapter": "example:adapter", "adapter_options": []}}, "must be a mapping"),
    ({"bind": "target_id", "binding": {"max_items": 2}}, "requires a collection binding"),
    ({"bind": "target_id", "binding": {"collection": "csv", "max_items": 0}}, "positive integer"),
    ({"bind": "target_id", "binding": {"collection": "csv", "max_items": True}}, "positive integer"),
])
def test_invalid_collection_binding_metadata_fails(tmp_path, valid_mapping, param, match):
    write_yaml(tmp_path / "endpoints.yaml", {"endpoints": {"objects": {"params": {"ids": param}}}})
    with pytest.raises(MappingSchemaError, match=match):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def test_adapter_collection_binding_metadata_passes(tmp_path, valid_mapping):
    write_yaml(
        tmp_path / "endpoints.yaml",
        {
            "endpoints": {
                "objects": {
                    "params": {
                        "conditions": {
                            "bind": "target_id",
                            "binding": {
                                "collection": "adapter",
                                "max_items": 100,
                                "adapter": "example:adapter",
                                "adapter_options": {
                                    "column": "objects.objectId",
                                    "value_pattern": r"^ZTF\d{2}[a-z]{7}$",
                                },
                            },
                        }
                    }
                }
            }
        },
    )

    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


def sql_time_parameter():
    return {
        "type": "string", "bind": "target_id",
        "binding": {
            "collection": "adapter", "max_items": 100,
            "adapter": "alertissimo.data_layer.transforms.sql:string_membership_condition",
            "adapter_options": {"column": "objects.objectId", "value_pattern": r"^ZTF\d{2}[a-z]{7}$"},
            "time_context": {
                "adapter": "alertissimo.data_layer.transforms.sql:time_window_condition",
                "adapter_options": {"first_column": "objects.jdmin", "last_column": "objects.jdmax",
                                    "subtract": 2400000.5, "order_by": "objects.objectId"},
            },
        },
    }


def test_alternate_whole_time_context_binding_passes_mapping_validation(tmp_path, valid_mapping):
    write_yaml(tmp_path / "endpoints.yaml", {"endpoints": {"objects": {"params": {"conditions": sql_time_parameter()}}}})
    validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize("change", ["null", "adapter", "missing_option", "unknown_key", "column", "subtract", "type", "role"])
def test_malformed_alternate_time_context_binding_is_rejected(tmp_path, valid_mapping, change):
    param = sql_time_parameter()
    alternate = param["binding"]["time_context"]
    if change == "null":
        param["binding"]["time_context"] = None
    elif change == "adapter":
        alternate["adapter"] = "unregistered:callable"
    elif change == "missing_option":
        alternate["adapter_options"].pop("last_column")
    elif change == "unknown_key":
        alternate["roles"] = ["time_context"]
    elif change == "column":
        alternate["adapter_options"]["first_column"] = "objects.jdmin; DROP TABLE objects"
    elif change == "subtract":
        alternate["adapter_options"]["subtract"] = float("inf")
    elif change == "type":
        param["type"] = "array"
    else:
        param["bind"] = "query"
    write_yaml(tmp_path / "endpoints.yaml", {"endpoints": {"objects": {"params": {"conditions": param}}}})
    with pytest.raises(MappingSchemaError, match="invalid time_context binding"):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))


@pytest.mark.parametrize("loader", [yaml.SafeLoader, getattr(yaml, "CSafeLoader", yaml.SafeLoader)])
@pytest.mark.parametrize("content,line", [
    ("same: 1\nsame: 2\n", 2),
    ("outer:\n  nested: 1\n  nested: 2\n", 3),
    ("map:\n  -1: null\n  -1.0: null\n", 3),
    ("defaults: &defaults {same: 1}\nother: {<<: *defaults, same: 2}\n", 2),
])
def test_shared_yaml_parser_rejects_duplicate_keys_with_file_and_line(tmp_path, loader, content, line):
    path = tmp_path / "any-declaration.yaml"
    path.write_text(content)
    for data in (content, content.encode()):
        with pytest.raises(yaml.constructor.ConstructorError, match="duplicate YAML key") as error:
            runtime.safe_load_yaml(data, loader=loader, source=path)
        assert str(path) in str(error.value) and f"line {line}" in str(error.value)
    with path.open() as stream:
        with pytest.raises(yaml.constructor.ConstructorError) as error:
            runtime.safe_load_yaml(stream, loader=loader)
        assert str(path) in str(error.value) and f"line {line}" in str(error.value)


@pytest.mark.parametrize("owner", ["mapping", "endpoint", "graph", "recipe", "inventory", "taxonomy", "execution"])
def test_duplicate_keys_fail_at_every_runtime_loader_with_source_location(tmp_path, monkeypatch, owner):
    from alertissimo.data_layer.execution import EndpointRegistry, load_execution_policy
    from alertissimo.data_layer.runtime import classification_headline, capability_graph, recipes

    providers = tmp_path / "providers"
    directory = providers / "example" / "ztf"
    directory.mkdir(parents=True)
    semantic = tmp_path / "semantic_model"
    semantic.mkdir()
    taxonomy = semantic / "classification_taxonomy.yaml"
    taxonomy.write_bytes((PROVIDERS_ROOT.parent / "semantic_model/classification_taxonomy.yaml").read_bytes())
    monkeypatch.setattr(classification_headline, "PROVIDERS_ROOT", providers)
    filename = {"mapping":"mappings.yaml", "endpoint":"endpoints.yaml", "graph":"endpoints.yaml",
                "recipe":"capabilities.yaml", "inventory":"classifiers.yaml", "taxonomy":"classification_taxonomy.yaml",
                "execution":"policy.yaml"}[owner]
    path = taxonomy if owner == "taxonomy" else directory / filename
    path.write_text("duplicate: first\nduplicate: second\n")
    calls = {
        "mapping": lambda: schema._load_yaml(path),
        "endpoint": lambda: EndpointRegistry(providers).resolve("example", "ztf", "test"),
        "graph": lambda: capability_graph._load_mapping(path),
        "recipe": lambda: recipes.load_provider_capabilities(path, None, {}, broker="example", origin="ztf"),
        "inventory": lambda: classification_headline.load_policy("example", "ztf", providers_root=providers),
        "taxonomy": classification_headline.load_taxonomy,
        "execution": lambda: load_execution_policy(path),
    }
    with pytest.raises((ValueError, yaml.YAMLError)) as error:
        calls[owner]()
    message = str(error.value)
    assert "duplicate YAML key" in message and str(path) in message and "line 2" in message


@pytest.mark.parametrize("path", YAML_SOURCES, ids=lambda path: "/".join(path.parts[-3:]))
def test_strict_provider_yaml_has_the_same_values_order_and_aliases_as_safe_yaml(path):
    content = path.read_bytes()
    expected = yaml.safe_load(content)
    actual = runtime.safe_load_yaml(content, source=path)
    assert actual == expected
    assert yaml.safe_dump(actual, sort_keys=False) == yaml.safe_dump(expected, sort_keys=False)


def test_strict_yaml_keeps_numeric_string_keys_distinct_and_alias_identity():
    value = runtime.safe_load_yaml("a: &map {1: one, '1': string-one}\nb: *map\n")
    assert value["a"] is value["b"]
    assert value["a"] == {1: "one", "1": "string-one"}
    # The shared helper does not change external PyYAML callers or enable unsafe tags.
    assert yaml.safe_load("same: 1\nsame: 2") == {"same": 2}
    with pytest.raises(yaml.constructor.ConstructorError):
        runtime.safe_load_yaml("!!python/object:builtins.object {}")


@pytest.mark.parametrize('guard', [
    {'field': 'oid'}, {'field': 'oid', 'invalid_values': ['U'], 'invalid_bits': 8},
    {'field': 'other#oid', 'invalid_values': ['U']},
    {'field': 'unknown', 'invalid_values': ['U']},
    {'field': 'oid', 'invalid_values': []}, {'field': 'oid', 'invalid_values': ['U', 'U']},
    {'field': 'oid', 'invalid_values': [{}]}, {'field': 'oid', 'invalid_values': ['U'], 'index': True},
    {'field': 'oid', 'invalid_values': ['U'], 'index': -1},
    {'field': 'oid', 'invalid_bits': True}, {'field': 'oid', 'invalid_bits': 0},
    {'field': 'oid', 'invalid_bits': 8, 'index': 0},
])
def test_uncertainty_guard_rejects_ambiguous_or_cross_row_declarations(tmp_path, valid_mapping, guard):
    semantic = 'measurement@ztf:example.photometry.g.psf.mag.error'
    valid_mapping['mappings'][semantic] = ['objects#sigma']
    valid_mapping['transforms'] = {semantic: {'objects#sigma': {'uncertainty_guard': guard}}}
    with pytest.raises(MappingSchemaError):
        validate_mapping_file(write_yaml(tmp_path / 'mappings.yaml', valid_mapping))


def test_uncertainty_guard_is_rejected_on_an_ordinary_quantity(tmp_path, valid_mapping):
    semantic = next(iter(valid_mapping['mappings']))
    valid_mapping['transforms'] = {semantic: {'objects#oid': {'uncertainty_guard': {
        'field': 'oid', 'invalid_values': ['U'],
    }}}}
    with pytest.raises(MappingSchemaError, match='only on .error'):
        validate_mapping_file(write_yaml(tmp_path / 'mappings.yaml', valid_mapping))


def test_uncertainty_guard_can_use_ledgered_codes_but_not_another_payload_row(tmp_path, valid_mapping):
    semantic = 'measurement@ztf:example.photometry.g.psf.mag.error'
    valid_mapping['mappings'][semantic] = ['objects#sigma']
    valid_mapping['transforms'] = {semantic: {'objects#sigma': {'uncertainty_guard': {
        'field': 'quality', 'index': 0, 'invalid_values': ['U', 'X', 'Z'],
    }}}}
    write_yaml(tmp_path / 'unmapped_fields.yaml', {
        'broker': 'example', 'origin': 'ztf', 'unmapped': [{'objects#quality': {'reason': 'native code'}}],
    })
    path = write_yaml(tmp_path / 'mappings.yaml', valid_mapping)
    validate_mapping_file(path)
    valid_mapping['payloads']['other'] = {'path': '.', 'object_partition': {'mode': 'single'}}
    write_yaml(tmp_path / 'unmapped_fields.yaml', {
        'broker': 'example', 'origin': 'ztf', 'unmapped': [{'other#quality': {'reason': 'different row'}}],
    })
    with pytest.raises(MappingSchemaError, match='same payload row'):
        validate_mapping_file(write_yaml(path, valid_mapping))


@pytest.mark.parametrize('bit_test', [None, {}, {'mask': True}, {'mask': 0}, {'mask': -1},
                                    {'mask': 32.0}, {'mask': '32'}, {'mask': 32, 'default': False}])
def test_bit_test_requires_only_a_positive_integer_mask(tmp_path, valid_mapping, bit_test):
    semantic = next(iter(valid_mapping['mappings']))
    valid_mapping['transforms'] = {semantic: {'objects#oid': {'bit_test': bit_test}}}
    with pytest.raises(MappingSchemaError):
        validate_mapping_file(write_yaml(tmp_path / 'mappings.yaml', valid_mapping))


def test_bit_test_accepts_skip_null_but_not_a_transform_pipeline(tmp_path, valid_mapping):
    semantic = next(iter(valid_mapping['mappings']))
    spec = {'bit_test': {'mask': 32}, 'skip_null': True}
    valid_mapping['transforms'] = {semantic: {'objects#oid': spec}}
    path = write_yaml(tmp_path / 'mappings.yaml', valid_mapping)
    validate_mapping_file(path)
    spec['type'] = 'to_int'
    with pytest.raises(MappingSchemaError, match='standalone transform'):
        validate_mapping_file(write_yaml(path, valid_mapping))


@pytest.mark.parametrize(("guard", "message"), [
    ({"requires_match": {"field": "oid", "pattern": "["}}, "pattern must compile"),
    ({"requires_match": {"field": "other#oid", "pattern": ".+"}}, "row-relative"),
    ({"requires_match": {"field": "missing", "pattern": ".+"}}, "requires unknown raw field"),
    ({"requires_missing": ["other#oid"]}, "requires_missing must be"),
    ({"requires_missing": ["missing"]}, "requires unknown raw field"),
])
def test_mapping_guards_reject_bad_patterns_and_unowned_fields(tmp_path, valid_mapping, guard, message):
    semantic = "measurement@ztf:example.identity.source_id"
    valid_mapping["transforms"] = {semantic: {"objects#oid": guard}}
    with pytest.raises(MappingSchemaError, match=message):
        validate_mapping_file(write_yaml(tmp_path / "mappings.yaml", valid_mapping))
