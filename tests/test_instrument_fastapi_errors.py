"""#8: instrument_fastapi raises when an installed instrumentor fails, instead
of only logging, so a caller knows /metrics or the OTel spans are missing. A
missing package is still a quiet skip."""
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nodus_observability_framework import init_observability, instrument_fastapi

OTEL_MOD = "opentelemetry.instrumentation.fastapi"
PROM_MOD = "prometheus_fastapi_instrumentator"


def _stub(monkeypatch, name, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    monkeypatch.setitem(sys.modules, name, module)


class _Boom:
    """An instrumentor whose use raises, as on a started app."""

    def __init__(self, *args, **kwargs):
        pass

    @staticmethod
    def instrument_app(*args, **kwargs):
        raise RuntimeError("Cannot add middleware after an application has started")

    def instrument(self, app):
        raise RuntimeError("Cannot add middleware after an application has started")


class _OkOtel:
    applied = []

    @staticmethod
    def instrument_app(app, **kwargs):
        _OkOtel.applied.append(app)


def test_a_failing_instrumentor_raises_with_a_hint(monkeypatch):
    _stub(monkeypatch, OTEL_MOD, FastAPIInstrumentor=_OkOtel)
    _stub(monkeypatch, PROM_MOD, Instrumentator=_Boom)
    app = FastAPI()
    _OkOtel.applied.clear()
    # Through 0.1.0: a WARNING log and a normal return.
    with pytest.raises(RuntimeError) as err:
        instrument_fastapi(app, registry=object())
    msg = str(err.value)
    assert "Prometheus instrumentation failed" in msg and "OTel" not in msg
    assert "before the app starts" in msg
    assert isinstance(err.value.__cause__, RuntimeError)
    assert _OkOtel.applied == [app]          # the part that worked stays applied


def test_both_failing_are_both_named(monkeypatch):
    _stub(monkeypatch, OTEL_MOD, FastAPIInstrumentor=_Boom)
    _stub(monkeypatch, PROM_MOD, Instrumentator=_Boom)
    with pytest.raises(RuntimeError) as err:
        instrument_fastapi(FastAPI(), registry=object())
    assert "OTel instrumentation failed" in str(err.value)
    assert "Prometheus instrumentation failed" in str(err.value)


def test_missing_packages_are_still_a_quiet_skip(monkeypatch):
    monkeypatch.setitem(sys.modules, OTEL_MOD, None)     # import raises ImportError
    monkeypatch.setitem(sys.modules, PROM_MOD, None)
    assert instrument_fastapi(FastAPI(), registry=object()) is None


def test_on_a_started_app_with_the_real_instrumentator():
    pytest.importorskip(PROM_MOD)
    from nodus_observability import create_registry

    app = FastAPI()
    client = TestClient(app)
    client.get("/")                          # the app has started
    with pytest.raises(RuntimeError, match="Prometheus instrumentation failed"):
        instrument_fastapi(app, registry=create_registry(), instrument_otel=False)
    assert client.get("/metrics").status_code == 404


def test_init_observability_records_it_in_ctx_skipped():
    pytest.importorskip(PROM_MOD)
    app = FastAPI()
    TestClient(app).get("/")                 # the app has started
    ctx = init_observability(app, include_health_router=False)
    # Through #3 this failure was logged inside instrument_fastapi and
    # invisible to init_observability.
    assert "before the app starts" in ctx.skipped["instrument_fastapi"]
