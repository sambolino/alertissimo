"""Load declarative physical-execution policy."""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import yaml

from ..runtime import safe_load_yaml


DEFAULT_EXECUTION_POLICY_PATH = Path(__file__).with_name("policy.yaml")


class ExecutionPolicyError(ValueError):
    """The declarative execution policy is missing or invalid."""


class EndpointPaginationError(RuntimeError):
    """A declared paginated or capped result could not be verified safely."""


class ExecutionPolicyLimitError(EndpointPaginationError):
    """A physical execution reached a configured operational safety limit."""


# Leaf HTTP requests performed by a composite client share its caller's budget.
# The outer call is charged by the runner before entering the transport.
physical_evidence_budget = ContextVar("physical_evidence_budget", default=None)


def charge_evidence_call(budget):
    if budget["calls"] >= budget["limit"]:
        raise ExecutionPolicyLimitError(
            "evidence calls would exceed execution-policy limit "
            f"evidence_max_calls={budget['limit']}; narrow your search. Policy source: {budget['source']}"
        )
    budget["calls"] += 1


ANTARES_SEARCH_RESULT_CEILING = 3000


@dataclass(frozen=True)
class ExecutionPolicy:
    """Validated runtime representation of declarative execution limits."""

    default_auto_page_size: int
    max_auto_pages: int
    source_path: Path
    evidence_soft_calls: int | None = None
    evidence_max_calls: int | None = None
    evidence_latest_walk_max_calls: int | None = None
    monitor_min_batch_seconds: int | None = None
    monitor_max_watched_objects: int | None = None
    monitor_default_delay_seconds: int | None = None

    skymap_max_cones: int = 50

    @property
    def client_iterator_result_ceiling(self) -> int:
        """Use the default automatic pagination allowance for client-managed rows."""
        return self.default_auto_page_size * self.max_auto_pages

    def __post_init__(self) -> None:
        # Preserve existing positional pagination-only construction; defaults
        # still come from the packaged declaration, never Python constants.
        names = (
            "evidence_soft_calls", "evidence_max_calls", "evidence_latest_walk_max_calls",
            "monitor_min_batch_seconds", "monitor_max_watched_objects",
            "monitor_default_delay_seconds",
        )
        defaults = load_execution_policy() if any(getattr(self, name) is None for name in names) else None
        for name in names:
            value = getattr(self, name)
            if value is None:
                value = getattr(defaults, name)
            check = _delay_seconds if name == "monitor_default_delay_seconds" else _budget_int
            object.__setattr__(self, name, check(value, name=name))


def _delay_seconds(value, *, name):
    if type(value) is not int or value < 0:
        raise ExecutionPolicyError(f"{name} must be a non-negative integer")
    return value


def _positive_int(value: Any, *, name: str) -> int:
    if isinstance(value, bool):
        raise ExecutionPolicyError(f"{name} must be a positive integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ExecutionPolicyError(f"{name} must be a positive integer") from exc
    if parsed <= 0:
        raise ExecutionPolicyError(f"{name} must be a positive integer")
    return parsed


def _mapping(value: Any, *, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ExecutionPolicyError(f"{name} must be a mapping")
    return value


def _budget_int(value: Any, *, name: str) -> int:
    if type(value) is not int or value <= 0:
        raise ExecutionPolicyError(f"{name} must be a positive integer")
    return value


def load_execution_policy(path: str | Path | None = None) -> ExecutionPolicy:
    """Load and validate the physical-execution policy from YAML."""

    source = Path(path) if path is not None else DEFAULT_EXECUTION_POLICY_PATH
    try:
        with source.open(encoding="utf-8") as stream:
            document = safe_load_yaml(stream) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ExecutionPolicyError(f"cannot read execution policy: {source}: {exc}") from exc

    root = _mapping(document, name="execution policy")
    if root.get("version") != 1:
        raise ExecutionPolicyError("execution policy version must be 1")
    pagination = _mapping(root.get("pagination"), name="execution policy pagination")
    # Local policies written before monitoring inherit the packaged defaults.
    monitoring_defaults = (safe_load_yaml(DEFAULT_EXECUTION_POLICY_PATH.read_text(encoding="utf-8"))
                           if source != DEFAULT_EXECUTION_POLICY_PATH else root)

    return ExecutionPolicy(
        default_auto_page_size=_positive_int(
            pagination.get("default_auto_page_size"),
            name="pagination.default_auto_page_size",
        ),
        max_auto_pages=_positive_int(
            pagination.get("max_auto_pages"),
            name="pagination.max_auto_pages",
        ),
        source_path=source,
        skymap_max_cones=_positive_int(root.get("skymap_max_cones", 50), name="skymap_max_cones"),
        evidence_soft_calls=_budget_int(root.get("evidence_soft_calls"), name="evidence_soft_calls"),
        evidence_max_calls=_budget_int(root.get("evidence_max_calls"), name="evidence_max_calls"),
        evidence_latest_walk_max_calls=_budget_int(
            root.get("evidence_latest_walk_max_calls"), name="evidence_latest_walk_max_calls",
        ),
        monitor_min_batch_seconds=_budget_int(
            root.get("monitor_min_batch_seconds", monitoring_defaults["monitor_min_batch_seconds"]),
            name="monitor_min_batch_seconds",
        ),
        monitor_max_watched_objects=_budget_int(
            root.get("monitor_max_watched_objects", monitoring_defaults["monitor_max_watched_objects"]),
            name="monitor_max_watched_objects",
        ),
        monitor_default_delay_seconds=_delay_seconds(
            root.get("monitor_default_delay_seconds", monitoring_defaults["monitor_default_delay_seconds"]),
            name="monitor_default_delay_seconds",
        ),
    )


__all__ = [
    "DEFAULT_EXECUTION_POLICY_PATH",
    "ExecutionPolicy",
    "ExecutionPolicyError",
    "EndpointPaginationError",
    "ExecutionPolicyLimitError",
    "load_execution_policy",
]
