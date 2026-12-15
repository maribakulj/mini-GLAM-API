#!/usr/bin/env bash
# Check the protection of the GitHub environment a publishing run of
# release.yml will wait on (lot L7-e; decision I-22).
#
#   scripts/release/check-environment.sh [NAME]          (default: release)
#
# Run by the `plan` job of a publishing run, before any job that names the
# environment: a job naming an environment that does not exist creates it,
# unprotected, and would publish without review. Reads
# GET /repos/$GITHUB_REPOSITORY/environments/NAME with `gh api` (GH_TOKEN;
# the job needs `actions: read`) and fails, naming the setting to fix:
#
#   - when the environment does not exist;
#   - when it has no `required_reviewers` rule with at least one reviewer;
#   - when its deployment policy is not restricted (custom branch and tag
#     policies: tags v* only, docs/signing.md).
#
# Prints a one-line summary on success.
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C

die() {
  printf 'check-environment.sh: %s\n' "$*" >&2
  exit 1
}

name=${1:-release}
repository=${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}
settings="Settings → Environments → $name"
command -v gh >/dev/null || die "gh is required"

errors=$(mktemp)
trap 'rm -f "$errors"' EXIT
if ! body=$(gh api "repos/$repository/environments/$name" 2>"$errors"); then
  if grep -q 'HTTP 404' "$errors"; then
    die "the environment '$name' does not exist in $repository: create it ($settings) with a required reviewer and tags v* only, then re-run all jobs (docs/signing.md)"
  fi
  die "cannot read the environment '$name' of $repository: $(tr '\n' ' ' <"$errors")(the plan job needs the actions: read permission)"
fi

python3 -I -c '
import json, sys

name, settings = sys.argv[1], sys.argv[2]
try:
    environment = json.loads(sys.stdin.read())
except ValueError:
    raise SystemExit(f"check-environment.sh: the answer for {name!r} is not JSON")
if not isinstance(environment, dict) or environment.get("name") != name:
    raise SystemExit(f"check-environment.sh: the answer does not describe the environment {name!r}")
problems = []
rules = environment.get("protection_rules")
if not isinstance(rules, list):
    problems.append("its protection rules are not readable")
    rules = []
reviewers = [
    reviewer
    for rule in rules
    if isinstance(rule, dict) and rule.get("type") == "required_reviewers"
    for reviewer in rule.get("reviewers") or []
]
if not reviewers:
    problems.append(
        "it has no required reviewer: tick \"Required reviewers\" and add the maintainer"
    )
policy = environment.get("deployment_branch_policy")
if not isinstance(policy, dict) or policy.get("custom_branch_policies") is not True:
    problems.append(
        "its deployments are not restricted: under \"Deployment branches and tags\","
        " choose \"Selected branches and tags\" and allow the tag pattern v* only"
    )
if problems:
    sys.exit(
        f"check-environment.sh: the environment {name!r} does not protect publication"
        f" ({settings}): " + "; ".join(problems)
    )
names = sorted(
    str((r.get("reviewer") or {}).get("login") or (r.get("reviewer") or {}).get("slug") or "?")
    for r in reviewers
)
listed = ", ".join(names)
print(f"environment {name!r}: required reviewers {listed}; restricted deployments")
' "$name" "$settings" <<<"$body"
