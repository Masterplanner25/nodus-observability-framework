"""#4: init_observability wires the writer's drop count to a Prometheus
counter, <prefix>_request_metrics_dropped_total."""
import threading

import pytest

pytest.importorskip("prometheus_client")

from nodus_observability_framework import AIMetrics, PendingMetric, init_observability  # noqa: E402


def _metric(i):
    return PendingMetric(request_id=f"r{i}", trace_id="", user_id=None, method="GET",
                         path="/x", status_code=200, duration_ms=1.0)


def _value(registry, name):
    return registry.get_sample_value(name)


def test_drops_reach_the_counter():
    gate = threading.Event()

    def slow_flush(batch):
        gate.wait(5)                      # hold the worker so the queue fills

    ctx = init_observability(flush_fn=slow_flush, writer_queue_size=2,
                             writer_batch_size=1, writer_flush_interval_seconds=0.05,
                             metrics_prefix="t4")
    try:
        results = [ctx.writer.enqueue(_metric(i)) for i in range(20)]
        dropped = results.count(False)
        assert dropped > 0
        # Through 0.1.0: no such metric; drops only in writer.snapshot().
        assert _value(ctx.registry, "t4_request_metrics_dropped_total") == dropped
        assert ctx.writer.snapshot()["dropped_total"] == dropped
    finally:
        gate.set()
        ctx.writer.stop(timeout=5)


def test_the_counter_starts_at_zero_and_uses_the_prefix():
    ctx = init_observability(metrics_prefix="t4b")
    assert _value(ctx.registry, "t4b_request_metrics_dropped_total") == 0.0
    assert ctx.metrics.request_metrics_dropped_total is not None


def test_aimetrics_built_without_the_field_still_works():
    # A caller constructing AIMetrics directly, as before 0.2.0.
    fields = {f: None for f in AIMetrics.__dataclass_fields__ if f != "request_metrics_dropped_total"}
    assert AIMetrics(**fields).request_metrics_dropped_total is None
