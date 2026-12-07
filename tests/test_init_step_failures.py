"""#3: init_observability no longer hides a failed step at DEBUG. A failure is
logged at WARNING and recorded in ctx.skipped (or raised with strict=True); a
missing optional package is still a quiet skip, recorded in ctx.unavailable."""
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import nodus_observability
from nodus_observability_framework import init_observability


@pytest.fixture
def warnings_logged():
    """WARNING records from the bootstrap logger. Not caplog: step 2,
    configure_logging, replaces the root logger's handlers, caplog's included."""
    records = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    handler = Capture(level=logging.WARNING)
    logger = logging.getLogger("nodus_observability_framework.bootstrap")
    logger.addHandler(handler)
    yield records
    logger.removeHandler(handler)


def _started_app():
    app = FastAPI()

    @app.get("/x")
    def x():
        return {}

    client = TestClient(app)
    client.get("/x")                     # the app has started
    return app, client


def test_a_failed_step_is_logged_at_warning_and_recorded(warnings_logged):
    # The issue's reproduction: middleware can't be added to a started app.
    app, client = _started_app()
    ctx = init_observability(app, service_name="svc", flush_fn=lambda batch: None,
                             include_health_router=False)
    try:
        # Through 0.1.0: DEBUG only, and the context looked complete.
        assert "request_metrics_middleware" in ctx.skipped
        assert "Cannot add middleware" in ctx.skipped["request_metrics_middleware"]
        assert any("request_metrics_middleware failed" in m for m in warnings_logged)
        assert ctx.writer is not None   # the steps that worked still did
    finally:
        ctx.writer.stop(timeout=1)


def test_strict_raises_and_stops_the_writer():
    app, _ = _started_app()
    started = []
    import nodus_observability_framework.writer as writer_mod
    real_start = writer_mod.RequestMetricWriter.start

    def track(self):
        started.append(self)
        real_start(self)

    writer_mod.RequestMetricWriter.start = track
    try:
        with pytest.raises(RuntimeError, match="Cannot add middleware"):
            init_observability(app, flush_fn=lambda batch: None,
                               include_health_router=False, strict=True)
    finally:
        writer_mod.RequestMetricWriter.start = real_start
    (writer,) = started
    assert not writer.snapshot()["worker_running"]   # not left running


def test_a_clean_run_records_nothing():
    ctx = init_observability(FastAPI(), service_name="svc", include_health_router=False)
    assert ctx.skipped == {}
    assert ctx.registry is not None


def test_a_missing_optional_package_is_unavailable_not_skipped(monkeypatch, warnings_logged):
    def no_registry():
        raise ImportError("prometheus-client is required for create_registry()")

    monkeypatch.setattr(nodus_observability, "create_registry", no_registry)
    ctx = init_observability(service_name="svc", strict=True)   # strict doesn't raise for it
    assert ctx.skipped == {}
    assert "registry" in ctx.unavailable
    assert ctx.registry is None and ctx.metrics is None
    assert warnings_logged == []


def test_a_renamed_function_in_nodus_observability_is_a_failure(monkeypatch):
    # The silent break CLAUDE.md warns about: `from nodus_observability import
    # init_otel` raises ImportError(name='nodus_observability').
    monkeypatch.delattr(nodus_observability, "init_otel")
    ctx = init_observability(service_name="svc")
    assert "otel" in ctx.skipped and "otel" not in ctx.unavailable
    with pytest.raises(ImportError):
        init_observability(service_name="svc", strict=True)
