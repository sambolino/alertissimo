"""Non-scientific presentation intent, deliberately outside WorkflowIR."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ResultViewModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ResultOrderSpec(ResultViewModel):
    """One ontology scalar; no computation, selection or provider pushdown."""

    expression: str = Field(min_length=1)
    direction: Literal["asc", "desc"] = "asc"

    @field_validator("direction", mode="before")
    @classmethod
    def legacy_default_direction(cls, value):
        return "asc" if value is None else value

    @field_validator("expression")
    @classmethod
    def canonical_reference(cls, value):
        # Reuse the language's reference grammar and ontology, including aliases.
        # Imports stay local: the DSL surface also uses these value objects.
        from alertissimo.dsl.expression import ExistsExpression, ReferenceExpression, parse_expression
        from alertissimo.dsl.validation import resolve_expression_references, _reference_display
        from alertissimo.orchestration.ir.predicates import _collection_paths
        from alertissimo.data_layer.semantic_model.semantic_paths import renamed_quantity_path
        from alertissimo.data_layer.semantic_model.semantic_paths import reject_renamed_output_path

        paths = _collection_paths()
        raw = value.strip()
        prefix, _, remaining = raw.partition(".")
        record = prefix.partition("@")[0].lower().replace("-", "_")
        nested = remaining.partition(".")[0].partition("@")[0].lower().replace("-", "_")
        scope = None
        if record not in paths.record_types and nested in paths.record_types and prefix.isidentifier():
            scope, raw = prefix.lower(), remaining
        expression = resolve_expression_references(
            parse_expression(f"exists {raw}"), paths.record_types,
        )
        if not isinstance(expression, ExistsExpression) or not isinstance(expression.operand, ReferenceExpression):
            raise ValueError("order by requires one ontology scalar reference")
        reference = expression.operand
        text = _reference_display(reference)
        reject_renamed_output_path(text)
        if renamed_quantity_path(text):
            raise ValueError("quantity path changed in version 16; recompile from its DSL text")
        head = text.partition(".")[0]
        semantic_path = (head if "@" in head else head + "@dsl") + "." + reference.field_path
        if (reference.resolution != "absolute" or not reference.field_path
            or not paths.is_valid(semantic_path)
            or not paths.is_scalar_path(text) or paths.array_boundaries(text)
            or "{" in text or "}" in text):
            raise ValueError("order by requires one ontology scalar reference")
        return f"{scope}.{text}" if scope is not None else text

    @property
    def reference(self):
        from alertissimo.orchestration.ir.predicates import SemanticReference, _collection_paths
        root, _, field_path = self.expression.partition(".")
        scope = None
        if root.partition("@")[0] not in _collection_paths().record_types:
            scope = root
            root, _, field_path = field_path.partition(".")
        noun, at, qualifier = root.partition("@")
        producer, colon, channel = qualifier.partition(":")
        return SemanticReference(semantic_type=noun, field_path=field_path,
                                 producer=producer if at and producer != "*" else None,
                                 channel=channel if colon else None, set_name=scope)


class ResultViewSpec(ResultViewModel):
    """Version-11 ordered keys; legacy single-key objects normalize on reading."""

    order_by: tuple[ResultOrderSpec, ...] | None = Field(default=None, min_length=1)

    @field_validator("order_by", mode="before")
    @classmethod
    def legacy_single_key(cls, value):
        return (value,) if isinstance(value, (dict, ResultOrderSpec)) else value

    @model_validator(mode="after")
    def unique_expressions(self):
        expressions = [key.expression for key in self.order_by or ()]
        if len(expressions) != len(set(expressions)):
            raise ValueError("duplicate order by expression")
        return self


__all__ = ["ResultOrderSpec", "ResultViewSpec"]
