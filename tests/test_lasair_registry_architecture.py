from pathlib import Path

import yaml


REGISTRY = Path("alertissimo/data_layer/providers/lasair")
ENDPOINT_KEYS = {
    "path", "method", "description", "headers", "params", "output",
    "operation_types", "server_filters", "post_filter", "projection", "citations",
    "enabled", "note", "notes", "transport",
    "rate_limit", "rate_limit_source", "oldest_data_served", "oldest_data_served_source",
    "stream_retention", "stream_retention_source",
}
FORBIDDEN_ENDPOINT_KEYS = {
    "provides", "output_type", "capabilities", "binding", "input",
    "value_from", "required_bindings", "optional_bindings", "record_scope",
    "returns_science_data",
}
MAPPING_KEYS = {
    "broker", "origin", "description", "notes", "payloads", "mappings",
    "transforms",
}
LEGACY_MAPPING_KEYS = {
    "field", "availability", "transform", "filter_field", "filter_transform",
    "producer_field",
}


def load(origin: str, filename: str) -> dict:
    with (REGISTRY / origin / filename).open(encoding="utf-8") as stream:
        return yaml.safe_load(stream)


def test_endpoint_contracts_are_physical_operations() -> None:
    expected = {
        "lsst": {
            "object", "cone", "query", "sherlock_object", "sherlock_position", "latest_image_links", "topic",
        },
        "ztf": {
            "object", "objects", "lightcurves", "cone", "query",
            "sherlock_object", "sherlock_objects", "sherlock_position", "latest_image_links", "topic",
        },
    }
    expected_baseurl = {
        "lsst": "https://api.lasair.lsst.ac.uk",
        "ztf": "https://lasair-ztf.lsst.ac.uk",
    }

    for origin in ("lsst", "ztf"):
        document = load(origin, "endpoints.yaml")
        endpoints = document["endpoints"]
        names = set(endpoints)
        if origin == "ztf" and "streams" in names:
            expected[origin].add("streams")
        assert names == expected[origin]
        assert document["baseurl"] == expected_baseurl[origin]

        for name, endpoint in endpoints.items():
            assert set(endpoint) <= ENDPOINT_KEYS
            assert not set(endpoint) & FORBIDDEN_ENDPOINT_KEYS
            if name == "latest_image_links":
                assert endpoint["method"] == "python"
                assert endpoint["path"] == "alertissimo.data_layer.execution.transports.lasair_latest_image_links"
                assert endpoint["transport"]["fixed_params"]["survey"] == origin
            elif name == "topic":
                assert endpoint["transport"]["kind"] == "kafka"
                assert endpoint["transport"]["url"].endswith(":9092")
                assert endpoint["stream_retention_source"].startswith("https://")
            else:
                assert endpoint["method"] == "POST"
                assert endpoint["path"].startswith("/api/")
            assert endpoint["description"].strip()
            assert endpoint["output"]["type"]
            assert all("@" not in operation for operation in endpoint.get("operation_types", []))
            for specification in endpoint.get("params", {}).values():
                assert specification["description"].strip()
            for specification in endpoint.get("headers", {}).values():
                assert specification["description"].strip()
            assert set(endpoint.get("server_filters", [])) <= set(
                endpoint.get("params", {})
            )
            if name == "query":
                assert endpoint["projection"] == {
                    "supports_columns": True,
                    "param": "selected",
                }
                assert list(endpoint["params"]) == [
                    "selected", "tables", "conditions", "limit", "offset",
                ]
            else:
                assert endpoint["projection"] == {"supports_columns": False}


def test_recipe_owned_endpoints_retire_operation_tags() -> None:
    migrated = {
        "ztf": (
            "object", "objects", "lightcurves", "cone",
            "sherlock_object", "sherlock_objects",
        ),
        "lsst": ("object", "cone", "sherlock_object"),
    }
    for origin, names in migrated.items():
        endpoints = load(origin, "endpoints.yaml")["endpoints"]
        for name in names:
            assert "operation_types" not in endpoints[name]
        assert endpoints["query"]["operation_types"] == ["sql_query", "native_search"]
        assert endpoints["sherlock_position"]["operation_types"] == ["context_lookup"]


