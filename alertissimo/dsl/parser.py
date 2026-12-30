"""Lark-backed parser for the formal Alertissimo DSL grammar."""

from __future__ import annotations

from functools import lru_cache
from importlib.resources import files
import json
import re
from typing import Literal

from lark import Lark, Transformer, UnexpectedInput, v_args
from lark.exceptions import VisitError


from .expression import ExpressionParseError, parse_expression, parse_initial_where

from .surface import (
    ProviderSelection,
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
    MatchBinding, MatchClause,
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
_WHERE_OWNERS = "where belongs to a search, latest, confirm, or fetch clause; use filter for a new stage"
_CLAUSE_TOKENS = re.compile(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|#[^\n]*|[()]|[A-Za-z_][\w]*''')
_CLAUSE_PREFIXES = (
    "inside",
    "within ",
    "latest ",
    "where ",
    "filter ",
    "fetch ",
    "derive ",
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
    provider_selection: ProviderSelection | None = None,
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
            "provider_selection": provider_selection,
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
        self.first_selection = None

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
        blocks = []
        for item in items:
            if isinstance(item, tuple) and isinstance(item[0], CandidateSet):
                blocks.append([item])
            else:
                blocks[-1].append(item)
        populations = []
        for (candidates, first_selection, *attached), *clauses in blocks:
            clauses, provider_selection = self._attach_where(
                [*attached, *clauses], search=True, first_selection=first_selection,
            )
            populations.append(SurfaceScript(candidates=candidates, clauses=clauses,
                                             provider_selection=provider_selection))
        return populations[0].model_copy(update={"additional_populations": tuple(populations[1:])})

    def _attach_where(self, items, *, search=False, first_selection=None):
        clauses = []
        provider_selection = first_selection
        for item in (entry for group in items for entry in (group if isinstance(group, list) else [group])):
            if not isinstance(item, tuple):
                clauses.append(item)
                continue
            condition, selection, line = item
            owner = clauses[-1] if clauses else None
            if isinstance(owner, MatchClause) and owner.bindings:
                if selection is not None or owner.condition is not None:
                    raise DSLParseError("a named match takes one semantic where", line=line)
                clauses[-1] = owner.model_copy(update={"condition": condition})
                continue
            if isinstance(owner, (LatestClause, ConfirmClause, RequirementClause)):
                if isinstance(owner, RequirementClause):
                    if owner.predicates or owner.provider_selection is not None:
                        raise DSLParseError("a fetch clause takes at most one where", line=line)
                    if selection is not None and selection.kind == "topic":
                        raise DSLParseError("topic is only allowed in a search", line=line)
                    clauses[-1] = _with_predicates(owner, (condition,) if condition is not None else (), selection)
                else:
                    if selection is not None:
                        raise DSLParseError("native and topic are only allowed in a search, filter or retrieval where", line=line)
                    if owner.condition is not None:
                        raise DSLParseError(f"a {owner.kind} clause takes at most one where", line=line)
                    clauses[-1] = owner.model_copy(update={"condition": condition})
                continue
            if not search or any(not isinstance(clause, (InsideClause, WithinClause, WhereClause)) for clause in clauses):
                raise DSLParseError(_WHERE_OWNERS, line=line)
            if any(isinstance(clause, WhereClause) for clause in clauses) or selection and provider_selection:
                raise DSLParseError("a search takes at most one where", line=line)
            if selection is not None:
                provider_selection = selection
            if condition is not None:
                clauses.append(WhereClause(condition=condition))
            else:
                search = False  # A provider-only where used the search's condition slot.
        return tuple(clauses), provider_selection

    def fragment(self, items):
        clauses, _ = self._attach_where(items)
        return SurfaceFragment(clauses=clauses)

    def set_name(self, items):
        return str(items[0]).lower()

    def candidate_line(self, items):
        candidates, *rest = items
        if rest and isinstance(rest[0], str):
            candidates = candidates.model_copy(update={"name": rest.pop(0)})
        selection, self.first_selection = self.first_selection, None
        return candidates, selection, *rest

    def search_constraint(self, items):
        return items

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

    def event_search_statement(self, items):
        origins, *qualifiers = items
        return self._remember_candidates(CandidateSet(kind="events", origins=origins, **(qualifiers[0] if qualifiers else {})))

    @v_args(meta=True)
    def provider_source(self, meta, _items):
        _, selection = parse_initial_where(self.source[meta.start_pos:meta.end_pos])
        return self._provider_selection(selection)

    def provider_search_statement(self, items):
        self.first_selection, origins, *qualifiers = items
        return self._remember_candidates(CandidateSet(origins=origins, **(qualifiers[0] if qualifiers else {})))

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

    def event_lookup_statement(self, items):
        return self._lookup_candidates(items, target_kind="event", singular=True)

    def events_lookup_statement(self, items):
        return self._lookup_candidates(items, target_kind="event", singular=False)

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

    def relative_bound(self, items):
        return str(items[0]).lower(), str(items[1])

    def within_relative(self, items):
        mode = items.pop(0) if isinstance(items[0], str) else "detection"
        duration, *bound = items
        direction, anchor = bound[0] if bound else ("before", "now")
        return WithinClause(mode=mode, duration=duration, relative_to=anchor, direction=direction)

    def within_explicit(self, items):
        mode, start, end = ("detection", *items) if len(items) == 2 else items
        return WithinClause(mode=mode, start=str(start).strip(), end=str(end).strip())

    def latest_clause(self, items):
        return LatestClause(count=int(str(items[0])), condition=items[1] if len(items) == 2 else None)

    @staticmethod
    def _provider_selection(selection):
        if selection is None:
            return None
        kind, text, broker = selection
        return ProviderSelection(kind=kind, text=text, broker=broker)

    @v_args(meta=True)
    def where_clause(self, meta, items):
        condition, selection = items[0]
        return condition, self._provider_selection(selection), meta.line

    def filter_clause(self, items):
        condition, selection = items[0]
        return FilterClause(condition=condition, provider_selection=self._provider_selection(selection))

    def confirm_clause(self, items):
        arguments = items[1:]
        return ConfirmClause(
            required_agreement=int(str(items[0])),
            brokers=next((item for item in arguments if isinstance(item, tuple)), ()),
            condition=next((item for item in arguments if isinstance(item, str)), None),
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

    def derive_clause(self, items):
        return RequirementClause(
            kind="derive", product=str(items[0]),
            method=next((item[1] for item in items[1:] if isinstance(item, tuple)), None),
            window=next((item for item in items[1:] if isinstance(item, WithinClause)), None),
        )

    def scoped_where(self, items):
        return str(items[0]).strip()

    def retrieval_where(self, items):
        return items[0]

    def fetch_clause(self, items):
        self.requirement_scope = None
        requirement = items[0]
        if len(items) == 1:
            return requirement
        condition, selection = items[1]
        selection = self._provider_selection(selection)
        if selection is not None and selection.kind == "topic":
            raise DSLParseError("topic is only allowed in a search")
        return _with_predicates(requirement, (condition,) if condition is not None else (), selection)

    def object_binding(self, items):
        return MatchBinding(set=str(items[0]).lower())

    def binding_any(self, _items):
        return "any"

    def binding_every(self, _items):
        return "every"

    def binding_first(self, _items):
        return "first"

    def binding_last(self, _items):
        return "last"

    def measurement_binding(self, items):
        mode, path, alias = items
        return MatchBinding(set=str(path).partition(".")[0].lower(), mode=mode, alias=str(alias).lower())

    def named_match(self, items):
        return MatchClause(bindings=tuple(items[:2]), condition=items[2] if len(items) > 2 else None)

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


def _reject_inline_where(line_no: int, text: str):
    if re.match(r"match\s+(?!from\b|via\b|on\b|within\b)[^#]+,", text, re.I):
        return
    if text.split(None, 1)[0].lower() not in {"filter", "order", "ranked", "match", "export", "notify", "monitor"}:
        return
    depth = 0
    for token in _CLAUSE_TOKENS.findall(text):
        if token.lower() == "where" and depth == 0:
            raise DSLParseError(_WHERE_OWNERS, line=line_no)
        depth += (token == "(") - (token == ")")


def _check_retrieval_verb(line_no, text):
    tokens = [token.casefold() for token in _CLAUSE_TOKENS.findall(text) if not token.startswith("#")]
    if not tokens:
        return
    if tokens[0] == "fetch" and "using" in tokens[:tokens.index("where") if "where" in tokens else None]:
        raise DSLParseError("using belongs to derive; fetch retrieves a broker product", line=line_no)
    if tokens[0] == "derive" and any(token in {"from", "via"} for token in tokens):
        raise DSLParseError("derive cannot use from or via; fetch selects the input brokers", line=line_no)
    if re.match(r"with(?:\s|$)", text, re.IGNORECASE):
        product = text[4:].strip()
        replacement = "derive" if re.match(r"color-(?:magnitude|color)\b", product, re.IGNORECASE) or re.match(
            r"(?:lightcurve|classification)\s+using\b", product, re.IGNORECASE,
        ) else "fetch"
        raise DSLParseError(f"use '{replacement} {product}'", line=line_no)


def _preflight_structure(script: str) -> None:
    lines = _meaningful_lines(script)
    if not lines:
        raise DSLParseError("DSL script is empty")

    first_line, first = lines[0]
    first_lower = first.lower()
    lookup_prefix = re.match(
        r"^(?:object|objects|alert|alerts|event|events)\s+\S.*\sfrom\s+\S", first_lower
    )
    if not first_lower.startswith(("objects from ", "events from ", "native ", "topic ")) and lookup_prefix is None:
        raise DSLParseError(
            "first statement must be a search with 'objects from ...' or a lookup "
            "'object(s)/alert(s)/event(s) <id>[, <id> ...] from <origin> [via <broker>]'",
            line=first_line,
        )

    for line_no, text in lines[1:]:
        if text.lower().startswith(("and ", "or ")):
            continue  # The predicate grammar owns Boolean continuations.
        _check_retrieval_verb(line_no, text)
        _reject_inline_where(line_no, text)
        lowered = text.lower()
        if lowered.startswith(("object ", "objects ", "alert ", "alerts ", "event ", "events ", "native ", "topic ")):
            if re.search(r"\bas\s+[a-z][a-z0-9_-]*\b", lowered):
                continue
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
            count = re.match(r"latest\s+(\d+)(?:\s+where\b|\s*(?:#|$))", text, re.IGNORECASE)
            if count is None or int(count[1]) <= 0:
                raise DSLParseError(
                    "latest requires a positive integer count",
                    line=line_no,
                )
        if lowered.startswith("fetch "):
            if text.endswith(":"):
                raise DSLParseError(
                    "fetch predicates attach with 'where <expression>'; remove the colon",
                    line=line_no,
                )
        if is_within and re.search(r"\bwithin\s*\[", text, re.IGNORECASE):
            raise DSLParseError("within bounds are written as 'within start, end' without brackets", line=line_no)


def _preflight_fragment(fragment: str) -> None:
    lines = _meaningful_lines(fragment)
    if not lines:
        raise DSLParseError("DSL continuation fragment is empty")
    allowed = ("filter ", "fetch ", "derive ", "confirm ", "match", "order by ", "ranked by ",
               "monitor ", "export ", "notify ", "where ")
    for line_no, text in lines:
        _check_retrieval_verb(line_no, text)
        _reject_inline_where(line_no, text)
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
