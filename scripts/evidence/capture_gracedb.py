#!/usr/bin/env python3
"""Capture public GraceDB superevents, notices and sky maps as evidence for P14.

Read-only: anonymous GET requests to GraceDB's public REST API, which serves only
publicly released data. Like the other evidence scripts, it writes to a timestamped
directory under /tmp unless a destination is given, and it refuses a non-empty one:

    python scripts/evidence/capture_gracedb.py
    python scripts/evidence/capture_gracedb.py --out tests/fixtures/gcn/lvk
    python scripts/evidence/capture_gracedb.py S250206dm --all-maps --out /tmp/s250206dm

For each superevent, under ``<out>/<id>/``:

    superevent.json, files.json       GET /api/superevents/<id>/ and .../files/
    notices/<id>-<type>.json_v<n>.gz  every versioned JSON notice; GraceDB's copies embed the
                                      sky map (event.skymap, base64) and have no urls.skymap
    voevents/<id>-<seq>-<Type>.xml_v<n>  every versioned VOEvent; its skymap_fits parameter
                                      names the sky-map file and version the notice carried
    skymaps/<name>_v<n>.gz            each sky map a VOEvent (or urls.skymap) names, stored only
                                      when its bytes differ from the map embedded in that notice;
                                      with --all-maps, every versioned *.multiorder.fits too

and ``searches/<slug>_p<n>.json``: the pages of GET /api/superevents/?query=…, followed
through ``links.next``. JSON notices and VOEvents are paired by type, in order (the k-th
Update notice with the k-th Update VOEvent). ``manifest.json`` records every request (URL,
status, stored file, SHA-256 and size of the raw response) and, per notice, the VOEvent,
the named sky map and whether the embedded map is byte-identical to it. Compressed files
use a fixed gzip timestamp, so the same bytes always give the same file.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, NamedTuple
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import Request, urlopen

DEFAULT_BASE = "https://gracedb.ligo.org/api/"
DEFAULT_EVENTS = ("S250206dm", "S251017di", "S251028cu")
# S250206dm: t_0 = GPS 1422912362 (2025-02-06 21:25:44 UTC); the range is about one day either side.
DEFAULT_SEARCHES = ("S250206*", "t_0: 1422826000 .. 1422999000")
USER_AGENT = "alertissimo-evidence/1.0 (+https://github.com/sambolino/alertissimo)"
NOTICE_ORDER = ("earlywarning", "preliminary", "initial", "update", "retraction")
MAX_SEARCH_PAGES = 20


class Response(NamedTuple):
    status: int
    reason: str
    headers: list[tuple[str, str]]
    body: bytes


Fetch = Callable[[str], Response]


def http_fetch(url: str, *, retries: int = 4) -> Response:
    """GET a URL anonymously, honouring 429 Retry-After."""
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    for attempt in range(retries + 1):
        try:
            with urlopen(request, timeout=120) as response:
                return Response(response.status, response.reason, list(response.headers.items()), response.read())
        except HTTPError as error:
            if error.code == 429 and attempt < retries:
                time.sleep(float(error.headers.get("Retry-After") or 5))
                continue
            return Response(error.code, str(error.reason), list(error.headers.items()), error.read())
    raise RuntimeError(f"unreachable retry loop for {url}")


def safe_name(name: str) -> str:
    """A fixture file name: ',' becomes '_v' and nothing outside [A-Za-z0-9._-] remains."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", name.replace(",", "_v"))


def _rank(kind: str) -> int:
    return NOTICE_ORDER.index(kind) if kind in NOTICE_ORDER else len(NOTICE_ORDER)


def notice_files(superevent_id: str, listing: dict) -> list[tuple[str, str, int]]:
    """Versioned JSON notices as (name, type, version), in notice order; unversioned aliases are skipped."""
    pattern = re.compile(rf"^{re.escape(superevent_id)}-([A-Za-z_]+)\.json,(\d+)$")
    found = [(m.group(0), m.group(1).lower().replace("_", ""), int(m.group(2)))
             for m in map(pattern.match, listing) if m]
    return sorted(found, key=lambda item: (_rank(item[1]), item[1], item[2]))


def voevent_files(superevent_id: str, listing: dict) -> list[tuple[str, int, str, int]]:
    """Versioned VOEvents as (name, sequence, type, version), in sequence order."""
    pattern = re.compile(rf"^{re.escape(superevent_id)}-(\d+)-([A-Za-z_]+)\.xml,(\d+)$")
    found = [(m.group(0), int(m.group(1)), m.group(2).lower().replace("_", ""), int(m.group(3)))
             for m in map(pattern.match, listing) if m]
    return sorted(found, key=lambda item: (item[1], item[3]))


