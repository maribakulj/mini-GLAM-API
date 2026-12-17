#!/usr/bin/env bash
set -euo pipefail

if ! command -v python >/dev/null 2>&1; then
  echo "Error: python is required but was not found on PATH." >&2
  exit 1
fi

python -m pip install --upgrade pip
# dev: the locked toolchain CI runs; hooks: pre-commit, for this
# workstation only, outside the lock (decision I-54).
python -m pip install --no-build-isolation -e ".[dev,hooks]"

echo "Setup complete. Next steps:"
echo "  silene init"
echo "  silene run --reload"
