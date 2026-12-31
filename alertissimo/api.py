"""Stable high-level facade for DSL-driven Alertissimo clients.

UI and other external callers should enter the backend through this module instead
of composing parser, capability graph, planner, binder/executor, normalization,
and post-normalization semantic finalization themselves.
"""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import is_search, is_lookup, endpoint_time_context

from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager, nullcontext
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime, make_msgid
from enum import Enum
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from shutil import copyfileobj
import smtplib
import ssl
from tempfile import NamedTemporaryFile
from threading import RLock
from time import sleep
from typing import Any, Literal
from uuid import uuid4

from alertissimo.data_layer.execution import EndpointRegistry, RegistryEndpointExecutor
from alertissimo.data_layer.execution.models import ExecutionResult
from alertissimo.data_layer.execution.transports import LasairTopicConsumer, lasair_topic_object_ids
from alertissimo.data_layer.execution.policy import ANTARES_SEARCH_RESULT_CEILING, ExecutionPolicy, load_execution_policy
from alertissimo.data_layer.representations import Portfolio
from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraph,
    build_capability_graph,
)
from alertissimo.data_layer.runtime.serialization import (
    delivery_receipts, export_path, format_email_digest, portfolio_to_dict, render_export,
)
from alertissimo.data_layer.transforms.temporal import first_appearance_lags, mjd_to_utc, resolve_time_context, time_bound, utc_instant
from alertissimo.dsl import (
    DSLParseError,
    SurfaceCapabilityReport,
    SurfaceCompilation,
    SurfaceFragment,
    SurfaceLoweringError,
    SurfaceScript,
    SurfaceValidationReport,
    compile_surface,
    compile_surface_fragment,
    parse_surface_fragment,
    parse_surface_script,
    validate_surface_capabilities,
    validate_surface_fragment_capabilities,
    validate_surface_fragment_semantics,
    validate_surface_semantics,
)
from alertissimo.dsl.surface import LookupCandidateSet
from alertissimo.orchestration.incremental import (
    IncrementalExecutionError,
    execute_incremental_workflow_run,
)
from alertissimo.orchestration.ir.steps import (
    ExportStep,
    RetrievePopulationStep,
    MonitorStep,
    NotifyStep,
)
from alertissimo.orchestration.ir.operations import Bound, Instant, Subject, TargetSelector
from alertissimo.orchestration.ir.predicates import TemporalRelation, and_predicates, conjuncts, measurement_interval, temporal_relation
from alertissimo.orchestration.ir.models import WorkflowIR
from alertissimo.orchestration.local_semantics import finalize_local_semantics
from alertissimo.orchestration.normalization import WorkflowPortfolioResult
from alertissimo.orchestration.normalization.models import summary_object_identity
from alertissimo.orchestration.pipeline import (
    EndpointExecutor,
    StagedWorkflowResult,
    execute_staged_workflow_run,
)
from alertissimo.orchestration.planner import (
    BatchRunnerRequiredError, PendingExecutionError, PlanningError, plan_workflow, validate_batch_monitor,
)
from alertissimo.orchestration.results import ResultViewSpec, apply_result_view
from alertissimo.orchestration.runtime import WorkflowRun
from alertissimo.orchestration.runtime.runner import WorkflowExecutionResult


@dataclass(frozen=True)
class DSLValidationResult:
    """Read-only DSL validation/compilation result suitable for interactive clients.

    ``is_valid`` means formal syntax parsed and ontology validation succeeded.
    ``is_runnable`` means the same surface passed capability/lowering and offline
    planning policy. A valid program can have a canonical ``SurfaceCompilation``
    and a pending execution diagnostic. Reports are kept separately so clients
    may still show supported/deferred/unsupported details.
    """

    source: str
    surface: SurfaceScript | SurfaceFragment | None = None
    semantic: SurfaceValidationReport | None = None
    capabilities: SurfaceCapabilityReport | None = None
    compilation: SurfaceCompilation | None = None
    parse_error: DSLParseError | None = None
    lowering_error: SurfaceLoweringError | None = None
    # Transient planner output, separate from canonical/persisted WorkflowIR.
    plan: WorkflowRun | None = None

    @property
    def is_valid(self) -> bool:
        return (
            self.parse_error is None
            and self.surface is not None
            and self.semantic is not None
            and self.semantic.is_valid
        )

    @property
    def is_runnable(self) -> bool:
        return (
            self.is_valid
            and self.compilation is not None
            and self.lowering_error is None
        )


