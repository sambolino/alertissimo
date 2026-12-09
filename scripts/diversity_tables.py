"""Generate the reference tables of the diversity documentation from provider mappings.

Tables live in the Markdown between marker comments::

    <!-- generated:crossmatch-matrix -->
    ...
    <!-- /generated:crossmatch-matrix -->

Usage::

    python scripts/diversity_tables.py           # rewrite the generated blocks
    python scripts/diversity_tables.py --check   # exit 1 if a block is out of date

The tables describe what the mappings *can* deliver, not what a particular object
returned; the documents' worked examples cover the latter.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PROVIDERS = ROOT / "alertissimo" / "data_layer" / "providers"
BROKERS = ("alerce", "fink", "lasair", "antares")
SURVEYS = ("ztf", "lsst")
DOCUMENTS = (ROOT / "docs" / "diversity" / "crossmatch.md",)

# Depth letters, in display order: what kind of information a catalogue record can carry.
CATEGORIES = (
    ("I", "identity", ("identity.",)),
    ("P", "position", ("position.",)),
    ("A", "astrometry and physical parameters",
     ("astrometric_solution.", "stellar_parameters.", "kinematics.")),
    ("M", "photometry", ("photometry.", "color.")),
    ("Z", "redshift or distance", ("redshift", "distance.")),
    ("L", "the catalogue's own label or classifier output", ("classification.",)),
    ("H", "a broker hypothesis about the transient", ("transient.",)),
)
TEMPLATE = "{producer}"


def mapping_keys(broker: str, survey: str) -> list[str]:
    document = yaml.safe_load((PROVIDERS / broker / survey / "mappings.yaml").read_text(encoding="utf-8"))
    mappings = document.get("mappings", document)
    return [key for key in mappings if isinstance(key, str) and key.startswith("crossmatch@")]


def templated_producers(broker: str, survey: str) -> list[str]:
    """Producers a ``crossmatch@{producer}`` template can resolve to (from its value map)."""
    document = yaml.safe_load((PROVIDERS / broker / survey / "mappings.yaml").read_text(encoding="utf-8"))
    transforms = document.get("transforms", {})
    producers: set[str] = set()
    for key, sources in transforms.items():
        if not key.startswith(f"crossmatch@{TEMPLATE}:") or not key.endswith(".provenance.producer.id"):
            continue
        for spec in (sources or {}).values():
            if isinstance(spec, dict) and spec.get("type") == "value_map":
                producers.update(str(value) for value in (spec.get("map") or {}).values())
    return sorted(producers)


def category(path: str) -> str | None:
    for letter, _label, prefixes in CATEGORIES:
        if path.startswith(prefixes):
            return letter
    return None


def coverage() -> dict[str, dict[str, set[str]]]:
    """producer -> "broker/survey" -> set of depth letters."""
    table: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for broker in BROKERS:
        for survey in SURVEYS:
            pair = f"{broker}/{survey}"
            templates = templated_producers(broker, survey)
            for key in mapping_keys(broker, survey):
                qualifier, _, path = key.partition(".")
                producer = qualifier[len("crossmatch@"):].split(":", 1)[0]
                letter = category(path)
                targets = templates if producer == TEMPLATE else [producer]
                for target in targets:
                    table[target][pair]  # register the cell even without a depth letter
                    if letter:
                        table[target][pair].add(letter)
    return table


def crossmatch_matrix() -> str:
    table = coverage()
    pairs = [f"{broker}/{survey}" for broker in BROKERS for survey in SURVEYS]
    order = "".join(letter for letter, _label, _prefixes in CATEGORIES)
    header = "| Catalogue producer | " + " | ".join(
        f"{broker.capitalize() if broker != 'alerce' else 'ALeRCE'} {survey.upper()}"
        .replace("Antares", "ANTARES") for broker, survey in (p.split("/") for p in pairs)) + " |"
    lines = [header, "|---|" + "---|" * len(pairs)]
    for producer in sorted(table, key=lambda name: (name == "unknown", name)):
        cells = []
        for pair in pairs:
            if pair not in table[producer]:
                cells.append("")
                continue
            letters = "".join(sorted(table[producer][pair], key=order.index))
            cells.append(letters or "·")
        lines.append(f"| `{producer}` | " + " | ".join(cells) + " |")
    legend = "; ".join(f"**{letter}** {label}" for letter, label, _prefixes in CATEGORIES)
    return "\n".join(lines) + f"\n\nLetters: {legend}; **·** matched, with only separation or bookkeeping mapped."


GENERATORS = {"crossmatch-matrix": crossmatch_matrix}
BLOCK = re.compile(r"(<!-- generated:(?P<name>[a-z-]+) -->\n)(?P<body>.*?)(\n<!-- /generated:(?P=name) -->)", re.S)


def render(text: str) -> str:
    def replace(match):
        name = match.group("name")
        if name not in GENERATORS:
            raise SystemExit(f"diversity_tables: unknown generated block {name!r}")
        return match.group(1) + GENERATORS[name]() + match.group(4)
    return BLOCK.sub(replace, text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--check", action="store_true", help="fail if a generated block is out of date")
    args = parser.parse_args(argv)
    stale = []
    for path in DOCUMENTS:
        text = path.read_text(encoding="utf-8")
        updated = render(text)
        if updated != text:
            if args.check:
                stale.append(path.relative_to(ROOT).as_posix())
            else:
                path.write_text(updated, encoding="utf-8")
    for path in stale:
        print(f"diversity_tables: out of date: {path}; run `python scripts/diversity_tables.py`", file=sys.stderr)
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
