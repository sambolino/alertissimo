"""Versioned workflow definitions and historical compatibility checks."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StrictInt, field_validator, model_validator

from alertissimo.data_layer.semantic_model.semantic_paths import (
    ALERCE_CATSHTM_CATALOGUE_VERSION, FINK_RUBIN_PHOTOZ_VERSION, RUBIN_FORCED_IMAGE_VERSION,
)

# Preserve the existing import surface for consumers of the execution schema.
from .legacy import (
    ActionStep, AggregateStep, AnalyzeStep, ClassifyStep, ColorColorStep,
    ColorMagnitudeStep, CompareStep, ConeSearchStep, ConfirmStep, DeriveStep,
    ExportStep, FilterStep, FollowupRequestStep, GetClassificationStep,
    GetCrossmatchStep, GetCutoutStep, GetDataProductStep, GetForcedPhotometryStep,
    GetLightcurveStep, GetMeasurementStep, GetSummaryStep, GetSpectrumStep,
    GetStep, LightcurveStep, LookupStep, MatchStep, MethodAnalysisStep,
    MonitorStep, NotifyStep, ProviderSelection, SearchSelection, SearchStep,
    SemanticSearchStep, SqlQueryStep, Step, StepUnion, TimeContext, UtilityScoreStep,
)
from .operations import IRModel, NonEmptyStr, PositiveFloat, Source, TargetKind, TargetSelector
from .predicates import Predicate, SemanticReference
from .steps import EnrichStep, PruneStep, StepUnion as OperationStep


CONTEST_QUANTIFIER_VERSION = 31
CONTEST_EVERY_VERSION = 32
SUMMARY_RETRIEVAL_VERSION = 37
WITH_AND_COUNT_VERSION = 38
FIXED_BAND_VALIDATION_VERSION = 40
DELIVERY_LANGUAGE_VERSION = 41
UNIT_LITERAL_VERSION = 43
VALUE_QUANTIFICATION_VERSION = 44
CLAUSE_CONDITION_VERSION = 45
# The lowerer still writes the v45 execution schema until P10b.
CURRENT_DSL_VERSION = CLAUSE_CONDITION_VERSION
IR_OPERATIONS_VERSION = 46
LIGHTCURVE_DERIVATION_METHOD = "photometry_v1"
LIGHTCURVE_DERIVATION_ARRAYS = frozenset({"points", "forced_photometry_points", "magnitude_rate_points", "color_points"})


class _VersionedWorkflow(IRModel):
    """Keep programmatic defaults distinct from the version of stored intent."""

    @classmethod
    def __get_pydantic_core_schema__(cls, source, handler):
        schema = handler(source)
        # Deserialization must bypass the construction default, including when
        # a workflow is nested inside another model or a TypeAdapter.
        # Model validators can wrap the model schema. Set the flag on the model,
        # while returning the complete schema so those validators still run.
        model_schema = schema
        while model_schema["type"] in {"function-before", "function-after", "function-wrap"}:
            model_schema = model_schema["schema"]
        if model_schema["type"] != "model":
            raise TypeError("WorkflowIR core schema must contain a model")
        model_schema["custom_init"] = False
        return schema


class WorkflowIR(_VersionedWorkflow):
    """An ordered collection of canonical operations, with no execution state."""

    steps: list[StepUnion]
    name: NonEmptyStr | None = None
    description: NonEmptyStr | None = None
    dsl_version: Annotated[StrictInt, Field(ge=1)] = CURRENT_DSL_VERSION

    def __init__(self, **data: Any) -> None:
        # New programmatic workflows use today's language contract. Loading an
        # unversioned serialized dictionary is handled separately below.
        data.setdefault("dsl_version", CURRENT_DSL_VERSION)
        super().__init__(**data)

    @model_validator(mode="after")
    def collection_contract(self):
        from .predicates import (
            contains_collection_predicate, contains_unit_literal, uses_extended_count_scope,
            uses_value_quantification, validate_collection_predicate,
        )
        origins = tuple(dict.fromkeys(source.origin for step in self.steps[:1]
                                      for source in step.sources if source.origin))
        for index, step in enumerate(self.steps):
            if self.dsl_version < CLAUSE_CONDITION_VERSION and (
                isinstance(step, FilterStep) and step.provider_selection is not None
                or isinstance(step, LookupStep) and step.selection is not None
                or isinstance(step, SearchStep) and step.provider_selection is not None
                and step.provider_selection.broker is not None
            ):
                raise ValueError("broker-qualified or filtered provider selections require dsl_version 45")
            if self.dsl_version < DELIVERY_LANGUAGE_VERSION and (
                isinstance(step, SearchStep) and step.provider_selection is not None
                or isinstance(step, MonitorStep) and step.mode is not None
                or isinstance(step, ExportStep) and step.destination is None
                or isinstance(step, NotifyStep) and step.message is None
            ):
                raise ValueError("provider selections and delivery clauses require dsl_version 41")
            if isinstance(step, SearchStep) and step.provider_selection is not None:
                if index != 0:
                    raise ValueError("provider selection must be the initial candidate source")
                if step.predicate is not None:
                    raise ValueError("predicates after a provider selection must be in a local filter")
            if isinstance(step, GetSummaryStep) and self.dsl_version < SUMMARY_RETRIEVAL_VERSION:
                raise ValueError("summary retrieval requires version 37; recompile from its DSL text")
            if isinstance(step, GetMeasurementStep) and self.dsl_version < 3:
                raise ValueError("measurement retrieval requires dsl_version 3")
            if isinstance(step, GetStep) and step.required_components and self.dsl_version < 3:
                raise ValueError("required components require dsl_version 3")
            predicate = getattr(step, "predicate", None)
            if self.dsl_version < UNIT_LITERAL_VERSION and contains_unit_literal(predicate):
                raise ValueError("unit literals require dsl_version 43")
            if predicate is not None and contains_collection_predicate(predicate):
                if self.dsl_version < VALUE_QUANTIFICATION_VERSION and uses_value_quantification(predicate):
                    raise ValueError("value quantification requires dsl_version 44")
                if self.dsl_version < 2:
                    raise ValueError("collection predicates require dsl_version 2")
                if self.dsl_version < WITH_AND_COUNT_VERSION and uses_extended_count_scope(predicate):
                    raise ValueError(f"this count condition requires version {WITH_AND_COUNT_VERSION}; recompile from its DSL text")
                validate_collection_predicate(predicate, origins=origins)
                # Product/array ambiguity depends on provider declarations and is
                # checked by orchestration validation, not provider-independent IR.
        return self

    @model_validator(mode="after")
    def fixed_band_contract(self):
        from .predicates import _collection_paths, iter_semantic_references

        origins = tuple(dict.fromkeys(source.origin for step in self.steps[:1]
                                      for source in step.sources if source.origin))
        paths = None
        for step in self.steps:
            references = list(getattr(step, "required_components", ()))
            if predicate := getattr(step, "predicate", None):
                references.extend(iter_semantic_references(predicate))
            for reference in references:
                if not reference.field_path:
                    continue
                paths = paths or _collection_paths()
                try:
                    paths.validate_fixed_bands(
                        reference.qualified_record_type + "." + reference.field_path, origins,
                    )
                except ValueError as error:
                    if self.dsl_version < FIXED_BAND_VALIDATION_VERSION:
                        raise ValueError(
                            f"{error}. Fixed-band validation changed in version "
                            f"{FIXED_BAND_VALIDATION_VERSION}; recompile from its DSL text"
                        ) from error
                    raise
        return self

    @model_validator(mode="after")
    def initial_evidence_contract(self):
        population = None
        for index, step in enumerate(self.steps):
            if isinstance(step, (SearchStep, LookupStep)):
                population = index
            if not isinstance(step, GetStep) or step.evidence_for is None:
                continue
            if self.dsl_version < 4:
                raise ValueError("initial evidence requires dsl_version 4")
            target = step.evidence_for
            if not index < target < len(self.steps) or not isinstance(self.steps[target], FilterStep):
                raise ValueError("evidence_for must reference a later Filter in the same workflow")
            if (population is None or self.steps[target].predicate is None or step.target is not None
                or (self.dsl_version < CLAUSE_CONDITION_VERSION or not isinstance(step, GetSummaryStep))
                and any(not isinstance(item, GetStep) for item in self.steps[population + 1:target])):
                raise ValueError("evidence_for must serve the first initial-condition Filter of its population")
        return self

    @model_validator(mode="after")
    def selection_meaning_contract(self):
        if (self.dsl_version < 5
            and any(isinstance(step, ConfirmStep) for step in self.steps)
            and any(isinstance(step, SearchStep) and step.selection is not None
                    for step in self.steps)):
            raise ValueError(
                "this workflow's meaning changed in version 5; recompile from its DSL text"
            )
        return self

    @model_validator(mode="after")
    def native_classification_meaning_contract(self):
        from alertissimo.data_layer.runtime.classification_headline import headline_reference, native_classification_reference
        from .predicates import iter_semantic_references
        for step in self.steps:
            predicate = getattr(step, "predicate", None)
            references = tuple(iter_semantic_references(predicate)) if predicate is not None else ()
            references += tuple(getattr(step, "required_components", ()))
            if self.dsl_version < 6 and any(native_classification_reference(reference) or (
                headline_reference(reference) and reference.field_path in {"best.policy_digest", "best.evidence_digest"}
            ) or (
                reference.semantic_type == "classification" and reference.producer not in (None, "headline")
                and reference.field_path == "best"
            ) for reference in references):
                raise ValueError(
                    "this workflow's meaning changed in version 6; recompile from its DSL text"
                )
            if self.dsl_version >= 6 and any(native_classification_reference(reference)
                                            and reference.channel is None for reference in references):
                raise ValueError("native classification interpretation requires classification@producer:broker")
        return self

    @model_validator(mode="after")
    def producer_voice_contract(self):
        for step in self.steps:
            if not any(source.producer is not None for source in step.sources):
                continue
            if not isinstance(step, ConfirmStep):
                raise ValueError("Source.producer is permitted only in ConfirmStep sources")
            if self.dsl_version < 7:
                raise ValueError(
                    "this workflow's meaning changed in version 7; recompile from its DSL text"
                )
        return self

    @model_validator(mode="after")
    def crossmatch_qualifier_meaning_contract(self):
        if self.dsl_version >= 14:
            return self
        # Historical compatibility only: current provider selection belongs to
        # declarations/planning. Never silently resolve these old identifiers.
        from .predicates import iter_semantic_references
        retired = {
            "gaia": {(b, o) for b in ("antares", "fink", "lasair") for o in ("ztf", "lsst")
                     if (b, o) != ("fink", "ztf")},
            "gaia_variability": {(b, o) for b in ("antares", "fink") for o in ("ztf", "lsst")
                                 if (b, o) != ("fink", "lsst")},
            "bailer_jones": {("antares", "ztf")},
            "twomass": {(b, o) for b in ("antares", "lasair") for o in ("ztf", "lsst")
                        if (b, o) != ("antares", "lsst")},
            "panstarrs": {("lasair", o) for o in ("ztf", "lsst")},
            "legacydr8": {("fink", "lsst")},
            "milliquas": {("lasair", o) for o in ("ztf", "lsst")},
            "desi_legacy_survey": {("lasair", o) for o in ("ztf", "lsst")},
            "sdss": {("lasair", o) for o in ("ztf", "lsst")},
        }
        candidates = []
        material_pairs = set()
        for step in self.steps:
            if isinstance(step, (SearchStep, LookupStep)):
                candidates = step.sources
                material_pairs = set()
            origins = {source.origin for source in candidates if source.origin} or {"ztf", "lsst"}
            sources = step.sources or candidates
            pairs = {(source.broker, origin) for source in sources
                     for origin in ({source.origin} if source.origin else origins)}
            if not sources:
                pairs = {(broker, origin) for scope in retired.values() for broker, origin in scope}
            if isinstance(step, (SearchStep, LookupStep, GetStep)):
                material_pairs.update(pairs)
            reference_pairs = pairs if step.sources else material_pairs or pairs
            references = tuple(iter_semantic_references(step.predicate)) if getattr(step, "predicate", None) else ()
            references += tuple(getattr(step, "required_components", ()))
            names = [(r.producer, {(r.channel, o) for o in origins} if r.channel else reference_pairs)
                     for r in references if r.semantic_type == "crossmatch"]
            if isinstance(step, GetCrossmatchStep) and step.catalog:
                names.append((step.catalog.lower(), pairs))
            if any(retired.get(name, set()) & scope for name, scope in names):
                raise ValueError("this workflow's crossmatch qualifier meaning changed in version 14; recompile from its DSL text")
        return self

    @field_validator("dsl_version")
    @classmethod
    def supported_dsl_version(cls, value: int) -> int:
        if value > CURRENT_DSL_VERSION:
            raise ValueError(f"DSL version {value} is newer than supported version {CURRENT_DSL_VERSION}")
        return value

    @model_validator(mode="before")
    @classmethod
    def legacy_version(cls, value: Any) -> Any:
        if isinstance(value, dict) and "dsl_version" not in value:
            return {**value, "dsl_version": 1}
        return value

    @model_validator(mode="before")
    @classmethod
    def fink_classification_meaning_contract(cls, value: Any) -> Any:
        """Refuse changed assertion ownership; completed receipts are not migrated."""
        from alertissimo.data_layer.semantic_model.semantic_paths import reject_renamed_output_path
        from alertissimo.data_layer.runtime.classification_headline import HEADLINE_FIELDS

        if not isinstance(value, dict) or type(value.get('dsl_version', 1)) is not int or value.get('dsl_version', 1) >= 26:
            return value
        steps = value.get('steps')
        if not isinstance(steps, (list, tuple)):
            return value
        steps = [step.model_dump() if isinstance(step, BaseModel) else step for step in steps]
        sources = [source for step in steps if isinstance(step, dict) for source in step.get('sources') or ()]
        fink_possible = not sources or any(not isinstance(source, dict) or source.get('broker') in (None, 'fink') for source in sources)
        fink_lsst_possible = not sources or any(
            not isinstance(source, dict) or source.get('broker') in (None, 'fink') and source.get('origin') in (None, 'lsst')
            for source in sources
        )
        model_producers = {'random_forest_snia', 'snn', 'kilonova', 'microlensing',
                           'superluminous', 'anomaly_detection', 'cats'}

        def visit(node, collection=None):
            if isinstance(node, BaseModel):
                node = node.model_dump()
            if not isinstance(node, dict) or node.get('kind') == 'literal':
                return
            ref = node
            if node.get('kind') == 'element_reference' and isinstance(collection, dict):
                ref = {**collection, 'field_path': '.'.join(part for part in (
                    collection.get('field_path', ''), node.get('field_path', '')) if part)}
            noun, path = ref.get('semantic_type'), ref.get('field_path')
            producer, channel = ref.get('producer'), ref.get('channel')
            if (noun in {'classification', 'crossmatch'} and isinstance(path, str)
                and channel in (None, '*', 'fink') and (fink_possible or channel == 'fink')):
                head = noun + '@' + (producer or '*') + (':' + channel if channel is not None else '')
                reject_renamed_output_path(head + '.' + path, workflow_version=value.get('dsl_version', 1))
                if (noun == 'classification' and producer in model_producers
                    or noun == 'classification' and producer == 'sextractor' and path.startswith('contest.star.galaxy')
                    or noun == 'crossmatch' and producer in (None, '*', 'panstarrs') and path.startswith('classification.contest.star.galaxy')):
                    raise ValueError('Fink model producer paths require version 26; recompile from its DSL text')
                if noun == 'classification' and (
                    producer in (None, '*', 'fink') and (not path or path == 'assessment' or path.startswith('assessment.{output}'))
                    or producer in (None, '*') and fink_lsst_possible and (path == 'best' or path.startswith('best.')
                        and path not in {'best.value', 'best.score', 'best.rank', 'best.method', 'best.description'}
                        and not (producer is None and path in HEADLINE_FIELDS))
                ):
                    raise ValueError('Fink classification assertion ownership changed in version 26; recompile from its DSL text')
            if (noun == 'summary' and isinstance(path, str) and (path == 'feature' or path.startswith('feature.'))
                and channel in (None, '*', 'fink') and (fink_possible or channel == 'fink')):
                raise ValueError('Fink feature relocations require version 26; recompile from its DSL text')
            if node.get('kind') == 'aggregate':
                collection_ref = node.get('reference')
                if (node.get('function') == 'count' and isinstance(collection_ref, dict)
                    and collection_ref.get('semantic_type') == 'summary' and not collection_ref.get('field_path')
                    and collection_ref.get('channel') in (None, '*', 'fink') and fink_lsst_possible):
                    raise ValueError('Fink source-summary membership changed in version 26; recompile from its DSL text')
                visit(node.get('reference'))
                visit(node.get('condition'), node.get('reference'))
                return
            for key in ('predicate', 'reference', 'left', 'right', 'operand'):
                visit(node.get(key), collection)
            for child in node.get('operands') or ():
                visit(child, collection)

        for step in steps:
            if not isinstance(step, dict):
                continue
            if (fink_possible and step.get('op') == 'get_classification' and isinstance(step.get('classifier'), str) and step['classifier'].lower() in model_producers
                and any(isinstance(source, dict) and source.get('broker') in (None, 'fink') for source in step.get('sources') or ({},))):
                raise ValueError('Fink model producer retrieval requires version 26; recompile from its DSL text')
            if step.get('op') == 'confirm' and any(
                isinstance(source, dict) and source.get('broker') in (None, 'fink') and source.get('producer') in model_producers
                for source in step.get('sources') or ()
            ):
                raise ValueError('Fink model producer voices require version 26; recompile from its DSL text')
            visit(step.get('predicate'))
            for ref in step.get('required_components') or ():
                visit(ref)
            for operand in (step.get('field'), step.get('comparison_target'), *(step.get('group_by') or ())):
                if not isinstance(operand, str):
                    continue
                head, dot, path = operand.strip().partition('.')
                noun, at, qualifier = head.partition('@')
                if dot and noun in {'classification', 'crossmatch'}:
                    producer, colon, channel = qualifier.partition(':')
                    visit({'semantic_type': noun, 'field_path': path,
                           'producer': producer if at else None, 'channel': channel if colon else None})
        return value

    @model_validator(mode="before")
    @classmethod
    def taxonomy_union_meaning_contract(cls, value: Any) -> Any:
        """Old code-0 intent meant Meta only; never reinterpret it on load."""
        if not isinstance(value, dict) or type(value.get("dsl_version", 1)) is not int or value.get("dsl_version", 1) >= 25:
            return value

        def visit(node):
            if isinstance(node, BaseModel):
                node = node.model_dump()
            if not isinstance(node, dict):
                return
            if node.get("kind") == "comparison":
                for ref, literal in ((node.get("left"), node.get("right")),
                                     (node.get("right"), node.get("left"))):
                    if isinstance(ref, dict) and isinstance(literal, dict):
                        codes = literal.get("value")
                        if (ref.get("kind") == "reference" and ref.get("semantic_type") == "classification"
                            and ref.get("field_path") == "best.taxon" and literal.get("kind") == "literal"
                            and isinstance(codes, (list, tuple)) and any(type(code) is int and code == 0 for code in codes)):
                            raise ValueError("taxonomy code 0 changed to the all-root union in version 25; recompile from its DSL text")
            for key, item in node.items():
                if key != "value":
                    if isinstance(item, (list, tuple)):
                        for child in item:
                            visit(child)
                    else:
                        visit(item)

        for step in value.get("steps") or ():
            visit(step)
        return value

    @model_validator(mode="before")
    @classmethod
    def quantity_path_meaning_contract(cls, value: Any) -> Any:
        # Inspect serialized references before collection/component validation:
        # otherwise an obsolete element path would fail without the remedy.
        # Only semantic slots are inspected, never literals or provider params.
        from alertissimo.data_layer.semantic_model.semantic_paths import (
            _output_rename, reject_renamed_output_path, renamed_quantity_path, quantity_namespace_version, retired_quantity_path,
        )

        if not isinstance(value, dict):
            return value
        steps = value.get("steps")
        if not isinstance(steps, (list, tuple)):
            return value
        version = value.get("dsl_version", 1)
        old = type(version) is int and version < 16
        steps = [step.model_dump() if isinstance(step, BaseModel) else step for step in steps]
        sources = [source for step in steps if isinstance(step, dict) for source in step.get("sources") or ()]
        fink_possible = not sources or any(not isinstance(source, dict) or source.get("broker") in (None, "fink")
                                           for source in sources)
        fink_lsst_possible = any(
            isinstance(source, dict) and source.get("broker") in (None, "fink")
            and source.get("origin") in (None, "lsst")
            and (source.get("broker") == "fink" or source.get("origin") == "lsst")
            for source in sources
        )
        lasair_lsst_possible = not sources or any(
            not isinstance(source, dict) or (
                source.get("broker") in (None, "lasair") and source.get("origin") in (None, "lsst")
            ) for source in sources
        )
        origins = {source["origin"] for source in sources
                   if isinstance(source, dict) and source.get("origin")}
        rubin_possible = not origins or "lsst" in origins

        antares_sources = [
            source for source in sources if not isinstance(source, dict) or source.get("broker") in (None, "antares")
        ]
        antares_possible = not sources or bool(antares_sources)
        antares_lsst_possible = not sources or any(
            not isinstance(source, dict) or source.get("origin") in (None, "lsst")
            for source in antares_sources
        )

        def check(path, *, membership=False):
            if type(version) is int and version < FINK_RUBIN_PHOTOZ_VERSION:
                rename = _output_rename(path, version)
                if rename is not None and rename[1] in {ALERCE_CATSHTM_CATALOGUE_VERSION, FINK_RUBIN_PHOTOZ_VERSION}:
                    reject_renamed_output_path(path, workflow_version=version)
            if retired_quantity_path(path):
                raise ValueError(
                    f"quantity path {path!r} was retired in version 24; recompile from its DSL text"
                )
            required = quantity_namespace_version(
                path, fink_possible=fink_possible, lasair_lsst_possible=lasair_lsst_possible,
                classification_membership=membership, summary_membership=membership,
                antares_possible=antares_possible, antares_lsst_possible=antares_lsst_possible,
                rubin_possible=rubin_possible, fink_lsst_possible=fink_lsst_possible,
            )
            if type(version) is int and version < required:
                raise ValueError(
                    f"quantity namespace {path!r} changed in version {required}; recompile from its DSL text"
                )
            # Appending the old wrapper detects only quantities whose existing
            # container-presence semantics became scalar-presence semantics.
            if renamed_quantity_path(path) or (old and renamed_quantity_path(path + ".value")):
                raise ValueError(
                    f"quantity path {path!r} changed in version 16; recompile from its DSL text"
                )
            if type(version) is int and version < 22:
                from .predicates import _collection_paths
                for prefix, parameter in _collection_paths().parameter_scopes(path):
                    component = prefix.rsplit(".", 1)[-1]
                    if (not component.startswith("{") and
                        (parameter in ("band", "output") or component == component.lower()
                         and any(character.isalpha() for character in component))):
                        raise ValueError(
                            f"parameter component {component!r} uses the spelling contract changed in version 22; "
                            "recompile from its DSL text"
                        )

        def reference_path(ref):
            noun, path = ref.get("semantic_type"), ref.get("field_path", "")
            if not isinstance(noun, str) or not isinstance(path, str):
                return None
            producer, channel = ref.get("producer"), ref.get("channel")
            if isinstance(producer, str) or isinstance(channel, str):
                noun += "@" + (producer if isinstance(producer, str) else "*")
                if isinstance(channel, str):
                    noun += ":" + channel
            path = path.strip().strip(".")
            return noun + ("." + path if path else "")

        def reference(ref, collection=None, *, membership=False):
            if isinstance(ref, BaseModel):
                ref = ref.model_dump()
            if not isinstance(ref, dict):
                return
            if ref.get("kind") == "element_reference":
                path = ref.get("field_path")
                if collection and isinstance(path, str):
                    check(collection + "." + path)
            else:
                path = reference_path(ref)
                if path is not None:
                    check(path, membership=membership)

        def predicate(node, collection=None):
            if isinstance(node, BaseModel):
                node = node.model_dump()
            if not isinstance(node, dict) or node.get("kind") == "literal":
                return
            if (node.get("kind") == "quantifier" and type(version) is int
                and node.get("parameter") in (("positive", "reference"), ["positive", "reference"])):
                if node.get("quantifier") == "every" and version < CONTEST_EVERY_VERSION:
                    raise ValueError(f"for every over contests requires DSL version {CONTEST_EVERY_VERSION}; recompile from its DSL text")
                if version < CONTEST_QUANTIFIER_VERSION:
                    raise ValueError(f"contest quantifiers require DSL version {CONTEST_QUANTIFIER_VERSION}; recompile from its DSL text")
            if version == 1 and node.get("kind") in ("aggregate", "quantifier"):
                raise ValueError("collection predicates require dsl_version 2")
            if node.get("kind") == "aggregate":
                ref = node.get("reference", {})
                reference(ref, membership=node.get("function") == "count" and node.get("condition") is None)
                collection = reference_path(ref) if isinstance(ref, dict) else None
                predicate(node.get("condition"), collection)
                return
            if node.get("kind") == "exists":
                reference(node.get("reference"), collection, membership=True)
                return
            reference(node, collection)
            for name in ("reference", "left", "right", "operand"):
                predicate(node.get(name), collection)
            operands = node.get("operands", ())
            if isinstance(operands, (list, tuple)):
                for operand in operands:
                    predicate(operand, collection)

        for step in steps:
            if not isinstance(step, dict):
                continue
            if step.get("op") == "get_crossmatch" and isinstance(step.get("catalog"), str):
                catalog = step["catalog"].lower()
                check(f"crossmatch@{catalog}")
                for source in step.get("sources") or ():
                    broker = source.get("broker") if isinstance(source, dict) else getattr(source, "broker", None)
                    if broker:
                        check(f"crossmatch@{catalog}:{broker}")
            if step.get("op") == "get_classification" and step.get("classifier") == "r0b_lvra":
                check("classification@r0b_lvra:lasair")
            predicate(step.get("predicate"))
            for component in step.get("required_components") or ():
                reference(component)
            # These retained IR operations name full or record-relative operands
            # as strings (the color-magnitude operand is point-relative).
            for path in (step.get("field"), step.get("comparison_target"), step.get("magnitude_field"),
                         *(step.get("group_by") or ())):
                if isinstance(path, str):
                    path = path.strip().strip(".")
                    check(path)
                    from .predicates import _collection_paths
                    for noun in _collection_paths().concrete_record_types:
                        check(noun + "." + path)
        return value

    @model_validator(mode="before")
    @classmethod
    def gaia_source_meaning_contract(cls, value: Any) -> Any:
        """Refuse affected historical intent, without migrating completed receipts."""
        if not isinstance(value, dict) or type(value.get("dsl_version", 1)) is not int:
            return value
        version = value.get("dsl_version", 1)
        steps = value.get("steps", ())
        if not isinstance(steps, (list, tuple)):
            return value
        steps = [step.model_dump() if isinstance(step, BaseModel) else step for step in steps]
        sources = []
        for step in steps:
            authored = step.get("sources") if isinstance(step, dict) else None
            if isinstance(authored, (list, tuple)):
                sources.extend(source.model_dump() if isinstance(source, BaseModel) else source for source in authored)
        antares_possible = not sources or any(not isinstance(source, dict) or source.get("broker") in (None, "antares") for source in sources)
        antares_ztf_possible = not sources or any(
            not isinstance(source, dict)
            or source.get("broker") in (None, "antares") and source.get("origin") in (None, "ztf")
            for source in sources
        )

        def refuse():
            raise ValueError("this workflow's Gaia source or catalogue filter-domain meaning changed in version 17; recompile from its DSL text")

        def visit(node, collection=None, filtering=False):
            if isinstance(node, BaseModel):
                node = node.model_dump()
            if not isinstance(node, dict) or node.get("kind") == "literal":
                return
            if node.get("kind") == "quantifier" and node.get("parameter") in ("band", "filter"):
                filtering = True
            ref = node
            if (node.get("kind") == "element_reference" and isinstance(collection, dict)
                and isinstance(collection.get("field_path", ""), str) and isinstance(node.get("field_path", ""), str)):
                ref = {**collection, "field_path": collection.get("field_path", "") + "." + node.get("field_path", "")}
            if ref.get("semantic_type") == "crossmatch" and isinstance(ref.get("field_path"), str):
                path = ref["field_path"].strip().strip(".").replace("{filter}", "{band}")
                if version < 17 and filtering and "{band}" in path:
                    refuse()
                if (version < 21 and antares_possible and ref.get("producer") in (None, "*", "gsc")
                    and ref.get("channel") in (None, "*", "antares")
                    and (path in ("identity", "identity.object_id") or path.startswith("identity.object_id."))):
                    raise ValueError("GSC source identity changed from internal gscID2 to public hstID in version 21; recompile from its DSL text")
                if (version < 20 and antares_ztf_possible and ref.get("producer") in (None, "twomass_psc")
                    and ref.get("channel") in (None, "antares")
                    and re.fullmatch(r"photometry\.(?:J|H|K|\{band\})\.mag\.error", path, flags=re.IGNORECASE)):
                    raise ValueError("2MASS PSC magnitude errors changed to combined total uncertainties in version 20; recompile from its DSL text")
                if antares_possible:
                    from alertissimo.data_layer.semantic_model.semantic_paths import reject_renamed_output_path
                    head = "crossmatch"
                    producer, channel = ref.get("producer"), ref.get("channel")
                    if producer is not None or channel is not None:
                        head += "@" + (producer or "*") + (":" + channel if channel is not None else "")
                    reject_renamed_output_path(head + "." + path, workflow_version=version)
                    if producer is None and channel in (None, "antares") and path.startswith("photometry.W"):
                        reject_renamed_output_path("crossmatch@allwise:antares." + path, workflow_version=version)
                if version < 17 and antares_possible and ref.get("producer") in (None, "gaia_dr3") and ref.get("channel") in (None, "antares"):
                    flux = any(path in (f"photometry.{band}.flux", f"photometry.{band}.flux.error")
                               for band in ("G", "BP", "RP", "{band}"))
                    if flux or path in ("position.ra.error", "position.dec.error"):
                        refuse()
            if node.get("kind") == "aggregate":
                visit(node.get("reference"), filtering=filtering)
                visit(node.get("condition"), node.get("reference"), filtering)
                return
            for name in ("reference", "left", "right", "operand"):
                visit(node.get(name), collection, filtering)
            operands = node.get("operands")
            if isinstance(operands, (list, tuple)):
                for operand in operands:
                    visit(operand, collection, filtering)

        for step in steps:
            if isinstance(step, dict):
                visit(step.get("predicate"))
                for component in step.get("required_components") or ():
                    visit(component)
                for operand in (step.get("field"), step.get("comparison_target"), *(step.get("group_by") or ())):
                    if isinstance(operand, str):
                        head, dot, path = operand.strip().partition(".")
                        noun, at, qualifier = head.partition("@")
                        if dot and noun == "crossmatch":
                            producer, colon, channel = qualifier.partition(":")
                            visit({"semantic_type": noun, "field_path": path,
                                   "producer": producer if at else None,
                                   "channel": channel if colon else None})
        return value


__all__ = [
    "ActionStep", "AggregateStep", "AnalyzeStep", "ClassifyStep", "ColorColorStep",
    "ColorMagnitudeStep", "CompareStep", "ConeSearchStep", "ConfirmStep",
    "DeriveStep", "ExportStep", "FilterStep", "FollowupRequestStep",
    "GetClassificationStep", "GetCrossmatchStep", "GetCutoutStep",
    "GetDataProductStep", "GetForcedPhotometryStep", "GetLightcurveStep", "GetMeasurementStep", "GetSummaryStep",
    "GetSpectrumStep", "GetStep", "LightcurveStep", "LookupStep", "MatchStep",
    "MethodAnalysisStep", "MonitorStep", "NotifyStep", "ProviderSelection", "SearchSelection",
    "SearchStep", "SemanticSearchStep", "Source", "SqlQueryStep", "Step",
    "StepUnion", "TargetKind", "TargetSelector", "TimeContext",
    "UtilityScoreStep", "WorkflowIR",
]


class WorkflowIRV46(_VersionedWorkflow):
    """A v46 workflow definition, upgraded from older intent when loaded.

    Execution receipts retain their recorded WorkflowIR and step indices.
    """

    steps: list[OperationStep]
    name: NonEmptyStr | None = None
    description: NonEmptyStr | None = None
    dsl_version: Literal[IR_OPERATIONS_VERSION] = IR_OPERATIONS_VERSION

    @model_validator(mode="before")
    @classmethod
    def migrate_stored_intent(cls, value: Any) -> Any:
        from .migration import migrate_steps

        from_instance = isinstance(value, WorkflowIR)
        if from_instance:
            value = value.model_dump()
        if isinstance(value, dict):
            version = value.get("dsl_version", 1)
            if type(version) is not int or version < 1:
                raise ValueError("dsl_version must be a positive integer")
            if version > IR_OPERATIONS_VERSION:
                raise ValueError(f"DSL version {version} is newer than supported version {IR_OPERATIONS_VERSION}")
            if version == IR_OPERATIONS_VERSION and not from_instance:
                return value
            # Keep earlier recompilation refusals, including on model copies.
            legacy_workflow = WorkflowIR.model_validate(value)
            return {
                "dsl_version": IR_OPERATIONS_VERSION,
                "name": legacy_workflow.name,
                "description": legacy_workflow.description,
                "steps": migrate_steps(legacy_workflow),
            }
        return value

    def __init__(self, **data: Any) -> None:
        data.setdefault("dsl_version", IR_OPERATIONS_VERSION)
        super().__init__(**data)

    @model_validator(mode="after")
    def evidence_contract(self) -> WorkflowIRV46:
        for index, step in enumerate(self.steps):
            if not isinstance(step, EnrichStep) or step.evidence_for is None:
                continue
            if not index < step.evidence_for < len(self.steps):
                raise ValueError("evidence_for must reference a later selection in the same workflow")
            if not isinstance(self.steps[step.evidence_for], PruneStep):
                raise ValueError("evidence_for must reference a PruneStep")
        return self
