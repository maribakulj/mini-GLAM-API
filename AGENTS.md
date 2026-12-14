# AGENTS.md

## Project
Silene (formerly EGG-API) is a plug-and-play API layer for GLAM collections.

## Current repository state
A working service: public API, admin API and web UI, setup wizard,
OAI-PMH provider, importers, Docker and desktop packaging.
Preserve the existing LICENSE and .gitignore.
Keep README.md, INSTALL.md and CHANGELOG.md in step with every change.

## Specifications
- `SPECS.md` is the specification in force.
- `docs/specs/silene-v1.md` is the V1 product specification, a proposal
  under the maintainer's review: it does not replace `SPECS.md` or the
  rules below until the maintainer validates it explicitly.
- Architecture decisions waiting for the maintainer are in
  `docs/decisions-phase2.md`; do not apply an option that is not decided.

## Product goal
Expose a safe, normalized, backend-agnostic public API on top of an existing GLAM search backend.

## Core rules
- Read-only against backend by default: the optional importers (`imports.enabled`, off by default) are the only write path, always through `container.ingest`
- Never expose raw backend DSL publicly
- Always pass public queries through QueryPolicyEngine
- Prefer explicit errors over silent fallback
- Resolve ambiguity in favor of backend safety and contract stability
- No multi-tenant in v1
- No deep pagination workaround in v1

## Naming and compatibility
- Environment variables are `SILENE_*`, read through `app/env.py` (never
  `os.getenv` directly): it also honours the deprecated `EGG_*` aliases.
- Pre-rename installations (`EGG_*` variables, `config/egg.yaml`,
  `data/egg_state.sqlite3`, the `EGG-API` desktop directory,
  `/var/lib/egg` in Docker, the `egg-api` command) keep working until a
  release announces their removal in CHANGELOG.md.

## Coding style
- Python 3.10+
- FastAPI
- Pydantic v2
- pytest
- strict typing
- small modules
- thin routes
- business logic in services

## Definition of done
- runnable application
- passing tests (ruff, ruff format, mypy, pytest; the real-backend suite
  for adapter or query changes)
- modular codebase
- complete README
- example config
- explicit deferred TODOs only for out-of-scope features