def test_mappings_use_minimal_payload_references() -> None:
    for origin in ("lsst", "ztf"):
        endpoints = load(origin, "endpoints.yaml")["endpoints"]
        document = load(origin, "mappings.yaml")
        assert set(document) <= MAPPING_KEYS
        payloads = document["payloads"]
        mappings = document["mappings"]
        mapped_refs = set()

        for payload in payloads.values():
            assert payload["endpoint"] in endpoints
            assert payload["path"] == "." or payload["path"].endswith(("[]", "{}"))
        for refs in mappings.values():
            assert isinstance(refs, list) and refs
            assert len(refs) == len(set(refs))
            for ref in refs:
                assert isinstance(ref, str) and ref.count("#") == 1
                assert ref.split("#", 1)[0] in payloads
                mapped_refs.add(ref)

        def visit(value: object) -> None:
            if isinstance(value, dict):
                assert not set(value) & LEGACY_MAPPING_KEYS
                for nested in value.values():
                    visit(nested)
            elif isinstance(value, list):
                for nested in value:
                    visit(nested)

        visit(mappings)
        transforms = document.get("transforms", {})
        for semantic_path, raw_transforms in transforms.items():
            assert semantic_path in mappings
            assert set(raw_transforms) <= set(mappings[semantic_path])

        unmapped = load(origin, "unmapped_fields.yaml")["unmapped"]
        unmapped_refs = {next(iter(entry)) for entry in unmapped}
        assert mapped_refs.isdisjoint(unmapped_refs)


def test_singleton_context_is_rooted_in_object_payload() -> None:
    for origin in ("lsst", "ztf"):
        document = load(origin, "mappings.yaml")
        payloads = document["payloads"]
        mappings = document["mappings"]
        assert "sherlock" not in payloads
        assert "tns" not in payloads
        assert not any(
            ref.startswith("sherlock#") or ref.startswith("tns#")
            for refs in mappings.values()
            for ref in refs
        )


def test_lsst_context_and_collection_mappings() -> None:
    document = load("lsst", "mappings.yaml")
    mappings = document["mappings"]
    transforms = document["transforms"]
    assert mappings["classification@sherlock:lasair.best.class"][0] == (
        "object#lasairData.sherlock.classification"
    )
    assert mappings["crossmatch@tns:lasair.identity.object_id"] == [
        "object#lasairData.TNS.name"
    ]
    assert "lightcurve@lsst:lasair.{filter}.points" not in mappings
    sherlock_classes = mappings[
        "crossmatch@{producer}:lasair.transient.classification.best.class"
    ]
    assert sherlock_classes == [
        "object#lasairData.sherlock.association_type",
        "sherlock_position_crossmatches#association_type",
        "sherlock_object_crossmatches#association_type",
    ]
    for band in ("J", "H", "K"):
        for suffix, raw_suffix in (("mag", ""), ("mag.error", "Err")):
            assert set(mappings[f"crossmatch@{{producer}}:lasair.photometry.{band}.{suffix}"]) == {
                f"sherlock_position_crossmatches#{band}{raw_suffix}",
                f"sherlock_object_crossmatches#{band}{raw_suffix}",
            }
    producer_transforms = transforms[
        "crossmatch@{producer}:lasair.provenance.producer.id"
    ]
    for raw_ref in (
        "object#lasairData.sherlock.catalogue_table_name",
        "sherlock_position_crossmatches#catalogue_table_name",
        "sherlock_object_crossmatches#catalogue_table_name",
    ):
        assert producer_transforms[raw_ref]["default"] == "unknown"


