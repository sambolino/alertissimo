"""Collection structure is retained without changing existing scalar paths."""

import pytest

from alertissimo.data_layer.semantic_model import SemanticPathModel


@pytest.fixture(scope="module")
def paths():
    return SemanticPathModel.from_ontology()


@pytest.mark.parametrize("collection,leaf", [
    ("points", "photometry.{filter}.psf.mag"),
    ("forced_photometry_points", "forced_photometry.{filter}.psf.flux"),
    ("magnitude_rate_points", "time.mjd"),
    ("color_points", "time.mjd"),
    ("feature_vector_points", "time.mjd"),
])
def test_real_lightcurve_arrays_keep_their_element_roots(paths, collection, leaf):
    prefix = f"lightcurve@ztf:fink.{collection}"
    assert paths.array_boundaries(f"{prefix}.{leaf}") == (prefix,)
    assert paths.is_valid_element_path(prefix, leaf)
    assert paths.is_valid(f"{prefix}.{leaf}")
    assert not paths.is_valid_element_path(prefix, f"lightcurve.{collection}.{leaf}")
    assert not paths.is_valid_element_path(prefix, f"measurement@ztf:fink.{leaf}")
    assert not paths.is_valid_element_path(prefix, "")


def test_scalar_and_unknown_paths_are_not_arrays(paths):
    assert paths.array_boundaries("measurement@ztf:fink.time.mjd") == ()
    assert paths.array_boundaries("lightcurve@ztf:fink.not_declared") == ()
    assert not paths.is_valid_element_path("lightcurve.time", "mjd")
    assert not paths.is_valid_element_path("lightcurve@@fink.points", "time.mjd")
    assert not paths.is_valid_element_path("lightcurve@:fink.points", "time.mjd")


def test_parameter_scopes_do_not_leak_from_generic_field_fallbacks(paths):
    assert paths.parameter_scopes("classification.assessment.{output}.probability") == (
        ("classification.assessment.{output}", "output"),
    )
    assert paths.parameter_scopes("measurement.forced_photometry.{filter}.psf.mag") == (
        ("measurement.forced_photometry.{filter}", "filter"),
    )
    assert paths.array_boundaries("classification.assessment.{output}.probability") == ()
    assert paths.parameter_domain("classification.assessment.{output}", "ztf") is None


@pytest.mark.parametrize("prefix", [
    "photometry", "measurement.photometry", "summary.photometry",
    "lightcurve.points.photometry", "lightcurve.forced_photometry_points.forced_photometry",
])
def test_referenced_and_projected_domains_retain_the_origin_not_observed_bands(paths, prefix):
    parameter = f"{prefix}.{{filter}}"
    assert paths.parameter_domain(parameter, "ztf") == ("g", "r", "i")
    assert paths.parameter_domain(parameter, "lsst") == ("u", "g", "r", "i", "z", "y")
    assert paths.parameter_domain(parameter, "unrecognized") is None


def test_ordered_reader_keeps_repeated_refs_nested_arrays_and_parameter_scopes(tmp_path):
    source = tmp_path / "ontology.yaml"
    source.write_text("""<one>:
  [first]:
<two>:
  [second]:
<sample>:
  <outer>:
    type: array
    items:
      $ref: <_one>
      $ref: <_two>
      <inner>:
        type: array
        items:
          <{filter}>:
            domains:
              ztf: [g, r]
            [value]:
  <other>:
    <{filter}>:
      domains:
        ztf: [i]
      [value]:
<portfolio>:
  $refs: <sample>@{producer}:{channel}
""")
    model = SemanticPathModel.from_ontology(source)
    for leaf in ("first", "second"):
        assert model.is_valid(f"sample@test.outer.{leaf}")
        assert model.is_valid_element_path("sample.outer", leaf)
    assert not model.is_valid("sample@test.outer.items.first")
    assert model.array_boundaries("sample.outer.inner.{filter}.value") == (
        "sample.outer", "sample.outer.inner",
    )
    assert model.parameter_domain("sample.outer.inner.{filter}", "ztf") == ("g", "r")
    assert model.parameter_domain("sample.other.{filter}", "ztf") == ("i",)
    assert model.parameter_scopes("sample.outer.inner.{filter}.value") == (
        ("sample.outer.inner.{filter}", "filter"),
    )


