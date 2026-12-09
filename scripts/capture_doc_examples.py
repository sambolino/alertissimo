#!/usr/bin/env python3
"""Capture live broker responses for the diversity documentation's running examples.

Read-only: it runs ordinary Alertissimo DSL programs (which only issue GET-style
queries to the brokers) and saves what came back. Run it from the repository root
on an up-to-date ``main``:

    PYTHONPATH=. python scripts/capture_doc_examples.py
    PYTHONPATH=. python scripts/capture_doc_examples.py --contrast <ZTF object ID>   # optional

Lasair needs LASAIR_ZTF_TOKEN / LASAIR_LSST_TOKEN in the environment or in .env;
without them Lasair programs are recorded as skipped and everything else still runs.

What it captures, each program in its own file so one failure never hides the rest:

1. SN 2023ixf in M101: a 10 arcsec cone at the TNS position through each ZTF broker,
   to *verify* the ZTF object ID rather than assume it.
2. For that ZTF ID and for the LSST object 170587117485817955: per broker, one program
   per product (crossmatch, classification, light curve, measurement, summary,
   summary features), plus multi-broker classification and a `confirm` example.
3. Optionally a contrast object given with --contrast (a known variable star or AGN).

Programs that don't validate or aren't runnable on a pair are recorded with their
exact diagnostic: that is evidence for the documentation too.

Output (default ./doc_captures/<UTC date>/):
    manifest.json          every program, its status and its file
    SUMMARY.md             a readable overview: IDs found, records per product, warnings
    <object>/<label>.json  the DSL, validation, semantic result and raw provider payloads
The documentation commits only a compact extract of a capture (see
``docs/diversity/evidence``); the full capture stays with whoever made it.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import traceback
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # python-dotenv is an Alertissimo dependency; tolerate its absence
    load_dotenv = None

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.orchestration.normalization.models import summary_object_identity

sys.path.insert(0, str(Path(__file__).resolve().parent / "evidence"))
from client_capture import jsonable  # noqa: E402  (serializes client objects such as ANTARES loci)

SN2023IXF = {"name": "SN 2023ixf", "ra": 210.910674, "dec": 54.311650, "radius": "10arcsec"}
LSST_OBJECT = "170587117485817955"
BROKERS = ("alerce", "fink", "lasair", "antares")
PRODUCTS = ("crossmatch", "classification", "lightcurve", "measurement", "summary", "summary.feature")
TOKENS = {("lasair", "ztf"): "LASAIR_ZTF_TOKEN", ("lasair", "lsst"): "LASAIR_LSST_TOKEN"}


def git_commit() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def dsl_version() -> int | None:
    try:
        from alertissimo.orchestration.ir.models import CURRENT_DSL_VERSION
        return int(CURRENT_DSL_VERSION)
    except Exception:
        return None


def separation_arcsec(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    a1, d1, a2, d2 = map(math.radians, (ra1, dec1, ra2, dec2))
    cos = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(a1 - a2)
    return math.degrees(math.acos(max(-1.0, min(1.0, cos)))) * 3600.0


def issue_text(validation) -> str:
    problem = validation.parse_error or validation.lowering_error
    if problem:
        return str(problem)
    issues = getattr(validation.semantic, "issues", ()) or ()
    return " | ".join(getattr(issue, "message", str(issue)) for issue in issues)


def payload_data(value):
    """Plain data for a payload; never silently a ``repr`` that looks like data."""
    try:
        return jsonable(value)
    except TypeError as exc:
        return {"__unserializable__": type(value).__name__, "error": str(exc)}


def raw_calls(result) -> list[dict]:
    calls = []
    for step in result.staged.execution.steps:
        for execution in step.executions:
            prov = execution.execution_provenance
            calls.append({
                "step_index": step.step_index,
                "broker": prov.broker,
                "origin": prov.origin,
                "endpoint": prov.endpoint,
                "params": payload_data(dict(prov.params)),
                "status": prov.status,
                "url": prov.url,
                "response_status_code": prov.response_status_code,
                "started_at": prov.started_at,
                "elapsed_ms": prov.elapsed_ms,
                "payload_fingerprint": prov.payload_fingerprint,
                "payload": payload_data(execution.payload),
            })
    return calls


def summarize(result) -> dict:
    portfolios = result.portfolios
    kinds = Counter(record.semantic_type for portfolio in portfolios for record in portfolio.records)
    identities = [summary_object_identity(portfolio) for portfolio in portfolios]
    warnings = []
    for step in result.run.steps:
        warnings.extend(str(w) for w in (getattr(step, "warnings", ()) or ()))
    return {
        "portfolios": len(portfolios),
        "identities": [list(identity) for identity in identities if identity],
        "records_by_type": dict(sorted(kinds.items())),
        "warnings": warnings,
    }


class Capture:
    def __init__(self, out: Path):
        self.out = out
        self.manifest: list[dict] = []

    def run(self, group: str, label: str, source: str, *, pair: tuple[str, str] | None = None) -> dict | None:
        entry = {"group": group, "label": label, "dsl": source, "file": f"{group}/{label}.json"}
        record = {"captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "alertissimo_commit": git_commit(), "dsl_version": dsl_version(), "dsl": source}
        print(f"  {group}/{label} ... ", end="", flush=True)
        token = TOKENS.get(pair) if pair else None
        if token and not os.environ.get(token):
            entry["status"] = record["status"] = "skipped"
            entry["reason"] = record["reason"] = f"{token} is not set"
            print("skipped (no token)")
            return self._save(entry, record)
        validation = validate_dsl(source, continue_from=None)
        record["validation"] = {"valid": validation.is_valid, "runnable": validation.is_runnable,
                                "diagnostic": issue_text(validation)}
        if not validation.is_runnable:
            entry["status"] = record["status"] = "not_runnable"
            entry["reason"] = record["reason"] = record["validation"]["diagnostic"]
            print("not runnable")
            return self._save(entry, record)
        try:
            result = execute_dsl(source, continue_from=None)
        except Exception as exc:  # provider outage, auth, or a real failure: keep the evidence
            entry["status"] = record["status"] = "error"
            entry["reason"] = record["reason"] = f"{type(exc).__name__}: {exc}"[:2000]
            record["traceback"] = traceback.format_exc()
            print(f"error ({type(exc).__name__})")
            return self._save(entry, record)
        record["status"] = entry["status"] = "ok"
        record["summary"] = entry["summary"] = summarize(result)
        record["result"] = result.to_dict()
        record["raw_calls"] = raw_calls(result)
        print(f"ok ({entry['summary']['portfolios']} portfolios)")
        saved = self._save(entry, record)
        saved["_result"] = result
        return saved

    def _save(self, entry: dict, record: dict) -> dict:
        path = self.out / entry["file"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=2, ensure_ascii=False, default=repr), encoding="utf-8")
        self.manifest.append(entry)
        return dict(entry)


def find_sn_id(capture: Capture) -> tuple[str | None, dict]:
    sn = SN2023IXF
    found: dict[str, list[dict]] = {}
    for broker in BROKERS:
        source = f"objects from ztf via {broker}\ninside ({sn['ra']}, {sn['dec']}, {sn['radius']})"
        outcome = capture.run("sn2023ixf", f"cone_{broker}", source, pair=(broker, "ztf"))
        result = outcome.get("_result") if outcome else None
        if result is None:
            continue
        hits = []
        for portfolio in result.portfolios:
            identity = summary_object_identity(portfolio)
            ra = dec = None
            for record in portfolio.records:
                if record.semantic_type.startswith("summary@"):
                    ra, dec = record.get("position.ra"), record.get("position.dec")
                    if ra is not None and dec is not None:
                        break
            hit = {"object_id": identity[1] if identity else None}
            if ra is not None and dec is not None:
                hit["separation_arcsec"] = round(separation_arcsec(sn["ra"], sn["dec"], float(ra), float(dec)), 3)
            hits.append(hit)
        found[broker] = hits
    votes = Counter(hit["object_id"] for hits in found.values() for hit in hits if hit["object_id"])
    chosen = votes.most_common(1)[0][0] if votes else None
    return chosen, {"found_by_broker": found, "votes": dict(votes), "chosen": chosen}


def capture_object(capture: Capture, group: str, object_id: str, survey: str) -> None:
    for broker in BROKERS:
        for product in PRODUCTS:
            source = f"objects {object_id} from {survey} via {broker}\nwith {product} via {broker}"
            capture.run(group, f"{broker}_{product.replace('.', '_')}", source, pair=(broker, survey))
    brokers = ", ".join(BROKERS)
    capture.run(group, "multi_classification",
                f"objects {object_id} from {survey} via {brokers}\nwith classification via {brokers}")
    capture.run(group, "multi_crossmatch",
                f"objects {object_id} from {survey} via {brokers}\nwith crossmatch via {brokers}")
    capture.run(group, "multi_confirm_supernova",
                f"objects {object_id} from {survey} via {brokers}\n"
                f"where classification.best.taxon = \"supernova\"\nconfirm by 2")


def write_summary(out: Path, manifest: list[dict], sn_info: dict) -> None:
    lines = ["# Documentation captures", "",
             f"Captured {datetime.now(timezone.utc).isoformat(timespec='seconds')} "
             f"at commit `{git_commit()}` (DSL version {dsl_version()}).", "",
             "## SN 2023ixf: ZTF object ID by broker (10 arcsec cone)", ""]
    for broker, hits in sn_info.get("found_by_broker", {}).items():
        described = ", ".join(f"{h['object_id']} ({h.get('separation_arcsec', '?')}\")" for h in hits) or "nothing"
        lines.append(f"- **{broker}:** {described}")
    lines += ["", f"Chosen ID: `{sn_info.get('chosen')}` (votes: {sn_info.get('votes')})", "",
              "## Programs", "", "| Group | Program | Status | Portfolios | Record types | Note |",
              "|---|---|---|---|---|---|"]
    for entry in manifest:
        summary = entry.get("summary") or {}
        types = ", ".join(f"{k} ×{v}" for k, v in (summary.get("records_by_type") or {}).items())
        note = entry.get("reason") or "; ".join(summary.get("warnings") or [])
        note = note.replace("|", "/").replace("\n", " ")[:220]
        lines.append(f"| {entry['group']} | {entry['label']} | {entry['status']} | "
                     f"{summary.get('portfolios', '')} | {types[:300]} | {note} |")
    (out / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture live examples for the diversity documentation.")
    parser.add_argument("--out", type=Path, default=Path("doc_captures"))
    parser.add_argument("--ztf-id", help="skip the SN 2023ixf cone and use this ZTF object ID")
    parser.add_argument("--contrast", help="optional contrast ZTF object ID (a known variable star or AGN)")
    args = parser.parse_args()
    if load_dotenv:
        load_dotenv()
    out = args.out / datetime.now(timezone.utc).strftime("%Y%m%d")
    out.mkdir(parents=True, exist_ok=True)
    capture = Capture(out)

    print("SN 2023ixf: verifying the ZTF object ID")
    if args.ztf_id:
        sn_id, sn_info = args.ztf_id, {"chosen": args.ztf_id, "note": "given with --ztf-id"}
    else:
        sn_id, sn_info = find_sn_id(capture)
    if sn_id:
        print(f"SN 2023ixf: capturing {sn_id}")
        capture_object(capture, "sn2023ixf", sn_id, "ztf")
    else:
        print("SN 2023ixf: no broker returned an object in the cone; pass --ztf-id to continue")

    print(f"LSST: capturing {LSST_OBJECT}")
    capture_object(capture, "lsst_" + LSST_OBJECT, LSST_OBJECT, "lsst")

    if args.contrast:
        print(f"Contrast: capturing {args.contrast}")
        capture_object(capture, "contrast_" + args.contrast, args.contrast, "ztf")

    manifest = [{k: v for k, v in entry.items() if k != "_result"} for entry in capture.manifest]
    (out / "manifest.json").write_text(json.dumps({"sn2023ixf": sn_info, "programs": manifest},
                                                  indent=2, ensure_ascii=False, default=repr), encoding="utf-8")
    write_summary(out, manifest, sn_info)
    counts = Counter(entry["status"] for entry in manifest)
    print(f"\nDone: {dict(counts)}. Results in {out}/ (see SUMMARY.md).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
