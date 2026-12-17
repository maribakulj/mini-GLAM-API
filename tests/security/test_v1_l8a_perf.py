"""Lot L8-a: the performance targets of spec V1 §15.1 are enforced (I-14).

The bench of L3-f measured and reported; a missed target left the
nightly job green. Here:

* the verdict covers every proposed target (p95 simple and with facets,
  unexpected errors), the load actually held, and two budgets derived
  from the reference machine of §15.1: the server's peak memory and the
  store's size;
* ``--enforce`` turns any miss into exit code 1;
* the workflow ``perf.yml`` runs the bench with ``--enforce`` every night
  at the reference scale and on the pull requests that touch the read
  path of the store, with actions pinned by commit.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.perf import bench
from app.perf.__main__ import main

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
SHA_PIN = re.compile(r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")


def _phase(requests: int, errors: int, p95: float | None) -> dict[str, Any]:
    return {"requests": requests, "errors": errors, "p95_ms": p95}


def _report(**over: Any) -> dict[str, Any]:
    report: dict[str, Any] = {
        "warm": {
            "simple": _phase(1500, 0, 90.0),
            "faceted": _phase(1500, 0, 200.0),
            "late_starts": 0,
        },
        "server_peak_memory_kib": 120_000,
        "load": {"store_bytes": 800_000_000, "records": 250_000},
        # Review finding F6: the verdict reads the rate (minimum sample)
        # and whether dropping the OS cache was asked and done.
        "environment": {
            "rate_per_second": 5.0,
            "drop_caches_requested": False,
            "os_cache_dropped": False,
        },
    }
    report.update(over)
    return report


def test_a_report_within_every_target_is_met() -> None:
    found = bench.assess(_report())
    assert found["met"] is True
    assert found["simple_p95"]["ok"] and found["faceted_p95"]["ok"]
    assert found["memory"]["ok"] and found["store"]["ok"] and found["load_held"]["ok"]


@pytest.mark.parametrize(
    ("change", "failing"),
    [
        ({"warm": {"simple": _phase(1500, 0, 501.0), "faceted": _phase(1500, 0, 1.0)}}, "simple_p95"),
        ({"warm": {"simple": _phase(1500, 0, 1.0), "faceted": _phase(1500, 0, 1001.0)}}, "faceted_p95"),
        ({"warm": {"simple": _phase(100, 1, 1.0), "faceted": _phase(100, 1, 1.0)}}, "error_rate_ok"),
        # A phase that sent nothing proves nothing.
        ({"warm": {"simple": _phase(0, 0, None), "faceted": _phase(1500, 0, 1.0)}}, "simple_p95"),
        ({"server_peak_memory_kib": bench.MEMORY_BUDGET_KIB + 1}, "memory"),
        # An unknown peak (no /proc) is not a pass.
        ({"server_peak_memory_kib": None}, "memory"),
        ({"load": {"store_bytes": bench.STORE_BUDGET_BYTES + 1, "records": 1}}, "store"),
    ],
)  # fmt: skip
def test_each_missed_target_fails_the_verdict(change: dict[str, Any], failing: str) -> None:
    report = _report(**change)
    report["warm"].setdefault("late_starts", 0)
    found = bench.assess(report)
    assert found["met"] is False
    entry = found[failing]
    assert (entry is False) if isinstance(entry, bool) else (entry["ok"] is False)


def test_too_few_warm_requests_per_kind_fail_the_verdict() -> None:
    # Review finding F6: a p95 of a handful of requests proves nothing.
    # At 5 requests/s a minute is 300 requests; one kind sent 299.
    report = _report()
    report["warm"]["simple"] = _phase(299, 0, 90.0)
    found = bench.assess(report)
    assert found["scale"] == {
        "required_per_kind": 300,
        "simple": 299,
        "faceted": 1500,
        "ok": False,
    }
    assert found["met"] is False
    # The gate's scale (120 s at 5 requests/s: 300 a kind) is enough.
    report["warm"]["simple"] = _phase(300, 0, 90.0)
    assert bench.assess(report)["met"] is True
    # No rate known: not a pass.
    del report["environment"]["rate_per_second"]
    assert bench.assess(report)["scale"]["ok"] is False


def test_a_cache_drop_asked_but_not_done_fails_the_verdict() -> None:
    # Review finding F6: a cold phase on a warm cache is not what was asked.
    report = _report()
    report["environment"]["drop_caches_requested"] = True
    found = bench.assess(report)
    assert found["os_cache"] == {"requested": True, "dropped": False, "ok": False}
    assert found["met"] is False
    report["environment"]["os_cache_dropped"] = True
    assert bench.assess(report)["met"] is True


def test_latency_counts_from_when_a_request_was_due(monkeypatch: pytest.MonkeyPatch) -> None:
    # Review finding F2 (coordinated omission): a request that waits for a
    # free worker waited for Silene. Its latency starts when it was due,
    # and a worker starting it more than one interval late counts as late.
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Slow(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            time.sleep(0.2)
            body = b"{}"
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(bench, "DRIVE_WORKERS", 1)
    try:
        # One worker, 0.2 s a request, one due every 0.05 s: the sixth is
        # due at 0.25 s and starts at about 1.0 s.
        phase = bench.drive(
            f"http://127.0.0.1:{server.server_address[1]}", rate=20, count=6, seed=1
        )
    finally:
        server.shutdown()
        server.server_close()
    slowest = max(sample.ms for sample in phase.samples)
    assert slowest >= 700, [round(s.ms) for s in phase.samples]
    assert phase.late_starts >= 4


def test_the_cold_phase_reports_its_late_starts(tmp_path: Path) -> None:
    code, report = _small_run(tmp_path)
    assert code == 0
    assert isinstance(report["cold"]["late_starts"], int)
    assert isinstance(report["warm"]["late_starts"], int)


def test_a_load_generator_that_fell_behind_fails_the_verdict() -> None:
    report = _report()
    # More than 1 % of the requests left late: the rate was not held.
    report["warm"]["late_starts"] = 31
    found = bench.assess(report)
    assert found["load_held"]["ok"] is False
    assert found["met"] is False


def test_the_budgets_come_from_the_reference_machine() -> None:
    # Spec V1 §15.1: 8 GiB of memory, 10 GiB of free SSD. The server may
    # use a quarter of the memory; the store must fit three times in the
    # free space (active generation, a rebuilt one, a backup).
    assert bench.REFERENCE_MEMORY_KIB == 8 * 1024 * 1024
    assert bench.MEMORY_BUDGET_KIB == bench.REFERENCE_MEMORY_KIB // 4
    assert bench.REFERENCE_FREE_DISK_BYTES == 10 * 1024**3
    assert bench.STORE_BUDGET_BYTES == bench.REFERENCE_FREE_DISK_BYTES // 3
    # The latency targets are the spec's, not relaxed for the runner.
    assert bench.SIMPLE_P95_TARGET_MS == 500.0
    assert bench.FACETED_P95_TARGET_MS == 1000.0
    assert bench.ERROR_RATE_TARGET == 0.01


def _small_run(tmp_path: Path, *extra: str) -> tuple[int, dict[str, Any]]:
    out = tmp_path / "report"
    code = main(
        [
            "--records", "200", "--rate", "20", "--duration", "1",
            "--cold-requests", "2",
            "--home", str(tmp_path / "home"), "--out", str(out), "--label", "unit test",
            *extra,
        ]
    )  # fmt: skip
    return code, json.loads((out / "perf-report.json").read_text(encoding="utf-8"))


def test_enforce_turns_a_missed_target_into_exit_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A target no run can meet: the bench must say so by its exit code.
    monkeypatch.setattr(bench, "SIMPLE_P95_TARGET_MS", 0.0)
    code, report = _small_run(tmp_path, "--enforce")
    assert code == 1
    assert report["verdict"]["met"] is False
    assert report["verdict"]["simple_p95"]["target_ms"] == 0.0


def test_a_run_within_the_targets_exits_0_and_records_the_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Review finding F6 asks a minute's worth of warm requests a kind; this
    # run lasts one second, alternating the two kinds, so its minimum is
    # half a second's worth: the check still runs and must pass. The
    # absolute floor of 300 a kind (second review of L8, F5) is lowered
    # the same way, for a run this short.
    monkeypatch.setattr(bench, "WARM_SAMPLE_SECONDS", 0.5)
    monkeypatch.setattr(bench, "MIN_WARM_PER_KIND", 1)
    code, report = _small_run(tmp_path, "--enforce")
    assert code == 0, report["verdict"]
    verdict = report["verdict"]
    assert verdict["met"] is True
    assert verdict["memory"]["budget_kib"] == bench.MEMORY_BUDGET_KIB
    assert verdict["store"]["budget_bytes"] == bench.STORE_BUDGET_BYTES
    markdown = (tmp_path / "report" / "perf-report.md").read_text(encoding="utf-8")
    assert "Peak memory" in markdown and "Store size" in markdown
    # Decision I-52: both budgets are derived, not read in the spec.
    assert verdict["memory"]["basis"] == verdict["store"]["basis"] == bench.BUDGET_BASIS
    assert "to be validated with the targets (L8-i)" in bench.BUDGET_BASIS
    assert markdown.count(bench.BUDGET_BASIS) == 2


# ---------------------------------------------------------------------------
# The workflow
# ---------------------------------------------------------------------------


def _perf_workflow() -> dict[Any, Any]:
    data = yaml.safe_load((WORKFLOWS / "perf.yml").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_the_nightly_workflow_is_replaced_by_perf_yml() -> None:
    assert not (WORKFLOWS / "perf-nightly.yml").exists()
    assert (WORKFLOWS / "perf.yml").exists()


def test_every_action_of_the_perf_workflow_is_pinned_by_commit() -> None:
    for name, job in _perf_workflow()["jobs"].items():
        uses = [s["uses"] for s in job["steps"] if "uses" in s]
        assert uses, name
        for use in uses:
            assert SHA_PIN.match(use), use


def _bench_step(job: dict[str, Any]) -> str:
    runs = [s["run"] for s in job["steps"] if "app.perf" in s.get("run", "")]
    assert len(runs) == 1
    return str(runs[0])


def test_the_nightly_job_enforces_the_targets_at_the_reference_scale() -> None:
    workflow = _perf_workflow()
    triggers = workflow[True]  # YAML reads the key ``on`` as True
    assert "schedule" in triggers
    job = workflow["jobs"]["nightly"]
    assert "github.event_name != 'pull_request'" in job["if"]
    env = {k: v for s in job["steps"] for k, v in (s.get("env") or {}).items()}
    assert "250000" in env["RECORDS"] and "600" in env["DURATION"]
    run = _bench_step(job)
    for flag in ("--enforce", "--rate 5", "--drop-caches"):
        assert flag in run, flag


def test_the_pull_request_gate_runs_on_every_pull_request_but_documentation() -> None:
    # Changed by decision I-51 (review finding F3): the hand-kept list of
    # read-path files missed modules the read path imports, so a pull
    # request slowing it through them passed without a measure. Only
    # documentation is left out now.
    workflow = _perf_workflow()
    pull_request = workflow[True]["pull_request"]
    assert pull_request["branches"] == ["main"]
    assert "paths" not in pull_request
    assert sorted(pull_request["paths-ignore"]) == sorted(["docs/**", "**/*.md", "LICENSE"])
    job = workflow["jobs"]["gate"]
    assert job["if"] == "github.event_name == 'pull_request'"
    run = _bench_step(job)
    assert "--enforce" in run
    # Every job keeps its report, even when the verdict fails.
    for name, any_job in workflow["jobs"].items():
        uploads = [s for s in any_job["steps"] if "upload-artifact" in s.get("uses", "")]
        assert uploads and uploads[0].get("if") == "always()", name
