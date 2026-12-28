#!/usr/bin/env python3
"""Capture how ALeRCE, Fink and Lasair answer "the latest LSST supernovae".

The question is whether each broker can search LSST objects by class and return the
newest first, and how its answer relates to the class Alertissimo reads for that broker
(its headline class). Read-only. It writes to a timestamped directory under /tmp unless
--out is given, and refuses a non-empty one:

    python scripts/evidence/capture_lsst_class_search.py
    python scripts/evidence/capture_lsst_class_search.py --out /tmp/lsst-sn --brokers alerce,fink

ALeRCE (official client, anonymous):
    alerce/class_search_headline.json       objects whose top class under the headline
                                            classifier is SN, newest last detection first
    alerce/class_search_any_classifier.json the same search without naming a classifier
    alerce/span_class_p<k>.json             the class search again, over the last-detection
                                            span of the first answer, every page of 200
    alerce/span_all_p<k>.json               every object over that span, whatever its class;
                                            the listing carries the headline top class, so
                                            supernovae the class search missed can be counted
    alerce/probabilities/<oid>.json         classifier rows of the first objects found, to
                                            check the listing against the classifier answer

Fink (REST, anonymous):
    fink/tags_list.json                     GET /api/v1/tags without a tag
    fink/tag_<tag>.json                     the newest alerts carrying each Fink tag
    fink/tag_most_likely_sn_7d.json         the same tag limited to the last 7 days
    fink/tag_most_likely_sn_before_fix.json the same tag in September and October 2026, before
                                            fink-filters 7.46 corrected its quality cut
    fink/tag_most_likely_sn_until_<date>.json the 5 newest tagged alerts before each of four
                                            dates, to find where the served tag history begins
    fink/objects/<diaObjectId>.json         headline label of objects the tag returned

Lasair/LSST (REST, LASAIR_LSST_TOKEN or LASAIR_TOKEN from the shell or the repository's .env;
skipped with a note when unset):
    lasair/sn_latest.json                   Sherlock SN joined to objects, newest first
    lasair/sn_latest_maxTai.json            the same ordered by objects.maxTai (probe)
    lasair/latest_objects.json              newest objects of any class
    lasair/sherlock/<diaObjectId>.json      Sherlock lite answer for a few of them

Lasair/ZTF (REST, LASAIR_ZTF_TOKEN; skipped with a note when unset): the same files under
lasair_ztf/, ordered by objects.jdmax, without the maxTai probe. ZTF shares the Sherlock
route, so its row of the headline-discovery table is decided with LSST's.

manifest.json records every call: label, transport, URL or client method, parameters
(never credentials), status, stored file, SHA-256 and size. summary.json holds the
counts the design decision needs: ordering, agreement with the headline class, alert
quality for the Fink tag, and, for ALeRCE, headline supernovae over the span of the class
search that the class search did not return.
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
ALERCE_PAGE = 200  # the LSST object search refuses page_size above 200 (HTTP 422)
FINK_BASE = "https://api.lsst.fink-portal.org"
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


def capture_alerce(rec: Recorder, client: Any, n: int, span_pages: int, verify: int,
                   pause: float) -> dict[str, Any]:
    def objects(label: str, **params: Any) -> list[dict[str, Any]]:
        params = {"survey": "lsst", "format": "json", "order_by": "lastmjd", "order_mode": "DESC", "page": 1, **params}
        return _rows(rec.client(f"alerce/{label}", client.query_objects, "query_objects", params))

    def pages(label: str, **params: Any) -> tuple[list[dict[str, Any]], bool]:
        rows: list[dict[str, Any]] = []
        for page in range(1, span_pages + 1):
            got = objects(f"{label}_p{page}", page=page, page_size=ALERCE_PAGE, **params)
            rows += got
            if len(got) < ALERCE_PAGE:
                return rows, False
            time.sleep(pause)
        return rows, True

    sn = {"classifier": ALERCE_HEADLINE, "class_name": "SN", "ranking": 1}
    found = objects("class_search_headline", page_size=n, **sn)
    anyclf = objects("class_search_any_classifier", class_name="SN", ranking=1, page_size=n)
    found_ids = _unique([r.get("oid") for r in found])
    found_mjd = [r["lastmjd"] for r in found if isinstance(r.get("lastmjd"), (int, float))]
    summary: dict[str, Any] = {
        "class_search_rows": len(found), "class_search_objects": len(found_ids),
        "class_search_newest_first": _newest_first(found_mjd),
        "class_search_lastmjd_range": [min(found_mjd), max(found_mjd)] if found_mjd else None,
        "class_search_probability": sorted(r["probability"] for r in found if isinstance(r.get("probability"), float)),
        "any_classifier_objects": len(_unique([r.get("oid") for r in anyclf])),
    }
    top: dict[str, str | None] = {}
    for oid in found_ids[:verify]:
        value = rec.client(f"alerce/probabilities/{oid}", client.query_probabilities, "query_probabilities",
                           {"survey": "lsst", "oid": oid, "format": "json"})
        top[oid] = headline_top(value) if value is not None else None
        time.sleep(pause)
    summary["verified_headline_top"] = {o: top[o] for o in top}
    if not found_mjd:
        return summary
    span = [min(found_mjd), max(found_mjd)]
    in_class, class_cut = pages("span_class", lastmjd=span, **sn)
    in_all, all_cut = pages("span_all", lastmjd=span)
    # With a page cap the newest part of the span is covered; compare only over what both covered.
    covered = max(min((r["lastmjd"] for r in rows if isinstance(r.get("lastmjd"), (int, float))), default=span[0])
                  for rows in (in_class, in_all))
    class_ids = {str(r.get("oid")) for r in in_class if (r.get("lastmjd") or 0) >= covered}
    headline_sn = {str(r.get("oid")) for r in in_all if (r.get("lastmjd") or 0) >= covered
                   and r.get("classifier_name") == ALERCE_HEADLINE and r.get("ranking") == 1
                   and r.get("class_name") == "SN"}
    summary.update({
        "span": span, "span_truncated": class_cut or all_cut, "span_compared_from": covered,
        "span_all_objects": len({str(r.get("oid")) for r in in_all if (r.get("lastmjd") or 0) >= covered}),
        "span_all_listing_classifiers": sorted({str(r.get("classifier_name")) for r in in_all}),
        "span_headline_sn": len(headline_sn), "span_class_search_objects": len(class_ids),
        "span_sn_missed_by_class_search": sorted(headline_sn - class_ids),
        "span_class_search_not_headline_sn": sorted(class_ids - headline_sn),
    })
    return summary


def capture_fink(rec: Recorder, fetch: Fetch, n: int, objects_cap: int, pause: float) -> dict[str, Any]:
    rec.rest(fetch, "fink/tags_list", "GET", f"{FINK_BASE}/api/v1/tags", {})
    summary: dict[str, Any] = {}
    since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    for tag, label, extra in [(t, f"tag_{t}", {}) for t in FINK_TAGS] + [
            ("most_likely_sn", "tag_most_likely_sn_7d", {"startdate": since}),
            ("most_likely_sn", "tag_most_likely_sn_before_fix",
             {"startdate": "2026-09-01 00:00:00", "stopdate": "2026-10-20 00:00:00"})] + [
            # the newest tagged alerts before each date locate where the served tag history begins
            ("most_likely_sn", f"tag_most_likely_sn_until_{stop[:10]}", {"startdate": "2026-01-01 00:00:00", "stopdate": stop})
            for stop in ("2026-11-01 00:00:00", "2026-11-15 00:00:00", "2026-12-01 00:00:00", "2026-12-15 00:00:00")]:
        size = 5 if "_until_" in label else n * 3 if tag == "most_likely_sn" else 20
        params = {"tag": tag, "n": size, "output-format": "json", **extra}
        rows = _rows(rec.rest(fetch, f"fink/{label}", "GET", f"{FINK_BASE}/api/v1/tags", params))
        mjd = [m for m in (_first(r, "r:midpointMjdTai", "midpointMjdTai") for r in rows) if isinstance(m, (int, float))]
        ids = _unique([_first(r, "r:diaObjectId", "diaObjectId") for r in rows])
        summary[label] = {"alerts": len(rows), "objects": len(ids), "newest_first": _newest_first(mjd),
                          "mjd_range": [min(mjd), max(mjd)] if mjd else None,
                          "columns": len({k for r in rows for k in r}),
                          "is_negative": sum(r.get("r:isNegative") is True for r in rows),
                          "negative_flux": sum(isinstance(r.get("r:psfFlux"), (int, float)) and r["r:psfFlux"] < 0
                                               for r in rows),
                          "snr_at_most_10": sum(isinstance(r.get("r:snr"), (int, float)) and r["r:snr"] <= 10
                                              for r in rows)}
        if label == "tag_most_likely_sn":
            labels: dict[str, Any] = {}
            for oid in ids[:objects_cap]:
                rows_o = _rows(rec.rest(fetch, f"fink/objects/{oid}", "GET", f"{FINK_BASE}/api/v1/objects",
                                        {"diaObjectId": oid, "output-format": "json"}))
                labels[oid] = _first(rows_o[0], "f:main_label_classifier") if rows_o else None
                time.sleep(pause)
            summary[label]["headline_labels"] = labels
    return summary


LASAIR = {
    # survey: base URL, token variables, object id column, last-detection column, extra probes
    "lsst": {"base": "https://api.lasair.lsst.ac.uk", "tokens": ("LASAIR_LSST_TOKEN", "LASAIR_TOKEN"),
             "id": "diaObjectId", "time": "lastDiaSourceMjdTai", "probe_time": "maxTai"},
    "ztf": {"base": "https://lasair-ztf.lsst.ac.uk", "tokens": ("LASAIR_ZTF_TOKEN",),
            "id": "objectId", "time": "jdmax", "probe_time": None},
}


def lasair_token(survey: str) -> str | None:
    return next((os.environ[v] for v in LASAIR[survey]["tokens"] if os.environ.get(v)), None)


def capture_lasair(rec: Recorder, fetch: Fetch, survey: str, token: str | None, n: int,
                   sherlock_cap: int) -> dict[str, Any]:
    cfg = LASAIR[survey]
    if not token:
        return {"skipped": f"{' or '.join(cfg['tokens'])} is not set"}
    prefix = "lasair" if survey == "lsst" else "lasair_ztf"
    base, oid_col, time_col = cfg["base"], cfg["id"], cfg["time"]
    headers = {"Authorization": f"Token {token}"}
    join = f"objects.{oid_col}=sherlock_classifications.{oid_col} AND sherlock_classifications.classification = 'SN'"
    selected = (f"objects.{oid_col},objects.{time_col},"
                "sherlock_classifications.classification,sherlock_classifications.classificationReliability")
    queries = [("sn_latest", selected, "objects,sherlock_classifications", f"{join} ORDER BY objects.{time_col} DESC", n),
               ("latest_objects", f"objects.{oid_col},objects.{time_col}", "objects",
                f"objects.{time_col} > 0 ORDER BY objects.{time_col} DESC", 20)]
    if cfg["probe_time"]:
        probe = cfg["probe_time"]
        queries.append((f"sn_latest_{probe}", f"objects.{oid_col},objects.{probe},sherlock_classifications.classification",
                        "objects,sherlock_classifications", f"{join} ORDER BY objects.{probe} DESC", 10))
    summary: dict[str, Any] = {}
    for label, sel, tables, cond, limit in queries:
        params = {"selected": sel, "tables": tables, "conditions": cond, "limit": limit, "offset": 0}
        value = rec.rest(fetch, f"{prefix}/{label}", "POST", f"{base}/api/query/", params, headers)
        rows = _rows(value)
        times = [m for m in (_first(r, time_col, cfg["probe_time"] or time_col) for r in rows)
                 if isinstance(m, (int, float))]
        summary[label] = {"ok": value is not None, "rows": len(rows), "newest_first": _newest_first(times),
                          "time_range": [min(times), max(times)] if times else None,
                          "classifications": sorted({str(r.get("classification")) for r in rows if "classification" in r})}
        if label == "sn_latest":
            agree: dict[str, Any] = {}
            for oid in _unique([r.get(oid_col) for r in rows])[:sherlock_cap]:
                answer = rec.rest(fetch, f"{prefix}/sherlock/{oid}", "POST", f"{base}/api/sherlock/object/",
                                  {"objectId": oid, "lite": "true"}, headers)
                # lite answer: {"classifications": {"<id>": ["SN", "<description>"]}, ...}
                labels = (answer or {}).get("classifications", {}).get(oid) if isinstance(answer, dict) else None
                agree[oid] = labels[0] if isinstance(labels, list) and labels else None
            summary[label]["sherlock_lite"] = agree
    return summary


def load_repository_env() -> None:
    """Read tokens from the repository's .env as the application does; the shell's values win."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(SCRIPT.parents[2] / ".env", override=False)


