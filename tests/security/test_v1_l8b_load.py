"""Lot L8-b: load and controlled degradation (spec V1 §15.1, TST-18, SPECS §36.4).

Spec V1 §15.1, "Charge source": in load tests Silene never goes past its
configured ceilings (rate, depth, timeout) and degrades in a controlled
way, 429 or 503. SPECS §36.4 asks for an ordinary load on ``/search``
and resilience to a slow backend.

Everything here goes through a real ``uvicorn`` with concurrent
clients, each on its own connection (never ``TestClient``):

* the bench's overload phase: closed-loop clients past the public quota
  on Silene's own store;
* direct mode against an Elasticsearch stand-in on a real socket, which
  records what the source receives: how many searches, how deep, how
  many at once, and how long it took, so Silene's own cost is measured
  apart from the source's (spec V1 §15.1, "en direct").
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from app.perf import bench
from app.perf.__main__ import main
from app.perf.load import Outcome, closed_loop, summarize

# The stand-in lives in tests/_engine_standin.py, shared with lot L8-l.
from tests._engine_standin import (
    Engine as _Engine,
    engine as _engine,
    peak_at_source as _peak_at_source,
    searches_so_far as _searches_so_far,
)
from tests._publication import published
from tests._uvicorn import running_app

# ---------------------------------------------------------------------------
# The summary of a closed-loop load
# ---------------------------------------------------------------------------


def _outcomes(*spec: tuple[int, int, bool]) -> list[Outcome]:
    return [Outcome(status, 5.0, retry) for status, count, retry in spec for _ in range(count)]


def test_a_controlled_overload_passes() -> None:
    found = summarize(
        _outcomes((200, 40, False), (429, 300, True), (503, 2, True)),
        seconds=5,
        clients=8,
        quota=40,
        window=60,
    )
    assert found["ok"] is True, found["checks"]
    assert found["served"] == 40 and found["refused"] == 302


@pytest.mark.parametrize(
    ("spec", "seconds", "failing"),
    [
        # More served than the quota allows in one window.
        (((200, 41, False), (429, 10, True)), 5, "within_quota"),
        # A phase as long as the window cannot bound the served answers.
        (((200, 10, False), (429, 10, True)), 60, "within_quota"),
        # The quota never bit: nothing was tested.
        (((200, 10, False),), 5, "quota_reached"),
        # A 500, or no answer at all, is not a controlled refusal.
        (((200, 10, False), (429, 5, True), (500, 1, False)), 5, "no_unexpected"),
        (((200, 10, False), (429, 5, True), (0, 1, False)), 5, "no_unexpected"),
        # A refusal must say when to come back.
        (((200, 10, False), (429, 5, False)), 5, "refusals_say_when"),
    ],
)
def test_an_uncontrolled_overload_fails(
    spec: tuple[tuple[int, int, bool], ...], seconds: float, failing: str
) -> None:
    found = summarize(_outcomes(*spec), seconds=seconds, clients=4, quota=40, window=60)
    assert found["checks"][failing] is False
    assert found["ok"] is False


def test_earlier_requests_still_in_the_window_shrink_what_may_be_served() -> None:
    # Review finding F7: the limiter also counts the earlier phases'
    # requests still in its window; 35 served of a quota of 40 is one too
    # many when 6 earlier requests are still counted.
    spec = ((200, 35, False), (429, 10, True))
    assert summarize(_outcomes(*spec), seconds=5, clients=4, quota=40, window=60, prior=5)["ok"]
    found = summarize(_outcomes(*spec), seconds=5, clients=4, quota=40, window=60, prior=6)
    assert found["prior_in_window"] == 6
    assert found["checks"]["within_quota"] is False
    assert found["ok"] is False


@pytest.mark.parametrize(
    ("served_ms", "refused_ms", "failing"),
    [
        # A refusal is cheaper than a simple search: as fast as its target.
        (5.0, bench.SIMPLE_P95_TARGET_MS + 1, "refusals_fast"),
        # What is served under overload stays within the faceted target.
        (bench.FACETED_P95_TARGET_MS + 1, 5.0, "served_in_time"),
    ],
)
def test_slow_answers_under_overload_fail(
    served_ms: float, refused_ms: float, failing: str
) -> None:
    # Review finding F7: a refusal after 30 s, or a served answer after a
    # minute, is not a controlled degradation.
    outcomes = [Outcome(200, served_ms, False) for _ in range(20)] + [
        Outcome(429, refused_ms, True) for _ in range(20)
    ]
    found = summarize(outcomes, seconds=5, clients=4, quota=40, window=60)
    assert found["checks"][failing] is False
    assert found["ok"] is False
    assert found["served_p95_target_ms"] == bench.FACETED_P95_TARGET_MS
    assert found["refused_p95_target_ms"] == bench.SIMPLE_P95_TARGET_MS


# ---------------------------------------------------------------------------
# The bench's overload phase, on Silene's own store
# ---------------------------------------------------------------------------


def _bench(tmp_path: Path, *extra: str) -> tuple[int, dict[str, Any]]:
    out = tmp_path / "report"
    code = main(
        [
            "--records", "200", "--rate", "10", "--duration", "1", "--cold-requests", "2",
            "--public-quota", "60", "--overload-seconds", "3", "--overload-clients", "6",
            "--home", str(tmp_path / "home"), "--out", str(out), "--label", "unit test",
            *extra,
        ]
    )  # fmt: skip
    return code, json.loads((out / "perf-report.json").read_text(encoding="utf-8"))


def test_the_overload_phase_stays_controlled_and_enters_the_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Review finding F6 asks a minute's worth of warm requests a kind; this
    # one-second run alternates the two kinds: half a second's worth. The
    # absolute floor of 300 a kind (second review of L8, F5) is lowered
    # the same way, for a run this short.
    monkeypatch.setattr(bench, "WARM_SAMPLE_SECONDS", 0.5)
    monkeypatch.setattr(bench, "MIN_WARM_PER_KIND", 1)
    code, report = _bench(tmp_path, "--enforce")
    overload = report["overload"]
    assert code == 0, (overload, report["verdict"])
    assert overload["ok"] is True, overload["checks"]
    assert overload["quota"] == 60
    assert overload["refused"] > 0
    # The quota also counts the requests of the earlier phases (F7: the
    # bench passes them to the check, 2 cold and 10 warm, all in the window).
    assert overload["prior_in_window"] == 12
    assert overload["served"] <= 60 - 12
    assert overload["unexpected"] == 0
    assert overload["alive_after"] is True
    assert report["verdict"]["overload"]["ok"] is True
    assert report["environment"]["config"]["rate_limit"]["public_max_requests"] == 60
    assert "Overload" in (tmp_path / "report" / "perf-report.md").read_text(encoding="utf-8")


def test_a_failed_overload_fails_the_verdict() -> None:
    report: dict[str, Any] = {
        "warm": {
            "simple": {"requests": 10, "errors": 0, "p95_ms": 1.0},
            "faceted": {"requests": 10, "errors": 0, "p95_ms": 1.0},
            "late_starts": 0,
        },
        "server_peak_memory_kib": 1,
        "load": {"store_bytes": 1},
        "overload": {"ok": False, "alive_after": True},
    }
    found = bench.assess(report)
    assert found["overload"]["ok"] is False
    assert found["met"] is False


def test_a_quota_the_measured_phases_would_reach_is_refused(tmp_path: Path) -> None:
    # 10 requests/s for 10 s plus the cold ones exceed 60 a minute: the
    # warm phase would measure 429s, not latency. Said, never measured.
    with pytest.raises(SystemExit) as raised:
        main(
            [
                "--records", "10", "--rate", "10", "--duration", "10",
                "--public-quota", "60", "--home", str(tmp_path / "home"),
                "--out", str(tmp_path / "out"),
            ]
        )  # fmt: skip
    assert raised.value.code == 2
    assert not (tmp_path / "out").exists()


def test_an_overload_as_long_as_the_window_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as raised:
        main(
            [
                "--records", "10", "--overload-seconds", "60",
                "--home", str(tmp_path / "home"), "--out", str(tmp_path / "out"),
            ]
        )  # fmt: skip
    assert raised.value.code == 2


# ---------------------------------------------------------------------------
# Direct mode: what the source receives
# ---------------------------------------------------------------------------


QUOTA = 40
TIMEOUT = 0.5
RETRIES = 1


@contextmanager
def _silene(engine: type[_Engine], home: Path) -> Iterator[str]:
    config = published(
        {
            "backend": {
                "url": engine.url,
                "index": "records",
                "timeout_seconds": TIMEOUT,
                "max_retries": RETRIES,
            },
            "rate_limit": {"public_max_requests": QUOTA, "public_window_seconds": 60},
        }
    )
    with running_app(config, home) as port:
        yield f"http://127.0.0.1:{port}"


def test_direct_overload_never_reaches_the_source_past_the_quota(tmp_path: Path) -> None:
    clients = 8
    with _engine(delay=0.02) as engine, _silene(engine, tmp_path / "home") as base:
        before = _searches_so_far(engine)
        outcomes = closed_loop(
            base, clients=clients, seconds=3.0, path="/v1/search",
            params_for=lambda n: [("q", f"word{n % 7}")],
        )  # fmt: skip
        found = summarize(outcomes, seconds=3.0, clients=clients, quota=QUOTA, window=60)
        assert found["ok"] is True, found
        searches = engine.searches[before:]
        # No search for a refused call: at most one per answer served.
        assert 0 < len(searches) <= found["served"] <= QUOTA
        # Never more searches at once at the source than callers at Silene.
        assert _peak_at_source(engine.searches) <= clients
        # Silene's own cost, apart from the source's: within the budget of
        # the simple search (spec V1 §15.1, "mesurer surcoût Silene séparément").
        # Per request (review of L8, F9): each search is paired with the
        # answer Silene gave by its request id (X-Opaque-Id at the source,
        # X-Request-ID at the caller), and the overhead is the difference.
        # It was the p95 of the answers less the median of the searches,
        # two different populations.
        answered = {o.request_id: o.ms for o in outcomes if o.status == 200}
        overheads = sorted(
            answered[s["opaque_id"]] - s["ms"] for s in searches if s["opaque_id"] in answered
        )
        # Every search the source saw is paired with an answer served.
        assert len(overheads) == len(searches), (len(overheads), len(searches))
        assert all(o >= 0 for o in overheads), overheads[:3]
        overhead_p95 = overheads[max(0, math.ceil(0.95 * len(overheads)) - 1)]
        assert overhead_p95 <= bench.SIMPLE_P95_TARGET_MS, overhead_p95
        with httpx.Client(base_url=base, timeout=5) as client:
            assert client.get("/v1/livez").status_code == 200


def test_a_page_past_the_depth_limit_never_reaches_the_source(tmp_path: Path) -> None:
    with _engine(delay=0.0) as engine, _silene(engine, tmp_path / "home") as base:
        before = _searches_so_far(engine)
        with httpx.Client(base_url=base, timeout=5) as client:
            deep = client.get("/v1/search", params={"q": "x", "page": "500", "page_size": "20"})
            shallow = client.get("/v1/search", params={"q": "x", "page": "2", "page_size": "20"})
        assert deep.status_code == 400, deep.text
        assert shallow.status_code == 200, shallow.text
        searches = engine.searches[before:]
        assert len(searches) == 1
        assert searches[0]["from"] + searches[0]["size"] <= 2000


def test_a_source_slower_than_the_timeout_gives_a_bounded_503(tmp_path: Path) -> None:
    with _engine(delay=3.0) as engine, _silene(engine, tmp_path / "home") as base:
        before = _searches_so_far(engine)
        with httpx.Client(base_url=base, timeout=30) as client:
            began = time.perf_counter()
            response = client.get("/v1/search", params={"q": "slow"})
            elapsed = time.perf_counter() - began
        assert response.status_code == 503, response.text
        assert response.headers.get("retry-after"), response.headers
        assert response.json()["error"]["code"] == "backend_unavailable"
        # Lot L8-l (decision I-53) changed this bound: a read time-out is no
        # longer retried (the source may still be working), so one attempt
        # of at most the timeout, and one second for Silene itself. It was
        # TIMEOUT * (RETRIES + 1) plus a backoff.
        bound = TIMEOUT + 1.0
        assert elapsed <= bound, (elapsed, bound)
        # The stand-in records an attempt once it notices the caller left.
        time.sleep(0.5)
        attempts = engine.searches[before:]
        # Was RETRIES + 1 attempts before I-53: exactly one now.
        assert len(attempts) == 1, attempts
        assert all(a["cancelled"] for a in attempts)


def test_a_slow_source_under_load_degrades_without_a_500(tmp_path: Path) -> None:
    clients = 6
    with _engine(delay=1.0) as engine, _silene(engine, tmp_path / "home") as base:
        outcomes = closed_loop(
            base, clients=clients, seconds=3.0, path="/v1/search",
            params_for=lambda n: [("q", f"w{n}")], timeout=10.0,
        )  # fmt: skip
        # An empty load would pass every check below (review of L8, F9).
        assert outcomes
        statuses = {o.status for o in outcomes}
        # Only refusals that say when to come back: the source is too slow.
        assert statuses <= {429, 503}, statuses
        assert all(o.retry_after for o in outcomes)
        # Never more searches at once at the source than callers at Silene.
        assert _peak_at_source(engine.searches) <= clients


# ---------------------------------------------------------------------------
# The workflow
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("job", ["nightly", "gate"])
def test_both_performance_jobs_run_the_overload_phase(job: str) -> None:
    workflow = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / ".github/workflows/perf.yml").read_text(
            encoding="utf-8"
        )
    )
    (run,) = [s["run"] for s in workflow["jobs"][job]["steps"] if "app.perf" in s.get("run", "")]
    assert "--overload-seconds" in run and "--overload-clients" in run
    assert "--enforce" in run
