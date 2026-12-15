.PHONY: setup install init dev run check-config check-backend print-paths test server-archive \
	release-dry-run

setup:
	./scripts/setup.sh

install: setup

init:
	silene init

# Developer loop: auto-reload on source edits. Do NOT use in production —
# uvicorn --reload forks a watcher process and is not hardened for real traffic.
dev:
	silene run --reload --port 8000

# Production-style local run: no --reload, bind loopback only.
run:
	silene run --port 8000

check-config:
	silene check-config

check-backend:
	silene check-backend

print-paths:
	silene print-paths

test:
	pytest

# Linux server archive for this machine's architecture (lot L7-a):
# dist/server-archive/silene-server-<version>-linux-<arch>.tar.gz + SHA256SUMS.
server-archive:
	./scripts/server-archive/build.sh

# Local release dry run (lot L7-c): image and server archive for this
# machine's architecture, CycloneDX SBOMs, image index pushed to a
# throwaway local registry, SHA256SUMS verified. Publishes and signs
# nothing. Options: make release-dry-run ARGS="--e2e --no-registry".
release-dry-run:
	./scripts/release/dry-run.sh $(ARGS)
