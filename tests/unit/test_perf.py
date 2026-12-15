"""Lot L3-f: the performance run on Silene's own store (decision I-14)."""

from __future__ import annotations

import json
import statistics
from pathlib import Path

from app.perf.__main__ import main
from app.perf.bench import _percentile, verdict
from app.perf.corpus import records


def test_the_corpus_is_deterministic_and_textual() -> None:
    first = list(records(500, seed=3))
    assert first == list(records(500, seed=3))
    assert first != list(records(500, seed=4))
    assert len({d["record"]["id"] for d in first}) == 500
    sizes = [len(json.dumps(d["record"], ensure_ascii=False).encode()) for d in first]
    # Spec V1 §15.1: textual records of at most 2 KiB in median.
    assert statistics.median(sizes) <= 2048


def test_percentiles_use_the_nearest_rank() -> None:
    assert _percentile([], 95) is None
    values = [float(v) for v in range(1, 101)]
    assert _percentile(values, 50) == 50.0
    assert _percentile(values, 95) == 95.0
    assert _percentile([7.0], 99) == 7.0


def test_the_verdict_compares_with_the_proposed_targets() -> None:
    warm = {
        "simple": {"requests": 99, "errors": 0, "p95_ms": 120.0},
        "faceted": {"requests": 99, "errors": 2, "p95_ms": 1500.0},
    }
    found = verdict(warm)
    assert found["simple_p95"]["ok"] is True
    assert found["faceted_p95"]["ok"] is False
    assert found["error_rate_ok"] is False


def test_a_small_run_serves_the_store_and_writes_its_report(tmp_path: Path) -> None:
    out = tmp_path / "report"
    code = main(
        [
            "--records", "300", "--rate", "20", "--duration", "1",
            "--cold-requests", "4", "--home", str(tmp_path / "home"), "--out", str(out),
            "--label", "unit test",
        ]
    )  # fmt: skip
    assert code == 0
    report = json.loads((out / "perf-report.json").read_text(encoding="utf-8"))
    assert report["load"]["records"] == 300
    assert report["environment"]["label"] == "unit test"
    for phase in ("cold", "warm"):
        for kind in ("simple", "faceted"):
            assert report[phase][kind]["errors"] == 0
    assert "unit test" in (out / "perf-report.md").read_text(encoding="utf-8")
    # The server's request log goes to a file: a pipe nobody reads fills up
    # and stalls the server after a few hundred requests.
    assert (tmp_path / "home" / "server.log").stat().st_size > 0
    assert report["warm"]["simple"]["statuses"] == {"200": report["warm"]["simple"]["requests"]}
