"""Pure, provider-neutral transforms for constrained SQL request fragments."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

from .temporal import time_bound


_COLUMN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_SQL_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NATIVE_TOKENS = re.compile(
    r"""'(?:''|\\.|[^'\\])*'|"(?:""|\\.|[^"\\])*"|\x60[A-Za-z_][A-Za-z0-9_]*\x60"""
    r"""|--|/\*|[A-Za-z_][A-Za-z0-9_]*|\S""",
    re.DOTALL,
)
_LASAIR_NATIVE_COLUMNS = {
    "ztf": "objects.objectId,objects.ramean,objects.decmean,objects.jdmax,objects.jdmin,objects.ncand",
    "lsst": ("objects.diaObjectId,objects.ra,objects.decl,objects.firstDiaSourceMjdTai,"
             "objects.lastDiaSourceMjdTai,objects.nDiaSources"),
}


def lasair_summary_columns(origin: str) -> str:
    """Fixed Lasair object-summary projection for opaque discovery."""
    return _LASAIR_NATIVE_COLUMNS[origin]


def lasair_native_params(text: str, origin: str) -> dict:
    """Pass SQL qualifiers to Lasair as written, with objects for the fixed projection."""
    tokens = _NATIVE_TOKENS.findall(text)
    if not tokens or any(token in {"'", '"', "`", ";", "--", "/*", "#", "\0"} for token in tokens):
        raise ValueError("Lasair native queries require one condition without comments or statement separators")
    if any(token.lower() in {"select", "where", "union", "limit", "offset", "into", "procedure"}
           for token in tokens):
        raise ValueError("Lasair native queries take only conditions; Alertissimo sets the projection and row limit")
    tables = {"objects": None}
    for left, dot, right in zip(tokens, tokens[1:], tokens[2:]):
        if dot == "." and _SQL_IDENTIFIER.fullmatch(left.strip("`")) and _SQL_IDENTIFIER.fullmatch(right.strip("`")):
            tables[left] = None
    return {"selected": lasair_summary_columns(origin), "tables": ",".join(tables),
            "conditions": text, "limit": 1000, "offset": 0}


def validate_lasair_native_filter(text: str) -> None:
    """Require a condition that can be parenthesized with an ID restriction."""
    tokens = _NATIVE_TOKENS.findall(text)
    if {"order", "group", "having"}.intersection(token.lower() for token in tokens):
        raise ValueError("a native filter takes a condition without ordering or grouping")
    depth = 0
    for token in tokens:
        depth += (token == "(") - (token == ")")
        if depth < 0:
            break
    if depth:
        raise ValueError("a native filter requires balanced parentheses")


def intersect_native_condition(text: str, membership: str) -> str:
    """Conjoin a native SQL condition with the declared ID membership expression."""
    validate_lasair_native_filter(text)
    return f"({text}) AND ({membership})"


def string_membership_condition(
    target_id: Any,
    *,
    column: str,
    value_pattern: str,
) -> str:
    """Build a quoted SQL ``IN`` condition from validated canonical IDs."""

    if not _COLUMN.fullmatch(column):
        raise ValueError(f"invalid SQL membership column {column!r}")
    values = target_id if isinstance(target_id, (list, tuple)) else (target_id,)
    if not values:
        raise ValueError("SQL membership condition requires at least one value")

    pattern = re.compile(value_pattern)
    normalized = tuple(str(value) for value in values)
    invalid = tuple(value for value in normalized if not pattern.fullmatch(value))
    if invalid:
        raise ValueError(f"invalid SQL membership values: {invalid!r}")

    quoted = ",".join(f'"{value}"' for value in normalized)
    return f"{column} IN ({quoted})"


def numeric_comparison(column: str, operator: str, value: Any, *, subtract: float = 0) -> str:
    """Render a declared numeric comparison; never interpolate arbitrary text.

    Subtraction operates on the raw column, matching the response transform
    without rounding a canonical bound through an inverse unit conversion.
    """
    if not _COLUMN.fullmatch(column) or operator not in {"=", "<", "<=", ">", ">="}:
        raise ValueError("invalid SQL comparison column or operator")
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("SQL comparison requires a finite numeric literal")
    if type(subtract) not in (int, float) or not math.isfinite(subtract):
        raise ValueError("SQL subtraction requires a finite number")
    expression = f"({column} - {subtract!r})" if subtract else column
    return f"{expression} {operator} {value!r}"


def enum_comparison(column: str, operator: str, value: Any, *, values: tuple) -> str:
    """Render equality to an explicitly declared, SQL-safe symbolic label.

    No escaping policy or database SQL mode is inferred. Both the domain and
    the requested value must be simple symbols; arbitrary strings stay local.
    Database collation can make this a superset, so callers retain a recheck.
    """
    if (not _COLUMN.fullmatch(column) or operator != "=" or not values
        or any(type(item) is not str or not re.fullmatch(r"[A-Z][A-Z0-9_]*", item) for item in values)
        or type(value) is not str or value not in values):
        raise ValueError("SQL symbolic equality requires an admitted safe label")
    return f'{column} = "{value}"'


