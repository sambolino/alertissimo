#!/usr/bin/env python3
"""Sample discovery routes over one six-hour observing window."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from importlib import import_module
import json
import math
import os
from pathlib import Path
import socket
from time import monotonic, sleep

from alertissimo.data_layer.execution import EndpointRegistry, PythonClientTransport, RestTransport
from alertissimo.data_layer.transforms.astropy import angle_arcsec, skycoord_icrs_degrees
from alertissimo.data_layer.transforms.sql import string_membership_condition
from alertissimo.data_layer.transforms.temporal import mjd_to_utc, time_bound
from scripts.audit_classifiers import _limit_failure, _limit_probe, limit_files, publish_limits, published_limit_state
from scripts.provider_limits import STATE, availability_runs

PROBE_INTERVAL_SECONDS = 15 * 60
PROBE_SAMPLES = 24
MJD_EPOCH = datetime(1858, 11, 17, tzinfo=timezone.utc)
CONE_SUMMARY_MAX = 25
LASAIR_OBJECT_FIELDS = {
    "ztf": ("objectId", "jdmax", "ramean", "decmean"),
    "lsst": ("diaObjectId", "lastDiaSourceMjdTai", "ra", "decl"),
}


@dataclass(frozen=True)
class Route:
    broker: str
    survey: str
    route: str
    sample: str

    @property
    def key(self):
        return f"{self.broker}/{self.survey}/{self.route}"


def discovery_routes(survey):
    return (
        Route("alerce", survey, "query_objects", "First 20 object rows ordered by last detection"),
        Route("fink", survey, "conesearch", "Observed field, declared per-pixel scan cap"),
        *(Route("fink", survey, route, sample) for route, sample in (
            (("latests", "20 SN candidate alert rows"), ("anomaly", "20 anomaly alert rows"))
            if survey == "ztf" else (("tags", "20 most_likely_sn alert rows"),)
        )),
        Route("lasair", survey, "query", "20 objects ordered by last detection"),
        Route("lasair", survey, "cone", "Observed field, summary lookup for up to 25 returned objects"),
        Route("antares", survey, "search", "Observed field, survey-scoped search, single-survey locus epochs"),
        Route("antares", survey, "cone_search", "Observed field, single-survey locus epochs"),
    )


def _rows(payload, wrapper):
    if isinstance(payload, dict):
        payload = payload[wrapper]
    if not isinstance(payload, (list, tuple)):
        raise ValueError("probe did not return a row collection")
    return payload


def _lasair_epochs(route, field, requested, read):
    ztf = route.survey == "ztf"
    id_field, column, _, _ = LASAIR_OBJECT_FIELDS[route.survey]
    query = Route("lasair", route.survey, "query", route.sample)
    if route.route == "cone":
        rows = _rows(read(route, {**field, "requestType": "all"}), "objects")
        if not rows:
            return []
        keys = ("object",) if ztf else ("diaObjectId", "object")
        ids = tuple(dict.fromkeys(str(row[key]) for row in rows for key in keys if row.get(key) is not None))
        if not ids:
            return [None] * len(rows)
        conditions = string_membership_condition(
            ids[:CONE_SUMMARY_MAX], column=f"objects.{id_field}",
            value_pattern=r"^ZTF\d{2}[a-z]{7}$" if ztf else r"^\d+$",
        )
        limit = CONE_SUMMARY_MAX
    else:
        start = requested - timedelta(days=2)
        after = (start - MJD_EPOCH).total_seconds() / 86400 + 2400000.5 if ztf else time_bound(
            time_context={"start": start, "end": requested}, bound="start", encoding="mjd", time_scale="tai",
        )
        conditions = f"{column} >= {after} ORDER BY {column} DESC, {id_field}"
        limit = 20
    rows = _rows(read(query, {"selected": f"{id_field},{column}", "tables": "objects",
                              "conditions": conditions, "offset": 0, "limit": limit}), "items")
    if route.route == "cone":
        returned = {str(row[id_field]): row.get(column) for row in rows}
        return [returned.get(oid) for oid in ids[:CONE_SUMMARY_MAX]]
    return [row.get(column) for row in rows]


def _valid_coordinates(ra, dec):
    return (type(ra) in (int, float) and type(dec) in (int, float)
            and 0 <= ra < 360 and -90 <= dec <= 90)


def _lasair_center(survey, read):
    id_field, epoch, ra_field, dec_field = LASAIR_OBJECT_FIELDS[survey]
    route = Route("lasair", survey, "query", "Newest object at probe startup")
    params = {
        "selected": f"{id_field},{epoch},{ra_field},{dec_field}",
        "tables": "objects",
        "conditions": f"{epoch} IS NOT NULL ORDER BY {epoch} DESC, {id_field} DESC",
        "offset": 0,
        "limit": 1,
    }
    context = f"Cannot choose a cone centre from Lasair/{survey}"
    action = "provide both --ra and --dec"
    try:
        rows = _rows(read(route, params), "items")
    except Exception as error:
        raise ValueError(f"{context} ({_limit_failure(error)}); {action}") from None
    if not rows:
        raise ValueError(f"{context} (no objects returned); {action}")
    row = rows[0]
    if not isinstance(row, dict) or not _valid_coordinates(row.get(ra_field), row.get(dec_field)):
        raise ValueError(f"{context} (the newest object has no valid position); {action}")
    return {"ra": row[ra_field], "dec": row[dec_field]}


def _antares_epochs(route, field, read):
    center = skycoord_icrs_degrees(ra=field["ra"], dec=field["dec"])
    radius = angle_arcsec(radius=field["radius"])
    ztf = route.survey == "ztf"
    if route.route == "cone_search":
        params = {"center": center, "radius": radius}
    else:
        identity = "properties.ztf_object_id" if ztf else "properties.survey.lsst.dia_object_id"
        params = {"query": {"query": {"bool": {"filter": [
            {"exists": {"field": identity}},
            {"sky_distance": {"distance": f"{radius.deg} degree", "htm16": {"center": center.to_string()}}},
        ]}}}}
    epochs = []
    for locus in _rows(read(route, params), "data"):
        props = locus["properties"] if isinstance(locus, dict) else locus.properties
        surveys = props.get("survey") or {}
        has_ztf = bool(props.get("ztf_object_id") or (surveys.get("ztf") or {}).get("id"))
        has_lsst = bool((surveys.get("lsst") or {}).get("dia_object_id"))
        if has_ztf == has_lsst or has_ztf != ztf:
            # A mixed locus's only index epoch has no survey attribution.
            epochs.append(None)
        else:
            epochs.append(props.get("newest_alert_observation_time"))
    return epochs


def _epochs(route, field, requested, read):
    ztf = route.survey == "ztf"
    if route.broker == "lasair":
        return _lasair_epochs(route, field, requested, read), 2400000.5 if ztf else 0
    if route.broker == "antares":
        return _antares_epochs(route, field, read), 0
    if route.broker == "alerce":
        rows = _rows(read(route, {"order_by": "lastmjd", "order_mode": "DESC", "page": 1, "page_size": 20}), "items")
        return [row.get("lastmjd") for row in rows], 0
    start = requested - timedelta(days=2)
    dates = {"startdate": start.strftime("%Y-%m-%d %H:%M:%S"),
             "stopdate": requested.strftime("%Y-%m-%d %H:%M:%S")}
    column = "i:jd" if ztf else "r:midpointMjdTai"
    if route.route == "conesearch":
        params = {**field, "n": 10000 if ztf else 100}
    elif route.route == "anomaly":
        params = {"n": 20, "start_date": start.date().isoformat(), "stop_date": requested.date().isoformat()}
    else:
        tag = {"class": "SN candidate"} if ztf else {"tag": "most_likely_sn"}
        params = {**dates, **tag, "n": 20}
    rows = _rows(read(route, {**params, "columns": column}), "items")
    return [row.get(column) for row in rows], 2400000.5 if ztf else 0


def observe(route, field, read, now):
    requested = now()
    sample = {"requested_at_utc": requested.isoformat()}
    try:
        epochs, subtract = _epochs(route, field, requested, read)
        valid = [value - subtract for value in epochs
                 if type(value) in (int, float) and math.isfinite(value) and value > subtract]
        if not valid:
            return {**sample, "status": "no_observation_time" if epochs else "empty", "rows": len(epochs)}
        scale = "tai" if route.survey == "lsst" else "utc"
        detected = MJD_EPOCH + timedelta(days=mjd_to_utc(max(valid), scale))
        return {
            **sample, "status": "ok", "rows": len(epochs), "rows_with_time": len(valid),
            "newest_detection_utc": detected.isoformat(),
            "lag_seconds": round((requested - detected).total_seconds(), 3),
        }
    except Exception as error:
        return {**sample, "status": "unavailable", "failure": _limit_failure(error)}


def collect(survey, night, field, read, *, now=lambda: datetime.now(timezone.utc), timer=monotonic, wait=sleep,
            sample_count=PROBE_SAMPLES):
    routes = discovery_routes(survey)
    started_at = now().isoformat()
    if field.get("ra") is None and field.get("dec") is None:
        field = {**field, **_lasair_center(survey, read)}
    series = {route.key: {"selection": route.sample, "samples": []} for route in routes}
    with ThreadPoolExecutor(max_workers=len(routes)) as pool:
        first_tick = timer()
        for index in range(sample_count):
            delay = first_tick + index * PROBE_INTERVAL_SECONDS - timer()
            if delay > 0:
                wait(delay)
            futures = [pool.submit(observe, route, field, read, now) for route in routes]
            for route, future in zip(routes, futures):
                series[route.key]["samples"].append(future.result())
    return {survey: {"night": night.isoformat(), "started_at_utc": started_at,
                     "interval_seconds": PROBE_INTERVAL_SECONDS, "cone": field, "routes": series}}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Omit both --ra and --dec to use the newest Lasair object's position.",
    )
    parser.add_argument("--survey", choices=("ztf", "lsst"))
    parser.add_argument("--night", type=date.fromisoformat, help="Local calendar date at the start of observations")
    parser.add_argument("--ra", type=float, help="Cone right ascension in degrees, supplied with --dec")
    parser.add_argument("--dec", type=float, help="Cone declination in degrees, supplied with --ra")
    parser.add_argument("--radius", type=float, help="Cone radius in arcseconds")
    parser.add_argument("--output", type=Path, default=Path("availability.json"))
    parser.add_argument("--publish", type=Path, metavar="PROBE_RESULT")
    args = parser.parse_args(argv)
    if args.publish:
        repository = os.environ["GITHUB_REPOSITORY"]
        revision = os.environ["AVAILABILITY_BASE_REVISION"]
        state = json.loads(STATE.read_text())
        draft = published_limit_state(repository)
        probe = {"data_availability": json.loads(args.publish.read_text())}
        state.update({key: entry for key, entry in draft.items() if key != "data_availability"
                      and entry["date"] >= state.get(key, {}).get("date", "")})
        state["data_availability"] = availability_runs(state, draft, probe)
        publish_limits(limit_files(state), repository=repository, revision=revision)
        return

    field = {"ra": args.ra, "dec": args.dec, "radius": args.radius}
    if args.survey is None or args.night is None or args.radius is None or not 0 < args.radius <= 1000:
        parser.error("provide a survey, observing night, and radius in (0,1000] arcsec")
    if (args.ra is not None or args.dec is not None) and not _valid_coordinates(args.ra, args.dec):
        parser.error("provide both --ra in [0,360) and --dec in [-90,90], or omit both for Lasair")
    socket.setdefaulttimeout(20)
    # These SDKs initialize overlapping Astropy modules. Load them before the
    # workers to avoid an import deadlock on the first simultaneous requests.
    import_module("alerce.core")
    import_module("antares_client.search")
    registry = EndpointRegistry()
    transports = {"rest": RestTransport(), "python_client": PythonClientTransport()}

    def read(route, params):
        return _limit_probe(route, params, registry, transports)

    try:
        result = collect(args.survey, args.night, field, read)
    except ValueError as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