@pytest.mark.parametrize("declaration", [
    "domains:\n    ztf: []", "domains:\n    ztf: [g, g]",
    "domains:\n    ztf: [g,,r]", "domains:\n    ztf: [0]",
    "domains:\n    ztf: g", "domains:\n    ztf: [g]\n    ztf: [r]",
    "domains:",
])
def test_invalid_domain_declarations_are_rejected_at_eof_and_before_next_node(tmp_path, declaration):
    for suffix in ("", "\n<next>:\n  [value]:\n"):
        source = tmp_path / "ontology.yaml"
        source.write_text(f"<{{filter}}>:\n  {declaration}\n{suffix}")
        with pytest.raises(ValueError, match="domains"):
            SemanticPathModel.from_ontology(source)


def test_domain_cannot_be_attached_to_an_ordinary_container(tmp_path):
    source = tmp_path / "ontology.yaml"
    source.write_text("<ordinary>:\n  domains:\n    ztf: [g]\n")
    with pytest.raises(ValueError, match="path parameter"):
        SemanticPathModel.from_ontology(source)


def test_collection_ir_path_cache_tracks_resolved_path_and_bytes(tmp_path, monkeypatch):
    import os
    from alertissimo.data_layer.semantic_model import semantic_paths
    from alertissimo.orchestration.ir import predicates

    source = tmp_path / "ontology.yaml"
    original = "<sample>:\n  [first]:\n<portfolio>:\n  $refs: <sample>@{producer}:{channel}\n"
    source.write_text(original)
    monkeypatch.setattr(semantic_paths, "ONTOLOGY_PATH", source)
    first = predicates._collection_paths()
    assert first.is_scalar_path("sample.first")
    assert not first.is_scalar_path("sample.other")
    with monkeypatch.context() as patch:
        patch.setattr(SemanticPathModel, "from_ontology", lambda *a, **k: pytest.fail("cache hit re-parsed ontology"))
        assert predicates._collection_paths() is first
        patch.setattr(semantic_paths, "ONTOLOGY_PATH", source.parent / "." / source.name)
        assert predicates._collection_paths() is first
    stat = source.stat()
    source.write_text(original.replace("[first]", "[other]"))
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert source.stat().st_size == stat.st_size and source.stat().st_mtime_ns == stat.st_mtime_ns
    changed = predicates._collection_paths()
    assert changed is not first
    assert changed.is_scalar_path("sample.other")
    assert not changed.is_scalar_path("sample.first")
    assert first.is_scalar_path("sample.first")  # Prior cached revisions remain unchanged.
    other = tmp_path / "same-bytes-other-path.yaml"
    other.write_bytes(source.read_bytes())
    monkeypatch.setattr(semantic_paths, "ONTOLOGY_PATH", other)
    assert predicates._collection_paths() is not changed


def test_collection_ir_cache_parses_the_hashed_snapshot_not_a_second_read(tmp_path, monkeypatch):
    from alertissimo.data_layer.semantic_model import semantic_paths
    from alertissimo.orchestration.ir import predicates
    from pathlib import Path

    source = tmp_path / "ontology.yaml"
    source.write_text("<sample>:\n  [first]:\n<portfolio>:\n  $refs: <sample>@{producer}:{channel}\n")
    monkeypatch.setattr(semantic_paths, "ONTOLOGY_PATH", source)
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: pytest.fail("ontology snapshot read twice"))
    assert predicates._collection_paths().is_scalar_path("sample.first")