@dataclass(frozen=True)
class DSLExecutionResult:
    """One complete DSL turn from parsed surface to finalized semantic result."""

    source: str
    surface: SurfaceScript | SurfaceFragment
    compilation: SurfaceCompilation
    staged: StagedWorkflowResult
    result: WorkflowPortfolioResult

    @property
    def workflow(self) -> WorkflowIR:
        return self.compilation.workflow

    @property
    def view(self) -> ResultViewSpec:
        return self.compilation.view

    @property
    def run(self) -> WorkflowRun:
        return self.result.run

    @property
    def result_step_index(self) -> int | None:
        """Step occurrence that owns the final semantic material view."""

        return self.result.steps[-1].step_index if self.result.steps else None

    @property
    def portfolios(self) -> tuple[Portfolio, ...]:
        """Final workflow result as occurrence-owned semantic Portfolios."""

        return self.result.steps[-1].portfolios if self.result.steps else ()

    @property
    def pairs(self):
        """Final pair working set, when a named match produced one."""
        return getattr(self.result.steps[-1], "pairs", None) if self.result.steps else None

    def found_by(self, portfolio: Portfolio) -> tuple[str, ...]:
        """Return discovery brokers from the original occurrence, without new wire fields."""
        return self.result.found_by(portfolio)

    def to_dict(self) -> dict[str, Any]:
        """Return the browser-safe final semantic result plus workflow metadata.

        Portfolio payloads reuse the canonical ``portfolio_to_dict`` serializer used
        by ``.ui-fixtures`` so live execution and offline UI fixtures share exactly
        the same Portfolio/SemanticRecord wire format. Historical Step Portfolio
        snapshots remain available on the Python ``result`` object but are not
        duplicated into the primary UI payload. Raw provider payloads are not
        exported.
        """

        data = {
            "source": self.source,
            "surface": self.surface.model_dump(mode="json"),
            "workflow": self.workflow.model_dump(mode="json"),
            "view": self.view.model_dump(mode="json"),
            "run": self.run.model_dump(mode="json", exclude={"workflow"}),
            "result_step_index": self.result_step_index,
            "portfolios": [
                portfolio_to_dict(portfolio) for portfolio in apply_result_view(self.portfolios, self.view)
            ],
        }

        if self.pairs is not None:
            from alertissimo.orchestration.matching.pairs import order_pairs

            data["pairs"] = [{
                "pair_id": pair.pair_id,
                "members": {member.name: portfolio_to_dict(member.portfolio) for member in pair.members},
                "material": portfolio_to_dict(pair.material),
            } for pair in order_pairs(self.pairs, self.view)]
        return data

    def to_json(self, *, indent: int = 2) -> str:
        """Serialize the final DSL result as deterministic browser-friendly JSON."""

        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)


# Compatibility context for single-client scripts that omit ``continue_from``.
# Interactive clients pass an explicit result (or None) stored by their session;
# those calls neither read nor replace this process-local reference.
_active_workflow: StagedWorkflowResult | None = None
_active_dsl_lock = RLock()


class _ContinuationMode(Enum):
    ACTIVE = "active"


def _is_complete_program(source: str) -> bool:
    for raw in source.splitlines():
        text = raw.strip()
        if text and not text.startswith("#"):
            head = text.lower()
            return head.startswith("objects from ") or head.split(maxsplit=1)[0] in {
                "object",
                "objects",
                "alert",
                "alerts",
                "event",
                "events",
                "native",
                "topic",
            }
    return False


def _parse_dsl_turn(
    source: str,
    *,
    continue_from: DSLExecutionResult | None | _ContinuationMode = _ContinuationMode.ACTIVE,
) -> tuple[SurfaceScript | SurfaceFragment, StagedWorkflowResult | None]:
    """Parse a complete program or an IR-contextual continuation fragment."""

    if _is_complete_program(source):
        if isinstance(continue_from, DSLExecutionResult):
            raise DSLParseError(
                "an explicit continuation must contain continuation clauses only; "
                "pass continue_from=None to start a fresh workflow"
            )
        return parse_surface_script(source), None
    if continue_from is _ContinuationMode.ACTIVE:
        previous = _active_workflow
    elif continue_from is None:
        previous = None
    else:
        previous = continue_from.staged
    sources = previous.run.workflow.steps[0].sources if previous and previous.run.workflow.steps else ()
    fragment = parse_surface_fragment(source, candidate_sources=sources)
    if previous is None:
        raise DSLParseError(
            "DSL continuation requires an already executed workflow; the first "
            "request must begin with a candidate search or explicit object/alert lookup"
        )
    return fragment, previous


