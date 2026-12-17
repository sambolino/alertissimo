"""Same-row bindings for terminal value mappings and their declared domains."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
import re

from .payload_paths import RawFieldMissing, extract_raw_field, matches_row_filter


@dataclass(frozen=True)
class TerminalBinding:
    name: str
    field: str
    values: tuple[tuple[object, str], ...]

    def resolve(self, row):
        value = extract_raw_field(row, self.field)
        if self.values:
            return next((name for key, name in self.values
                         if type(key) is type(value) and key == value), None)
        if not isinstance(value, str):
            return None
        return terminal_identifier(value)


def terminal_identifier(name: str) -> str | None:
    return re.sub(r"[^A-Za-z0-9_]+", "_", name.strip()) or None


@dataclass(frozen=True)
class TerminalValue:
    path: str
    value_field: str
    bindings: tuple[TerminalBinding, ...]
    row_filter: dict

    def paths(self):
        """Expose finite mapped domains while retaining open identifier parameters."""
        domains = [[{binding.name: value} for _, value in binding.values]
                   or [{binding.name: "{" + binding.name + "}"}] for binding in self.bindings]
        return tuple(self.path.format(**{key: value for entry in choice
                                        for key, value in entry.items()})
                     for choice in product(*domains))

    def bind(self, row):
        if not matches_row_filter(row, self.row_filter):
            return None
        try:
            names = {binding.name: binding.resolve(row) for binding in self.bindings}
        except RawFieldMissing:
            return None
        if None in names.values():
            return None
        return self.path.format(**names)


def prepare_terminal_values(definition):
    return tuple(
        TerminalValue(item["path"], item["value"], tuple(
            TerminalBinding(name, binding["field"], tuple(binding.get("map", {}).items()))
            for name, binding in item["bindings"].items()
        ), item.get("row_filter", {}))
        for item in definition.get("terminal_values", ())
    )


def terminal_inputs(definition):
    """Return raw inputs given semantic meaning by terminal assembly."""
    assembly = definition.get("assembly")
    if assembly is None:
        return set()
    return {
        assembly["version_field"],
        *(field for item in prepare_terminal_values(definition) for field in (
            item.value_field, *item.row_filter, *(binding.field for binding in item.bindings),
        )),
    }
