"""Abstract syntax for the user-facing declarative Alertissimo DSL.

The surface model preserves what the scientist asked for without deciding how the
request will be satisfied. Formal syntax lives in ``grammar.lark``; predicate
syntax lives in ``expression.lark``. Ontology, capability validation, IR lowering,
and result-view lowering remain separate stages.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer, model_validator

from alertissimo.orchestration.results import ResultOrderSpec, ResultViewSpec

from .expression import ExpressionParseError, parse_expression


class SurfaceModel(BaseModel):
    """Strict immutable value object in the user-facing DSL surface."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ProviderSelection(SurfaceModel):
    kind: Literal["native", "topic"]
    text: str = Field(min_length=1)
    broker: str | None = None

    @model_serializer(mode="wrap")
    def serialize_selection(self, handler):
        data = handler(self)
        if self.broker is None:
            data.pop("broker", None)
        return data

    @field_validator("text")
    @classmethod
    def require_text(cls, text):
        if not text.strip():
            raise ValueError("provider selection requires non-empty text")
        return text


class DSLParseError(ValueError):
    """Formal-syntax or structural DSL error with optional source location."""

    def __init__(
        self,
        message: str,
        *,
        line: int | None = None,
        column: int | None = None,
    ) -> None:
        self.message = message
        self.line = line
        self.column = column
        location = ""
        if line is not None:
            location = f"Line {line}"
            if column is not None:
                location += f", column {column}"
            location += ": "
        super().__init__(location + message)