def validate_dsl(
    source: str,
    *,
    graph: CapabilityGraph | None = None,
    name: str | None = None,
    policy: ExecutionPolicy | None = None,
    continue_from: DSLExecutionResult | None | _ContinuationMode = _ContinuationMode.ACTIVE,
) -> DSLValidationResult:
    """Validate DSL without contacting provider APIs.

    The function performs formal parsing, ontology validation, capability
    validation, and canonical lowering. Errors expected during interactive DSL
    construction are returned as data rather than raised.

    A complete program validates independently. A clause-only fragment is compiled
    directly against the canonical WorkflowIR inside the supplied prior result.
    Explicit None requires a fresh complete program. Omitting ``continue_from``
    preserves implicit continuation for single-client scripts. Validation never
    changes either the supplied result or the compatibility context.
    """

    with _active_dsl_lock:
        try:
            surface, previous = _parse_dsl_turn(source, continue_from=continue_from)
        except DSLParseError as error:
            return DSLValidationResult(source=source, parse_error=error)

        semantic = (
            validate_surface_semantics(surface, graph=graph)
            if previous is None
            else validate_surface_fragment_semantics(
                surface,
                previous.run.workflow, graph=graph,
            )
        )
        if not semantic.is_valid:
            return DSLValidationResult(
                source=source,
                surface=surface,
                semantic=semantic,
            )

        effective_graph = graph if graph is not None else build_capability_graph()
        capabilities = None
        try:
            capabilities = (
                validate_surface_capabilities(surface, graph=effective_graph)
                if previous is None
                else validate_surface_fragment_capabilities(
                    surface,
                    previous.run.workflow,
                    graph=effective_graph,
                )
            )
            compilation = (
                compile_surface(
                    surface,
                    graph=effective_graph,
                    name=name,
                )
                if previous is None
                else compile_surface_fragment(
                    surface,
                    previous.run.workflow,
                    graph=effective_graph,
                    name=name,
                )
            )
            # Admission uses the same offline planner as execution. Feasible
            # capabilities alone do not establish an unambiguous physical plan.
            plan = plan_workflow(compilation.workflow, effective_graph,
                                 **({"previous_run": previous.run} if previous is not None else {}),
                                 **({"policy": policy} if policy is not None else {}))
        except (BatchRunnerRequiredError, PendingExecutionError) as error:
            return DSLValidationResult(
                source=source,
                surface=surface,
                semantic=semantic,
                capabilities=capabilities,
                compilation=compilation,
                lowering_error=SurfaceLoweringError(
                    str(error), code="monitor_batch_runner" if isinstance(error, BatchRunnerRequiredError)
                    else "not_runnable_yet",
                ),
            )
        except PlanningError as error:
            return DSLValidationResult(
                source=source,
                surface=surface,
                semantic=semantic,
                capabilities=capabilities,
                lowering_error=SurfaceLoweringError(str(error), code="planning_error"),
            )
        except SurfaceLoweringError as error:
            return DSLValidationResult(
                source=source,
                surface=surface,
                semantic=semantic,
                capabilities=capabilities,
                lowering_error=error,
            )

        return DSLValidationResult(
            source=source,
            surface=surface,
            semantic=semantic,
            capabilities=capabilities,
            compilation=compilation,
            plan=plan,
        )


def execute_dsl(
    source: str,
    *,
    name: str | None = None,
    graph: CapabilityGraph | None = None,
    registry: EndpointRegistry | None = None,
    executor: EndpointExecutor | None = None,
    validate_semantic_model: bool = True,
    continue_from: DSLExecutionResult | None | _ContinuationMode = _ContinuationMode.ACTIVE,
    reference_time: datetime | None = None,
    dry_run: bool = False,
    email_directory: str | Path = ".",
) -> DSLExecutionResult:
    """Execute a complete DSL program or continue a prior execution result.

    A complete program starts a fresh generic workflow. A clause-only fragment is
    lowered directly onto the supplied prior WorkflowIR, then incremental execution
    replays the exact old physical prefix and executes only new provider work.
    Interactive clients pass ``continue_from=None`` for fresh work and their
    session's prior result for fragments. Explicit calls never read or update the
    implicit active workflow; omitting the argument retains script compatibility.
    ``reference_time`` optionally pins new relative discovery windows to an aware
    datetime. Continuation retains prior occurrence clocks when replaying its prefix.
    For email notifications, dry_run writes .eml files to email_directory.
    """

    global _active_workflow
    with _active_dsl_lock:
        effective_graph = graph if graph is not None else build_capability_graph()
        surface, previous = _parse_dsl_turn(source, continue_from=continue_from)
        compilation = (
            compile_surface(
                surface,
                graph=effective_graph,
                name=name,
            )
            if previous is None
            else compile_surface_fragment(
                surface,
                previous.run.workflow,
                graph=effective_graph,
                name=name,
            )
        )
        prior_count = len(previous.run.steps) if previous is not None else 0
        new_steps = getattr(compilation.workflow, "steps", ())[prior_count:]
        exports = _export_destinations(step for step in new_steps if isinstance(step, ExportStep))
        notifications = tuple(step for step in new_steps if isinstance(step, NotifyStep))
        run = _plan_compilation(compilation, effective_graph, executor, previous) if notifications else None
        send_digest = _email_delivery(notifications, dry_run=dry_run, directory=email_directory)
        execution = _execute_compilation(
            source, surface, compilation, effective_graph, registry, executor,
            previous=previous, reference_time=reference_time, run=run,
            validate_semantic_model=validate_semantic_model,
        )
        if exports or send_digest:
            portfolios = apply_result_view(execution.portfolios, execution.view)
            if exports:
                _write_exports(exports, (execution,), portfolios)
            if send_digest:
                send_digest((execution,), portfolios, name=execution.workflow.name, end=_monitor_now())
        if continue_from is _ContinuationMode.ACTIVE:
            _active_workflow = execution.staged
        return execution


def _plan_compilation(compilation, graph, executor, previous, *, topic_lookup=False):
    execution_policy = getattr(executor, "policy", None)
    return plan_workflow(compilation.workflow, graph,
                         **({"previous_run": previous.run} if previous is not None else {}),
                         **({"policy": execution_policy} if execution_policy is not None else {}),
                         **({"topic_lookup": True} if topic_lookup else {}))


