"""Lark-backed parser for the formal Alertissimo DSL grammar."""

from __future__ import annotations

from functools import lru_cache
from importlib.resources import files
import json
import re
from typing import Literal

from lark import Lark, Transformer, UnexpectedInput, v_args
from lark.exceptions import VisitError

from alertissimo.orchestration.ir.models import ProviderSelection

from .expression import ExpressionParseError, parse_expression, parse_initial_where

from .surface import (
    AngularRadius,
    CandidateSet,
    ConfirmClause,
    DSLParseError,
    Duration,
    ExportClause,
    FilterClause,
    InsideClause,
    LatestClause,
    LookupCandidateSet,
    MatchClause,
    MonitorClause,
    NotifyClause,
    OrderByClause,
    RankedByClause,
    RequirementClause,
    SurfaceFragment,
    SurfaceScript,
    WhereClause,
    WithinClause,
)

_DURATION_RE = re.compile(
    r"^(?P<value>\d+(?:\.\d*)?|\.\d+)(?P<unit>s|min|h|d|w)$", re.IGNORECASE
)
_ANGLE_RE = re.compile(
    r"^(?P<value>\d+(?:\.\d*)?|\.\d+)(?P<unit>deg|arcmin|arcsec)?$",
    re.IGNORECASE,
)
_WITHIN_PREFIX = re.compile(r"^(?:(?:first|last)\s+)?within(?:\s|$)", re.IGNORECASE)
_CLAUSE_PREFIXES = (
    "inside",
    "within ",
    "latest ",
    "where ",
    "filter ",
    "with ",
    "confirm ",
    "match",
    "order by ",
    "ranked by ",
    "monitor ",
    "export ",
    "notify ",
)


def grammar_text() -> str:
    """Return the version-controlled formal grammar used by the parser."""

    return files("alertissimo.dsl").joinpath("grammar.lark").read_text(
        encoding="utf-8"
    )


@lru_cache(maxsize=1)
def _lark_parser() -> Lark:
    return Lark(
        grammar_text(),
        parser="lalr",
        lexer="contextual",
        propagate_positions=True,
        start=["start", "fragment"],
    )


def _parse_duration(raw: str) -> Duration:
    match = _DURATION_RE.fullmatch(raw.strip())
    if match is None:
        raise ValueError("invalid duration")
    return Duration(
        value=float(match.group("value")),
        unit=match.group("unit").lower(),
    )


def _parse_angle(raw: str) -> AngularRadius:
    match = _ANGLE_RE.fullmatch(raw.strip())
    if match is None:
        raise ValueError("invalid angular radius")
    unit = match.group("unit")
    return AngularRadius(
        value=float(match.group("value")),
        unit=unit.lower() if unit else None,
    )


def _split_direction(
    raw: str,
) -> tuple[str, Literal["asc", "desc"] | None]:
    text = raw.strip()
    parts = text.rsplit(None, 1)
    if len(parts) == 2 and parts[1].lower() in {"asc", "desc"}:
        return text[: -len(parts[1])].rstrip(), parts[1].lower()  # type: ignore[return-value]
    return text, None


def _with_predicates(
    requirement: RequirementClause,
    predicates: tuple[str, ...],
) -> RequirementClause:
    """Rebuild a requirement so Pydantic validates attached predicates.

    ``model_copy(update=...)`` deliberately skips validation in Pydantic v2 and
    must not be used at this syntax boundary: scoped predicates need to pass the
    same production expression grammar as top-level WHERE/FILTER conditions.
    """

    return RequirementClause.model_validate(
        {
            **requirement.model_dump(),
            "predicates": predicates,
        }
    )


