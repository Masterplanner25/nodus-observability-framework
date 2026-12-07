"""#7: without a trace ID, each request gets its own request_id (a UUID),
not id(request), which CPython reuses once a request object is freed."""
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from nodus_observability_framework import make_request_metrics_middleware


class _Writer:
    def __init__(self):
        self.metrics = []

    def enqueue(self, metric):
        self.metrics.append(metric)


def _app(writer, **kwargs):
    app = FastAPI()

    @app.get("/x")
    def x():
        return {}

    app.add_middleware(make_request_metrics_middleware(writer, **kwargs))
    return app


def test_request_ids_are_distinct_across_many_requests():
    w = _Writer()
    client = TestClient(_app(w))
    for _ in range(1000):
        client.get("/x")
    ids = [m.request_id for m in w.metrics]
    # Through 0.1.0: about 938 distinct of 1000, the rest reused addresses.
    assert len(ids) == 1000 and len(set(ids)) == 1000


def test_a_generated_request_id_is_a_uuid():
    w = _Writer()
    TestClient(_app(w)).get("/x")
    (m,) = w.metrics
    assert uuid.UUID(hex=m.request_id).version == 4
    assert m.trace_id == ""


def test_the_trace_id_is_still_used_when_there_is_one():
    w = _Writer()
    client = TestClient(_app(w, get_trace_id_fn=lambda: "trace-abc"))
    client.get("/x")
    client.get("/x", headers={})
    assert [m.request_id for m in w.metrics] == ["trace-abc", "trace-abc"]


def test_the_x_trace_id_header_is_used_without_a_trace_fn():
    w = _Writer()
    TestClient(_app(w)).get("/x", headers={"x-trace-id": "hdr-1"})
    assert (w.metrics[0].request_id, w.metrics[0].trace_id) == ("hdr-1", "hdr-1")
