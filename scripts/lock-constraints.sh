#!/usr/bin/env bash
# Derive a pip constraints file from the hash-pinned lock.
#
# ``requirements-dev.txt`` is compiled on one Python version, so a
# ``--require-hashes`` install would miss marker-gated backports (tomli,
# exceptiongroup) on 3.10. Constraints pin every locked version while
# still letting pip resolve those extras, so CI runs against exactly the
# toolchain the lock describes instead of whatever is newest on PyPI.
set -euo pipefail
lock="${1:-requirements-dev.txt}"
grep -E '^[A-Za-z0-9_.-]+==' "$lock" | sed 's/ *\\$//'
