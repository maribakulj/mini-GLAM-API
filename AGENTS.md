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
- `docs/audit/conformite-v1.md` audits the repository against it, and
  `docs/plan-v1.md` turns the audit into lots L0-bis to L8.
- Architecture decisions waiting for the maintainer are in
  `docs/decisions-phase2.md` and in the plan; do not apply an option
  that is not decided.

## Product goal
Expose a safe, normalized, backend-agnostic public API on top of an existing GLAM search backend.

## Core rules
- Read-only against the backend, always: nothing writes to an engine Silene reads. The only write is to the store Silene owns (`app/store/`, SQLite FTS5), read with `backend.type: mirror` (decisions D-1, D-2, I-15); imports and synchronisations go there and nowhere else
- Never expose raw backend DSL publicly
- Always pass public queries through QueryPolicyEngine
- Prefer explicit errors over silent fallback
- Resolve ambiguity in favor of backend safety and contract stability
- No multi-tenant in v1
- No deep pagination workaround in v1

## Naming
- Environment variables are `SILENE_*`, read through `app/env.py` (never
  `os.getenv` directly).
- The project has never been deployed: until a first release says
  otherwise, prefer the coherent change over backward compatibility.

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