class _SurfaceTransformer(Transformer):
    """Transform formal syntax directly into the provider-independent surface AST."""

    def __init__(self, source: str, *, candidate_sources=()):
        super().__init__()
        self.source = source
        self.origins = tuple(dict.fromkeys(source.origin for source in candidate_sources if source.origin))
        self.brokers = tuple(dict.fromkeys(source.broker for source in candidate_sources if source.broker))
        self.requirement_scope = None

    def _remember_candidates(self, candidates):
        self.origins = candidates.origins
        self.brokers = candidates.effective_brokers
        return candidates

    @v_args(meta=True)
    def predicate_text(self, meta, _items):
        return self._read_predicate(meta, initial=False)

    @v_args(meta=True)
    def initial_predicate_text(self, meta, _items):
        return self._read_predicate(meta, initial=True)

    def _read_predicate(self, meta, *, initial):
        raw = self.source[meta.start_pos:meta.end_pos]
        value = raw.strip()
        start = meta.start_pos + len(raw) - len(raw.lstrip())
        try:
            if initial:
                return parse_initial_where(value)
            parse_expression(value)
        except ExpressionParseError as error:
            prefix = self.source[:start]
            base_line = prefix.count("\n") + 1
            base_column = len(prefix.rsplit("\n", 1)[-1]) + 1
            relative_line = error.line or 1
            column = error.column or 1
            message = error.message
            if "/" in value and self.origins:
                from .validation import _semantic_path_model, _slash_feature_hint, resolve_record_type
                model = _semantic_path_model()
                requirement = self.requirement_scope
                hint = _slash_feature_hint(
                    value, model, offset=sum(map(len, value.splitlines(keepends=True)[:relative_line - 1])) + column - 1,
                    origins=self.origins,
                    brokers=(requirement.brokers or self.brokers) if requirement else self.brokers,
                    scoped_noun=resolve_record_type(requirement.product, model.record_types) if requirement else None,
                    scoped_producer=requirement.source if requirement else None,
                    scoped_channel=requirement.via if requirement else None,
                )
                if hint:
                    message += f" ({hint})"
            raise DSLParseError(message, line=base_line + relative_line - 1,
                                column=column + (base_column - 1 if relative_line == 1 else 0)) from error
        return value

    def start(self, items):
        return items[0]

    def script(self, items):
        clauses = []
        provider_selection = None
        for item in items[1:]:
            if isinstance(item, tuple):
                where, provider_selection = item
                if where is not None:
                    clauses.append(where)
            else:
                clauses.append(item)
        return SurfaceScript(candidates=items[0], clauses=clauses,
                             provider_selection=provider_selection)

    def fragment(self, items):
        return SurfaceFragment(clauses=tuple(items))

    def origin_list(self, items):
        return tuple(str(item).lower() for item in items)

    def broker_list(self, items):
        return tuple(str(item).lower() for item in items)

    def voice(self, items):
        return ":".join(str(item).lower() for item in items)

    def voice_list(self, items):
        return tuple(items)

    def via_clause(self, items):
        return "via", str(items[0]).lower()

    def candidate_via(self, items):
        brokers = items[0]
        return {"broker": brokers[0]} if len(brokers) == 1 else {"brokers": brokers}

    def requirement_via(self, items):
        brokers = items[0]
        return ("via", brokers[0]) if len(brokers) == 1 else ("brokers", brokers)

    def from_clause(self, items):
        return "from", str(items[0]).lower()

    def using_clause(self, items):
        return "using", str(items[0])

    def search_statement(self, items):
        origins = items[0]
        qualifiers = items[1] if len(items) > 1 else {}
        return self._remember_candidates(CandidateSet(origins=origins, **qualifiers))

    def lookup_id_list(self, items):
        return tuple(str(item) for item in items)

    def _lookup_candidates(self, items, *, target_kind, singular):
        ids = items[0]
        origins = items[1]
        qualifiers = items[2] if len(items) > 2 else {}
        return self._remember_candidates(LookupCandidateSet(
            target_kind=target_kind,
            ids=ids,
            origins=origins,
            singular=singular,
            **qualifiers,
        ))

    def object_lookup_statement(self, items):
        return self._lookup_candidates(items, target_kind="object", singular=True)

    def objects_lookup_statement(self, items):
        return self._lookup_candidates(items, target_kind="object", singular=False)

    def alert_lookup_statement(self, items):
        return self._lookup_candidates(items, target_kind="alert", singular=True)

    def alerts_lookup_statement(self, items):
        return self._lookup_candidates(items, target_kind="alert", singular=False)

    def duration(self, items):
        return _parse_duration(str(items[0]))

    def inside_clause(self, items):
        return InsideClause(
            ra=float(items[0]),
            dec=float(items[1]),
            radius=_parse_angle(str(items[2])),
        )

    def first_within_mode(self, items):
        return "first"

    def last_within_mode(self, items):
        return "last"

    def quoted_window_bound(self, items):
        return json.loads(str(items[0]))

    def within_relative(self, items):
        mode, duration = ("detection", items[0]) if len(items) == 1 else items
        return WithinClause(mode=mode, duration=duration, relative_to="now")

    def within_explicit(self, items):
        mode, start, end = ("detection", *items) if len(items) == 2 else items
        return WithinClause(mode=mode, start=str(start).strip(), end=str(end).strip())

    def latest_clause(self, items):
        return LatestClause(count=int(str(items[0])))

    def where_clause(self, items):
        condition, selection = items[0]
        where = WhereClause(condition=condition) if condition is not None else None
        if selection is None:
            return where
        kind, text = selection
        return where, ProviderSelection(kind=kind, text=text)

    def filter_clause(self, items):
        return FilterClause(condition=str(items[0]).strip())

    def confirm_clause(self, items):
        return ConfirmClause(
            required_agreement=int(str(items[0])),
            brokers=items[1] if len(items) > 1 else (),
        )

    def requirement(self, items):
        product = str(items[0]).strip()
        qualifiers = {item[0]: item[1] for item in items[1:]}
        self.requirement_scope = RequirementClause(
            product=product,
            source=qualifiers.get("from"),
            via=qualifiers.get("via"),
            brokers=qualifiers.get("brokers", ()),
            method=qualifiers.get("using"),
        )

        return self.requirement_scope

    def scoped_where(self, items):
        return str(items[0]).strip()

    def with_clause(self, items):
        self.requirement_scope = None
        requirement = items[0]
        if len(items) == 1:
            return requirement
        return _with_predicates(requirement, (items[1],))

    def match_from(self, items):
        return "from", str(items[0]).lower()

    def match_within(self, items):
        return "within", items[0]

    def match_on(self, items):
        return "on", str(items[0]).strip()

    def match_clause(self, items):
        qualifiers = {item[0]: item[1] for item in items}
        return MatchClause(
            counterpart_origin=qualifiers.get("from"),
            via=qualifiers.get("via"),
            within=qualifiers.get("within"),
            on=qualifiers.get("on"),
        )

    def order_clause(self, items):
        keys = []
        for part in str(items[0]).split(","):
            expression, direction = _split_direction(part)
            keys.append({"expression": expression, "direction": direction or "asc"})
        return OrderByClause(keys=keys)

    def ranked_clause(self, items):
        criterion, direction = _split_direction(str(items[0]))
        return RankedByClause(criterion=criterion, direction=direction)

    def monitor_live(self, _items):
        return MonitorClause(mode="live")

    def monitor_batch(self, items):
        return MonitorClause(mode="batch", duration=items[0])

    def export_clause(self, items):
        return ExportClause(format=str(items[0]).lower().replace("_", "-"),
                            path=json.loads(str(items[1])) if len(items) == 2 else None)

    def notify_me(self, _items):
        return NotifyClause()

    def notify_address(self, items):
        return NotifyClause(email=json.loads(str(items[0])))


