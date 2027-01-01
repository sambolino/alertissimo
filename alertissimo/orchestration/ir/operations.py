"""Provider-independent values used by IR steps and predicates."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer, model_validator


NonEmptyStr = Annotated[str, Field(min_length=1, pattern=r".*\S.*")]
PositiveFloat = Annotated[float, Field(gt=0)]


class IRModel(BaseModel):
    """Common configuration for immutable-in-shape IR value objects."""

    model_config = ConfigDict(extra="forbid")


class Source(IRModel):
    """Optional constraints on the execution source selected by a planner."""

    broker: NonEmptyStr | None = None
    origin: NonEmptyStr | None = None
    producer: NonEmptyStr | None = None

    @model_serializer(mode="wrap")
    def serialize_source(self, handler):
        data = handler(self)
        if self.producer is None:
            data.pop("producer", None)
        return data

    @model_validator(mode="after")
    def require_constraint(self) -> Source:
        if self.broker is None and self.origin is None:
            raise ValueError("source requires at least one of broker or origin")
        if self.producer is not None and self.broker is None:
            raise ValueError("a classifier producer source requires an explicit broker")
        return self


TargetKind = Literal["object", "alert", "source", "detection", "event"]


class TargetSelector(IRModel):
    """Explicit selection of one or more entities in an optional namespace."""

    ids: list[NonEmptyStr] = Field(min_length=1)
    kind: TargetKind | None = None

    @field_validator("ids")
    @classmethod
    def reject_duplicate_ids(cls, ids: list[str]) -> list[str]:
        if len(set(ids)) != len(ids):
            raise ValueError("ids must not contain duplicates")
        return ids



Grain = Literal["object", "measurement", "event"]
Element = Literal["first", "last"]


class Subject(IRModel):
    set: NonEmptyStr | None = None
    grain: Grain
    element: Element | None = None

    @model_validator(mode="after")
    def validate_element(self) -> Subject:
        if self.element is not None and self.grain != "measurement":
            raise ValueError("Subject.element requires measurement grain")
        return self


class Binding(Subject):
    set: NonEmptyStr
    quantifier: Literal["any", "every"] | None = None
    alias: NonEmptyStr | None = None
    element_domain: Literal["detections"] | None = None

    @model_serializer(mode="wrap")
    def serialize_binding(self, handler):
        data = handler(self)
        if self.element_domain is None:
            data.pop("element_domain", None)
        return data

    @model_validator(mode="after")
    def validate_quantifier(self) -> Binding:
        if self.element is not None and self.quantifier is not None:
            raise ValueError("a binding cannot select both one element and a quantifier")
        if self.element_domain is not None and self.element is None:
            raise ValueError("Binding.element_domain requires a first or last element")
        return self


class Instant(IRModel):
    kind: Literal["now", "at", "of", "previous_run"]
    at: datetime | None = None
    of: Subject | None = None

    @model_validator(mode="after")
    def validate_anchor(self) -> Instant:
        if (self.kind == "at") != (self.at is not None):
            raise ValueError("Instant.at is required only for kind 'at'")
        if (self.kind == "of") != (self.of is not None):
            raise ValueError("Instant.of is required only for kind 'of'")
        if self.at is not None and self.at.utcoffset() is None:
            raise ValueError("Instant.at must be timezone-aware")
        return self


class Bound(IRModel):
    anchor: Instant
    offset: timedelta = timedelta(0)


class Position(IRModel):
    """An ICRS position in degrees."""

    ra: Annotated[float, Field(ge=0, lt=360)]
    dec: Annotated[float, Field(ge=-90, le=90)]


class Quantity(IRModel):
    value: Annotated[float, Field(allow_inf_nan=False)]
    unit: NonEmptyStr


class Cone(IRModel):
    kind: Literal["cone"] = "cone"
    center: Position | Subject
    radius: Quantity

    @model_validator(mode="after")
    def validate_radius(self) -> Cone:
        if self.radius.value <= 0 or self.radius.unit not in {"deg", "arcmin", "arcsec"}:
            raise ValueError("cone radius must be a positive angular quantity")
        return self


class SkyMap(IRModel):
    """A credible level of an event sky map."""

    kind: Literal["skymap"] = "skymap"
    of: Subject
    level: Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]
    version: NonEmptyStr | None = None
    as_of: datetime | None = None

    @model_validator(mode="after")
    def validate_pin(self) -> SkyMap:
        if self.version is not None and self.as_of is not None:
            raise ValueError("a sky map may set at most one of version and as_of")
        if self.as_of is not None and self.as_of.utcoffset() is None:
            raise ValueError("SkyMap.as_of must be timezone-aware")
        return self


Region = Annotated[Cone | SkyMap, Field(discriminator="kind")]


def validate_required_components(op, components, sources):
    if not components:
        return
    from .predicates import _collection_paths
    if len(set(components)) != len(components):
        raise ValueError("required components must be duplicate-free")
    noun = op.removeprefix("get_")
    for component in components:
        from alertissimo.data_layer.semantic_model.semantic_paths import reject_renamed_output_path
        head = component.qualified_record_type
        qualified = (head if "@" in head else head + "@dsl") + "." + component.field_path
        reject_renamed_output_path(head + "." + component.field_path)
        if (component.semantic_type != noun or not component.field_path
            or not _collection_paths().is_valid(qualified)):
            raise ValueError(f"unknown component {component!r} under {noun!r}")
        if sources and component.channel is not None and all(
            source.broker not in (None, component.channel) for source in sources
        ):
            raise ValueError("component selector is outside the retrieval sources")


def _require_non_negative_delta(value: timedelta) -> timedelta:
    if value < timedelta(0):
        raise ValueError("max_time_delta must be non-negative")
    return value