def voevent_skymap_url(xml: bytes) -> str | None:
    """The value of the VOEvent's skymap_fits parameter, if any."""
    for tag in re.findall(rb"<Param\b[^>]*>", xml):
        attributes = dict(re.findall(rb'(\w+)\s*=\s*"([^"]*)"', tag))
        if attributes.get(b"name") == b"skymap_fits" and attributes.get(b"value"):
            return attributes[b"value"].decode()
    return None


def skymap_versions(listing: dict) -> list[str]:
    """Every versioned multi-order sky map in a file listing."""
    return sorted(name for name in listing if re.search(r"\.multiorder\.fits,\d+$", name))


def file_name(url: str) -> str:
    return unquote(urlsplit(url).path.rsplit("/", 1)[-1])


class Capture:
    def __init__(self, base: str, out: Path, fetch: Fetch):
        self.base = base if base.endswith("/") else base + "/"
        self.out = out
        self.fetch = fetch
        self.records: list[dict] = []

    def _get(self, url: str, relative: str, *, compress: bool = False,
             store: Callable[[bytes], bool] = lambda body: True) -> tuple[Response, dict]:
        response = self.fetch(url)
        record = {"url": url, "status": response.status, "file": None, "gzip": compress,
                  "sha256": hashlib.sha256(response.body).hexdigest(), "bytes": len(response.body)}
        if response.status != 200 or store(response.body):
            path = self.out / (relative + (".gz" if compress else ""))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(gzip.compress(response.body, mtime=0) if compress else response.body)
            head = [f"HTTP/1.1 {response.status} {response.reason}"] + [f"{k}: {v}" for k, v in response.headers]
            path.with_name(path.name + ".headers").write_text("\n".join(head) + "\n")
            record["file"] = path.relative_to(self.out).as_posix()
        self.records.append(record)
        if response.status != 200:
            print(f"  {response.status} {response.reason}: {url}", file=sys.stderr)
        return response, record

    def superevent(self, superevent_id: str, *, all_maps: bool = False) -> dict:
        root = f"{superevent_id}/"
        api = f"{self.base}superevents/{quote(superevent_id)}/"
        detail, _ = self._get(api, root + "superevent.json")
        listing_response, _ = self._get(api + "files/", root + "files.json")
        summary = {"superevent_id": superevent_id, "status": detail.status, "notices": [], "skymaps": []}
        if listing_response.status != 200:
            return summary
        listing = json.loads(listing_response.body)

        voevents_by_type: dict[str, list[dict]] = defaultdict(list)
        for name, sequence, kind, version in voevent_files(superevent_id, listing):
            response, record = self._get(listing[name], root + "voevents/" + safe_name(name))
            voevents_by_type[kind].append({"name": name, "sequence": sequence, "file": record["file"],
                                           "skymap_url": voevent_skymap_url(response.body)
                                           if response.status == 200 else None})

        embedded: dict[str, list[str]] = defaultdict(list)  # sha256 of an embedded map -> notice names
        wanted: dict[str, str] = {}
        seen_of_type: dict[str, int] = defaultdict(int)
        for name, kind, version in notice_files(superevent_id, listing):
            response, record = self._get(listing[name], root + "notices/" + safe_name(name), compress=True)
            entry = {"name": name, "type": kind, "version": version, "file": record["file"]}
            pair = voevents_by_type[kind][seen_of_type[kind]] if seen_of_type[kind] < len(voevents_by_type[kind]) else None
            seen_of_type[kind] += 1
            if pair:
                entry["voevent"] = pair["name"]
            skymap_url = pair["skymap_url"] if pair else None
            if response.status == 200:
                notice = json.loads(response.body)
                entry["alert_type"] = notice.get("alert_type")
                entry["time_created"] = notice.get("time_created")
                skymap_url = skymap_url or (notice.get("urls") or {}).get("skymap")
                encoded = (notice.get("event") or {}).get("skymap")
                if encoded:
                    raw = base64.b64decode(encoded)
                    entry["embedded_skymap_sha256"] = hashlib.sha256(raw).hexdigest()
                    entry["embedded_skymap_bytes"] = len(raw)
                    embedded[entry["embedded_skymap_sha256"]].append(name)
            if skymap_url:
                entry["skymap"] = file_name(skymap_url)
                wanted.setdefault(entry["skymap"], skymap_url)
            summary["notices"].append(entry)

        if all_maps:
            for name in skymap_versions(listing):
                wanted.setdefault(name, listing[name])
        identical: dict[str, list[str]] = {}
        for name, url in sorted(wanted.items()):
            def store(body: bytes, name=name) -> bool:
                digest = hashlib.sha256(body).hexdigest()
                identical[name] = embedded.get(digest, [])
                return not identical[name]
            response, record = self._get(url, root + "skymaps/" + safe_name(name), compress=True, store=store)
            summary["skymaps"].append({"name": name, "url": url, "status": response.status, "file": record["file"],
                                       "sha256": record["sha256"], "identical_to_embedded_in": identical.get(name, [])})
        for entry in summary["notices"]:
            if "skymap" in entry and "embedded_skymap_sha256" in entry:
                entry["embedded_is_named_skymap"] = entry["name"] in identical.get(entry["skymap"], [])
        return summary

    def search(self, query: str, *, count: int = 50) -> dict:
        slug = safe_name(query.replace(" ", "_"))[:60]
        url = f"{self.base}superevents/?" + urlencode({"query": query, "count": count})
        pages, ids = 0, []
        while url and pages < MAX_SEARCH_PAGES:
            pages += 1
            response, _ = self._get(url, f"searches/{slug}_p{pages}.json")
            if response.status != 200:
                break
            payload = json.loads(response.body)
            ids += [item.get("superevent_id") for item in payload.get("superevents", [])]
            url = (payload.get("links") or {}).get("next")
        return {"query": query, "pages": pages, "superevent_ids": ids}

    def write_summary(self, captured_at: str, events: list[dict], searches: list[dict]) -> None:
        manifest = {"captured_at": captured_at, "base": self.base, "events": events,
                    "searches": searches, "requests": self.records}
        (self.out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        (self.out / "capture_date.txt").write_text(captured_at + "\n")
        lines = [
            "# GraceDB capture for P14 (events and sky maps)",
            "",
            f"Captured at **{captured_at}** from `{self.base}` with `scripts/evidence/capture_gracedb.py`, "
            "anonymously; GraceDB serves only publicly released data without authentication.",
            "Notices and sky maps are gzip-compressed with a fixed timestamp; checksums and sizes are those of "
            "the raw responses, and `manifest.json` lists every request. A sky map identical to the map embedded "
            "in its notice is not stored twice.",
            "",
            "| Superevent | Notice | Created | VOEvent | Sky map named | Embedded map is that file |",
            "|---|---|---|---|---|---|",
        ]
        for event in events:
            for notice in event["notices"]:
                same = {True: "yes", False: "no"}.get(notice.get("embedded_is_named_skymap"), "—")
                lines.append(f"| {event['superevent_id']} | {notice['type']},{notice['version']} | "
                             f"{notice.get('time_created', '')} | {notice.get('voevent', '—')} | "
                             f"{notice.get('skymap', '—')} | {same} |")
        if searches:
            lines += ["", "| Search | Pages | Superevents |", "|---|---:|---|"]
            for search in searches:
                lines.append(f"| `{search['query']}` | {search['pages']} | {', '.join(search['superevent_ids'])} |")
        lines += ["", "## Checksums (raw responses)", "", "```text"]
        lines += [f"{r['sha256']}  {r['bytes']:>9}  {r['status']}  {r['file'] or '(not stored: ' + r['url'] + ')'}"
                  for r in self.records]
        lines += ["```", ""]
        (self.out / "README.md").write_text("\n".join(lines))


def main(argv: list[str] | None = None, fetch: Fetch = http_fetch) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("events", nargs="*", default=list(DEFAULT_EVENTS), help="superevent IDs")
    parser.add_argument("--search", action="append", dest="searches",
                        help="a GraceDB superevent query (repeatable); defaults to the P14 searches")
    parser.add_argument("--no-search", action="store_true", help="capture no searches")
    parser.add_argument("--all-maps", action="store_true", help="also every versioned multi-order sky map")
    parser.add_argument("--out", type=Path, help="destination (default: a timestamped directory under /tmp)")
    parser.add_argument("--base", default=DEFAULT_BASE)
    args = parser.parse_args(argv)

    now = datetime.now(timezone.utc)
    out = args.out or Path(f"/tmp/gcn-lvk-capture-{now:%Y%m%dT%H%M%SZ}")
    if out.exists() and any(out.iterdir()):
        print(f"ERROR: destination exists and is non-empty: {out}", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    capture = Capture(args.base, out, fetch)
    events = []
    for superevent_id in args.events:
        print(f"{superevent_id} …", file=sys.stderr)
        events.append(capture.superevent(superevent_id, all_maps=args.all_maps))
    searches = [] if args.no_search else [capture.search(q) for q in (args.searches or DEFAULT_SEARCHES)]
    capture.write_summary(now.strftime("%Y-%m-%dT%H:%M:%SZ"), events, searches)
    failed = [r for r in capture.records if r["status"] != 200]
    print(f"{len(capture.records)} requests, {len(failed)} not 200; written to {out}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