def _canonicalize_layout(script: str) -> str:
    """Whitespace is cosmetic in Lark; retain it for original source coordinates."""
    return script


def _meaningful_lines(script: str) -> list[tuple[int, str]]:
    """Preflight clauses without splitting open groups or quoted text."""
    result = []
    depth = 0
    quote = None
    escaped = False
    for number, raw in enumerate(script.splitlines(), start=1):
        text = raw.strip()
        if depth == 0 and quote is None and text and not text.startswith("#"):
            result.append((number, text))
        for character in raw:
            if quote is not None:
                if escaped:
                    escaped = False
                elif character == "\\":
                    escaped = True
                elif character == quote:
                    quote = None
            elif character == "#":
                break
            elif character in ("'", '"'):
                quote = character
            elif character == "(":
                depth += 1
            elif character == ")":
                depth = max(0, depth - 1)
    return result


def _preflight_structure(script: str) -> None:
    lines = _meaningful_lines(script)
    if not lines:
        raise DSLParseError("DSL script is empty")

    first_line, first = lines[0]
    first_lower = first.lower()
    lookup_prefix = re.match(
        r"^(?:object|objects|alert|alerts)\s+\S.*\sfrom\s+\S", first_lower
    )
    if not first_lower.startswith("objects from ") and lookup_prefix is None:
        raise DSLParseError(
            "first statement must be a search with 'objects from ...' or a lookup "
            "'object(s)/alert(s) <id>[, <id> ...] from <origin> [via <broker>]'",
            line=first_line,
        )

    filter_seen = False
    where_count = 0
    for line_no, text in lines[1:]:
        lowered = text.lower()
        if lowered.startswith(("object ", "objects ", "alert ", "alerts ")):
            raise DSLParseError(
                "candidate origins are fixed by the first candidate population statement",
                line=line_no,
            )
        is_within = _WITHIN_PREFIX.match(text) is not None
        if not is_within and not any(
            lowered == prefix.rstrip() or lowered.startswith(prefix)
            for prefix in _CLAUSE_PREFIXES
        ):
            raise DSLParseError(f"unknown DSL clause: {text!r}", line=line_no)
        if lowered.startswith("latest "):
            raw_count = text[len("latest ") :].strip()
            if not raw_count.isdigit() or int(raw_count) <= 0:
                raise DSLParseError(
                    "latest requires a positive integer count",
                    line=line_no,
                )
        if lowered.startswith("with "):
            if text.endswith(":"):
                raise DSLParseError(
                    "with predicates are inline; use 'with <requirement> where <expression>'",
                    line=line_no,
                )
        if lowered.startswith("filter "):
            filter_seen = True
        elif lowered.startswith("where "):
            where_count += 1
            if where_count > 1:
                raise DSLParseError(
                    "only one general where clause is allowed",
                    line=line_no,
                )
            if filter_seen:
                raise DSLParseError(
                    "where belongs to the initial candidate pass; use filter for "
                    "later refinement",
                    line=line_no,
                )
        elif filter_seen and (is_within or lowered.startswith(("inside", "latest "))):
            raise DSLParseError(
                "inside, within, and latest belong to the initial candidate pass",
                line=line_no,
            )