def _execute_compilation(source, surface, compilation, graph, registry, executor, *,
                         previous=None, reference_time=None, validate_semantic_model=True, run=None,
                         topic_lookup=False):
    """Execute one compiled occurrence, including optional continuation replay."""
    from alertissimo.orchestration.ir.predicates import contains_collection_predicate
    from alertissimo.orchestration.ir.steps import MatchStep, RecencyStep

    if run is None:
        run = _plan_compilation(compilation, graph, executor, previous, topic_lookup=topic_lookup)
    registry = registry if registry is not None else EndpointRegistry()
    executor = executor if executor is not None else RegistryEndpointExecutor(registry=registry)
    # Selection claims must come from the same graph used for planning.
    options = {"validate_semantic_model": validate_semantic_model}
    if any(isinstance(step, RecencyStep) or getattr(step, "required_components", ())
           or (isinstance(step, MatchStep) and step.binds_measurement_extremum)
           or contains_collection_predicate(step.condition)
           for step in getattr(compilation.workflow, "steps", ())):
        options["graph"] = graph
    if reference_time is not None:
        options["reference_time"] = reference_time
    if topic_lookup:
        options["_topic_lookup_attempts"] = 3
    if previous is None:
        staged = execute_staged_workflow_run(run, registry, executor, **options)
    else:
        staged = execute_incremental_workflow_run(run, previous, registry, executor, **options)
    result = finalize_local_semantics(
        staged.normalized, preserved_step_count=len(previous.run.steps) if previous is not None else 0,
    )
    # Continuation consumes the frozen semantic prefix and its physical replay.
    return DSLExecutionResult(source, surface, compilation, replace(staged, normalized=result), result)


@dataclass(frozen=True)
class MonitorBatch:
    """One completed polling window and its newly reportable results."""

    start: datetime
    end: datetime
    results: tuple[DSLExecutionResult, ...]
    actions: tuple[ExportStep | NotifyStep, ...]
    warnings: tuple[str, ...]
    topic_receipt: ExecutionResult | None = None

    @property
    def portfolios(self) -> tuple[Portfolio, ...]:
        return tuple(portfolio for result in self.results
                     for portfolio in apply_result_view(result.portfolios, result.view))


