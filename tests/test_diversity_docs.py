"""Contracts for the diversity documentation (docs/diversity).

Every fenced ``dsl`` block must validate and be runnable against the current code,
unless the line before it marks an intended failure::

    <!-- dsl-check: expect-error "fragment of the expected diagnostic" -->

Generated tables must match the provider mappings, and the committed evidence
extract must stay well formed.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

pytest.importorskip("lark")
pytest.importorskip("pydantic")

from alertissimo.api import validate_dsl  # noqa: E402
from alertissimo.data_layer.representations import InternalPortfolioId, InternalRecordId, Portfolio, SemanticRecord  # noqa: E402
from alertissimo.orchestration.normalization.predicate import evaluate_portfolio_predicate_truth  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs" / "diversity"
BLOCK = re.compile(r"(?:<!-- dsl-check: expect-error \"(?P<expect>[^\"]+)\" -->\n)?```dsl\n(?P<source>.*?)```", re.S)


def dsl_blocks():
    for path in sorted(DOCS.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        for match in BLOCK.finditer(text):
            line = text.count("\n", 0, match.start("source")) + 1
            yield pytest.param(match["source"], match["expect"], id=f"{path.name}:{line}")


def diagnostic(validation) -> str:
    return str(validation.parse_error or validation.lowering_error or validation.semantic)


@pytest.mark.parametrize("source, expect", list(dsl_blocks()))
def test_documented_programs(source, expect):
    validation = validate_dsl(source, continue_from=None)
    if expect is None:
        assert validation.is_runnable, diagnostic(validation)
    else:
        assert not validation.is_runnable, "expected a documented failure"
        assert expect in diagnostic(validation)


@pytest.mark.parametrize("name", ["crossmatch.md", "classification.md", "measurement.md"])
def test_documents_keep_their_worked_examples(name):
    text = (DOCS / name).read_text(encoding="utf-8")
    assert len(BLOCK.findall(text)) >= 10


def test_generated_tables_match_mappings():
    spec = importlib.util.spec_from_file_location("diversity_tables", ROOT / "scripts" / "diversity_tables.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["diversity_tables"] = module
    spec.loader.exec_module(module)
    assert module.main(["--check"]) == 0


def test_evidence_extract_is_well_formed():
    files = sorted((DOCS / "evidence").glob("*.json"))
    assert {path.stem.rsplit("-", 1)[-1] for path in files} >= {"crossmatch", "classification", "measurement"}
    for path in files:
        evidence = json.loads(path.read_text(encoding="utf-8"))
        assert evidence["captured_at"] and evidence["alertissimo_commit"]
        for obj in evidence["objects"].values():
            for name, program in obj["programs"].items():
                assert program["dsl"] and program["status"] in {"ok", "not_runnable", "error", "skipped"}, name
                for record in program["records"]:
                    assert record["count"] >= 1 and record["semantic_type"]


@pytest.mark.parametrize("doc,target,program,condition", [
    ("classification", "sn2023ixf", "lasair_classification",
     'count(classification@tns:lasair where best.taxon = "snii") >= 1'),
    ("crossmatch", "lsst_170587117485817955", "lasair_crossmatch",
     'count(crossmatch@desi:lasair where separation.total < 2 and classification.assessment.catalogue.class = "galaxy") >= 1'),
])
def test_documented_counts_hold_on_the_capture(doc, target, program, condition):
    evidence = json.loads((DOCS / "evidence" / f"2026-12-09-{doc}.json").read_text())
    capture = evidence["objects"][target]["programs"][program]
    records = [item for item in capture["records"] for _ in range(item["count"])]
    portfolio = Portfolio(InternalPortfolioId(target), tuple(
        SemanticRecord(InternalRecordId(f"record:{index}"), record["semantic_type"], record["fields"])
        for index, record in enumerate(records)
    ))
    # The archived capture predates the v47 retrieval verb.
    source = capture["dsl"].replace("\nwith ", "\nfetch ")
    validation = validate_dsl(source.rstrip() + "\nfilter " + condition, continue_from=None)
    assert validation.is_runnable, diagnostic(validation)
    assert evaluate_portfolio_predicate_truth(portfolio, validation.compilation.workflow.steps[-1].condition) is True


def test_documentation_set_tallies_support_the_negative_forced_flux_example():
    evidence = json.loads((DOCS / "evidence" / "2026-12-12-measurement.json").read_text(encoding="utf-8"))
    tallies = evidence["objects"]["set_lsst"]["programs"]["lasair_lightcurve"]["tallies"]
    negative_z = {obj: tally["negative_forced"].get("z", 0) for obj, tally in tallies.items()}
    assert {obj for obj, n in negative_z.items() if n} == {"170587117485817955", "314003014107006318"}


def test_documentation_set_confirmations_match_the_classification_evidence():
    evidence = json.loads((DOCS / "evidence" / "2026-12-12-classification.json").read_text(encoding="utf-8"))
    sets = evidence["objects"]
    assert sets["set_ztf"]["programs"]["multi_confirm_supernova"]["confirmed"] == [
        "ZTF26aahjpbx", "ZTF26aaonmha", "ZTF26abbrrpr"]
    assert sets["set_lsst"]["programs"]["multi_confirm_supernova"]["confirmed"] == [
        "170032917163016282", "170503521580875964", "170587117485817955"]
    sherlock = {record["object"]: record["fields"]["best.class"]
                for record in sets["set_lsst"]["programs"]["multi_classification"]["records"]
                if record["semantic_type"] == "classification@sherlock:lasair"}
    assert sherlock["314003014107006318"] == "NT"


def test_documentation_set_crossmatches_match_the_evidence():
    evidence = json.loads((DOCS / "evidence" / "2026-12-12-crossmatch.json").read_text(encoding="utf-8"))
    ztf = evidence["objects"]["set_ztf"]["programs"]
    vsx = {record["object"] for record in ztf["alerce_crossmatch"]["records"]
           if record["semantic_type"] == "crossmatch@vsx:alerce"}
    assert vsx == {"ZTF20aaywnna"}
    tns = {record["object"]: record["fields"]["identity.object_id"] for record in ztf["lasair_crossmatch"]["records"]
           if record["semantic_type"] == "crossmatch@tns:lasair"}
    assert tns["ZTF26aaonmha"] == "2018mtl" and tns["ZTF20aaywnna"] == "2019cgu"
