"""Generate the reference tables of the diversity documentation from provider declarations.

Tables live in the Markdown between marker comments::

    <!-- generated:crossmatch-matrix -->
    ...
    <!-- /generated:crossmatch-matrix -->

Usage::

    python scripts/diversity_tables.py           # rewrite the generated blocks
    python scripts/diversity_tables.py --check   # exit 1 if a block is out of date

The tables describe what the declarations *can* deliver (mappings, classifier
inventories, the taxonomy), not what a particular object returned; the documents'
worked examples cover the latter.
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
TAXONOMY = ROOT / "alertissimo" / "data_layer" / "semantic_model" / "classification_taxonomy.yaml"
BROKERS = ("alerce", "fink", "lasair", "antares")
SURVEYS = ("ztf", "lsst")
DOCUMENTS = (
    ROOT / "docs" / "diversity" / "crossmatch.md",
    ROOT / "docs" / "diversity" / "classification.md",
)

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


PAIRS = [f"{broker}/{survey}" for broker in BROKERS for survey in SURVEYS]


def pair_title(pair: str) -> str:
    broker, survey = pair.split("/")
    name = {"alerce": "ALeRCE", "antares": "ANTARES"}.get(broker, broker.capitalize())
    return f"{name} {survey.upper()}"


def crossmatch_matrix() -> str:
    table = coverage()
    pairs = PAIRS
    order = "".join(letter for letter, _label, _prefixes in CATEGORIES)
    header = "| Catalogue producer | " + " | ".join(pair_title(pair) for pair in pairs) + " |"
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


# Classifier kinds as declared in each pair's classifiers.yaml, in display order.
KINDS = (
    ("M", "model", "model"),
    ("C", "conditional_model", "conditional model (presupposes a class)"),
    ("X", "contextual", "contextual (reasons from the surroundings)"),
    ("B", "broker_composite", "broker composite"),
    ("S", "score_only", "score only (no categorical label)"),
    ("R", "reported", "reported (an external report, such as TNS)"),
    ("F", "filter_tag", "filter tag (membership, not a class)"),
)


def classifier_inventories() -> dict[str, dict]:
    return {pair: yaml.safe_load((PROVIDERS / pair / "classifiers.yaml").read_text(encoding="utf-8"))
            for pair in PAIRS}


def classifier_matrix() -> str:
    letters = {kind: letter for letter, kind, _label in KINDS}
    table: dict[str, dict[str, str]] = defaultdict(dict)
    for pair, inventory in classifier_inventories().items():
        headline = list(inventory.get("headline") or [])
        for entry in inventory["classifiers"]:
            producer = entry["producer"]
            cell = letters[entry["kind"]]
            if producer in headline:
                cell += f"★{headline.index(producer) + 1}"
            table[producer][pair] = cell
    lines = ["| Classifier producer | " + " | ".join(pair_title(pair) for pair in PAIRS) + " |",
             "|---|" + "---|" * len(PAIRS)]
    for producer in sorted(table):
        lines.append(f"| `{producer}` | " + " | ".join(table[producer].get(pair, "") for pair in PAIRS) + " |")
    legend = "; ".join(f"**{letter}** {label}" for letter, _kind, label in KINDS)
    return "\n".join(lines) + (f"\n\nKinds: {legend}. **★n** marks a headline source and its place in the "
                               "pair's headline order; a pair whose column has no ★ has no headline.")


def taxonomy_nodes() -> list[dict]:
    return yaml.safe_load(TAXONOMY.read_text(encoding="utf-8"))["nodes"]


def taxonomy_tree() -> str:
    nodes = [node for node in taxonomy_nodes() if node.get("used_for") != "unused"]
    shown = {node["code"] for node in nodes}
    lines = ["```mermaid", "flowchart LR"]
    for node in nodes:
        label = f'{node["code"]} {node["name"]}'.replace('"', "'")
        lines.append(f'  n{node["code"]}["{label}"]')
    for node in nodes:
        if node["parent"] is not None and node["parent"] in shown:
            lines.append(f'  n{node["parent"]} --> n{node["code"]}')
    local = " ".join(f'n{node["code"]}' for node in nodes if node.get("origin") != "elasticc")
    lines.append("  classDef local stroke-dasharray: 5 3")
    lines.append(f"  class {local.replace(' ', ',')} local")
    lines.append("```")
    omitted = sorted(node["code"] for node in taxonomy_nodes() if node.get("used_for") == "unused")
    return "\n".join(lines) + ("\n\nDashed boxes are Alertissimo's local extensions; the rest are ELAsTiCC codes. "
                               f"Unused `/Other` nodes ({', '.join(map(str, omitted))}) are not drawn.")


def taxonomy_unions() -> str:
    names = {node["code"]: node["name"] for node in taxonomy_nodes()}
    document = yaml.safe_load(TAXONOMY.read_text(encoding="utf-8"))
    lines = ["| Alias | Codes |", "|---|---|"]
    for alias in document["aliases"]:
        if len(alias["codes"]) > 1:
            codes = ", ".join(f"{code} {names[code]}" for code in sorted(alias["codes"]))
            lines.append(f'| `"{alias["alias"]}"` | {codes} |')
    return "\n".join(lines)


GENERATORS = {
    "crossmatch-matrix": crossmatch_matrix,
    "classifier-matrix": classifier_matrix,
    "taxonomy-tree": taxonomy_tree,
    "taxonomy-unions": taxonomy_unions,
}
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
