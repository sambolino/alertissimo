#!/usr/bin/env python3
"""Capture public GraceDB superevents, notices and sky maps as test fixtures for P14.

Read-only: it issues anonymous GET requests to GraceDB's public REST API, which
serves only data released publicly. Run it from the repository root:

    python scripts/capture_gracedb.py                       # the three P14 events
    python scripts/capture_gracedb.py S250206dm --all-maps  # also every sky-map version

For each superevent it stores, under ``tests/fixtures/gcn/lvk/<id>/``:

    superevent.json (+ .headers)   GET /api/superevents/<id>/
    files.json (+ .headers)        GET /api/superevents/<id>/files/
    notices/<name>.json.gz         every versioned public notice (<id>-<type>.json,<n>)
    skymaps/<name>.gz              every sky map a notice names in urls.skymap
                                   (with --all-maps, every *.multiorder.fits,<n> too)

and, for each search, ``searches/<slug>_p<n>.json``: the pages of
GET /api/superevents/?query=<query>, followed through ``links.next``.

Large files are gzip-compressed with a fixed timestamp, so a repeated capture of the
same bytes produces the same file. File names replace "," with "_v"
(``Bilby.multiorder.fits,1`` becomes ``Bilby.multiorder.fits_v1``). ``manifest.json``
records, for every request, the URL, the HTTP status, the stored file and the SHA-256 and
size of the raw (uncompressed) response; ``README.md`` summarizes it.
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
DEFAULT_OUT = Path("tests/fixtures/gcn/lvk")
USER_AGENT = "alertissimo-capture/1.0 (+https://github.com/sambolino/alertissimo)"
NOTICE_ORDER = ("earlywarning", "early_warning", "preliminary", "initial", "update", "retraction")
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
    """A fixture file name: the GraceDB name with ',' as '_v' and nothing outside [A-Za-z0-9._-]."""
    name = name.replace(",", "_v")
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)


def notice_files(superevent_id: str, listing: dict) -> list[tuple[str, str, int]]:
    """The versioned notice JSON files, as (name, type, version), in notice order.

    GraceDB lists every version (``<id>-preliminary.json,0``) and an unversioned name that
    points to the latest; only the versioned names are kept, so nothing is fetched twice.
    """
    pattern = re.compile(rf"^{re.escape(superevent_id)}-([A-Za-z_]+)\.json,(\d+)$")
    found = []
    for name in listing:
        match = pattern.match(name)
        if match:
            found.append((name, match.group(1).lower(), int(match.group(2))))

    def rank(item):
        _, kind, version = item
        position = NOTICE_ORDER.index(kind) if kind in NOTICE_ORDER else len(NOTICE_ORDER)
        return position, kind, version

    return sorted(found, key=rank)


def skymap_versions(listing: dict) -> list[str]:
    """Every versioned multi-order sky map in a file listing."""
    return sorted(name for name in listing if re.search(r"\.multiorder\.fits,\d+$", name))


class Capture:
    def __init__(self, base: str, out: Path, fetch: Fetch, *, compress_over: int = 256 * 1024):
        self.base = base if base.endswith("/") else base + "/"
        self.out = out
        self.fetch = fetch
        self.compress_over = compress_over
        self.records: list[dict] = []

    def _store(self, url: str, response: Response, relative: str, *, compress: bool | None = None) -> dict:
        path = self.out / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        compressed = (len(response.body) > self.compress_over) if compress is None else compress
        if compressed:
            path = path.with_name(path.name + ".gz")
            path.write_bytes(gzip.compress(response.body, mtime=0))
        else:
            path.write_bytes(response.body)
        header_lines = [f"HTTP/1.1 {response.status} {response.reason}"]
        header_lines += [f"{key}: {value}" for key, value in response.headers]
        path.with_name(path.name + ".headers").write_text("\n".join(header_lines) + "\n")
        record = {
            "url": url,
            "status": response.status,
            "file": path.relative_to(self.out).as_posix(),
            "gzip": compressed,
            "sha256": hashlib.sha256(response.body).hexdigest(),
            "bytes": len(response.body),
        }
        self.records.append(record)
        return record

    def _get(self, url: str, relative: str, **kwargs) -> tuple[Response, dict]:
        response = self.fetch(url)
        record = self._store(url, response, relative, **kwargs)
        if response.status != 200:
            print(f"  {response.status} {response.reason}: {url}", file=sys.stderr)
        return response, record

    def superevent(self, superevent_id: str, *, all_maps: bool = False) -> dict:
        root = f"{superevent_id}/"
        api = f"{self.base}superevents/{quote(superevent_id)}/"
        detail, _ = self._get(api, root + "superevent.json", compress=False)
        listing_response, _ = self._get(api + "files/", root + "files.json", compress=False)
        summary = {"superevent_id": superevent_id, "status": detail.status, "notices": [], "skymaps": []}
        if listing_response.status != 200:
            return summary
        listing = json.loads(listing_response.body)
        wanted_maps: dict[str, str] = {}
        for name, kind, version in notice_files(superevent_id, listing):
            response, record = self._get(listing[name], root + "notices/" + safe_name(name), compress=True)
            entry = {"name": name, "type": kind, "version": version, "file": record["file"]}
            if response.status == 200:
                notice = json.loads(response.body)
                entry["alert_type"] = notice.get("alert_type")
                skymap_url = (notice.get("urls") or {}).get("skymap")
                if skymap_url:
                    entry["skymap_url"] = skymap_url
                    wanted_maps.setdefault(unquote(urlsplit(skymap_url).path.rsplit("/", 1)[-1]), skymap_url)
                embedded = (notice.get("event") or {}).get("skymap")
                if embedded:
                    raw = base64.b64decode(embedded)
                    entry["embedded_skymap_sha256"] = hashlib.sha256(raw).hexdigest()
                    entry["embedded_skymap_bytes"] = len(raw)
            summary["notices"].append(entry)
        if all_maps:
            for name in skymap_versions(listing):
                wanted_maps.setdefault(name, listing[name])
        for name, url in sorted(wanted_maps.items()):
            response, record = self._get(url, root + "skymaps/" + safe_name(name), compress=True)
            summary["skymaps"].append({"name": name, "url": url, "file": record["file"], "status": response.status})
        return summary

    def search(self, query: str, *, count: int = 50) -> dict:
        slug = safe_name(query.replace(" ", "_"))[:60]
        url = f"{self.base}superevents/?" + urlencode({"query": query, "count": count})
        pages, ids = 0, []
        while url and pages < MAX_SEARCH_PAGES:
            pages += 1
            response, _ = self._get(url, f"searches/{slug}_p{pages}.json", compress=False)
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
            f"Captured at **{captured_at}** from `{self.base}` with `scripts/capture_gracedb.py`, "
            "anonymously; GraceDB serves only publicly released data without authentication.",
            "Files above 256 KB, every notice and every sky map are gzip-compressed with a fixed timestamp; "
            "checksums and sizes are those of the raw responses. `manifest.json` has every request.",
            "",
            "| Superevent | Notices | Sky maps |",
            "|---|---|---|",
        ]
        for event in events:
            notices = ", ".join(f"{n['type']},{n['version']}" for n in event["notices"]) or "none"
            maps = ", ".join(m["name"] for m in event["skymaps"]) or "none"
            lines.append(f"| {event['superevent_id']} | {notices} | {maps} |")
        if searches:
            lines += ["", "| Search | Pages | Superevents |", "|---|---:|---|"]
            for search in searches:
                lines.append(f"| `{search['query']}` | {search['pages']} | {', '.join(search['superevent_ids'])} |")
        lines += ["", "## Checksums (raw responses)", "", "```text"]
        lines += [f"{r['sha256']}  {r['bytes']:>9}  {r['status']}  {r['file']}" for r in self.records]
        lines += ["```", ""]
        (self.out / "README.md").write_text("\n".join(lines))


def main(argv: list[str] | None = None, fetch: Fetch = http_fetch) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("events", nargs="*", default=list(DEFAULT_EVENTS), help="superevent IDs")
    parser.add_argument("--search", action="append", dest="searches",
                        help="a GraceDB superevent query (repeatable); defaults to the P14 searches")
    parser.add_argument("--no-search", action="store_true", help="capture no searches")
    parser.add_argument("--all-maps", action="store_true", help="also every versioned multi-order sky map")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--base", default=DEFAULT_BASE)
    args = parser.parse_args(argv)

    captured_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    args.out.mkdir(parents=True, exist_ok=True)
    capture = Capture(args.base, args.out, fetch)
    events = []
    for superevent_id in args.events:
        print(f"{superevent_id} …", file=sys.stderr)
        events.append(capture.superevent(superevent_id, all_maps=args.all_maps))
    searches = [] if args.no_search else [capture.search(q) for q in (args.searches or DEFAULT_SEARCHES)]
    capture.write_summary(captured_at, events, searches)
    failed = [r for r in capture.records if r["status"] != 200]
    print(f"{len(capture.records)} requests, {len(failed)} not 200; written to {args.out}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
