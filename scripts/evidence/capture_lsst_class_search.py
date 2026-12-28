#!/usr/bin/env python3
"""Capture how ALeRCE, Fink and Lasair answer "the latest LSST supernovae".

The question is whether each broker can search LSST objects by class and return the
newest first, and how its answer relates to the class Alertissimo reads for that broker
(its headline class). Read-only. It writes to a timestamped directory under /tmp unless
--out is given, and refuses a non-empty one:

    python scripts/evidence/capture_lsst_class_search.py
    LASAIR_TOKEN=... python scripts/evidence/capture_lsst_class_search.py --out /tmp/lsst-sn

ALeRCE (official client, anonymous):
    alerce/class_search_headline.json       objects whose top class under the headline
                                            classifier is SN, newest last detection first
    alerce/class_search_any_classifier.json the same search without naming a classifier
    alerce/latest_sample.json               the newest objects of any class, for a
                                            completeness check of the class search
    alerce/probabilities/<oid>.json         classifier rows of every object above

Fink (REST, anonymous):
    fink/tags_list.json                     GET /api/v1/tags without a tag
    fink/tag_<tag>.json                     the newest alerts carrying each Fink tag
    fink/tag_most_likely_sn_7d.json         the same tag limited to the last 7 days
    fink/objects/<diaObjectId>.json         headline label of objects the tag returned

Lasair (REST, LASAIR_TOKEN; skipped with a note when unset):
    lasair/sn_latest.json                   Sherlock SN joined to objects, newest first
    lasair/sn_latest_maxTai.json            the same ordered by objects.maxTai (probe)
    lasair/latest_objects.json              newest objects of any class
    lasair/sherlock/<diaObjectId>.json      Sherlock lite answer for a few of them

manifest.json records every call: label, transport, URL or client method, parameters
(never credentials), status, stored file, SHA-256 and size. summary.json holds the
counts the design decision needs: ordering, agreement with the headline class, and,
for ALeRCE, headline supernovae in the sample that the class search did not return.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path
from typing import Any, NamedTuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from client_capture import git_value, jsonable, package_version, prepare_output

ALERCE_HEADLINE = "stamp_classifier_rubin_beta_20260421"
FINK_BASE = "https://api.lsst.fink-portal.org"
LASAIR_BASE = "https://api.lasair.lsst.ac.uk"
FINK_TAGS = ("most_likely_sn", "sn_near_galaxy_candidate", "early_snia_candidate", "extragalactic_new_candidate")
USER_AGENT = "alertissimo-evidence/1.0 (+https://github.com/sambolino/alertissimo)"
SCRIPT = Path(__file__).resolve()


class Response(NamedTuple):
    status: int
    body: bytes


Fetch = Callable[[str, str, dict[str, Any], dict[str, str]], Response]


def http_fetch(method: str, url: str, params: dict[str, Any], headers: dict[str, str]) -> Response:
    """GET with a query string or POST a form; return the status and raw body."""
    data = None
    if method == "GET" and params:
        url = f"{url}?{urlencode(params)}"
    elif method == "POST":
        data = urlencode(params).encode()
    request = Request(url, data=data, method=method, headers={"User-Agent": USER_AGENT, **headers})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=120) as response:
                return Response(response.status, response.read())
        except HTTPError as exc:
            if exc.code == 429 and attempt < 2:
                time.sleep(float(exc.headers.get("Retry-After") or 5))
                continue
            return Response(exc.code, exc.read())
        except URLError as exc:
            return Response(0, str(exc.reason).encode())
    return Response(429, b"")


class Recorder:
    def __init__(self, out: Path):
        self.out = out
        self.calls: list[dict[str, Any]] = []

    def store(self, label: str, entry: dict[str, Any], status: int, body: bytes) -> Any:
        """Store a raw response as <label>.json when it parses, otherwise <label>.body."""
        try:
            value = json.loads(body) if body else None
            name, payload = f"{label}.json", json.dumps(value, indent=2, sort_keys=True).encode() + b"\n"
        except ValueError:
            value, name, payload = None, f"{label}.body", body
        path = self.out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        self.calls.append({**entry, "label": label, "status": status, "file": name,
                           "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body)})
        return value if 200 <= status < 300 else None

    def rest(self, fetch: Fetch, label: str, method: str, url: str, params: dict[str, Any],
             headers: dict[str, str] | None = None) -> Any:
        response = fetch(method, url, params, headers or {})
        return self.store(label, {"transport": "rest", "method": method, "url": url, "params": params},
                          response.status, response.body)

    def client(self, label: str, call: Callable[..., Any], method: str, params: dict[str, Any]) -> Any:
        entry = {"transport": "python-client", "client_method": method, "params": params}
        try:
            value = jsonable(call(**params))
        except Exception as exc:  # noqa: BLE001 - any client error is stored as evidence
            return self.store(label, {**entry, "error": f"{type(exc).__name__}: {exc}"}, 0,
                              f"{type(exc).__name__}: {exc}".encode())
        return self.store(label, entry, 200, json.dumps(value).encode())


def _rows(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict) and isinstance(value.get("items"), list):
        value = value["items"]
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _first(row: dict[str, Any], *keys: str) -> Any:
    return next((row[key] for key in keys if row.get(key) is not None), None)


def _newest_first(values: list[float]) -> bool | None:
    return all(a >= b for a, b in pairwise(values)) if len(values) > 1 else None


def _unique(ids: list[Any]) -> list[str]:
    return list(dict.fromkeys(str(i) for i in ids if i is not None))


def headline_top(probabilities: Any) -> str | None:
    """Top class of ALeRCE's headline classifier in a probabilities answer."""
    rows = [r for r in _rows(probabilities) if r.get("classifier_name") == ALERCE_HEADLINE]
    top = [r for r in rows if r.get("ranking") == 1] or sorted(rows, key=lambda r: -(r.get("probability") or 0))[:1]
    return top[0].get("class_name") if top else None


