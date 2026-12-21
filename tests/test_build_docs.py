"""Contracts for the static documentation builder (scripts/build_docs.py)."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

pytest.importorskip("markdown")
pytest.importorskip("pygments")

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("build_docs", ROOT / "scripts" / "build_docs.py")
build_docs = importlib.util.module_from_spec(SPEC)
sys.modules["build_docs"] = build_docs
SPEC.loader.exec_module(build_docs)


def make_config(tmp_path: Path, documents: list[dict], vendor: bytes = b"mermaid") -> Path:
    output = tmp_path / "html"
    (output / "vendor").mkdir(parents=True)
    (output / "vendor" / "mermaid.js").write_bytes(vendor)
    config = {
        "site_title": "Test docs",
        "repository_url": "https://example.org/repo/blob/main",
        "output": str(output),
        "theme": "docs/_theme",
        "mermaid": {"file": "vendor/mermaid.js", "sha256": hashlib.sha256(b"mermaid").hexdigest()},
        "documents": documents,
    }
    path = tmp_path / "build.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return path


@pytest.fixture
def sample(tmp_path):
    """A temporary Markdown document inside the repository tree, removed afterwards."""
    source = ROOT / "docs" / f"_test_build_docs_{tmp_path.name}.md"
    yield source
    source.unlink(missing_ok=True)


def render(sample: Path, tmp_path: Path, text: str) -> str:
    sample.write_text(text, encoding="utf-8")
    relative = sample.relative_to(ROOT).as_posix()
    config = build_docs.load_config(make_config(tmp_path, [
        {"source": relative, "output": "sample.html", "title": "Sample", "group": "Test"},
        {"source": "docs/dsl_collections.md", "output": "collections.html", "title": "Collections", "group": "Test"},
    ]))
    assert build_docs.run(config, check=False) == []
    return (config.output / "sample.html").read_text(encoding="utf-8")


def test_committed_html_is_current():
    config = build_docs.load_config(build_docs.DEFAULT_CONFIG)
    assert build_docs.run(config, check=True) == []


def test_build_is_deterministic():
    config = build_docs.load_config(build_docs.DEFAULT_CONFIG)
    assert build_docs.build(config) == build_docs.build(config)


def test_callouts_split_merged_blockquotes(sample, tmp_path):
    page = render(sample, tmp_path, (
        "# T\n\n> **Note** First.\n\n> **Limitation:** Second.\n\n"
        "> **For astronomers**\n> Third.\n\n> Still part of the astronomers box.\n\n"
        "Ordinary text.\n\n> A plain quote.\n"
    ))
    assert '<aside class="callout note"><p class="callout-title">Note</p><p>First.</p>' in page
    assert '<aside class="callout limitation"><p class="callout-title">Limitation</p><p>Second.</p>' in page
    astronomers = page.split('<details class="callout for-astronomers"><summary>For astronomers</summary>', 1)[1]
    assert "Still part of the astronomers box." in astronomers.split("</details>", 1)[0]
    assert "<blockquote>\n<p>A plain quote.</p>" in page


def test_tables_scroll_including_inside_callouts(sample, tmp_path):
    page = render(sample, tmp_path, (
        "# T\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
        "> **For astronomers**\n>\n> | c | d |\n> |---|---|\n> | 3 | 4 |\n"
    ))
    assert page.count('<div class="table-wrap"><table>') == 2


def test_code_highlighting_and_mermaid(sample, tmp_path):
    page = render(sample, tmp_path, (
        "# T\n\n```dsl\nobjects from ztf via alerce\nwhere classification@snn:fink.contest.SNIa.nonIa.probability > 0.8\n```\n\n"
        "```mermaid\nflowchart LR\n  A --> B\n```\n\n```nosuchlanguage\nplain\n```\n"
    ))
    assert '<div class="code-block" data-lang="dsl">' in page
    assert '<span class="k">objects</span>' in page
    assert '<span class="nd">@snn:fink</span>' in page
    assert '<pre class="mermaid">flowchart LR\n  A --&gt; B\n</pre>' in page
    assert 'src="vendor/mermaid.js"' in page
    assert 'data-lang="nosuchlanguage"' in page


def test_pages_without_diagrams_do_not_load_mermaid(sample, tmp_path):
    page = render(sample, tmp_path, "# T\n\nNo diagrams here.\n")
    assert "mermaid" not in page


def test_links_are_rewritten(sample, tmp_path):
    page = render(sample, tmp_path, (
        "# T\n\n[a](dsl_collections.md#quantifiers) [b](../alertissimo/api.py) "
        "[c](https://example.com/x.md) [d](#t) [e](missing_file.md)\n"
    ))
    assert 'href="collections.html#quantifiers"' in page
    assert 'href="https://example.org/repo/blob/main/alertissimo/api.py"' in page
    assert 'href="https://example.com/x.md"' in page
    assert 'href="#t"' in page
    assert 'href="missing_file.md"' in page


def test_check_mode_reports_drift_and_extra_pages(sample, tmp_path):
    render(sample, tmp_path, "# T\n\nOriginal.\n")
    config = build_docs.load_config(tmp_path / "build.yaml")
    assert build_docs.run(config, check=True) == []
    sample.write_text("# T\n\nChanged.\n", encoding="utf-8")
    (config.output / "orphan.html").write_text("old\n", encoding="utf-8")
    problems = build_docs.run(config, check=True)
    assert "out of date: sample.html" in problems
    assert "not produced by the current configuration: orphan.html" in problems
    assert build_docs.run(config, check=False) == []
    assert not (config.output / "orphan.html").exists()
    assert build_docs.run(config, check=True) == []


def test_vendor_checksum_is_enforced(tmp_path):
    config = build_docs.load_config(make_config(tmp_path, [], vendor=b"tampered"))
    problems = build_docs.run(config, check=True)
    assert any("checksum mismatch" in problem for problem in problems)


@pytest.mark.parametrize("entry, message", [
    ({"source": "docs/nope.md", "output": "a.html", "title": "A", "group": "G"}, "source not found"),
    ({"source": "README.md", "output": "index.html", "title": "A", "group": "G"}, "output must be"),
    ({"source": "README.md", "output": "a.html", "title": "", "group": "G"}, "non-empty 'title'"),
    ({"source": "README.md", "output": "a.html", "title": "A", "group": "G", "extra": 1}, "unknown keys"),
])
def test_configuration_errors(tmp_path, entry, message):
    with pytest.raises(build_docs.BuildError, match=message):
        build_docs.load_config(make_config(tmp_path, [entry]))


def test_main_check_exit_code_on_stale_output(sample, tmp_path):
    render(sample, tmp_path, "# T\n")
    sample.write_text("# Changed\n", encoding="utf-8")
    assert build_docs.main(["--check", "--config", str(tmp_path / "build.yaml")]) == 1
    assert build_docs.main(["--config", str(tmp_path / "build.yaml")]) == 0
    assert build_docs.main(["--check", "--config", str(tmp_path / "build.yaml")]) == 0


def test_provider_limits_audit_renders_state_and_html_without_editing_the_checkout():
    import json
    from scripts import audit_classifiers, provider_limits

    original = provider_limits.STATE.read_text()
    state = json.loads(original)
    state["alerce/lsst/query_objects"] = {
        "status": "unavailable", "date": "2026-12-14", "observed": "Probe unavailable.",
        "failure": "HTTP 503",
        "last_verified": {"date": "2026-12-13", "observed": "Controlled verification."},
    }
    changes = audit_classifiers.limit_files(state)
    assert set(changes) == {"docs/limits-audit.json", "docs/limits.md", "docs/html/limits.html"}
    assert ("Unavailable (2026-12-14). Probe unavailable. Failure class: HTTP 503. "
            "Last verified (2026-12-13). Controlled verification.") in changes["docs/html/limits.html"]
    limits = changes["docs/limits.md"]
    assert "200 × 3 = 600 object rows per paginated execution" in limits
    assert limits.count("1000 × 3 = 3000 object rows per paginated execution") == 3
    assert limits.count("Run-wide evidence budgets") == 1
    assert limits.count("Provider iterator, local ceiling of 3000 loci") == 4
    assert "Minimum batch interval 900 seconds" in limits
    assert "Maximum 100 watched objects" in limits
    assert "| `query` | object | Rate limit | 100 calls per hour" in limits
    assert "| `query` | object | Batch size | `conditions` = 100" in limits
    assert "| `objects` | alert | Oldest data served | 2019-11-01" in limits
    assert "| `sources` | alert | Data availability | Database updated in real time" in limits
    assert "maintainer runs or approves the Documentation pages workflow" in limits
    assert provider_limits.STATE.read_text() == original
    assert "Controlled verification." not in provider_limits.PAGE.read_text()


def test_provider_limits_render_observed_availability_with_failures_visible():
    from scripts.provider_limits import render

    run = {
        "night": "2026-12-14", "started_at_utc": "2026-12-15T04:00:00+00:00",
        "interval_seconds": 900, "cone": {"ra": 1.0, "dec": 2.0, "radius": 300.0},
        "routes": {"fink/ztf/latests": {"selection": "SN candidate", "samples": [
            {"status": "ok", "lag_seconds": 123, "newest_detection_utc": "2026-12-15T03:57:57+00:00"},
            {"status": "unavailable", "failure": "Timeout"},
        ]}},
    }
    page = render({"data_availability": {"ztf": run}})
    assert "ZTF observing night of 2026-12-14" in page
    assert "`fink/ztf/latests` | SN candidate | 1/2 | 2026-12-15T03:57:57+00:00 | no new detection during the run | 1 unavailable" in page

    samples = run["routes"]["fink/ztf/latests"]["samples"]
    samples.extend([
        {"status": "ok", "lag_seconds": 9999, "newest_detection_utc": samples[0]["newest_detection_utc"]},
        {"status": "ok", "lag_seconds": 180, "newest_detection_utc": "2026-12-15T04:12:00+00:00"},
        {"status": "ok", "lag_seconds": 420, "newest_detection_utc": "2026-12-15T04:23:00+00:00"},
    ])
    assert "5.0 typical, 7.0 longest (2 first appearances)" in render({"data_availability": {"ztf": run}})

    run["routes"]["lasair/ztf/query"] = {"selection": "20 objects", "samples": [
        {"status": "unavailable", "failure": "Timeout"}, {"status": "unavailable", "failure": "Timeout"},
    ]}
    assert "`lasair/ztf/query` | 20 objects | 0/2 | — | not measured | 2 unavailable" in render(
        {"data_availability": {"ztf": run}})


def test_unmapped_fields_page_matches_the_ledgers():
    from scripts import unmapped_fields

    page = unmapped_fields.render()
    assert unmapped_fields.PAGE.read_text(encoding="utf-8") == page
    for path, data, entries in unmapped_fields.ledgers():
        name = unmapped_fields.pair_name(data["broker"], data["origin"])
        assert f"### {name}" in page
        assert f"{len(entries):,} fields." in page
    assert "<https://" in page and "fields on ANTARES/Rubin, ANTARES/ZTF" in page