def _predicate_text(value: str, *, context: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{context} requires a condition")
    try:
        parse_expression(value)
    except ExpressionParseError as exc:
        raise ValueError(f"{context} has invalid expression syntax: {exc}") from exc
    return value


class CandidateSet(SurfaceModel):
    """Initial object population; these candidate origins remain fixed."""

    kind: Literal["objects", "events"] = "objects"
    origins: tuple[str, ...]
    broker: str | None = None
    brokers: tuple[str, ...] = ()
    name: str | None = None

    @model_serializer(mode="wrap")
    def serialize_candidates(self, handler):
        data = handler(self)
        if self.name is None:
            data.pop("name", None)
        return data

    @model_validator(mode="after")
    def validate_broker_list(self) -> "CandidateSet":
        if self.brokers:
            if self.broker is not None or len(self.brokers) < 2:
                raise ValueError("candidates require one broker or a list of at least two")
            if any(not broker.strip() for broker in self.brokers):
                raise ValueError("candidate brokers must be non-empty")
            if len({broker.lower() for broker in self.brokers}) != len(self.brokers):
                raise ValueError("candidate brokers must be unique")
        return self

    @property
    def effective_brokers(self) -> tuple[str, ...]:
        return self.brokers or ((self.broker,) if self.broker is not None else ())

    @field_validator("origins")
    @classmethod
    def require_unique_origins(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            raise ValueError("at least one candidate origin is required")
        if len(set(value)) != len(value):
            raise ValueError("candidate origins must be unique")
        return value


class LookupCandidateSet(CandidateSet):
    """Initial population named by explicit object or alert identifiers."""

    kind: Literal["lookup"] = "lookup"
    target_kind: Literal["object", "alert", "event"]
    ids: tuple[str, ...]
    singular: bool = False

    @model_validator(mode="before")
    @classmethod
    def accept_single_origin(cls, value):
        # Preserve callers constructing the previous single-origin surface model.
        if isinstance(value, dict) and "origin" in value:
            if "origins" in value:
                raise ValueError("lookup must use either origin or origins")
            value = dict(value)
            value["origins"] = (value.pop("origin"),)
        return value

    @field_validator("ids")
    @classmethod
    def require_unique_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or any(not item.strip() for item in value):
            raise ValueError("lookup requires at least one non-empty identifier")
        if len(set(value)) != len(value):
            raise ValueError("lookup identifiers must be unique")
        return value

    @model_validator(mode="after")
    def enforce_singular_spelling(self) -> "LookupCandidateSet":
        if len(self.origins) != 1:
            raise ValueError("lookup statements name exactly one survey; origin lists are only allowed for discovery")
        if self.singular and len(self.ids) != 1:
            raise ValueError("singular object/alert lookup requires exactly one identifier")
        return self

    @property
    def origin(self) -> str | None:
        """Retain the single-origin convenience without choosing from a list."""

        return self.origins[0] if len(self.origins) == 1 else None


class AngularRadius(SurfaceModel):
    value: float = Field(gt=0)
    unit: Literal["deg", "arcmin", "arcsec"] | None = None


class InsideClause(SurfaceModel):
    kind: Literal["inside"] = "inside"
    ra: float = Field(ge=0, lt=360)
    dec: float = Field(ge=-90, le=90)
    radius: AngularRadius


class Duration(SurfaceModel):
    value: float = Field(gt=0)
    unit: Literal["s", "min", "h", "d", "w"]


class WithinClause(SurfaceModel):
    """Candidate time selection; an unqualified window means detection existence."""

    kind: Literal["within"] = "within"
    mode: Literal["detection", "first", "last"] = "detection"
    duration: Duration | None = None
    start: str | None = None
    end: str | None = None
    relative_to: str | None = None
    direction: Literal["before", "after", "of"] = "before"

    @model_serializer(mode="wrap")
    def serialize_window(self, handler):
        data = handler(self)
        if self.direction == "before":
            data.pop("direction", None)
        return data

    @model_validator(mode="after")
    def require_one_window_form(self) -> "WithinClause":
        relative = self.duration is not None
        explicit = self.start is not None or self.end is not None
        if relative == explicit:
            raise ValueError(
                "within must be either a duration or an explicit start/end window"
            )
        if relative and self.relative_to is None:
            raise ValueError("a relative within needs a time anchor")
        if explicit and (self.start is None or self.end is None):
            raise ValueError("explicit within requires both start and end")
        if explicit and self.relative_to is not None:
            raise ValueError("explicit within cannot also be relative to now")
        return self


class LatestClause(SurfaceModel):
    """Keep the latest N candidates after first-pass selection semantics."""

    kind: Literal["latest"] = "latest"
    count: int = Field(gt=0)
    condition: str | None = None


class WhereClause(SurfaceModel):
    """One general first-pass candidate predicate."""

    kind: Literal["where"] = "where"
    condition: str

    @field_validator("condition")
    @classmethod
    def require_condition(cls, value: str) -> str:
        return _predicate_text(value, context="where")


class FilterClause(SurfaceModel):
    kind: Literal["filter"] = "filter"
    condition: str | None = None
    provider_selection: ProviderSelection | None = None

    @field_validator("condition")
    @classmethod
    def require_condition(cls, value: str | None) -> str | None:
        return _predicate_text(value, context="filter") if value is not None else None

    @model_validator(mode="after")
    def require_predicate(self):
        if self.condition is None and self.provider_selection is None:
            raise ValueError("filter requires a condition")
        return self


class RequirementClause(SurfaceModel):
    """Semantic requirement, optionally carrying one scoped predicate block.

    ``predicates`` are conjunctive conditions over the requested product. A
    predicate-bearing requirement therefore means both "ensure this semantic
    product" and "select/refine candidates using these conditions". Whether the
    provider can satisfy both in one call is a planner concern.
    """

    kind: Literal["fetch", "derive"] = "fetch"
    product: str
    source: str | None = None
    via: str | None = None
    brokers: tuple[str, ...] = ()
    method: str | None = None
    window: WithinClause | None = None
    predicates: tuple[str, ...] = ()
    provider_selection: ProviderSelection | None = None

    @model_serializer(mode="wrap")
    def serialize_requirement(self, handler):
        data = handler(self)
        if self.provider_selection is None:
            data.pop("provider_selection", None)
        if self.window is None:
            data.pop("window", None)
        return data

    @model_validator(mode="before")
    @classmethod
    def load_older_requirement(cls, value):
        if isinstance(value, dict) and value.get("kind") == "with":
            return {**value, "kind": "derive" if value.get("method") else "fetch"}
        return value

    @field_validator("brokers")
    @classmethod
    def normalize_brokers(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(broker.strip().lower() for broker in value)

    @model_validator(mode="after")
    def validate_broker_list(self) -> "RequirementClause":
        if self.brokers:
            if self.via is not None:
                raise ValueError("fetch must use either one via broker or a broker list")
            if len(self.brokers) < 2 or any(not broker.strip() for broker in self.brokers):
                raise ValueError("fetch broker list requires at least two non-empty brokers")
            if len({broker.lower() for broker in self.brokers}) != len(self.brokers):
                raise ValueError("fetch brokers must be unique")
        return self

    def broker_requirements(self) -> tuple["RequirementClause", ...]:
        """Keep one authored clause while emitting existing broker-bound Gets."""
        if not self.brokers:
            return (self,)
        return tuple(self.model_copy(update={"via": broker.lower(), "brokers": ()})
                     for broker in self.brokers)

    @field_validator("product")
    @classmethod
    def require_product(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("fetch requires a semantic product")
        return value

    @field_validator("predicates")
    @classmethod
    def require_valid_predicates(
        cls, value: tuple[str, ...]
    ) -> tuple[str, ...]:
        return tuple(
            _predicate_text(item, context="fetch predicate") for item in value
        )


class ConfirmClause(SurfaceModel):
    """Require explicit voices, or the multi-broker discovery defaults."""

    kind: Literal["confirm"] = "confirm"
    required_agreement: int = Field(ge=1)
    brokers: tuple[str, ...] = ()
    condition: str | None = None

    @model_validator(mode="after")
    def validate_quorum(self) -> "ConfirmClause":
        if len(set(self.brokers)) != len(self.brokers):
            raise ValueError("confirm brokers must be unique")
        if self.brokers and self.required_agreement > len(self.brokers):
            raise ValueError("confirm quorum cannot exceed the broker count")
        return self


class MatchBinding(SurfaceModel):
    set: str
    mode: Literal["any", "every", "first", "last"] | None = None
    alias: str | None = None


class MatchClause(SurfaceModel):
    """Association request; counterpart origins never mutate candidate origins."""

    kind: Literal["match"] = "match"
    counterpart_origin: str | None = None
    via: str | None = None
    within: Duration | None = None
    on: str | None = None
    bindings: tuple[MatchBinding, ...] = ()
    condition: str | None = None

    @model_serializer(mode="wrap")
    def serialize_match(self, handler):
        data = handler(self)
        if not self.bindings:
            data.pop("bindings", None)
            data.pop("condition", None)
        return data

    @model_validator(mode="after")
    def require_counterpart_or_predicate(self) -> "MatchClause":
        if self.counterpart_origin is None and self.on is None and not self.bindings:
            raise ValueError("match requires a counterpart origin or an 'on' predicate")
        return self


class OrderByClause(SurfaceModel):
    """Result-view ordering; this does not create scientific workflow content."""

    kind: Literal["order_by"] = "order_by"
    keys: tuple[ResultOrderSpec, ...] = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def legacy_single_key(cls, value):
        if isinstance(value, dict) and "expression" in value:
            value = dict(value)
            key = {"expression": value.pop("expression"), "direction": value.pop("direction", "asc")}
            value["keys"] = [key]
        return value

    @model_validator(mode="after")
    def unique_keys(self):
        ResultViewSpec(order_by=self.keys)
        return self


RANKED_BY_BETA_MESSAGE = (
    "ranked by is not part of the beta DSL; derive with "
    "`derive <product> using <method>`, then sort with `order by <attribute path>`"
)


class RankedByClause(SurfaceModel):
    """Retained, unscoped future custom-ranking intent; outside the beta DSL."""

    kind: Literal["ranked_by"] = "ranked_by"
    criterion: str
    direction: Literal["asc", "desc"] | None = None


class MonitorClause(SurfaceModel):
    kind: Literal["monitor"] = "monitor"
    mode: Literal["live", "batch"]
    duration: Duration | None = None

    @model_validator(mode="after")
    def check_duration(self) -> "MonitorClause":
        if (self.mode == "batch") != (self.duration is not None):
            raise ValueError("only monitor batch takes a duration")
        return self


class ExportClause(SurfaceModel):
    kind: Literal["export"] = "export"
    format: str
    path: str | None = None


class NotifyClause(SurfaceModel):
    kind: Literal["notify"] = "notify"
    email: str | None = None


SurfaceClause = Annotated[
    InsideClause
    | WithinClause
    | LatestClause
    | WhereClause
    | FilterClause
    | RequirementClause
    | ConfirmClause
    | MatchClause
    | OrderByClause
    | RankedByClause
    | MonitorClause
    | ExportClause
    | NotifyClause,
    Field(discriminator="kind"),
]


class SurfaceScript(SurfaceModel):
    """Ordered user intent before capability resolution and WorkflowIR lowering."""

    candidates: LookupCandidateSet | CandidateSet
    clauses: tuple[SurfaceClause, ...] = ()
    provider_selection: ProviderSelection | None = None
    additional_populations: tuple[SurfaceScript, ...] = ()

    @model_serializer(mode="wrap")
    def serialize_script(self, handler):
        data = handler(self)
        if self.provider_selection is None:
            data.pop("provider_selection", None)
        if not self.additional_populations:
            data.pop("additional_populations", None)
        return data

    @model_validator(mode="after")
    def validate_single_general_where_and_view_order(self) -> "SurfaceScript":
        if isinstance(self.candidates, LookupCandidateSet):
            forbidden = tuple(
                clause.kind
                for clause in self.clauses
                if isinstance(
                    clause,
                    (InsideClause, WithinClause),
                )
            )
            if forbidden:
                raise ValueError(
                    "lookup candidates cannot carry search constraints: "
                    + ", ".join(forbidden)
                )
        for clause in self.clauses:
            if isinstance(clause, RequirementClause) and clause.brokers:
                outside = set(clause.brokers).difference(self.candidates.effective_brokers)
                if outside:
                    raise ValueError(f"fetch broker list must name candidate brokers; outside the candidate set: {', '.join(sorted(outside))}")
            if isinstance(clause, ConfirmClause) and not clause.brokers:
                brokers = self.candidates.effective_brokers
                if len(brokers) < 2:
                    raise ValueError("confirm requires via unless discovery names multiple brokers")
                if clause.required_agreement > len(brokers):
                    raise ValueError("confirm quorum cannot exceed the discovery broker count")
        where_count = sum(isinstance(clause, WhereClause) for clause in self.clauses)
        if where_count > 1:
            raise ValueError("only one general where clause is allowed")
        order_count = sum(isinstance(clause, OrderByClause) for clause in self.clauses)
        if order_count > 1:
            raise ValueError("only one order by clause is allowed")
        return self


class SurfaceFragment(SurfaceModel):
    """Additional surface intent applied to an existing canonical WorkflowIR."""

    clauses: tuple[SurfaceClause, ...]

    @model_validator(mode="after")
    def require_continuation_clauses(self) -> "SurfaceFragment":
        if not self.clauses:
            raise ValueError("DSL continuation fragment is empty")
        forbidden = tuple(
            clause.kind
            for clause in self.clauses
            if isinstance(
                clause,
                (InsideClause, WithinClause, LatestClause, WhereClause),
            )
        )
        if forbidden:
            raise ValueError(
                "continuation cannot change initial candidate constraints: "
                + ", ".join(forbidden)
            )
        order_count = sum(isinstance(clause, OrderByClause) for clause in self.clauses)
        if order_count > 1:
            raise ValueError("only one order by clause is allowed")
        return self


def parse_surface_script(script: str) -> SurfaceScript:
    """Compatibility entry point; the production implementation is Lark-backed."""

    from .parser import parse_surface_script as parse

    return parse(script)


def parse_surface_fragment(fragment: str, *, candidate_sources=()) -> SurfaceFragment:
    """Compatibility entry point for a continuation-only DSL fragment."""

    from .parser import parse_surface_fragment as parse

    return parse(fragment, candidate_sources=candidate_sources)


__all__ = [
    "AngularRadius",
    "CandidateSet",
    "ConfirmClause",
    "DSLParseError",
    "Duration",
    "FilterClause",
    "InsideClause",
    "LatestClause",
    "LookupCandidateSet",
    "MatchClause",
    "OrderByClause",
    "RankedByClause",
    "RequirementClause",
    "SurfaceClause",
    "SurfaceFragment",
    "SurfaceScript",
    "WhereClause",
    "WithinClause",
    "parse_surface_fragment",
    "parse_surface_script",
]