def capture_alerce(rec: Recorder, client: Any, n: int, sample: int, pause: float) -> dict[str, Any]:
    def objects(label: str, **params: Any) -> list[dict[str, Any]]:
        params = {"survey": "lsst", "format": "json", "order_by": "lastmjd", "order_mode": "DESC", "page": 1, **params}
        return _rows(rec.client(f"alerce/{label}", client.query_objects, "query_objects", params))

    found = objects("class_search_headline", classifier=ALERCE_HEADLINE, class_name="SN", ranking=1, page_size=n)
    anyclf = objects("class_search_any_classifier", class_name="SN", ranking=1, page_size=n)
    latest = objects("latest_sample", page_size=sample)
    found_ids = _unique([r.get("oid") for r in found])
    latest_ids = _unique([r.get("oid") for r in latest])
    top: dict[str, str | None] = {}
    for oid in _unique(found_ids + latest_ids):
        value = rec.client(f"alerce/probabilities/{oid}", client.query_probabilities, "query_probabilities",
                           {"survey": "lsst", "oid": oid, "format": "json"})
        top[oid] = headline_top(value) if value is not None else None
        time.sleep(pause)
    found_mjd = [r["lastmjd"] for r in found if isinstance(r.get("lastmjd"), (int, float))]
    oldest_found = min(found_mjd) if found_mjd else None
    sample_sn = [r for r in latest if top.get(str(r.get("oid"))) == "SN"]
    comparable = [r for r in sample_sn if oldest_found is not None
                  and isinstance(r.get("lastmjd"), (int, float)) and r["lastmjd"] >= oldest_found]
    return {
        "class_search_rows": len(found), "class_search_objects": len(found_ids),
        "class_search_newest_first": _newest_first(found_mjd),
        "class_search_lastmjd_range": [oldest_found, max(found_mjd)] if found_mjd else None,
        "class_search_headline_top_sn": sum(top.get(o) == "SN" for o in found_ids),
        "class_search_headline_top_other": {o: top.get(o) for o in found_ids if top.get(o) != "SN"},
        "any_classifier_objects": len(_unique([r.get("oid") for r in anyclf])),
        "any_classifier_classifiers": sorted({str(r.get("classifier_name")) for r in anyclf}),
        "sample_objects": len(latest_ids), "sample_headline_top_sn": len(sample_sn),
        "sample_sn_within_class_search_span": len(comparable),
        "sample_sn_missed_by_class_search": [str(r.get("oid")) for r in comparable if str(r.get("oid")) not in found_ids],
    }


def capture_fink(rec: Recorder, fetch: Fetch, n: int, objects_cap: int, pause: float) -> dict[str, Any]:
    rec.rest(fetch, "fink/tags_list", "GET", f"{FINK_BASE}/api/v1/tags", {})
    summary: dict[str, Any] = {}
    since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    for tag, label, extra in [(t, f"tag_{t}", {}) for t in FINK_TAGS] + [
            ("most_likely_sn", "tag_most_likely_sn_7d", {"startdate": since})]:
        params = {"tag": tag, "n": n * 3 if tag == "most_likely_sn" else 20, "output-format": "json", **extra}
        rows = _rows(rec.rest(fetch, f"fink/{label}", "GET", f"{FINK_BASE}/api/v1/tags", params))
        mjd = [m for m in (_first(r, "r:midpointMjdTai", "midpointMjdTai") for r in rows) if isinstance(m, (int, float))]
        ids = _unique([_first(r, "r:diaObjectId", "diaObjectId") for r in rows])
        summary[label] = {"alerts": len(rows), "objects": len(ids), "newest_first": _newest_first(mjd),
                          "mjd_range": [min(mjd), max(mjd)] if mjd else None,
                          "columns": len({k for r in rows for k in r})}
        if label == "tag_most_likely_sn":
            labels: dict[str, Any] = {}
            for oid in ids[:objects_cap]:
                rows_o = _rows(rec.rest(fetch, f"fink/objects/{oid}", "GET", f"{FINK_BASE}/api/v1/objects",
                                        {"diaObjectId": oid, "output-format": "json"}))
                labels[oid] = _first(rows_o[0], "f:main_label_classifier") if rows_o else None
                time.sleep(pause)
            summary[label]["headline_labels"] = labels
    return summary


