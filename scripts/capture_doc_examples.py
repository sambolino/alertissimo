#!/usr/bin/env python3
"""Capture live broker responses for the diversity documentation's running examples.

Read-only: it runs ordinary Alertissimo DSL programs (which only issue GET-style
queries to the brokers) and saves what came back. Run it from the repository root
on an up-to-date ``main``:

    PYTHONPATH=. python scripts/capture_doc_examples.py                  # documentation sets (default)
    PYTHONPATH=. python scripts/capture_doc_examples.py --with-anchors   # also every product per anchor and broker

Lasair needs LASAIR_ZTF_TOKEN / LASAIR_LSST_TOKEN in the environment or in .env;
without them Lasair programs are recorded as skipped and everything else still runs.

What it captures, each program in its own file so one failure never hides the rest:

1. Cones that *verify* object IDs instead of assuming them: SN 2023ixf in M101 on ZTF,
   and the quasar 3C 273 on both ZTF and Rubin (a non-transient contrast).
2. Cross-survey counterparts: the ZTF set matched against Rubin and the Rubin set against
   ZTF, through every broker that can supply positions; counterparts found join the sets.
3. One documentation set per survey (see SETS), and for each set: every broker's
   classification, crossmatch and light curve (ALeRCE also its summary with features),
   multi-broker classification and a `confirm by 2` for "supernova". Documentation
   examples filter these sets, so a result reads "keeps A, drops B".
4. With --with-anchors, the 9 December single-object programs again for both anchors.
5. Optionally a contrast object given with --contrast (a known variable star or AGN).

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
QUASAR_3C273 = {"name": "3C 273", "ra": 187.27791596, "dec": 2.05238857, "radius": "5arcsec"}
# Documentation sets: transients seen by both surveys, plus the anchors (SN 2023ixf on ZTF and
# AT 2026qhm on Rubin) and 3C 273 found by cone. Sources for each choice:
# - SN 2026gzf = ZTF26aaonmha, Type Ic-BL counterpart of EP 260321a with ZTF and LSST photometry (arXiv:2606.10011)
# - AT 2026pab = ZTF26abbrrpr, first detected by Rubin in z, reported from ZTF (TNS)
# - AT 2026ekf = Rubin 170032917163016282, followed by ZTF while fading (TNS AstroNote 2026-67)
# - Rubin 314003014107006318, a supernova with decade-long pre-explosion activity (arXiv:2606.10009)
SETS = {
    "ztf": {"ZTF26aaonmha": "SN 2026gzf", "ZTF26abbrrpr": "AT 2026pab"},
    "lsst": {LSST_OBJECT: "AT 2026qhm", "170032917163016282": "AT 2026ekf",
             "314003014107006318": "supernova with pre-explosion activity"},
}
# Brokers that can supply positions for a cross-survey match from each survey's set (DSL version 12).
MATCH_BROKERS = {"ztf": ("lasair", "fink"), "lsst": ("lasair", "alerce")}
OTHER = {"ztf": "lsst", "lsst": "ztf"}
SET_PRODUCTS = ("classification", "crossmatch", "lightcurve")  # ALeRCE adds summary.feature (its get_summary op)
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
        for key, build in (("summary", summarize), ("result", lambda r: r.to_dict()), ("raw_calls", raw_calls)):
            try:
                record[key] = build(result)
            except Exception as exc:  # a value the capture can't serialize must not stop the run
                record[key] = None
                record.setdefault("serialization_errors", []).append(f"{key}: {type(exc).__name__}: {exc}"[:500])
        entry["summary"] = record["summary"] or {"portfolios": len(result.portfolios)}
        if record.get("serialization_errors"):
            entry["reason"] = "; ".join(record["serialization_errors"])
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
    return find_id(capture, SN2023IXF, "ztf", "sn2023ixf")


def find_id(capture: Capture, target: dict, survey: str, group: str) -> tuple[str | None, dict]:
    sn = target
    found: dict[str, list[dict]] = {}
    for broker in BROKERS:
        source = f"objects from {survey} via {broker}\ninside ({sn['ra']}, {sn['dec']}, {sn['radius']})"
        outcome = capture.run(group, f"cone_{survey}_{broker}" if group != "sn2023ixf" else f"cone_{broker}",
                              source, pair=(broker, survey))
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
            source = f"objects {object_id} from {survey} via {broker}\nfetch {product} via {broker}"
            capture.run(group, f"{broker}_{product.replace('.', '_')}", source, pair=(broker, survey))
    brokers = ", ".join(BROKERS)
    capture.run(group, "multi_classification",
                f"objects {object_id} from {survey} via {brokers}\nfetch classification via {brokers}")
    capture.run(group, "multi_crossmatch",
                f"objects {object_id} from {survey} via {brokers}\nfetch crossmatch via {brokers}")
    capture.run(group, "multi_confirm_supernova",
                f"objects {object_id} from {survey} via {brokers}\n"
                f"fetch classification via {brokers}\nconfirm by 2 where classification.best.taxon = \"supernova\"")


def counterparts(outcome: dict | None, survey: str) -> list[str]:
    """Object IDs of the other survey that a cross-survey match kept."""
    result = outcome.get("_result") if outcome else None
    found = []
    for portfolio in (result.portfolios if result is not None else ()):
        for record in portfolio.records:
            if record.semantic_type.startswith(f"summary@{OTHER[survey]}:"):
                object_id = record.get("identity.object_id")
                if object_id is not None and str(object_id) not in found:
                    found.append(str(object_id))
    return found


def capture_sets(capture: Capture, sets: dict[str, dict[str, str]]) -> dict:
    """Cross-survey matches first (their counterparts join the other set), then every set program."""
    info: dict = {"matches": {}}
    for survey in ("ztf", "lsst"):
        ids = ", ".join(sets[survey])
        for broker in MATCH_BROKERS[survey]:
            label = f"match_{survey}_to_{OTHER[survey]}_via_{broker}"
            source = f"objects {ids} from {survey} via {broker}\nmatch from {OTHER[survey]} via {broker} on position inside 1arcsec"
            outcome = capture.run("sets", label, source, pair=(broker, OTHER[survey]))
            found = counterparts(outcome, survey)
            info["matches"][label] = found
            for object_id in found:
                sets[OTHER[survey]].setdefault(object_id, f"counterpart from {label}")
    for survey in ("ztf", "lsst"):
        ids = ", ".join(sets[survey])
        group = f"set_{survey}"
        for broker in BROKERS:
            products = SET_PRODUCTS + (("summary.feature",) if broker == "alerce" else ())
            for product in products:
                capture.run(group, f"{broker}_{product.replace('.', '_')}",
                            f"objects {ids} from {survey} via {broker}\nfetch {product} via {broker}",
                            pair=(broker, survey))
        brokers = ", ".join(BROKERS)
        capture.run(group, "multi_classification",
                    f"objects {ids} from {survey} via {brokers}\nfetch classification via {brokers}")
        capture.run(group, "multi_confirm_supernova",
                    f"objects {ids} from {survey} via {brokers}\n"
                    f"fetch classification via {brokers}\nconfirm by 2 where classification.best.taxon = \"supernova\"")
    info["sets"] = sets
    return info


def write_summary(out: Path, manifest: list[dict], sn_info: dict, set_info: dict | None = None) -> None:
    lines = ["# Documentation captures", "",
             f"Captured {datetime.now(timezone.utc).isoformat(timespec='seconds')} "
             f"at commit `{git_commit()}` (DSL version {dsl_version()}).", "",
             "## SN 2023ixf: ZTF object ID by broker (10 arcsec cone)", ""]
    for broker, hits in sn_info.get("found_by_broker", {}).items():
        described = ", ".join(f"{h['object_id']} ({h.get('separation_arcsec', '?')}\")" for h in hits) or "nothing"
        lines.append(f"- **{broker}:** {described}")
    lines += ["", f"Chosen ID: `{sn_info.get('chosen')}` (votes: {sn_info.get('votes')})", ""]
    if set_info:
        lines += ["## Documentation sets", ""]
        for survey, members in set_info.get("sets", {}).items():
            lines.append(f"- **{survey}:** " + ", ".join(f"`{object_id}` ({name})" for object_id, name in members.items()))
        lines += ["", "Cross-survey counterparts kept by each match:", ""]
        for label, found in set_info.get("matches", {}).items():
            lines.append(f"- {label}: " + (", ".join(f"`{object_id}`" for object_id in found) or "none"))
        lines.append("")
    lines += [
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
    parser.add_argument("--with-anchors", action="store_true",
                        help="also capture every product per broker for SN 2023ixf and AT 2026qhm")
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
    sets = {survey: dict(members) for survey, members in SETS.items()}
    if sn_id:
        sets["ztf"] = {sn_id: "SN 2023ixf", **sets["ztf"]}
    else:
        print("SN 2023ixf: no broker returned an object in the cone; pass --ztf-id to include it")
    print("3C 273: verifying the ZTF and Rubin object IDs")
    for survey in ("ztf", "lsst"):
        quasar_id, _ = find_id(capture, QUASAR_3C273, survey, "quasar_3c273")
        if quasar_id:
            sets[survey].setdefault(quasar_id, "3C 273")
    print("Documentation sets: matches, then every set program")
    set_info = capture_sets(capture, sets)

    if args.with_anchors:
        if sn_id:
            print(f"SN 2023ixf: capturing {sn_id}")
            capture_object(capture, "sn2023ixf", sn_id, "ztf")
        print(f"LSST: capturing {LSST_OBJECT}")
        capture_object(capture, "lsst_" + LSST_OBJECT, LSST_OBJECT, "lsst")

    if args.contrast:
        print(f"Contrast: capturing {args.contrast}")
        capture_object(capture, "contrast_" + args.contrast, args.contrast, "ztf")

    manifest = [{k: v for k, v in entry.items() if k != "_result"} for entry in capture.manifest]
    (out / "manifest.json").write_text(json.dumps({"sn2023ixf": sn_info, "sets": set_info, "programs": manifest},
                                                  indent=2, ensure_ascii=False, default=repr), encoding="utf-8")
    write_summary(out, manifest, sn_info, set_info)
    counts = Counter(entry["status"] for entry in manifest)
    print(f"\nDone: {dict(counts)}. Results in {out}/ (see SUMMARY.md).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
