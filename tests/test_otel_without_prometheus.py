"""#5: init_observability applies OTel FastAPI instrumentation whether or not
prometheus-client is installed."""
import sys
import types

from fastapi import FastAPI

import nodus_observability
from nodus_observability_framework import init_observability

OTEL_MOD = "opentelemetry.instrumentation.fastapi"
PROM_MOD = "prometheus_fastapi_instrumentator"


def _stub_instrumentors(monkeypatch):
    applied = {"otel": [], "prometheus": []}

    class FastAPIInstrumentor:
        @staticmethod
        def instrument_app(app, **kwargs):
            applied["otel"].append(app)

    class Instrumentator:
        def __init__(self, **kwargs):
            pass

        def instrument(self, app):
            applied["prometheus"].append(app)
            return self

        def expose(self, app, **kwargs):
            return self

    for name, attr, value in [(OTEL_MOD, "FastAPIInstrumentor", FastAPIInstrumentor),
                              (PROM_MOD, "Instrumentator", Instrumentator)]:
        module = types.ModuleType(name)
        setattr(module, attr, value)
        monkeypatch.setitem(sys.modules, name, module)
    return applied


def test_otel_is_applied_without_prometheus_client(monkeypatch):
    applied = _stub_instrumentors(monkeypatch)

    def no_prometheus():
        raise ImportError("prometheus-client is required for create_registry()")

    monkeypatch.setattr(nodus_observability, "create_registry", no_prometheus)
    app = FastAPI()
    ctx = init_observability(app, include_health_router=False)
    assert ctx.registry is None and "registry" in ctx.unavailable
    # Through 0.1.0: instrument_fastapi wasn't called at all, so no OTel spans.
    assert applied["otel"] == [app]
    assert applied["prometheus"] == []      # nothing to expose without a registry
    assert ctx.skipped == {}


def test_both_are_applied_with_prometheus_client(monkeypatch):
    applied = _stub_instrumentors(monkeypatch)
    app = FastAPI()
    ctx = init_observability(app, include_health_router=False)
    assert ctx.registry is not None
    assert applied["otel"] == [app] and applied["prometheus"] == [app]