@contextmanager
def _file_lock(path: Path, label: str = "monitor state"):
    """Serialize updates at a local path; the OS releases the lock on exit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + ".lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                if not lock.tell():
                    lock.write(b"\0")
                    lock.flush()
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError(f"cannot acquire {label} lock for {path}: {error}") from error
        yield


def _read_monitor_state(path, fingerprint):
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, set(), {}, {}
    try:
        state = json.loads(raw)
        if not isinstance(state, dict) or type(state.get("version")) is not int or state["version"] != 1:
            raise ValueError("unknown state version")
        if state.get("program") != fingerprint:
            raise ValueError("state belongs to a different monitor program or watch list")
        last = utc_instant(datetime.fromisoformat(state["last_run_utc"]))
        rows = state["reported"]
        if not isinstance(rows, list) or any(
            not isinstance(row, list) or len(row) != 2 or any(not isinstance(value, str) or not value for value in row)
            for row in rows
        ):
            raise ValueError("invalid reported object identities")
        epochs = state.get("watch_epochs", [])
        if not isinstance(epochs, list) or any(
            not isinstance(row, list) or len(row) != 4
            or any(not isinstance(key, str) or not key for key in row[:3])
            or type(row[3]) not in (int, float) or not math.isfinite(row[3]) or row[3] <= 0
            for row in epochs
        ):
            raise ValueError("invalid watched detection times")
        reported = {tuple(row) for row in rows}
        watched = {tuple(row[:3]): row[3] for row in epochs}
        watch_reports = state.get("watch_reported_epochs")
        if watch_reports is None:
            # Older checkpoints used the discovery set for watches as well.
            watch_reported = {}
            for identity, epoch in watched.items():
                if identity[:2] in reported:
                    watch_reported[identity[:2]] = max(epoch, watch_reported.get(identity[:2], 0))
        else:
            if not isinstance(watch_reports, list) or any(
                not isinstance(row, list) or len(row) != 3
                or any(not isinstance(key, str) or not key for key in row[:2])
                or type(row[2]) not in (int, float) or not math.isfinite(row[2]) or row[2] <= 0
                for row in watch_reports
            ):
                raise ValueError("invalid reported watch detections")
            watch_reported = {tuple(row[:2]): row[2] for row in watch_reports}
        return last, reported, watched, watch_reported
    except (ValueError, TypeError, KeyError) as error:
        raise ValueError(f"invalid monitor state at {path}: {error}") from error


def _write_monitor_state(path, fingerprint, end, reported, watched, watch_reported):
    state = {"version": 1, "program": fingerprint, "last_run_utc": end.isoformat(), "reported": sorted(reported),
             "watch_epochs": [(*key, epoch) for key, epoch in sorted(watched.items())],
             "watch_reported_epochs": [(*key, epoch) for key, epoch in sorted(watch_reported.items())]}
    _write_local_file(path, (json.dumps(state) + "\n").encode())


def _write_local_file(path, data, *, append=False):
    """Stage each file on the same filesystem and atomically replace its destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(mode="wb", dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            if append and path.exists():
                with path.open("rb") as previous:
                    copyfileobj(previous, stream)
                    if previous.tell():
                        previous.seek(-1, os.SEEK_END)
                        if previous.read(1) != b"\n":
                            stream.write(b"\n")
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _export_destinations(actions, *, reserved=(), monitor=False):
    destinations = {}
    occupied = set(reserved)
    for action in actions:
        path = export_path(action)
        paths = {path}
        if monitor and action.format == "jsonl":
            paths.add(path.with_name(path.name + ".lock"))
        if conflict := occupied.intersection(paths):
            raise ValueError(f"export destination conflicts with another output or checkpoint: {min(conflict)}")
        if path.is_dir():
            raise ValueError(f"export destination is a directory: {path}")
        occupied.update(paths)
        destinations[path] = action.format
    return destinations


def _write_exports(destinations, results, portfolios, *, batch=None):
    # Render all outputs before touching paths. A bad position or unsupported
    # value must not leave an earlier format partly written.
    rendered = [(path, format, render_export(format, results, portfolios, batch=batch).encode("utf-8"))
                for path, format in destinations.items()]
    for path, format, data in rendered:
        if batch is not None and format == "jsonl":
            with _file_lock(path, "JSON Lines export"):
                _write_local_file(path, data, append=True)
        else:
            _write_local_file(path, data)


def _email_address(value, setting):
    if value:
        try:
            address = Address(addr_spec=value)
        except (ValueError, IndexError, HeaderParseError):
            pass
        else:
            if address.username and address.domain:
                return address
    raise ValueError(f"{setting} requires a single email address")


def _email_delivery(actions, *, dry_run, directory):
    """Configure one digest delivery before any provider calls."""
    if not actions:
        return None
    sender = _email_address(os.environ.get("ALERTISSIMO_SMTP_SENDER"), "ALERTISSIMO_SMTP_SENDER")
    me = os.environ.get("ALERTISSIMO_EMAIL_TO")
    addresses = (_email_address(action.recipient or me,
                                "notify recipient" if action.recipient else "ALERTISSIMO_EMAIL_TO")
                 for action in actions)
    recipients = tuple({address.addr_spec: address for address in addresses}.values())
    if dry_run:
        directory = Path(directory).expanduser().resolve()
    else:
        host = os.environ.get("ALERTISSIMO_SMTP_HOST")
        if not host:
            raise ValueError("ALERTISSIMO_SMTP_HOST is required for email delivery")
        try:
            port = int(os.environ.get("ALERTISSIMO_SMTP_PORT", "587"))
        except ValueError:
            port = 0
        if not 1 <= port <= 65535:
            raise ValueError("ALERTISSIMO_SMTP_PORT must be in [1, 65535]")
        user = os.environ.get("ALERTISSIMO_SMTP_USER")
        password = os.environ.get("ALERTISSIMO_SMTP_PASSWORD")
        if bool(user) != bool(password):
            raise ValueError("provide both ALERTISSIMO_SMTP_USER and ALERTISSIMO_SMTP_PASSWORD for authentication")

    def send(results, portfolios, *, name, end, start=None, topic_receipt=None, warnings=()):
        program = " ".join((name or "DSL program").split())
        message = EmailMessage(policy=SMTP)
        message["Subject"] = f"Alertissimo: {program}"
        message["From"] = sender
        message["To"] = recipients
        message["Date"] = format_datetime(end)
        message["Message-ID"] = make_msgid()
        message.set_content(format_email_digest(results, portfolios, name=program, end=end, start=start,
                                                topic_receipt=topic_receipt, warnings=warnings))
        if dry_run:
            filename = f"alertissimo-{end:%Y%m%dT%H%M%S}-{uuid4().hex}.eml"
            _write_local_file(directory / filename, message.as_bytes())
            return
        context = ssl.create_default_context()
        if port == 465:
            connection = smtplib.SMTP_SSL(host, port, timeout=30, context=context)
        else:
            connection = smtplib.SMTP(host, port, timeout=30)
        with connection as server:
            if port != 465:
                server.starttls(context=context)
            if user:
                server.login(user, password)
            server.send_message(message)

    return send


def _watch_surfaces(fragment, result):
    """Freeze the final materialized objects with their available survey/broker identities."""
    groups = defaultdict(set)
    for portfolio in result.portfolios:
        identity = summary_object_identity(portfolio)
        if identity is None:
            raise ValueError("monitor batch requires one survey/object identity for each watched portfolio")
        origin, oid = identity
        brokers = tuple(sorted({record.semantic_type.partition(":")[2] for record in portfolio.records
                                if record.semantic_type.startswith(f"summary@{origin}:")
                                and str(record.get("identity.object_id")) == oid}))
        if not brokers or not all(brokers):
            raise ValueError("monitor batch requires an identified broker for each watched object")
        groups[(origin, brokers)].add(oid)
    if not groups:
        raise ValueError("monitor batch requires a non-empty materialized watch list")
    return tuple(SurfaceScript(
        candidates=LookupCandidateSet(
            origins=(origin,), broker=brokers[0] if len(brokers) == 1 else None,
            brokers=brokers if len(brokers) > 1 else (), ids=tuple(sorted(ids)), target_kind="object",
        ), clauses=fragment.clauses,
    ) for (origin, brokers), ids in sorted(groups.items()))


_DECLARED_AVAILABILITY_DELAY = {
    "Database updated daily after the observing night": 86400,
    "Database updated in real time": 0,
}


def _measured_monitor_delays(availability_path):
    path = (Path(availability_path) if availability_path is not None
            else Path(__file__).resolve().parents[1] / "docs" / "limits-audit.json")
    if availability_path is None and not path.is_file():
        return {}
    state = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(state, dict):
        raise ValueError(f"expected a data-availability report at {path}")
    runs = state.get("data_availability", state)
    delays = {}
    for origin, run in runs.items():
        if origin not in {"ztf", "lsst"}:
            continue
        interval = run["interval_seconds"]
        for route, series in run["routes"].items():
            broker, survey, _ = route.split("/", 2)
            if survey != origin:
                continue
            lags = first_appearance_lags(series["samples"])
            if lags:
                key = (broker, origin)
                delays[key] = max(delays.get(key, 0), math.ceil(max(lags) + interval))
    return delays


def _monitor_delay(workflow, graph, measured, policy):
    initial = workflow.steps[0]
    if not is_search(initial) or initial.native_query is not None:
        return timedelta(0)
    declared = {}
    pairs = set()
    for source in initial.sources:
        for endpoint in graph.query_endpoints(broker=source.broker, origin=source.origin):
            key = (endpoint.broker, endpoint.origin)
            pairs.add(key)
            if endpoint.data_availability in _DECLARED_AVAILABILITY_DELAY:
                delay = _DECLARED_AVAILABILITY_DELAY[endpoint.data_availability]
                declared[key] = max(declared.get(key, 0), delay)
    evidence = {key: max(declared.get(key, 0), measured.get(key, 0)) for key in declared.keys() | measured.keys()}
    seconds = max((evidence.get(key, policy.monitor_default_delay_seconds) for key in pairs),
                  default=policy.monitor_default_delay_seconds)
    return timedelta(seconds=seconds)


def _monitor_window(workflow, start, end, delay):
    search = workflow.steps[0]
    if not is_search(search) or search.native_query is not None:
        return workflow
    start -= delay
    context = endpoint_time_context(search)
    mode = context["mode"] if context is not None else "detection"
    if context is not None:
        authored = resolve_time_context(context, end)
        authored_start = authored["start"] - delay if context.get("window") is not None else authored["start"]
        start, end = max(start, authored_start), min(end, authored["end"])
        if start > end:
            return None
    interval = TemporalRelation(
        subject=Subject(grain="measurement", element=None if mode == "detection" else mode),
        start=Bound(anchor=Instant(kind="at", at=start)), end=Bound(anchor=Instant(kind="at", at=end)),
    )
    rest = tuple(node for node in conjuncts(search.where) if temporal_relation(node) is None)
    bounded = search.model_copy(update={"where": and_predicates((*rest, measurement_interval(interval)))})
    return workflow.model_copy(update={"steps": [bounded, *workflow.steps[1:]]})


def _watch_times(portfolio, identity):
    origin, oid = identity
    scale = "tai" if origin == "lsst" else "utc"
    for record in portfolio.records:
        if str(record.get("identity.object_id")) != oid:
            continue
        if record.semantic_type.startswith(f"summary@{origin}:"):
            epoch = record.get("time.last_mjd")
        elif record.semantic_type.startswith(f"measurement@{origin}:") and record.get("identity.source_id") is not None:
            if not any(path.startswith("photometry.") and path.endswith((".mag", ".flux"))
                       and "limit" not in path.split(".") and type(value) in (int, float) and math.isfinite(value)
                       for path, value in record.fields.items()):
                continue
            epoch = record.get("time.mjd")
        else:
            continue
        if type(epoch) in (int, float) and math.isfinite(epoch) and epoch > 0:
            yield record.semantic_type.partition(":")[2], mjd_to_utc(epoch, scale)


def _updated_watches(result, watch_ids, start, end, watched):
    """Compare per-broker detection times with the last captured watch material."""
    lower, upper = time_bound(time_context={"start": start, "end": end}, bound="range", encoding="mjd")
    current = {}
    views = result.result.steps if len(result.result.steps) == 1 else (result.result.steps[0], result.result.steps[-1])
    for view in views:
        for portfolio in view.portfolios:
            identity = summary_object_identity(portfolio)
            if identity not in watch_ids:
                continue
            for broker, epoch in _watch_times(portfolio, identity):
                if epoch <= upper:
                    key = (*identity, broker)
                    current[key] = max(epoch, current.get(key, 0))
    advanced = {}
    for key, epoch in current.items():
        if epoch > watched.get(key, lower):
            advanced[key[:2]] = max(advanced.get(key[:2], 0), epoch)
        watched[key] = max(epoch, watched.get(key, 0))
    return advanced, {key[:2] for key in current}


def _select_monitor_results(result, start, end, reported, watched, watch_reported, policy, *, topic=False):
    retained = []
    warnings = []
    unknown = 0
    root = result.workflow.steps[0]
    watch_ids = {(source.origin, str(oid)) for source in root.sources for oid in root.target.ids} if not topic and is_lookup(root) else set()
    advanced, observed = _updated_watches(result, watch_ids, start, end, watched) if watch_ids else ({}, set())
    for portfolio in result.portfolios:
        identity = summary_object_identity(portfolio)
        if identity is None:
            unknown += 1
            continue
        if watch_ids:
            if identity not in watch_ids:
                continue
            if identity not in observed:
                unknown += 1
            epoch = advanced.get(identity)
            if epoch is None or epoch <= watch_reported.get(identity, 0):
                continue
            watch_reported[identity] = epoch
        elif identity in reported:
            continue
        else:
            reported.add(identity)
        retained.append(portfolio)
    if unknown:
        warnings.append(f"Skipped {unknown} candidates without sufficient object identity or detection time.")
    for receipt in result.staged.execution.steps[0].executions:
        provenance = receipt.execution_provenance
        if "native_text" not in provenance.params:
            continue
        cap = (min(ANTARES_SEARCH_RESULT_CEILING, policy.client_iterator_result_ceiling)
               if provenance.broker == "antares" else provenance.params["limit"])
        rows = len(receipt.payload)
        if rows * 10 >= cap * 9:
            route = f"{provenance.broker}/{provenance.origin}/{provenance.endpoint}"
            warnings.append(f"{route} returned {rows} of {cap} rows; narrow your search before it reaches the ceiling.")
    steps = result.result.steps
    filtered = replace(result.result, steps=(*steps[:-1], replace(steps[-1], materialized_portfolios=tuple(retained))))
    return replace(result, staged=replace(result.staged, normalized=filtered), result=filtered), warnings


def _monitor_now():
    return datetime.now(timezone.utc)


def monitor_dsl(
    source: str,
    *,
    state_path: str | Path,
    name: str | None = None,
    continue_from: DSLExecutionResult | None = None,
    graph: CapabilityGraph | None = None,
    registry: EndpointRegistry | None = None,
    executor: EndpointExecutor | None = None,
    deliver: Callable[[MonitorBatch], None] | None = None,
    availability_path: str | Path | None = None,
    dry_run: bool = False,
    email_directory: str | Path = ".",
) -> Iterator[MonitorBatch]:
    """Yield committed polling windows or live topic events using a local checkpoint.

    A fragment uses the final objects of an explicit prior execution as a fixed
    watch list. Each poll acquires fresh material. A delivery handler runs before
    checkpointing and receives only new results plus the declared action steps.
    Pass an availability probe or audit JSON to supply measured ingestion lags.
    For built-in email notifications, dry_run writes .eml files to email_directory.
    Close the iterator to release the checkpoint lock.
    """
    graph = graph if graph is not None else build_capability_graph()
    registry = registry if registry is not None else EndpointRegistry()
    executor = executor if executor is not None else RegistryEndpointExecutor(registry=registry)
    policy = getattr(executor, "policy", None) or load_execution_policy()
    surface, _ = _parse_dsl_turn(source, continue_from=continue_from)
    surfaces = _watch_surfaces(surface, continue_from) if isinstance(surface, SurfaceFragment) else (surface,)
    if name is None and continue_from is not None:
        name = continue_from.workflow.name
    programs = tuple(compile_surface(script, graph=graph) for script in surfaces)
    monitors = tuple(step for step in programs[0].workflow.steps if isinstance(step, MonitorStep))
    if len(monitors) != 1:
        raise ValueError("monitor_dsl requires a monitor batch or monitor live clause")
    monitor = monitors[0]
    live = monitor.mode == "live"
    roots = tuple(program.workflow.steps[0] for program in programs)
    initial = roots[0]
    topic = (is_search(initial) and initial.native_query is not None
             and initial.native_query.form == "topic")
    if live and not topic:
        raise ValueError("monitor live requires where topic")
    if not live:
        validate_batch_monitor(monitor, policy, sum(len(root.target.ids) for root in roots if is_lookup(root)))
    actions = tuple(step for step in programs[0].workflow.steps if isinstance(step, (ExportStep, NotifyStep)))
    notifications = tuple(action for action in actions if isinstance(action, NotifyStep))
    send_digest = (_email_delivery(notifications, dry_run=dry_run, directory=email_directory)
                   if deliver is None else None)

    fingerprint = sha256(json.dumps(
        [program.model_dump(mode="json") for program in programs], sort_keys=True,
    ).encode()).hexdigest()
    programs = tuple(program.model_copy(update={
        "workflow": program.workflow.model_copy(update={"steps": [
            step for step in program.workflow.steps if not isinstance(step, (MonitorStep, ExportStep, NotifyStep))
        ]}),
    }) for program in programs)
    measured = _measured_monitor_delays(availability_path) if (
        availability_path is not None or any(is_search(root) and root.native_query is None
                                             for root in roots)) else {}
    delays = tuple(_monitor_delay(program.workflow, graph, measured, policy) for program in programs)
    path = Path(state_path).expanduser().resolve()
    exports = (_export_destinations((action for action in actions if isinstance(action, ExportStep)),
                                    reserved=(path, path.with_name(path.name + ".lock")), monitor=True)
               if deliver is None else {})
    topic_limit = policy.client_iterator_result_ceiling
    if live:
        owner = initial.sources[0]
        lookup = registry.resolve(owner.broker, owner.origin, "query")
        topic_limit = min(topic_limit, lookup.params["conditions"]["binding"]["max_items"])

    def topic_consumer():
        owner = initial.sources[0]
        spec = registry.resolve(owner.broker, owner.origin, "topic")
        group = "alertissimo-" + sha256(f"{path}\0{fingerprint}".encode()).hexdigest()
        return LasairTopicConsumer(spec, initial.native_query.text, group, live=live)

    with _file_lock(path), ExitStack() as stack:
        last, reported, watched, watch_reported = _read_monitor_state(path, fingerprint)
        live_stream = stack.enter_context(topic_consumer()) if live else None
        while True:
            end = _monitor_now()
            if last is not None and end < last:
                raise ValueError("monitor clock is earlier than the last committed batch")
            if last is not None and not live:
                remaining = (last + monitor.interval - end).total_seconds()
                if remaining > 0:
                    sleep(remaining)
                    continue
            start = last or end
            if last is None and not live:
                start -= monitor.interval
            with (topic_consumer() if topic and not live else nullcontext(live_stream)) as stream:
                receipt = stream.read(limit=topic_limit, start_time=start) if topic else None
                if live:
                    if not receipt.payload:
                        continue
                    end = _monitor_now()
                results = []
                topic_warnings = list(receipt.execution_provenance.params["warnings"]) if topic else []
                warnings = []
                next_reported, next_watched = reported.copy(), watched.copy()
                next_watch_reported = watch_reported.copy()
                for program, delay in zip(programs, delays, strict=True):
                    workflow = (_topic_lookup_workflow(program.workflow, receipt, reported) if receipt is not None
                                else _monitor_window(program.workflow, start, end, delay))
                    if workflow is None:
                        continue
                    compilation = program.model_copy(update={"workflow": workflow})
                    result = _execute_compilation(source, surface, compilation, graph, registry, executor,
                                                  reference_time=end, topic_lookup=topic)
                    if topic:
                        topic_warnings.extend(warning for warning in result.run.steps[0].warnings
                                              if warning.startswith("topic_lookup_unavailable:"))
                    result, notices = _select_monitor_results(
                        result, start, end, next_reported, next_watched, next_watch_reported, policy, topic=topic,
                    )
                    results.append(result)
                    warnings.extend(notices)
                if topic and topic_warnings:
                    provenance = receipt.execution_provenance
                    receipt = replace(receipt, execution_provenance=replace(
                        provenance, params={**provenance.params, "warnings": tuple(topic_warnings)},
                    ))
                batch = MonitorBatch(start, end, tuple(results), actions, tuple(warnings + topic_warnings),
                                     topic_receipt=receipt)
                portfolios = batch.portfolios
                skipped = any(warning.startswith("topic_lookup_unavailable:") for warning in topic_warnings)
                if deliver is not None:
                    if portfolios or skipped:
                        deliver(batch)
                else:
                    if exports and portfolios:
                        _write_exports(exports, batch.results, portfolios, batch=batch)
                    if send_digest and (portfolios or skipped):
                        send_digest(batch.results, portfolios, name=name, start=start, end=end, topic_receipt=receipt,
                                    warnings=tuple(topic_warnings))
                _write_monitor_state(path, fingerprint, end, next_reported, next_watched, next_watch_reported)
                if stream is not None:
                    stream.acknowledge()
            last, reported, watched, watch_reported = end, next_reported, next_watched, next_watch_reported
            yield batch


def _topic_lookup_workflow(workflow, receipt, reported):
    initial = workflow.steps[0]
    origin = initial.sources[0].origin
    ids = [oid for oid in lasair_topic_object_ids(receipt) if (origin, oid) not in reported]
    if not ids:
        return None
    root = RetrievePopulationStep(
        sources=initial.sources, name=initial.name, target=TargetSelector(kind="object", ids=ids),
        where=initial.condition,
    )
    return WorkflowIR(steps=[root, *workflow.steps[1:]], name=workflow.name, description=workflow.description)


def cite_run(run: DSLExecutionResult | WorkflowExecutionResult | MonitorBatch, *,
            format: Literal["text", "bibtex", "json"] = "text") -> str:
    """Render credits for answered calls and recorded local work, without network access."""
    from alertissimo.data_layer.runtime.serialization import delivery_skymap_computations, format_run_citations

    if isinstance(run, MonitorBatch):
        return format_run_citations(delivery_receipts(run.results, run.topic_receipt), format=format,
                                    skymap_computations=delivery_skymap_computations(run.results))
    execution = run.staged.execution if isinstance(run, DSLExecutionResult) else run
    return format_run_citations((receipt.execution_provenance for step in execution.steps
                                 for receipt in step.executions), format=format,
                                skymap_computations=(item for step in execution.run.steps
                                                     for item in step.skymap_computations))


__all__ = [
    "DSLExecutionResult",
    "DSLValidationResult",
    "IncrementalExecutionError",
    "MonitorBatch",
    "cite_run",
    "execute_dsl",
    "monitor_dsl",
    "validate_dsl",
]


def _main(argv=None):
    """Run a DSL file and optionally save email notifications for review."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=_main.__doc__)
    parser.add_argument("program", type=Path, help="DSL program file")
    parser.add_argument("--state", type=Path, help="Checkpoint for a batch or live monitor")
    parser.add_argument("--dry-run", action="store_true", help="Write .eml files instead of sending email")
    parser.add_argument("--email-directory", type=Path, default=Path("."))
    args = parser.parse_args(argv)
    source = args.program.read_text(encoding="utf-8")
    options = {"name": args.program.stem, "dry_run": args.dry_run, "email_directory": args.email_directory}
    if args.state is None:
        print(execute_dsl(source, continue_from=None, **options).to_json())
    else:
        with closing(monitor_dsl(source, state_path=args.state, **options)) as batches:
            for batch in batches:
                print(f"{batch.end.isoformat()}  {len(batch.portfolios)} objects", flush=True)
                for warning in batch.warnings:
                    print(warning, file=sys.stderr, flush=True)


if __name__ == "__main__":
    _main()
