"""Single-call observability bootstrap.

Usage::

    from fastapi import FastAPI
    from nodus_observability_framework import init_observability

    app = FastAPI()
    ctx = init_observability(
        app,
        service_name="my-ai-service",
        env="production",
        flush_fn=my_db_flush,
        get_trace_id_fn=get_trace_id,
        health_check_fns={"db": db_ping, "redis": redis_ping},
    )
    # ctx.registry   → Prometheus CollectorRegistry
    # ctx.metrics    → AIMetrics with pre-built metric set
    # ctx.writer     → RequestMetricWriter (already started)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .metrics import AIMetrics
from .stream import BlockStreamRegistry, get_stream_registry
from .writer import FlushFn, PendingMetric, RequestMetricWriter  # noqa: F401 (re-export)

logger = logging.getLogger(__name__)


@dataclass
class ObservabilityContext:
    """Returned by ``init_observability()``.  Holds all initialized components.

    Attributes
    ----------
    registry:        Prometheus ``CollectorRegistry``.  None if prometheus-client
                     is not installed.
    metrics:         Pre-built ``AIMetrics`` set.  None if prometheus-client is absent.
    writer:          Started ``RequestMetricWriter``.  None if no *flush_fn* was provided.
    service_name:    The service name used for OTel + logging.
    stream_registry: :class:`BlockStreamRegistry` for real-time execution block streaming.
                     Always present (defaults to the module-level singleton).
    skipped:         Steps that **failed**, ``{step: "ExceptionType: message"}``.
                     Each was also logged at WARNING. Empty when everything that
                     could run did.
    unavailable:     Steps skipped because an optional package is not installed,
                     ``{step: reason}``. Expected, and logged at DEBUG only.
    """

    registry: Any  # CollectorRegistry | None
    metrics: Optional[AIMetrics]
    writer: Optional[RequestMetricWriter]
    service_name: str
    stream_registry: BlockStreamRegistry = None  # type: ignore[assignment]
    skipped: dict[str, str] = field(default_factory=dict)
    unavailable: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.stream_registry is None:
            self.stream_registry = get_stream_registry()


# The required dependency. An ImportError naming it means this package's wiring
# is broken (a renamed function, say), not that an optional extra is missing.
_REQUIRED_MODULES = ("nodus_observability", "nodus_observability_framework")


class _Steps:
    """Runs each step of init_observability under one policy (#3).

    - An ImportError for an optional package: the step is skipped quietly,
      recorded in ``unavailable``, logged at DEBUG.
    - Anything else, including an ImportError from the required
      nodus_observability: recorded in ``skipped`` and logged at WARNING, or,
      with ``strict=True``, raised.

    Through 0.1.0 every exception was caught and logged at DEBUG only, so a real
    wiring failure was invisible and the returned context looked complete.
    """

    def __init__(self, strict: bool) -> None:
        self.strict = strict
        self.skipped: dict[str, str] = {}
        self.unavailable: dict[str, str] = {}

    def run(self, name: str, fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except ImportError as exc:
            missing = getattr(exc, "name", None) or ""
            if not missing.startswith(_REQUIRED_MODULES):
                self.unavailable[name] = str(exc)
                logger.debug("[init_observability] %s skipped: %s", name, exc)
                return None
            self._fail(name, exc)
        except Exception as exc:
            self._fail(name, exc)
        return None

    def _fail(self, name: str, exc: BaseException) -> None:
        if self.strict:
            raise exc
        self.skipped[name] = f"{type(exc).__name__}: {exc}"
        logger.warning("[init_observability] %s failed: %s: %s", name, type(exc).__name__, exc)


def init_observability(
    app: Any = None,
    *,
    service_name: str = "app",
    env: str = "development",
    log_level: str = "INFO",
    flush_fn: Optional[FlushFn] = None,
    get_user_id_fn: Optional[Callable[[Any], Any]] = None,
    get_trace_id_fn: Optional[Callable[[], Optional[str]]] = None,
    excluded_paths: Optional[set[str]] = None,
    health_check_fns: Optional[dict[str, Callable[[], bool]]] = None,
    include_health_router: bool = True,
    metrics_prefix: str = "nodus",
    writer_queue_size: int = 10_000,
    writer_batch_size: int = 200,
    writer_flush_interval_seconds: float = 5.0,
    stream_registry: Optional[BlockStreamRegistry] = None,
    strict: bool = False,
) -> ObservabilityContext:
    """Bootstrap the full observability stack in a single call.

    Execution order
    ---------------
    1. ``init_otel(service_name)``             — OTel TracerProvider (noop without endpoint)
    2. ``configure_logging(env, ...)``          — structured JSON logging
    3. ``create_registry()``                    — Prometheus CollectorRegistry
    4. ``AIMetrics.create(registry, ...)``      — pre-built AI metric set
    5. If *app* provided:
       a. ``instrument_fastapi(app, ...)``      — OTel + Prometheus wiring
       b. ``app.add_middleware(...)``           — request metrics middleware
       c. ``app.include_router(...)``           — health router (if enabled)
    6. If *flush_fn* provided:
       ``RequestMetricWriter(flush_fn).start()``

    Noop fallbacks
    --------------
    - OTel: no-op if ``opentelemetry`` packages are absent or OTLP endpoint unset
    - Prometheus: metrics is None in returned context if ``prometheus-client`` absent
    - RequestMetricWriter: writer is None if no flush_fn provided
    - Middleware/health router: skipped if ``fastapi`` absent or app is None

    A step skipped for a missing optional package is listed in
    ``ctx.unavailable``. A step that fails for any other reason (for example,
    adding middleware to an app that has already started) is logged at
    WARNING and listed in ``ctx.skipped``; with ``strict=True`` it raises
    instead, and the steps after it don't run.

    Args:
        app:                      Optional FastAPI instance.
        service_name:             OTel service name + log context label.
        env:                      Deployment environment (``"development"``, ``"production"``).
        log_level:                Root log level string.
        flush_fn:                 Callback ``fn(batch: list[PendingMetric]) -> None``
                                  for persisting request metrics.  Pass None to disable.
        get_user_id_fn:           Extract user_id from ``Request``; passed to middleware.
        get_trace_id_fn:          Zero-arg callable returning current trace ID.
        excluded_paths:           URL paths excluded from middleware + OTel spans.
        health_check_fns:         Component health checks for ``/health`` endpoint.
        include_health_router:    Whether to mount ``/health`` and ``/ready`` on *app*.
        metrics_prefix:           Prefix for all ``AIMetrics`` metric names.
        writer_queue_size:        ``RequestMetricWriter`` queue capacity.
        writer_batch_size:        ``RequestMetricWriter`` flush batch size.
        writer_flush_interval_seconds: ``RequestMetricWriter`` flush cadence.
        stream_registry:          Optional :class:`BlockStreamRegistry` to use for
                                  execution block streaming.  Defaults to the
                                  module-level singleton from ``get_stream_registry()``.
        strict:                   Raise a step's failure instead of logging it
                                  and recording it in ``ctx.skipped``. A missing
                                  optional package never raises.

    Returns:
        ``ObservabilityContext`` with all initialized components.
    """
    steps = _Steps(strict)

    # ── Step 1: OTel ──────────────────────────────────────────────────────────
    def _otel() -> None:
        from nodus_observability import init_otel
        init_otel(service_name=service_name)
    steps.run("otel", _otel)

    # ── Step 2: Structured logging ────────────────────────────────────────────
    def _logging() -> None:
        from nodus_observability import configure_logging
        configure_logging(env=env, log_level=log_level, get_trace_id_fn=get_trace_id_fn)
    steps.run("logging", _logging)

    # ── Step 3: Prometheus registry ───────────────────────────────────────────
    def _registry() -> Any:
        from nodus_observability import create_registry
        return create_registry()
    registry = steps.run("registry", _registry)

    # ── Step 4: AI metrics ────────────────────────────────────────────────────
    metrics: Optional[AIMetrics] = None
    if registry is not None:
        metrics = steps.run(
            "ai_metrics", lambda: AIMetrics.create(registry, prefix=metrics_prefix)
        )

    # ── Step 5: RequestMetricWriter ───────────────────────────────────────────
    writer: Optional[RequestMetricWriter] = None
    if flush_fn is not None:
        # Drops go to <prefix>_request_metrics_dropped_total when there is a
        # metric set. Through 0.1.0 this step held a placeholder that wired
        # nothing, so drops were visible only in writer.snapshot() (#4).
        drop_counter = metrics.request_metrics_dropped_total if metrics is not None else None
        writer = RequestMetricWriter(
            flush_fn,
            queue_size=writer_queue_size,
            batch_size=writer_batch_size,
            flush_interval_seconds=writer_flush_interval_seconds,
            on_drop=drop_counter.inc if drop_counter is not None else None,
        )
        writer.start()

    # ── Step 6: FastAPI wiring ────────────────────────────────────────────────
    # Under strict=True a failure here raises; stop the writer started in
    # step 5 first, so its thread doesn't outlive the failed call.
    try:
        if app is not None:
            _excluded = excluded_paths or {"/health", "/ready", "/metrics"}

            # 6a: OTel + Prometheus instrumentation. The two halves are
            # independent: OTel spans don't need a Prometheus registry. Through
            # 0.1.0 the whole call was skipped without one, so without
            # prometheus-client no route got an OTel span (#5).
            def _instrument() -> None:
                from .fastapi import instrument_fastapi
                instrument_fastapi(
                    app,
                    registry=registry,
                    service_name=service_name,
                    excluded_paths=_excluded,
                    instrument_prometheus=registry is not None,
                )
            steps.run("instrument_fastapi", _instrument)

            # 6b: Request metrics middleware
            if writer is not None:
                def _middleware() -> None:
                    from .middleware import make_request_metrics_middleware
                    app.add_middleware(
                        make_request_metrics_middleware(
                            writer,
                            get_user_id_fn=get_user_id_fn,
                            excluded_paths=frozenset(_excluded),
                            get_trace_id_fn=get_trace_id_fn,
                        )
                    )
                steps.run("request_metrics_middleware", _middleware)

            # 6c: Health router
            if include_health_router:
                def _health() -> None:
                    from .health import make_health_router
                    app.include_router(make_health_router(check_fns=health_check_fns))
                steps.run("health_router", _health)
    except BaseException:
        if writer is not None:
            writer.stop()
        raise

    return ObservabilityContext(
        registry=registry,
        metrics=metrics,
        writer=writer,
        service_name=service_name,
        stream_registry=stream_registry if stream_registry is not None else get_stream_registry(),
        skipped=steps.skipped,
        unavailable=steps.unavailable,
    )
