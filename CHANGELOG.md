# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versioning: [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

---

## [0.2.0] — 2026-12-06

**`instrument_fastapi` now raises where it used to log** (#8): when an installed
instrumentor fails, for example on an app that has already started, it raises
`RuntimeError` instead of returning normally. Code that called it directly on a started
app and relied on it returning needs to call it before startup, or catch the error.
`init_observability` is unaffected by default: it records the error in `ctx.skipped`.
Under the README's Compatibility rules, a change to what is raised makes the next
release a minor (0.2.0).

### Fixed

- **#4: the writer's drop count never reached a metric.** Step 5 of
  `init_observability` held a placeholder block that assigned a few variables and did
  nothing, so the `RequestMetricWriter` was built without `on_drop` and drops were
  visible only in `writer.snapshot()`. `AIMetrics.create` now registers
  `{prefix}_request_metrics_dropped_total`, and `init_observability` passes its `inc`
  as the writer's `on_drop`. The placeholder is gone. The new
  `AIMetrics.request_metrics_dropped_total` field defaults to `None`, so building
  `AIMetrics` yourself still works.

- **#5: without `prometheus-client`, `init_observability` skipped OTel FastAPI
  instrumentation too.** It called `instrument_fastapi` only when a Prometheus registry
  existed, although its OTel and Prometheus halves are independent. With
  `opentelemetry-instrumentation-fastapi` installed and `prometheus-client` absent, no
  route got a span. Now it always calls it when given an `app`, with
  `instrument_prometheus=registry is not None`. The issue's reproduction records 3
  spans, where it recorded 0.

- **#8: `instrument_fastapi` reported failure only as a log warning.** It caught every
  non-`ImportError` exception from the OTel and Prometheus steps, logged a WARNING and
  returned `None`, so a caller couldn't tell `/metrics` was missing, and a scrape target
  then got 404. Now it attempts both halves and then raises one `RuntimeError` naming
  each that failed, chaining the first cause, with a hint to call it before the app
  starts when that's the reason. A missing package is still a quiet skip. Inside
  `init_observability` the error lands in `ctx.skipped["instrument_fastapi"]` (#3),
  which couldn't see it before.

- **#3: `init_observability` hid every failed step at DEBUG.** Each step was wrapped in
  `except Exception` and logged at DEBUG, so a real wiring failure (such as adding the
  request-metrics middleware to an app that had already started, which left the writer
  running and receiving nothing) was invisible, and the returned context looked
  complete. Now one policy covers every step:
  - A missing optional package is still a quiet skip, listed in the new
    `ObservabilityContext.unavailable`.
  - Any other failure is logged at WARNING and listed in the new
    `ObservabilityContext.skipped`, `{step: "ExceptionType: message"}`. That includes
    an `ImportError` from `nodus-observability` itself, such as a renamed function.
  - The new `strict=True` raises such a failure instead. It stops a writer that
    was already started first.

  The default still never raises, so startup isn't taken down.

- **#7: request IDs repeated across requests.** Without a trace ID, the request-metrics
  middleware used `str(id(request))`, a CPython memory address that is reused once a
  request object is freed: 934 distinct IDs in 1000 sequential requests. A `flush_fn`
  that keys or deduplicates on `request_id` merged or rejected distinct requests. The
  fallback is now `uuid.uuid4().hex`, as `PendingMetric`'s docstring always said. With
  a trace ID, `request_id` is still the trace ID.

- **#6: a `BlockStream` subscriber could hang forever, and drops were silent.** The
  end-of-stream marker was queued like a block with `put_nowait`, so when a
  subscriber's queue was full at `close()` the marker was discarded, and its
  `for block in stream.subscribe()` loop blocked in `q.get()` forever. The same
  happened to a late subscriber to a closed stream whose replay filled the queue.
  Now the end is a flag the subscriber checks once its buffer is empty, signalled
  with a condition variable, so it never depends on buffer space. Blocks dropped for
  a full subscriber are counted in the new `BlockStream.dropped_blocks` and the
  first drop per subscriber logs a warning. The emitter still never waits.

### Added

- **`py.typed`.** The package already had type hints, but without this marker mypy
  and other type checkers ignored them in an installed copy.
- **PyPI metadata.** Adds Python 3.13 (CI runs 3.11–3.13), `Framework :: FastAPI`,
  `Typing :: Typed` and topic classifiers, and Changelog and Issues links. `license` is
  now the SPDX expression `"MIT"` rather than the deprecated `{ text = ... }` table.
- **README: "Compatibility".** Lists what callers rely on (`init_observability`'s
  keywords, `ObservabilityContext`, the mounted routes, metric names, the
  `nodus-observability` floor) and which changes break them.

---

## [0.1.0] — 2026-05-31

Initial release.

### Added

- **`init_observability(app?, *, service_name, env, log_level, flush_fn,
  get_user_id_fn, get_trace_id_fn, excluded_paths, health_check_fns,
  include_health_router, metrics_prefix, writer_queue_size, writer_batch_size,
  writer_flush_interval_seconds, stream_registry)`** — single call that wires
  OTel, Prometheus, structured logging, request metric writing, and a health
  router together. Returns `ObservabilityContext` holding all components.

- **`ObservabilityContext`** — holds `registry`, `metrics`, `writer`,
  `service_name`, `stream_registry`.

- **`AIMetrics`** — pre-built set of eight metrics, created with
  `AIMetrics.create(registry, prefix=...)`: execution runs (total, duration,
  active gauge), embedding generation (total, latency), event handling
  (timeouts, duration), circuit breaker state gauge.
  `register_llm_provider(name, registry)` adds retry and error counters for
  any LLM provider name.

- **`RequestMetricWriter`** — background-thread batch writer that buffers
  `PendingMetric` records and flushes via a caller-provided `FlushFn`.
  Thread-safe. `start()`, `enqueue(metric)`, `stop()`, `snapshot()`.

- **`make_request_metrics_middleware(writer, *, get_user_id_fn?,
  excluded_paths?, get_trace_id_fn?)`** — Starlette middleware class factory.
  Records HTTP method, path, status, and duration for every request; the
  trace ID comes from `get_trace_id_fn` or the `x-trace-id` header.

- **`instrument_fastapi(app, *, registry, service_name?, metrics_endpoint?,
  excluded_paths?, instrument_otel?, instrument_prometheus?)`** — wires OTel
  FastAPI instrumentation and Prometheus FastAPI instrumentator onto a
  FastAPI app.

- **`make_health_router(*, version?, check_fns?, ready_check_fn?, prefix?)`**
  — FastAPI `APIRouter` with `GET /health` and `GET /ready`. Each registered
  check function is called; returns 200 if all pass, 503 if any fail.

- **`ExecutionBlock`** — real-time event from one execution run. Fields:
  `type`, `run_id`, `content`, `timestamp`.

- **`BlockStream`** — thread-safe broadcast stream for one run. `emit(block)`,
  `subscribe()` → iterator, `close()`.

- **`BlockStreamRegistry`** — registry of active streams.
  `create(run_id)`, `get(run_id)`, `close(run_id)`, `active_run_ids()`.

- **`get_stream_registry()`** — module-level singleton `BlockStreamRegistry`.

- **`emit_block(run_id, block_type, content)`** — convenience function to
  emit to a named stream in the singleton registry; returns `False` when
  there is no such stream.

- **`CostTracker` / `CostAttribution` / `TokenUsage`** — token usage and cost
  attribution tracking per execution run.

- **57 tests** across 5 test files (health, metrics, middleware, stream, writer).

- **One required dependency:** `nodus-observability>=0.1.0`.
  Optional: `[fastapi]`, `[otel]`, `[metrics]`.

No git tags or GitHub releases exist for this package; each version links to
its PyPI release.

[0.2.0]: https://github.com/Masterplanner25/nodus-observability-framework/releases/tag/v0.2.0
[0.1.0]: https://pypi.org/project/nodus-observability-framework/0.1.0/
