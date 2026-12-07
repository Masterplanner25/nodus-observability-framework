# nodus-observability-framework

Single-install observability for AI systems. Wires OTel distributed tracing, Prometheus metrics, structured logging, per-request metric writing, and a health router together with noop fallbacks, all from a single `init_observability()` call.

Builds on `nodus-observability` (the low-level library), which is its one required dependency.

> **Status:** v0.2.0 — published on [PyPI](https://pypi.org/project/nodus-observability-framework/).

## Install

```bash
pip install nodus-observability-framework                    # core only
pip install "nodus-observability-framework[metrics]"         # + prometheus-client
pip install "nodus-observability-framework[fastapi]"         # + fastapi + prometheus-fastapi-instrumentator
pip install "nodus-observability-framework[otel]"            # + opentelemetry stack
pip install "nodus-observability-framework[all]"             # everything
```

## Quickstart — single call

```python
from fastapi import FastAPI
from fastapi.testclient import TestClient
from nodus_observability import get_trace_id
from nodus_observability_framework import init_observability

def my_db_flush_fn(batch):
    for m in batch:
        print("flushed", m.method, m.path, m.status_code)

app = FastAPI()

ctx = init_observability(
    app,
    service_name="my-ai-service",
    env="development",
    flush_fn=my_db_flush_fn,         # persist request metrics
    get_trace_id_fn=get_trace_id,    # from nodus_observability
    health_check_fns={
        "database": lambda: True,    # e.g. lambda: db.ping()
        "redis": lambda: True,
    },
)
# ctx.registry         → Prometheus CollectorRegistry (None without prometheus-client)
# ctx.metrics          → AIMetrics with pre-built metric set (None without prometheus-client)
# ctx.writer           → RequestMetricWriter, already started (None without flush_fn)
# ctx.service_name     → "my-ai-service"
# ctx.stream_registry  → BlockStreamRegistry for execution-block streaming
# ctx.skipped          → {step: reason} for steps that failed (empty here)
# ctx.unavailable      → {step: reason} for steps skipped for a missing optional package

client = TestClient(app)
print(client.get("/health").json())
ctx.writer.stop()
```

Output:

```
{'status': 'healthy', 'version': 'unknown', 'checks': {'database': True, 'redis': True}}
```

`/health` is excluded from request metrics, so nothing is flushed here.

All arguments after `app` are keyword-only. Besides those above:
`log_level`, `get_user_id_fn` (receives the `Request`), `excluded_paths`
(default `{"/health", "/ready", "/metrics"}`), `include_health_router`,
`metrics_prefix` (default `"nodus"`), `writer_queue_size`,
`writer_batch_size`, `writer_flush_interval_seconds`, `stream_registry` and
`strict` (default `False`; see below).

In order, it calls `init_otel`, `configure_logging` (which replaces the root
logger's handlers), `create_registry`, and `AIMetrics.create`; it starts a
`RequestMetricWriter` if `flush_fn` is given; and with an `app` it runs
`instrument_fastapi`, adds the request-metrics middleware (only when there is
a writer) and mounts the health router.

**A step that can't run doesn't stop the others, and it is never silent:**

| Why the step didn't run | What happens |
|---|---|
| An optional package is missing (for example `prometheus-client`) | Skipped quietly: listed in `ctx.unavailable`, logged at DEBUG |
| Anything else, such as calling it after the app has started (Starlette refuses new middleware then), or a function missing from `nodus-observability` | Logged at **WARNING** and listed in `ctx.skipped` with the exception; with `strict=True` it raises instead |

So `if ctx.skipped: ...` tells you whether everything that could run did.
Through 0.1.0 every failure was logged at DEBUG only and the returned context
looked complete (#3). Under `strict=True` a raise stops the remaining steps, and
a writer already started is stopped first.
Without `prometheus-client` there is no registry, so `/metrics` isn't mounted,
but the OTel FastAPI instrumentation still runs when its package is installed.
Through 0.1.0 `instrument_fastapi` was skipped entirely without a registry, so
no route got an OTel span (#5).

## AIMetrics

```python
from nodus_observability import create_registry
from nodus_observability_framework import AIMetrics, register_llm_provider

registry = create_registry()
metrics = AIMetrics.create(registry, prefix="myapp")

# Record execution outcome
metrics.execution_total.labels(route="flow.run", status="success").inc()
with metrics.execution_duration_seconds.labels(route="flow.run").time():
    result = sum(range(1000))   # your flow here

# Wire circuit breaker (nodus-circuit-breaker on_state_change hook)
def cb_hook(name, prev, new):
    value = {"closed": 0, "half_open": 1, "open": 2}.get(new, -1)
    metrics.ai_circuit_breaker_state.labels(provider=name).set(value)

# Register an LLM provider
openai = register_llm_provider("openai", registry, prefix="myapp")
openai["retries_total"].labels(call_type="chat").inc()
```

`AIMetrics` holds nine metrics, each named `{prefix}_<field>`:
`execution_total` `[route, status]`, `execution_duration_seconds` `[route]`,
`active_executions_total`, `embedding_generation_total` `[outcome]`,
`embedding_generation_latency_seconds`, `event_handler_timeouts_total`
`[event_type]`, `event_handler_duration_seconds` `[event_type, result]`,
`ai_circuit_breaker_state` `[provider]` and `request_metrics_dropped_total`.
`init_observability` passes `request_metrics_dropped_total.inc` to its
`RequestMetricWriter` as `on_drop`, so request metrics lost to a full queue are
counted in Prometheus. Through 0.1.0 that step held a placeholder that wired
nothing, and drops showed only in `writer.snapshot()` (#4). The field defaults to
`None` when you build `AIMetrics` yourself. `register_llm_provider(name,
registry, *, call_types=None, prefix="nodus")` returns
`{"retries_total": Counter, "errors_total": Counter}`, named
`{prefix}_{name}_retries_total` and `{prefix}_{name}_errors_total`, with a
`call_type` label; `call_types` is not used. Both raise `ImportError`
without `prometheus-client`, and registering the same name twice in one
registry raises `ValueError` (from `prometheus_client`).

## RequestMetricWriter

```python
from nodus_observability_framework import RequestMetricWriter, PendingMetric

rows = []

def flush_to_db(batch: list[PendingMetric]) -> None:
    # Your persistence code here — SQL, HTTP, file, etc.
    for m in batch:
        rows.append((m.method, m.path, m.status_code, m.duration_ms))

writer = RequestMetricWriter(flush_fn=flush_to_db)
writer.start()
writer.enqueue(PendingMetric("req-1", "trace-1", "user-42", "GET", "/api", 200, 12.5))
writer.stop()
print(rows)
```

Output:

```
[('GET', '/api', 200, 12.5)]
```

A daemon thread calls `flush_fn` every `flush_interval_seconds` (default 5)
with up to `batch_size` (default 200) metrics. `enqueue` never blocks: when
the queue (`queue_size`, default 10 000) is full it returns `False`, counts a
drop and calls `on_drop(1)` if one was given. An exception from `flush_fn` is
logged and that batch is discarded. `stop(timeout=10.0)` joins the thread and
flushes what is left. `snapshot()` returns `queue_depth`, `dropped_total`,
`worker_running` and `last_flush_monotonic`.

## Request metrics middleware

```python
from nodus_observability_framework import make_request_metrics_middleware

api = FastAPI()

@api.get("/api/items")
def items():
    return []

mw_writer = RequestMetricWriter(flush_fn=flush_to_db)
api.add_middleware(make_request_metrics_middleware(
    mw_writer,
    get_user_id_fn=lambda request: request.headers.get("x-user"),
))
TestClient(api).get("/api/items", headers={"x-trace-id": "t-1", "x-user": "u-7"})
mw_writer.stop()
print(rows[-1][:3])
```

Output:

```
('GET', '/api/items', 200)
```

The factory returns a Starlette middleware class. Each request outside
`excluded_paths` (default `/health`, `/ready`, `/metrics`, `/healthz`) is
enqueued as a `PendingMetric`. The trace ID comes from `get_trace_id_fn()`,
then from the `x-trace-id` header. `request_id` is that trace ID or, when there
is none, a fresh UUID (`uuid4().hex`). So requests that share a trace ID, such as
a client's retries with the same `x-trace-id`, share a `request_id`: key a table
on it only if each trace is one request. Through 0.1.0 the fallback was Python's
`id()` of the request object, a memory address that is reused, so about 6% of
1000 sequential requests repeated an earlier ID (#7). Needs the `[fastapi]` extra
(Starlette).

## Health router

```python
from nodus_observability_framework import make_health_router

health_app = FastAPI()
health_app.include_router(make_health_router(
    version="1.0.0",
    check_fns={"db": lambda: True, "redis": lambda: False},
))
health_client = TestClient(health_app)
for path in ("/health", "/ready"):
    r = health_client.get(path)
    print(path, r.status_code, r.json())
```

Output:

```
/health 503 {'status': 'unhealthy', 'version': '1.0.0', 'checks': {'db': True, 'redis': False}}
/ready 503 {'status': 'not_ready', 'version': '1.0.0'}
```

`make_health_router(*, version="unknown", check_fns=None,
ready_check_fn=None, prefix="")`. A check that raises counts as failing.
`/ready` uses `ready_check_fn` when given, otherwise the same checks as
`/health`. `init_observability` passes its `health_check_fns` as `check_fns`
and leaves `version` as `"unknown"`.

## FastAPI instrumentation

```python
from nodus_observability_framework import instrument_fastapi

metrics_app = FastAPI()
instrument_fastapi(metrics_app, registry=registry, service_name="my-service")
print(TestClient(metrics_app).get("/metrics").status_code)
```

Output:

```
200
```

Call it before the app serves its first request. On an app that has already
started, Starlette refuses new middleware, so `instrument_fastapi` **raises
`RuntimeError`**, naming each half that failed and saying to call it before the
app starts. It tries both halves first, so one that worked stays applied.
Through 0.1.0 it only logged a warning and returned, so `/metrics` could be
missing with no error to the caller (#8). `init_observability` records that
error in `ctx.skipped["instrument_fastapi"]` (or raises it with `strict=True`).

`instrument_fastapi(app, *, registry, service_name="app",
metrics_endpoint="/metrics", excluded_paths=None, instrument_otel=True,
instrument_prometheus=True)`. With `opentelemetry-instrumentation-fastapi`
installed it adds OTel spans to every route; with
`prometheus-fastapi-instrumentator` it exposes `registry` at
`metrics_endpoint`. Each half is skipped quietly, with an INFO log line, when
its package is missing; that never raises.

## Execution-block streaming

```python
from nodus_observability_framework import emit_block, get_stream_registry

streams = get_stream_registry()
stream = streams.create("run-1")
emit_block("run-1", "text", "hello")
emit_block("run-1", "end", None)
streams.close("run-1")
print([(b.type, b.content) for b in stream.subscribe()])
print(emit_block("run-1", "text", "late"))
```

Output:

```
[('text', 'hello'), ('end', None)]
False
```

`ExecutionBlock` has `type`, `run_id`, `content` and `timestamp`. A
`BlockStream` keeps the first `buffer_size` (default 1000) blocks and replays
them to every new subscriber, then delivers new blocks until `close()`.
`emit_block(run_id, block_type, content)` returns `False` when no open stream
has that `run_id`; `BlockStreamRegistry.close` removes the stream from the
registry. Block types are not checked against `BLOCK_TYPES`.

Each subscriber has its own buffer of `buffer_size` blocks, and `emit()` never
waits for a slow one. When a subscriber's buffer is full, the new block is
dropped for that subscriber only: `stream.dropped_blocks` counts it, and the
first drop per subscriber logs a warning. After `close()`, every subscriber gets
what is buffered for it and then its loop ends, however full its buffer was.
Through 0.1.0 a subscriber whose buffer was full at `close()` never saw the end
and blocked forever, and drops were silent (#6).

## Cost tracking

```python
from nodus_observability_framework import CostAttribution, CostTracker, TokenUsage

tracker = CostTracker()
tracker.record(CostAttribution(
    run_id="run-1",
    model="claude-opus-4-6",
    provider="anthropic",
    usage=TokenUsage(input_tokens=100, output_tokens=50),
    cost_usd=0.0045,
))
total = tracker.total_for_run("run-1")
print(total.usage.total_tokens, total.cost_usd, tracker.snapshot())
```

Output:

```
150 0.0045 {'total_calls': 1, 'total_tokens': 150, 'total_cost_usd': 0.0045}
```

The caller supplies `cost_usd`; the package has no pricing table.

## Compatibility

What code depends on:
- **`init_observability`'s keywords and `ObservabilityContext`'s fields.**
  Infinity Claw's gateway calls
  `init_observability(app, service_name=..., env=..., log_level=..., include_health_router=False)`.
  CI's wheel smoke test makes exactly that call.
- **The routes it mounts:** `/metrics`, and `/health` and `/ready` unless
  `include_health_router=False`.
- **Metric names**, which dashboards and alerts query. They start with
  `metrics_prefix` (default `nodus`); for example `nodus_execution_total`.
- **The `nodus-observability` floor.** This package needs `nodus-observability>=0.1.0`,
  and CI runs the suite against 0.1.0 as well as the latest release.

**What counts as breaking:**

| Change | Effect on existing code | Kind |
|---|---|---|
| An export, an `init_observability` keyword, or an `ObservabilityContext` field removed or renamed | Callers break; claw's gateway would silently lose observability, since it catches the error | Breaking |
| A metric renamed, or its labels changed | Dashboards and alerts stop matching | Breaking (behaviour) |
| A route moved, or mounted where it wasn't before | Probes and scrapers miss it, or routes collide | Breaking (behaviour) |
| What `init_observability` raises or swallows by default | Callers' error handling changes | Breaking (behaviour) |
| Raising the `nodus-observability` floor | Installs pinned below it can't upgrade | Breaking |
| A new optional keyword, field, metric or export | None | Compatible |

Before 1.0, a compatible change takes a patch release and a breaking change a
minor release (0.x → 0.x+1). A breaking change's CHANGELOG entry opens by saying
what breaks.

## Extracted from

`AINDY/core/request_metric_writer.py`, `AINDY/platform_layer/metrics.py`, `AINDY/middleware.py`, and `AINDY/routes/health_router.py` in the A.I.N.D.Y. runtime.