def test_ztf_context_collection_mappings_and_transforms() -> None:
    document = load("ztf", "mappings.yaml")
    mappings = document["mappings"]
    transforms = document["transforms"]
    payloads = document["payloads"]

    assert set(mappings["classification@sherlock:lasair.best.class"]) == {
        "query#classification",
        "object#sherlock.classification",
        "objects#sherlock.classification",
        "sherlock_position_classifications#_value.0",
        "sherlock_objects_classifications#_value.0",
        "sherlock_object_classifications#_value.0",
    }
    assert set(mappings["classification@sherlock:lasair.best.description"]) == {
        "query#description",
        "object#sherlock.description",
        "objects#sherlock.description",
        "sherlock_position_classifications#_value.1",
        "sherlock_objects_classifications#_value.1",
        "sherlock_object_classifications#_value.1",
    }
    assert payloads["sherlock_objects_classifications"] == {
        "endpoint": "sherlock_objects",
        "path": "classifications{}",
        "object_partition": {"mode": "field", "field": "_key"},
    }
    assert payloads["sherlock_objects_crossmatches"] == {
        "endpoint": "sherlock_objects",
        "path": "crossmatches[]",
        "object_partition": {"mode": "field", "field": "transient_object_id"},
    }
    assert payloads["sherlock_object_classifications"]["object_partition"] == {
        "mode": "field", "field": "_key"
    }
    assert payloads["sherlock_object_crossmatches"]["object_partition"] == {
        "mode": "field", "field": "transient_object_id"
    }
    assert not any(
        key.startswith("classification@sherlock:lasair.")
        and key.endswith(("identity.object_id", "subject.object_id", "target.object_id"))
        for key in mappings
    )
    assert not any(
        ref.endswith("#_key")
        for key, refs in mappings.items()
        if key.startswith("classification@sherlock:lasair.")
        for ref in refs
    )
    assert "classification@sherlock:lasair.description" not in mappings
    assert set(mappings["classification@tns:lasair.best.class"]) == {
        "object#TNS.type",
        "objects#TNS.type",
    }
    assert set(mappings["crossmatch@tns:lasair.identity.object_id"]) == {
        "object#TNS.name",
        "object#TNS.tns_name",
        "objects#TNS.name",
        "objects#TNS.tns_name",
    }
    assert payloads["objects_candidates"] == {
        "endpoint": "objects",
        "path": "[].candidates[]",
        "object_partition": {"mode": "root_field", "field": "objectId"},
    }
    assert "lightcurve@ztf:lasair.{filter}.points" not in mappings
    assert transforms["measurement@ztf:lasair.time.mjd"]["candidates#jd"][
        "type"
    ] == "jd_to_mjd"
    assert transforms["measurement@ztf:lasair.time.mjd"]["objects_candidates#jd"][
        "type"
    ] == "jd_to_mjd"
    assert transforms["measurement@ztf:lasair.photometry.{filter}"][
        "candidates#fid"
    ]["type"] == "value_map"
    assert transforms["measurement@ztf:lasair.photometry.{filter}"][
        "objects_candidates#fid"
    ]["type"] == "value_map"
    assert transforms["measurement@ztf:lasair.image_metrics.is_positive"][
        "candidates#isdiffpos"
    ]["type"] == "value_map"
    producer_transforms = transforms[
        "crossmatch@{producer}:lasair.provenance.producer.id"
    ]
    assert all(
        producer_transforms[raw_ref]["default"] == "unknown"
        for raw_ref in mappings["crossmatch@{producer}:lasair.provenance.producer.id"]
    )


def test_lasair_raw_field_ledgers_use_the_reviewed_reasons():
    reasons = {
        'bookkeeping', 'redundancy', 'unestablished meaning',
        'specialist detail: kept raw, mapped on request',
    }
    for origin in ('ztf', 'lsst'):
        ledger = load(origin, 'unmapped_fields.yaml')
        assert {entry['reason'] for row in ledger['unmapped'] for entry in row.values()} == reasons