def _preflight_fragment(fragment: str) -> None:
    lines = _meaningful_lines(fragment)
    if not lines:
        raise DSLParseError("DSL continuation fragment is empty")
    allowed = ("filter ", "with ", "confirm ", "match", "order by ", "ranked by ",
               "monitor ", "export ", "notify ")
    for line_no, text in lines:
        lowered = text.lower()
        if lowered.startswith("objects "):
            raise DSLParseError(
                "continuation cannot introduce a new objects statement",
                line=line_no,
            )
        if not any(
            lowered == prefix.rstrip() or lowered.startswith(prefix)
            for prefix in allowed
        ):
            raise DSLParseError(
                f"clause is not valid in a continuation fragment: {text!r}",
                line=line_no,
            )


def parse_surface_script(script: str) -> SurfaceScript:
    """Parse declarative DSL text into a surface AST without orchestration lowering."""

    if not script or not script.strip():
        raise DSLParseError("DSL script is empty")
    normalized = _canonicalize_layout(script)
    _preflight_structure(normalized)

    try:
        result = _SurfaceTransformer(normalized).transform(
            _lark_parser().parse(normalized, start="start")
        )
    except VisitError as exc:
        if isinstance(exc.orig_exc, DSLParseError):
            raise exc.orig_exc from exc
        raise DSLParseError(str(exc.orig_exc)) from exc
    except UnexpectedInput as exc:
        raise DSLParseError(
            "syntax error",
            line=getattr(exc, "line", None),
            column=getattr(exc, "column", None),
        ) from exc
    except ValueError as exc:
        raise DSLParseError(str(exc)) from exc

    if not isinstance(result, SurfaceScript):
        raise DSLParseError("parser did not produce a surface script")
    return result


def parse_surface_fragment(fragment: str, *, candidate_sources=()) -> SurfaceFragment:
    """Parse clauses that extend an already-existing workflow."""

    if not fragment or not fragment.strip():
        raise DSLParseError("DSL continuation fragment is empty")
    normalized = _canonicalize_layout(fragment)
    _preflight_fragment(normalized)

    try:
        result = _SurfaceTransformer(normalized, candidate_sources=candidate_sources).transform(
            _lark_parser().parse(normalized, start="fragment")
        )
    except VisitError as exc:
        if isinstance(exc.orig_exc, DSLParseError):
            raise exc.orig_exc from exc
        raise DSLParseError(str(exc.orig_exc)) from exc
    except UnexpectedInput as exc:
        raise DSLParseError(
            "syntax error",
            line=getattr(exc, "line", None),
            column=getattr(exc, "column", None),
        ) from exc
    except ValueError as exc:
        raise DSLParseError(str(exc)) from exc

    if not isinstance(result, SurfaceFragment):
        raise DSLParseError("parser did not produce a surface fragment")
    return result


__all__ = ["grammar_text", "parse_surface_fragment", "parse_surface_script"]