def main(argv: list[str] | None = None, *, fetch: Fetch = http_fetch, alerce_client: Any = None) -> Path:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", help="empty output directory (default: /tmp/lsst-class-search-capture-TIMESTAMP)")
    parser.add_argument("--brokers", default="alerce,fink,lasair,lasair_ztf")
    parser.add_argument("--n", type=int, default=100, help="objects asked of each class search")
    parser.add_argument("--span-pages", type=int, default=60, help="pages of 200 objects read over the ALeRCE span")
    parser.add_argument("--verify", type=int, default=30, help="ALeRCE objects checked against query_probabilities")
    parser.add_argument("--objects-cap", type=int, default=30, help="Fink objects looked up for their headline label")
    parser.add_argument("--pause", type=float, default=0.2, help="seconds between per-object calls")
    args = parser.parse_args(argv)
    brokers = {b.strip() for b in args.brokers.split(",") if b.strip()}
    load_repository_env()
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
        summary["alerce"] = capture_alerce(rec, alerce_client, args.n, args.span_pages, args.verify, args.pause)
    if "fink" in brokers:
        summary["fink"] = capture_fink(rec, fetch, args.n, args.objects_cap, args.pause)
    if "lasair" in brokers:
        summary["lasair"] = capture_lasair(rec, fetch, "lsst", lasair_token("lsst"), args.n, 5)
    if "lasair_ztf" in brokers:
        summary["lasair_ztf"] = capture_lasair(rec, fetch, "ztf", lasair_token("ztf"), args.n, 5)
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