def capture_lasair(rec: Recorder, fetch: Fetch, token: str | None, n: int, sherlock_cap: int) -> dict[str, Any]:
    if not token:
        return {"skipped": "LASAIR_TOKEN is not set"}
    headers = {"Authorization": f"Token {token}"}
    join = "objects.diaObjectId=sherlock_classifications.diaObjectId AND sherlock_classifications.classification = 'SN'"
    selected = ("objects.diaObjectId,objects.lastDiaSourceMjdTai,objects.nDiaSources,"
                "sherlock_classifications.classification,sherlock_classifications.classificationReliability")
    summary: dict[str, Any] = {}
    for label, sel, tables, cond, limit in [
        ("sn_latest", selected, "objects,sherlock_classifications",
         f"{join} ORDER BY objects.lastDiaSourceMjdTai DESC", n),
        ("sn_latest_maxTai", "objects.diaObjectId,objects.maxTai,sherlock_classifications.classification",
         "objects,sherlock_classifications", f"{join} ORDER BY objects.maxTai DESC", 10),
        ("latest_objects", "objects.diaObjectId,objects.lastDiaSourceMjdTai,objects.nDiaSources", "objects",
         "objects.nDiaSources >= 1 ORDER BY objects.lastDiaSourceMjdTai DESC", 20),
    ]:
        params = {"selected": sel, "tables": tables, "conditions": cond, "limit": limit, "offset": 0}
        value = rec.rest(fetch, f"lasair/{label}", "POST", f"{LASAIR_BASE}/api/query/", params, headers)
        rows = _rows(value)
        mjd = [m for m in (_first(r, "lastDiaSourceMjdTai", "maxTai") for r in rows) if isinstance(m, (int, float))]
        summary[label] = {"ok": value is not None, "rows": len(rows), "newest_first": _newest_first(mjd),
                          "mjd_range": [min(mjd), max(mjd)] if mjd else None,
                          "classifications": sorted({str(r.get("classification")) for r in rows if "classification" in r})}
        if label == "sn_latest":
            agree: dict[str, Any] = {}
            for oid in _unique([r.get("diaObjectId") for r in rows])[:sherlock_cap]:
                answer = rec.rest(fetch, f"lasair/sherlock/{oid}", "POST", f"{LASAIR_BASE}/api/sherlock/object/",
                                  {"objectId": oid, "lite": "true"}, headers)
                # lite answer: {"classifications": {"<id>": ["SN", "<description>"]}, ...}
                labels = (answer or {}).get("classifications", {}).get(oid) if isinstance(answer, dict) else None
                agree[oid] = labels[0] if isinstance(labels, list) and labels else None
            summary[label]["sherlock_lite"] = agree
    return summary


def main(argv: list[str] | None = None, *, fetch: Fetch = http_fetch, alerce_client: Any = None) -> Path:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", help="empty output directory (default: /tmp/lsst-class-search-capture-TIMESTAMP)")
    parser.add_argument("--brokers", default="alerce,fink,lasair")
    parser.add_argument("--n", type=int, default=100, help="objects asked of each class search")
    parser.add_argument("--sample", type=int, default=200, help="newest ALeRCE objects for the completeness check")
    parser.add_argument("--objects-cap", type=int, default=30, help="Fink objects looked up for their headline label")
    parser.add_argument("--pause", type=float, default=0.2, help="seconds between per-object calls")
    args = parser.parse_args(argv)
    brokers = {b.strip() for b in args.brokers.split(",") if b.strip()}
    out, captured_at = prepare_output(args.out, "lsst-class-search")
    rec = Recorder(out)
    summary: dict[str, Any] = {"captured_at": captured_at, "alerce_headline_classifier": ALERCE_HEADLINE}
    if "alerce" in brokers:
        if alerce_client is None:
            try:
                from alerce.core import Alerce
            except ImportError as exc:
                raise SystemExit("ERROR: install the repository-supported alerce client") from exc
            alerce_client = Alerce()
        summary["alerce"] = capture_alerce(rec, alerce_client, args.n, args.sample, args.pause)
    if "fink" in brokers:
        summary["fink"] = capture_fink(rec, fetch, args.n, args.objects_cap, args.pause)
    if "lasair" in brokers:
        summary["lasair"] = capture_lasair(rec, fetch, os.environ.get("LASAIR_TOKEN"), args.n, 5)
    manifest = {"captured_at": captured_at, "script": SCRIPT.name, "git_commit": git_value("rev-parse", "HEAD"),
                "alerce_client_version": package_version("alerce"), "calls": rec.calls}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    (out / "capture_script.sha256").write_text(f"{hashlib.sha256(SCRIPT.read_bytes()).hexdigest()}  {SCRIPT.name}\n")
    print(json.dumps(summary, indent=2, sort_keys=True))
    print(f"Capture complete: {out}")
    return out


if __name__ == "__main__":
    main()