def validate_time_window_options(*, last_column: str, subtract: float, order_by: str,
                                 first_column: str | None = None, time_scale: str = "utc") -> None:
    from .temporal import validate_time_scale
    validate_time_scale(time_scale)
    columns = (last_column, order_by) if first_column is None else (first_column, last_column, order_by)
    for column in columns:
        if not isinstance(column, str) or not _COLUMN.fullmatch(column):
            raise ValueError("invalid SQL time column or ordering identifier")
    if first_column == last_column:
        raise ValueError("first and last SQL time columns must be distinct")
    if type(subtract) not in (int, float) or not math.isfinite(subtract):
        raise ValueError("SQL time subtraction requires a finite number")


def time_window_condition(*, time_context: Mapping, last_column: str, subtract: float, order_by: str,
                          first_column: str | None = None, time_scale: str = "utc") -> str:
    """Encode a resolved window using declared summary columns and subtraction.

    Detection mode prefilters using the latest epoch and, when declared, the first.
    Without a verified first column, only the lower bound is safe.
    A recipe must supply required detection evidence for actual membership.
    First/last modes encode the corresponding closed summary-time interval.

    JD columns additionally get a wider, indexable raw-column prefilter. Keep
    the canonical subtraction comparisons: inverting their bounds alone could
    change membership through floating-point rounding.
    """
    validate_time_window_options(first_column=first_column, last_column=last_column,
                                 subtract=subtract, order_by=order_by, time_scale=time_scale)
    mode = time_context.get("mode", "detection")
    lower_column = first_column if mode == "first" else last_column
    if lower_column is None:
        raise ValueError("SQL first-detection window requires a first column")
    start, end = time_bound(time_context=time_context, bound="range", encoding="mjd", mode=mode, time_scale=time_scale)
    upper_column = last_column if mode == "last" else first_column
    conditions = [numeric_comparison(lower_column, ">=", start, subtract=subtract)]
    if upper_column is not None:
        conditions.append(numeric_comparison(upper_column, "<=", end, subtract=subtract))
    if subtract == 2400000.5:
        # One second is wider than double rounding across datetime's supported
        # JD range. Pad encoded numbers, avoiding datetime min/max overflow;
        # nextafter ensures the prefilter bounds round outwards as well.
        padding_days = 1 / 86400
        native_start = math.nextafter(start + subtract - padding_days, -math.inf)
        prefilter = [numeric_comparison(lower_column, ">=", native_start)]
        if upper_column is not None:
            native_end = math.nextafter(end + subtract + padding_days, math.inf)
            prefilter.append(numeric_comparison(upper_column, "<=", native_end))
        conditions[:0] = prefilter
    return " AND ".join(f"({condition})" for condition in conditions) + f" ORDER BY {order_by}"


def conjoin_ordered_conditions(left: str, right: str) -> str:
    """Conjoin two compiled WHERE fragments, keeping one matching ORDER BY.

    These inputs are trusted compiler/encoder products, not public raw SQL.
    Reject mismatched/missing ordering rather than guessing how to combine it.
    """
    parts = []
    ordering = None
    for value in (left, right):
        if not isinstance(value, str) or value.count(" ORDER BY ") != 1:
            raise ValueError("SQL composition requires one declared ordering per fragment")
        body, _, column = value.partition(" ORDER BY ")
        if not body.strip() or not _COLUMN.fullmatch(column):
            raise ValueError("invalid compiled SQL condition or ordering")
        if ordering is not None and column != ordering:
            raise ValueError("SQL condition orderings conflict")
        ordering = column
        parts.append(body)
    return f"({parts[0]}) AND ({parts[1]}) ORDER BY {ordering}"


def newest_first_conditions(conditions: str, *, recency_column: str, identity_column: str) -> str:
    """Order a compiler-owned scan after identity-ordered fragments are conjoined.

    This never changes the non-walk identity-ordered completeness path. Column
    identifiers come from mapped declarations, never public raw SQL.
    """
    if (not isinstance(recency_column, str) or not _COLUMN.fullmatch(recency_column)
        or not isinstance(identity_column, str) or not _COLUMN.fullmatch(identity_column)
        or recency_column == identity_column):
        raise ValueError("newest-first ordering requires distinct mapped recency and identity columns")
    if not isinstance(conditions, str) or conditions.count(" ORDER BY ") != 1:
        raise ValueError("newest-first ordering requires one compiled identity ordering")
    body, _, ordering = conditions.partition(" ORDER BY ")
    expected = f"{recency_column} DESC, {identity_column}"
    if not body.strip() or ordering not in (identity_column, expected):
        raise ValueError("newest-first ordering conflicts with compiled identity ordering")
    return f"{body} ORDER BY {expected}"


__all__ = ["string_membership_condition", "numeric_comparison", "enum_comparison", "time_window_condition",
           "validate_time_window_options", "conjoin_ordered_conditions", "newest_first_conditions"]
