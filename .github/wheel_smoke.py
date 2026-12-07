"""Smoke-test the installed wheel with [all]. Run by CI from /tmp, so the
checkout can't shadow it.

init_observability() swallows every failure, so "it returned" proves nothing.
This makes Infinity Claw's exact call (claw/gateway/server.py) and checks what
each step produced: a registry, the AI metric set, /metrics served from that
registry, and, with the default arguments, the /health router. It also checks
py.typed and LICENSE ship and nodus-observability is the only requirement.
"""
import importlib.metadata
import importlib.resources
import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient

import nodus_observability_framework as fw
from nodus_observability_framework import init_observability

assert "/tmp/wheel-venv/" in fw.__file__, fw.__file__
assert importlib.resources.files("nodus_observability_framework").joinpath("py.typed").is_file(), "py.typed missing"
assert any(f.name == "LICENSE" for f in importlib.metadata.files("nodus-observability-framework")), "LICENSE missing"
requires = [r for r in (importlib.metadata.requires("nodus-observability-framework") or []) if "extra ==" not in r]
assert [r.split(">")[0].split("=")[0].strip() for r in requires] == ["nodus-observability"], requires

# Every step logs its failure at DEBUG; surface them if anything below fails.
logging.getLogger("nodus_observability_framework").setLevel(logging.DEBUG)

# Claw's call.
app = FastAPI()
ctx = init_observability(app, service_name="claw-gateway", env="development",
                         log_level="INFO", include_health_router=False)
assert ctx.registry is not None, "create_registry step failed"
assert ctx.metrics is not None, "AIMetrics step failed"
assert ctx.service_name == "claw-gateway"
assert ctx.stream_registry is not None

with TestClient(app) as client:
    r = client.get("/metrics")
    assert r.status_code == 200, r.status_code
    assert "nodus_" in r.text, "AIMetrics not in /metrics"
    assert client.get("/health").status_code == 404   # include_health_router=False

# The defaults mount /health and /ready.
app2 = FastAPI()
init_observability(app2, service_name="smoke")
with TestClient(app2) as client:
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200

print("ok", fw.__file__)
