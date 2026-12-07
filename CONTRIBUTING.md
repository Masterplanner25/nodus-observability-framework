# Contributing to nodus-observability-framework

## Setup

```bash
git clone https://github.com/Masterplanner25/nodus-observability-framework.git
cd nodus-observability-framework
pip install -e ".[dev]"
pip install "nodus-observability>=0.1.0"
```

## Running tests

```bash
pytest tests/ -q
```

## Code style

- Python 3.11+
- All optional integrations (FastAPI, OTel, Prometheus) must degrade
  gracefully when their extra is absent — use `try/except ImportError`
- `create_registry()` must never use the global Prometheus registry
- `get_stream_registry()` singleton must be reset-safe between tests
- Do not commit `.bak` files

## Changing the API or behaviour

`init_observability()` swallows failures in each step, so a broken step can
leave tests green and a feature off. When you change a step, assert on what it
built (the `ObservabilityContext` fields, the mounted routes), not just that the
call returned. Read [Compatibility](README.md#compatibility) in the README before
changing a keyword, a field, a metric name or a route. In the PR, say what
existing callers will see.

## Submitting changes

`main` is protected. Every change goes through a pull request, including the
maintainer's.

1. Fork the repo, or create a branch from `main`.
2. Add tests for any new behaviour.
3. Add an entry under `## [Unreleased]` in `CHANGELOG.md`, in the same PR.
4. Open a pull request saying what changes and why.
5. CI (`.github/workflows/ci.yml`) runs one job, **`test`**:
   - pytest on Python 3.11, 3.12 and 3.13 with `[dev]`;
   - pytest on 3.11 with `[all,dev]`, failing on any skip;
   - pytest on 3.11 against `nodus-observability` 0.1.0, the oldest release
     `pyproject.toml` allows;
   - builds the wheel and sdist and checks them with `twine check`;
   - installs the wheel with `[all]` and runs `.github/wheel_smoke.py`, which
     makes Infinity Claw's `init_observability` call and checks what it built.

   The PR can merge only when `test` passes and the branch is up to date with
   `main`. Use "Update branch" on the PR if it falls behind.
