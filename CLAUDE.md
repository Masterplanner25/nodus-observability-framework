# nodus-observability-framework — Claude instructions

## What this is, and where it sits

The batteries-included layer over `nodus-observability`: `init_observability(app, ...)`
wires OTel, structured logging, a Prometheus registry, `AIMetrics`, a
`RequestMetricWriter`, request-metrics middleware and a `/health` + `/ready` router in one
call, returning an `ObservabilityContext`. Also `instrument_fastapi`, execution-block
streaming (`BlockStream`, `BlockStreamRegistry`, `emit_block`) and cost tracking
(`CostTracker`, `CostAttribution`, `TokenUsage`). Published to **PyPI** as
`nodus-observability-framework` (module `nodus_observability_framework`).

- It does **not** depend on `nodus-lang` and is **not** a registered dependent (not in
  `tools/nodus_lang_dependents.json` in the language repo, `C:\dev\Coding Language`).
- **It depends on `nodus-observability>=0.1.0`** (`C:\dev\nodus-observability`), the one
  required dependency, and imports `init_otel`, `configure_logging` and `create_registry`
  from it. That repo's `CLAUDE.md` says the same from the other side.
- `nodus-sdk` lists this package in its `[observability]` extra but **imports nothing from
  it**; its bridge calls `nodus-observability` directly. `C:\dev\claw` calls
  `init_observability(app, service_name=, env=, log_level=, include_health_router=False,
  ...)` from its gateway, so those keywords are a contract there.

## Running and testing

```powershell
cd C:\dev\nodus-observability-framework
& "C:/dev/Coding Language/.venv/Scripts/python.exe" -m pytest -q
```

Needs the `[dev]` extra: `pytest-asyncio` (`asyncio_mode = "auto"`), `httpx`,
`fastapi[standard]` and `prometheus-client` (`tests/test_metrics.py` imports it at module
level). The language repo's `.venv` has them and this package editable; a
`StarletteDeprecationWarning` about `httpx` from FastAPI's test client is expected there.

Test files cover `health`, `metrics`, `middleware`, `stream` and `writer`. **There are no
tests for `bootstrap.py` (`init_observability`), `cost.py` or `fastapi.py`.**

**There is no CI in this repo.** A local run is the only check. `ruff check .` is not
clean today and there is no ruff config here, so it is not a gate.

## Gotchas

- **`init_observability()` swallows every failure.** Each step (OTel, logging, registry,
  `AIMetrics`) is wrapped in `except Exception` and logged at **debug** level, so a
  missing extra, a renamed `nodus_observability` function or a bad argument switches that
  feature off without a visible error. This is the shape that hid nodus-sdk's broken
  bridges for several releases (see `C:\dev\nodus-sdk\CLAUDE.md`, bridge rules). When
  debugging "metrics/tracing does nothing", turn on debug logging for
  `nodus_observability_framework.bootstrap` first, and when changing a step, check the
  `ObservabilityContext` fields, not just that the call returned.
- **Every metric goes into a caller-provided `CollectorRegistry`**, never the global one
  (`metrics.py` docstring); this keeps metric names from colliding across libraries and
  test runs. Keep it that way.

## Version: one place

`pyproject.toml` (`version =`). No `__version__`, no test pins it. The status lines in
`README.md` and `llms.txt` name it as prose (`llms.txt` still says "not yet published";
it is on PyPI).

## Release

1. `CHANGELOG.md` `[Unreleased]` → `[X.Y.Z] — date`; bump `pyproject.toml` and the status
   lines.
2. Run the suite. PR to `main` and merge it (`main` requires a PR).
3. If it needs a newer `nodus-observability`, publish that first and raise the floor here.
4. Clear `dist/` (it holds older builds), then from a clean tree `python -m build` →
   `python -m twine check dist/*`.
5. `python -m twine upload dist/nodus_observability_framework-X.Y.Z*` (account-scoped
   token in `~/.pypirc`). **Never write a token into any file in any repo.**
6. Tag `vX.Y.Z` and create the GitHub release **only after** the upload succeeds (none
   exist yet; 0.1.0 was PyPI-only).
7. `pip install nodus-observability-framework==X.Y.Z` in a fresh venv to confirm. PyPI's
   JSON API and simple index lag for minutes after an upload; that is not a failed upload.

## Repo mechanics

- Default branch `main`. Branch, PR, the user merges. Commit with the
  `Co-Authored-By: Claude <model you are running> <noreply@anthropic.com>` trailer.
- A commit or PR body with `fix`/`close`/`resolve` before `#N` closes issue N on merge,
  even after "not". Only use them for issues the change resolves.
- `CHANGELOG.md` entries go in `[Unreleased]` in the same PR as the change.
- `Session Handoff Summary.md` at the root is gitignored: local notes on where work
  stopped, never committed.
- Write files containing backslashes with the editor tools, not shell heredocs.
