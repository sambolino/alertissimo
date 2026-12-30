"""Generate the provider limits page from Alertissimo's declarations and last audit."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
from statistics import median
import sys

import yaml

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from alertissimo.data_layer.transforms.temporal import first_appearance_lags
PROVIDERS = ROOT / "alertissimo/data_layer/providers"
POLICY = ROOT / "alertissimo/data_layer/execution/policy.yaml"
STATE = ROOT / "docs/limits-audit.json"
PAGE = ROOT / "docs/limits.md"

DOCUMENTED_LIMITS = {
    "rate_limit": "Rate limit",
    "oldest_data_served": "Oldest data served",
    "stream_retention": "Stream retention",
    "data_availability": "Data availability",
}


@dataclass(frozen=True)
class RouteLimit:
    broker: str
    survey: str
    route: str
    kind: str
    parameter: str | None = None
    value: str = ""
    source: str | None = None

    @property
    def checkable(self):
        return self.kind in {"Page size", "Result ceiling", "Scan cap", "Client-managed paging"}

    @property
    def key(self):
        return f"{self.broker}/{self.survey}/{self.route}"


def declared_limits(providers=PROVIDERS):
    for path in sorted(providers.glob("*/*/endpoints.yaml")):
        broker, survey = path.parent.parent.name, path.parent.name
        endpoints = yaml.safe_load(path.read_text())["endpoints"]
        recipes = yaml.safe_load(path.with_name("capabilities.yaml").read_text())["recipes"]
        for route, endpoint in endpoints.items():
            calls = [call for variants in recipes.values() for recipe in variants
                     for call in recipe["calls"] if call["endpoint"] == route]
            params = endpoint.get("params", {})
            output = endpoint.get("output", {})
            sizes = [name for name in ("page_size", "limit") if params.get(name, {}).get("role") == "pagination"]
            if any(param.get("role") == "pagination" for param in params.values()):
                if len(sizes) != 1:
                    raise ValueError(f"{broker}/{survey}/{route}: expected one declared page-size parameter")
                name, = sizes
                maximum = params[name].get("auto_page_size_max")
                if type(maximum) is not int or maximum <= 0:
                    raise ValueError(f"{broker}/{survey}/{route}: {name} requires a positive auto_page_size_max")
                yield RouteLimit(broker, survey, route, "Page size", name, str(maximum))
            caps = [name for name, param in params.items() if param.get("role") == "result_limit"]
            scan_cap = any(warning.startswith("provider_truncation_possible:") for warning in output.get("warnings", ()))
            if calls and "n" in params and (("n" in caps) == scan_cap):
                raise ValueError(f"{broker}/{survey}/{route}: n needs exactly one result-limit role or scan-cap warning")
            for name in caps + (["n"] if scan_cap and "n" in params else []):
                options = {call.get("params", {}).get(name, {}).get("value", params[name].get("default"))
                           for call in calls} or {params[name].get("default")}
                values = "/".join(str(value) for value in sorted(options) if value is not None)
                yield RouteLimit(broker, survey, route, "Scan cap" if scan_cap else "Result ceiling", name, values)
            if output.get("type") == "iterator":
                yield RouteLimit(broker, survey, route, "Client-managed paging")
            for name, param in params.items():
                maximum = param.get("binding", {}).get("max_items")
                if maximum is not None:
                    yield RouteLimit(broker, survey, route, "Batch size", name, str(maximum))
            for field, kind in DOCUMENTED_LIMITS.items():
                if field not in endpoint:
                    continue
                value, source = endpoint[field], endpoint.get(f"{field}_source")
                if not isinstance(value, str) or not value.strip() or not (
                    isinstance(source, str) and source.startswith("https://")
                ):
                    raise ValueError(f"{broker}/{survey}/{route}: {field} requires text and an HTTPS source")
                yield RouteLimit(broker, survey, route, kind, value=value, source=source)


_ROW = {"alerce": "object", "antares": "locus", "fink": "alert", "lasair": "object"}
_BEHAVIOUR = {
    "Page size": "Follow another page after a full page",
    "Result ceiling": "Fail when the returned row count reaches the ceiling",
    "Scan cap": "Warn that the provider may have scanned an incomplete population",
    "Client-managed paging": "Follow the iterator to exhaustion or fail at the local result ceiling",
    "Batch size": "Split identity requests into declared batch sizes",
}


def limit_attempt(entry):
    message = entry["observed"]
    if failure := entry.get("failure"):
        message += f" Failure class: {failure}."
    if (verified := entry.get("last_verified")) and (
        entry["status"] != "verified" or verified["date"] != entry["date"]
    ):
        message += f" Last verified ({verified['date']}). {verified['observed']}"
    return message


def _observation(entry):
    if not entry:
        return "Unavailable (not yet audited)"
    message = f"{entry['status'].capitalize()} ({entry['date']})"
    return (message + ". " + limit_attempt(entry)).replace("|", r"\|")


def availability_runs(*states):
    """Keep the most recent complete series for each survey."""
    latest = {}
    for state in states:
        for survey, run in state.get("data_availability", {}).items():
            saved = latest.get(survey)
            if saved is None or run["started_at_utc"] > saved["started_at_utc"]:
                latest[survey] = run
    return latest


def _availability_lines(runs):
    lines = [
        "## Measured data availability", "",
        "First-appearance delay is measured from a detection time to the first sample in which it advances the route's "
        "newest detection. The first timed sample establishes a baseline unless the route was previously empty. "
        "Typical is the median. Cone and named selections describe their sampled populations.", "",
        "When RA and Dec are omitted, the probe fixes the cone centre at the first sample where Lasair's newest "
        "object has a detection less than one hour old and a valid position.", "",
        "A first appearance is a sample in which a route returns a newer detection than in the previous sample, so a "
        "six-hour run has at most 23. The count measures how often new data reached the route, not how many alerts "
        "it received. A route with no timed response was not measured. [Monitoring, section 4]"
        "(monitoring.md#4-how-fresh-broker-data-is) explains the method and compares the published nights.", "",
    ]
    if not runs:
        return lines + ["No observing-window probes have been published.", ""]
    for survey, run in sorted(runs.items()):
        cone = run["cone"]
        field = (f"Sampled cone at ({cone['ra']}°, {cone['dec']}°), {cone['radius']} arcsec."
                 if cone.get("ra") is not None else "No fresh Lasair detection supplied a cone centre.")
        lines += [
            f"### {survey.upper()} observing night of {run['night']}", "",
            f"Started {run['started_at_utc']}. Cadence {run['interval_seconds'] // 60} minutes. "
            f"{field}", "",
            "| Discovery route | Sample | Timed responses | Newest detection in last timed response (UTC) | First-appearance delay (minutes) | Other responses |",
            "|---|---|---|---|---|---|",
        ]
        for route, evidence in sorted(run["routes"].items()):
            samples = evidence["samples"]
            timed = [point for point in samples if point["status"] == "ok"]
            lags = first_appearance_lags(samples)
            if not timed:
                delays = "not measured"
            elif lags:
                count = f"{len(lags)} first appearance" + ("" if len(lags) == 1 else "s")
                delays = f"{median(lags) / 60:.1f} typical, {max(lags) / 60:.1f} longest ({count})"
            else:
                delays = "no new detection during the run"
            newest = timed[-1]["newest_detection_utc"] if timed else "—"
            other = ", ".join(
                f"{count} {status.replace('_', ' ')}"
                for status in ("empty", "no_observation_time", "unavailable", "waiting_for_cone")
                if (count := sum(point["status"] == status for point in samples))
            ) or "—"
            lines.append(f"| `{route}` | {evidence['selection']} | {len(timed)}/{len(samples)} | {newest} | {delays} | {other} |")
        lines.append("")
    return lines


def render(state, *, providers=PROVIDERS, policy_path=POLICY):
    policy = yaml.safe_load(policy_path.read_text())
    pagination = policy["pagination"]
    iterator_ceiling = pagination["default_auto_page_size"] * pagination["max_auto_pages"]
    lines = [
        "# Provider limits",
        "",
        "One row is one item returned by a provider. ALeRCE and Lasair object queries return object rows. "
        "Fink can return several alert rows for the same object. ANTARES returns loci, which can contain alerts from more than one survey.",
        "",
        "- **Page size** is the number of rows per request. Alertissimo follows pages until the provider indicates exhaustion or a page is short. "
        "A safe requested size can be lower than the provider's maximum.",
        "- **Pages followed** is Alertissimo's ceiling on a paginated scan. When another page is required beyond that ceiling, "
        "Alertissimo fails and asks you to narrow the search.",
        "- **Result ceiling** is the maximum rows in a single limited response. When the response reaches the ceiling, "
        "Alertissimo fails because more rows may exist.",
        "- **Scan cap** limits how many rows a provider reads before filtering. Alertissimo warns because an empty response can still be incomplete.",
        "- **Client-managed paging** is followed by the provider's client. Alertissimo counts ANTARES loci before survey filtering "
        f"and fails on reaching {iterator_ceiling} loci in one execution. The ceiling uses the default automatic page size "
        "multiplied by the page allowance. ANTARES `search` also has a fixed upper ceiling of 3000 loci. "
        "Narrow your search if the ceiling is reached.",
        "",
        f"**Run-wide evidence budgets.** Alertissimo warns above {policy['evidence_soft_calls']} planned evidence calls "
        f"and fails before exceeding {policy['evidence_max_calls']} actual evidence calls. "
        f"A latest walk has its own ceiling of {policy['evidence_latest_walk_max_calls']} evidence calls. "
        "A policy stop means the search stopped before completeness was established.",
        "",
        f"**Monitoring policy.** Minimum batch interval {policy['monitor_min_batch_seconds']} seconds. "
        f"Maximum {policy['monitor_max_watched_objects']} watched objects per program. "
        f"Default polling overlap {policy['monitor_default_delay_seconds']} seconds "
        "when a broker and survey lack a declared cadence or measured lag.",
        "",
        "The weekly audit checks declared requests and records availability. A failed probe records its failure class and retains the last verification. "
        "The audit reports differences for review and leaves the declarations for a normal PR.",
        "Before merging an audit draft, the maintainer runs or approves the Documentation pages workflow on the draft branch and checks that it passes.",
        "",
    ]
    routes = list(declared_limits(providers))
    # A source that declares no limits (GraceDB) gets no section.
    pairs = sorted({(route.broker, route.survey) for route in routes})
    for broker, survey in pairs:
        lines.extend([
            f"## {broker} / {survey.upper()}", "",
            "| Route | Row | Limit | Declared value | Alertissimo behaviour | Latest audit |",
            "|---|---|---|---|---|---|",
        ])
        for route in (item for item in routes if (item.broker, item.survey) == (broker, survey)):
            value = f"`{route.parameter}` = {route.value}" if route.parameter else route.value or "Provider iterator"
            behaviour = _BEHAVIOUR.get(route.kind, "Provider declaration")
            observation = (_observation(state.get(route.key)) if route.checkable
                           else f"Declared ([source]({route.source}))" if route.source
                           else "Declared (endpoint binding)")
            if route.kind == "Page size":
                value = f"{route.value} rows per page"
                behaviour = f"Alertissimo asks for up to {route.value} rows per page and follows full pages"
                if (broker, survey) == ("alerce", "lsst"):
                    behaviour += f". The provider rejects more than {route.value}"
            if route.kind == "Scan cap":
                value += " alert rows per HEALPix pixel"
            if route.kind == "Client-managed paging":
                value += f", local ceiling of {iterator_ceiling} loci"
            lines.append(f"| `{route.route}` | {_ROW[broker]} | {route.kind} | {value} | "
                         f"{behaviour} | {observation} |")
            if route.kind == "Page size":
                pages = pagination["max_auto_pages"]
                maximum = int(route.value) * pages
                lines.append(f"| `{route.route}` | {_ROW[broker]} | Pages followed | "
                             f"{route.value} × {pages} = {maximum} {_ROW[broker]} rows per paginated execution "
                             "| Fail if another page is needed. Narrow the search | Local execution policy |")
        if (broker, survey) == ("fink", "lsst"):
            lines.extend(["", "`tags` and `resolver` are unused by Alertissimo capabilities."])
        lines.append("")
    lines.extend(_availability_lines(availability_runs(state)))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    generated = render(json.loads(STATE.read_text()))
    if args.check:
        if not PAGE.is_file() or PAGE.read_text() != generated:
            print(f"{PAGE.relative_to(ROOT)} is stale. Run python scripts/provider_limits.py.")
            return 1
    else:
        PAGE.write_text(generated)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
