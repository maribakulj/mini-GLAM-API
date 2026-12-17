"""Load the synthetic catalogue, serve it, measure it (decision I-14).

Steps, each timed and reported:

1. write a configuration reading Silene's own store (``backend.type:
   mirror``) with a published catalogue, and declare one file source;
2. load ``records`` synthetic records into one generation and activate it;
3. start ``uvicorn`` on that home, wait for ``/v1/readyz``;
4. *cold*: the first requests after the start (``--drop-caches`` also
   empties the OS page cache, which needs root);
5. *warm*: an open-loop load at ``rate`` requests per second for
   ``duration`` seconds, half simple searches and half searches with
   facets; a request is never held back by a slow previous one;
6. *overload* (lot L8-b, opt-in): ``overload_clients`` concurrent
   clients in a closed loop for ``overload_seconds``, past the public
   quota; every answer must be a 200 or a refusal that says when to come
   back (:mod:`app.perf.load`), and the server must still answer after;
7. the server's peak memory (``VmHWM``, Linux).

The targets are those proposed in spec V1 §15.1 for the reference mirror:
p95 at most 500 ms for a simple search and 1 s with facets, under 1 %
unexpected errors. A report from a CI runner says so: it is not the
reference workstation (I-14).
"""

from __future__ import annotations

import json
import math
import os
import platform
import socket
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from typing import Any

import httpx

from app.config.manager import ConfigManager
from app.config.models import AppConfig
from app.config.revisions import RevisionNote
from app.perf.corpus import query_words, records
from app.perf.load import REFUSALS, closed_loop, summarize
from app.storage.sqlite_store import SQLiteStore
from app.store.mirror import MirrorStore
from app.store.writer import MirrorWriter
from app.sync.projection import canonical, fingerprint, projection_spec
from app.sync.task import index_spec

SIMPLE_P95_TARGET_MS = 500.0
FACETED_P95_TARGET_MS = 1000.0
ERROR_RATE_TARGET = 0.01
# Budgets derived from the reference machine of spec V1 §15.1 (lot L8-a,
# decision I-52): 8 GiB of memory and 10 GiB of free SSD. The spec states
# neither figure: like the targets, they are to be validated with the
# maintainer on the reference machine (L8-i). The server may take a quarter
# of the memory (the rest is the system's, the browser's and the source's);
# the store must fit three times in the free space: the active generation,
# the one a full resynchronisation builds beside it, and a backup.
BUDGET_BASIS = "budget derived from the reference machine, to be validated with the targets (L8-i)"
REFERENCE_MEMORY_KIB = 8 * 1024 * 1024
MEMORY_BUDGET_KIB = REFERENCE_MEMORY_KIB // 4
REFERENCE_FREE_DISK_BYTES = 10 * 1024**3
STORE_BUDGET_BYTES = REFERENCE_FREE_DISK_BYTES // 3
# Requests the load generator may start late before the rate counts as not held.
LATE_START_TOLERANCE = 0.01
# Workers that send the open-loop requests of a phase.
DRIVE_WORKERS = 32
# A verdict needs at least this many seconds of warm requests of each kind
# at the measured rate (review finding F6): at 5 requests/s, 300 a kind.
WARM_SAMPLE_SECONDS = 60.0
# The rate of spec V1 §15.1 ("5 req/s"): ``--enforce`` refuses a lower
# one, and whatever the rate a verdict needs this many warm requests of
# each kind (second review of L8, F5: a low rate lowered the sample).
SPEC_RATE_PER_SECOND = 5.0
MIN_WARM_PER_KIND = 300
LOAD_BATCH = 1000
READY_TIMEOUT_SECONDS = 120.0
CI_LABEL = "GitHub-hosted runner, not the reference workstation (decision I-14)"


@dataclass
class BenchSettings:
    home: Path
    records: int = 250_000
    seed: int = 1
    rate: float = 5.0
    duration: float = 600.0
    cold_requests: int = 50
    label: str = CI_LABEL
    drop_caches: bool = False
    # Public requests a minute; ``None``: well above the measured rate.
    public_quota: int | None = None
    # The overload phase (lot L8-b); 0 seconds: not run.
    overload_seconds: float = 0.0
    overload_clients: int = 16

    def quota(self) -> int:
        return self.public_quota or default_quota(self.rate)


@dataclass
class Sample:
    kind: str  # "simple" or "faceted"
    ms: float
    status: int  # 0: no answer (timeout, connection error)
    # When it was due (``time.perf_counter``): what the limiter's window holds.
    at: float = 0.0


@dataclass
class Phase:
    samples: list[Sample] = field(default_factory=list)
    late_starts: int = 0

    def summary(self, kind: str) -> dict[str, Any]:
        mine = [s for s in self.samples if s.kind == kind]
        ok = sorted(s.ms for s in mine if s.status == 200)
        errors = sum(1 for s in mine if s.status != 200)
        return {
            "requests": len(mine),
            "errors": errors,
            "p50_ms": _percentile(ok, 50),
            "p95_ms": _percentile(ok, 95),
            "p99_ms": _percentile(ok, 99),
            "max_ms": round(ok[-1], 1) if ok else None,
            # 0: no answer (timeout or connection error).
            "statuses": {
                str(code): sum(1 for s in mine if s.status == code)
                for code in sorted({s.status for s in mine})
            },
        }


def _percentile(sorted_ms: list[float], pct: float) -> float | None:
    if not sorted_ms:
        return None
    # Nearest rank: the smallest value with at least pct % of the values at or below it.
    rank = max(0, min(len(sorted_ms) - 1, math.ceil(pct / 100 * len(sorted_ms)) - 1))
    return round(sorted_ms[rank], 1)


# ---------------------------------------------------------------------------
# Configuration and load
# ---------------------------------------------------------------------------


QUOTA_WINDOW_SECONDS = 60


def default_quota(rate: float) -> int:
    """Four times the measured rate: the warm phase never meets the limit."""
    return max(60, int(rate * QUOTA_WINDOW_SECONDS * 4))


def measured_in_window(settings: BenchSettings) -> int:
    """The most cold and warm requests one quota window can see."""
    return settings.cold_requests + math.ceil(
        settings.rate * min(settings.duration, QUOTA_WINDOW_SECONDS)
    )


def bench_config(rate: float, quota: int | None = None) -> dict[str, Any]:
    """A published catalogue read from the store; public rate limit above the load."""
    return {
        "backend": {"type": "mirror"},
        # The corpus is stored in its public form already: the mapping only
        # declares the public fields the publication approves.
        "mapping": {
            "id": {"source": "id", "criticality": "required"},
            "type": {"source": "type", "criticality": "required"},
            "title": {"source": "title"},
            "description": {"source": "description"},
            "creators": {"source": "creators"},
            "subjects": {"source": "subjects"},
        },
        "rate_limit": {
            "public_max_requests": quota or default_quota(rate),
            "public_window_seconds": QUOTA_WINDOW_SECONDS,
            # Every request of the bench comes from one address: its share
            # of requests at once (decision I-61) at the bound, so the warm
            # phase measures the latency, not the share. The quota stays
            # the limit the overload phase is about.
            "public_max_inflight": 20,
        },
        "publication": {
            "status": "public",
            "scope": {
                "visibility": {
                    "strategy": "verified_public_surface",
                    "evidence": "synthetic performance catalogue (decision I-14)",
                }
            },
            "fields": {
                "id": {"display": True},
                "type": {"display": True, "filter": True, "facet": True},
                "title": {"display": True, "search": True, "sort": True, "suggest": True},
                "description": {"display": True, "search": True},
                "creators": {"display": True, "search": True},
                "subjects": {"display": True, "search": True, "filter": True, "facet": True},
            },
        },
    }


def paths(home: Path) -> dict[str, Path]:
    return {
        "state": home / "data" / "silene_state.sqlite3",
        "mirror": home / "data" / "mirror.sqlite3",
    }


def server_env(home: Path) -> dict[str, str]:
    where = paths(home)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SILENE_")}
    env.update(
        {
            "SILENE_HOME": str(home),
            "SILENE_STATE_DB_PATH": str(where["state"]),
            "SILENE_MIRROR_DB_PATH": str(where["mirror"]),
            "SILENE_ENV": "development",
        }
    )
    return env


def load(settings: BenchSettings) -> dict[str, Any]:
    """Write the configuration, declare the source, load and activate the corpus."""
    where = paths(settings.home)
    for path in where.values():
        path.parent.mkdir(parents=True, exist_ok=True)
    raw = bench_config(settings.rate, settings.quota())
    config = AppConfig.model_validate(raw)
    # The active revision is the configuration (decision I-31).
    ConfigManager(settings.home).save(
        config, note=RevisionNote(reason="performance bench", origin="init")
    )
    state = SQLiteStore(where["state"])
    state.initialize()
    source = state.add_import_source(label="Performance corpus", kind="csv_file")
    source_id = f"source-{source.id}"

    started = time.perf_counter()
    store = MirrorStore(where["mirror"])
    try:
        writer = MirrorWriter(store, index_spec(config))
        number = store.begin_generation(
            source_id,
            policy_revision=config.publication.revision,
            fingerprint=fingerprint(config),
            projection=canonical(projection_spec(config)),
        )
        from app.connectors.contracts import ChangeBatch, Generation

        generation = Generation(source_id, number)
        docs: Iterator[dict[str, Any]] = records(settings.records, seed=settings.seed)
        while batch := tuple(islice(docs, LOAD_BATCH)):
            writer.apply(generation, ChangeBatch(upserts=batch))
        writer.activate(generation)
        count = store.active_generation(source_id)
    finally:
        store.close()
    seconds = time.perf_counter() - started
    sizes = _record_sizes(where["mirror"])
    return {
        "records": count.record_count if count is not None else 0,
        "seconds": round(seconds, 1),
        "records_per_second": round(settings.records / seconds) if seconds else None,
        "store_bytes": sum(
            p.stat().st_size for p in where["mirror"].parent.glob("mirror.sqlite3*")
        ),
        "record_bytes_median": sizes[0],
        "record_bytes_p95": sizes[1],
    }


def _record_sizes(path: Path) -> tuple[int | None, int | None]:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        sizes = sorted(
            int(r[0])
            for r in conn.execute("SELECT length(CAST(record_json AS BLOB)) FROM documents")
        )
    finally:
        conn.close()
    if not sizes:
        return None, None
    return int(statistics.median(sizes)), sizes[int(0.95 * (len(sizes) - 1))]


# ---------------------------------------------------------------------------
# Server and load
# ---------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def server_log(home: Path) -> Path:
    return home / "server.log"


def start_server(home: Path, port: int) -> subprocess.Popen[bytes]:
    # The server logs every request: to a file, never to a pipe nobody
    # reads, which fills up and stalls the server mid-run.
    with server_log(home).open("ab") as log:
        return subprocess.Popen(  # noqa: S603 - fixed argv, our own interpreter
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
                "--no-access-log",
            ],
            env=server_env(home),
            stdout=subprocess.DEVNULL,
            stderr=log,
        )


def wait_ready(base: str, server: subprocess.Popen[bytes], timeout: float, log: Path) -> float:
    started = time.perf_counter()
    deadline = started + timeout
    with httpx.Client(base_url=base, timeout=5.0) as client:
        while time.perf_counter() < deadline:
            if server.poll() is not None:
                err = log.read_text(encoding="utf-8", errors="replace")
                raise RuntimeError(f"the server stopped at start-up:\n{err[-2000:]}")
            try:
                if client.get("/v1/readyz").status_code == 200:
                    return time.perf_counter() - started
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
    raise RuntimeError(f"/v1/readyz did not answer 200 within {timeout:.0f} s")


def _request(client: httpx.Client, words: list[str], n: int) -> tuple[str, str, list[Any]]:
    word = words[n % len(words)]
    if n % 2 == 0:
        return "simple", "/v1/search", [("q", word)]
    return "faceted", "/v1/search", [("q", word), ("facet", "type"), ("facet", "subject")]


def drive(base: str, *, rate: float, count: int, seed: int) -> Phase:
    """``count`` requests at ``rate`` per second, open loop.

    No coordinated omission (review finding F2): a request's latency
    counts from when it was due, so the time it waited for a free worker
    is in it, and a request a worker starts more than one interval after
    it was due is a late start.
    """
    words = query_words(seed)
    phase = Phase()
    lock = threading.Lock()
    interval = 1.0 / rate if rate > 0 else 0.0
    with httpx.Client(base_url=base, timeout=30.0) as client:

        def one(n: int, due: float) -> None:
            kind, path, params = _request(client, words, n)
            late = time.perf_counter() - due > interval
            try:
                status = client.get(path, params=params).status_code
            except httpx.HTTPError:
                status = 0
            ms = (time.perf_counter() - due) * 1000
            with lock:
                phase.samples.append(Sample(kind, ms, status, due))
                phase.late_starts += int(late)

        with ThreadPoolExecutor(max_workers=DRIVE_WORKERS) as pool:
            t0 = time.perf_counter()
            for n in range(count):
                due = t0 + n * interval
                delay = due - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                pool.submit(one, n, due)
    return phase


def overload(
    base: str, settings: BenchSettings, earlier: list[Sample] | None = None
) -> dict[str, Any]:
    """Closed-loop clients past the public quota (lot L8-b).

    ``earlier``: the requests of the measured phases; those still in the
    limiter's window when the phase ends shrink what may be served (F7).
    """
    words = query_words(settings.seed + 2)

    def params(n: int) -> list[tuple[str, str]]:
        word = words[n % len(words)]
        if n % 2 == 0:
            return [("q", word)]
        return [("q", word), ("facet", "type"), ("facet", "subject")]

    outcomes = closed_loop(
        base,
        clients=settings.overload_clients,
        seconds=settings.overload_seconds,
        path="/v1/search",
        params_for=params,
    )
    ended = time.perf_counter()
    # When it was due is at most when the limiter counted it: a request of
    # the window may be left out, never one outside it counted.
    prior = sum(
        1 for s in earlier or [] if s.status not in REFUSALS and s.at > ended - QUOTA_WINDOW_SECONDS
    )
    found = summarize(
        outcomes,
        seconds=settings.overload_seconds,
        clients=settings.overload_clients,
        quota=settings.quota(),
        window=QUOTA_WINDOW_SECONDS,
        prior=prior,
    )
    try:
        with httpx.Client(base_url=base, timeout=10.0) as client:
            alive = client.get("/v1/livez").status_code == 200
    except httpx.HTTPError:
        alive = False
    found["alive_after"] = alive
    found["checks"]["alive_after"] = alive
    found["ok"] = found["ok"] and alive
    return found


def peak_memory_kib(pid: int) -> int | None:
    status = Path(f"/proc/{pid}/status")
    if not status.exists():
        return None
    for line in status.read_text(encoding="ascii", errors="replace").splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1])
    return None


def _drop_os_caches() -> bool:
    try:
        subprocess.run(["sync"], check=True)  # noqa: S607 - coreutils
        Path("/proc/sys/vm/drop_caches").write_text("3\n", encoding="ascii")
    except (OSError, subprocess.CalledProcessError):
        return False
    return True


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def environment(settings: BenchSettings) -> dict[str, Any]:
    mem_total = None
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        first = meminfo.read_text(encoding="ascii", errors="replace").splitlines()[0]
        mem_total = int(first.split()[1])
    return {
        "label": settings.label,
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(),
        "cpus": os.cpu_count(),
        "memory_kib": mem_total,
        "records": settings.records,
        "seed": settings.seed,
        "rate_per_second": settings.rate,
        "duration_seconds": settings.duration,
        "cold_requests": settings.cold_requests,
        "drop_caches_requested": settings.drop_caches,
        "os_cache_dropped": False,
        "overload_seconds": settings.overload_seconds,
        "overload_clients": settings.overload_clients,
        "config": bench_config(settings.rate, settings.quota()),
    }


def verdict(warm: dict[str, Any]) -> dict[str, Any]:
    simple, faceted = warm["simple"], warm["faceted"]
    total = simple["requests"] + faceted["requests"]
    errors = simple["errors"] + faceted["errors"]
    rate = errors / total if total else 0.0
    return {
        "simple_p95": _meets(simple["p95_ms"], SIMPLE_P95_TARGET_MS),
        "faceted_p95": _meets(faceted["p95_ms"], FACETED_P95_TARGET_MS),
        "error_rate": round(rate, 4),
        "error_rate_ok": rate < ERROR_RATE_TARGET,
    }


def _meets(value: float | None, target: float) -> dict[str, Any]:
    return {"value_ms": value, "target_ms": target, "ok": value is not None and value <= target}


def assess(report: dict[str, Any]) -> dict[str, Any]:
    """Every proposed target of §15.1 and the derived budgets (lot L8-a).

    ``met`` is true only when each check passed: an unknown value (no
    request in a phase, no peak memory read) is a miss, never a pass.
    """
    warm = report["warm"]
    found = verdict(warm)
    sent = warm["simple"]["requests"] + warm["faceted"]["requests"]
    late = int(warm.get("late_starts", 0))
    found["load_held"] = {
        "late_starts": late,
        "requests": sent,
        "ok": sent > 0 and late <= LATE_START_TOLERANCE * sent,
    }
    peak = report.get("server_peak_memory_kib")
    found["memory"] = {
        "peak_kib": peak,
        "budget_kib": MEMORY_BUDGET_KIB,
        "basis": BUDGET_BASIS,
        "ok": peak is not None and peak <= MEMORY_BUDGET_KIB,
    }
    size = report["load"].get("store_bytes")
    found["store"] = {
        "bytes": size,
        "budget_bytes": STORE_BUDGET_BYTES,
        "basis": BUDGET_BASIS,
        "ok": size is not None and size <= STORE_BUDGET_BYTES,
    }
    # Enough warm requests of each kind for a p95 (review finding F6).
    env = report.get("environment", {})
    rate = env.get("rate_per_second")
    required = (
        max(MIN_WARM_PER_KIND, math.ceil(float(rate) * WARM_SAMPLE_SECONDS)) if rate else None
    )
    simple_n, faceted_n = warm["simple"]["requests"], warm["faceted"]["requests"]
    found["scale"] = {
        "required_per_kind": required,
        "simple": simple_n,
        "faceted": faceted_n,
        "ok": required is not None and min(simple_n, faceted_n) >= required,
    }
    # A cold phase asked on a dropped OS cache ran on one (F6).
    asked = bool(env.get("drop_caches_requested", False))
    dropped = bool(env.get("os_cache_dropped", False))
    found["os_cache"] = {"requested": asked, "dropped": dropped, "ok": dropped or not asked}
    checks = [
        found["scale"]["ok"],
        found["os_cache"]["ok"],
        found["simple_p95"]["ok"],
        found["faceted_p95"]["ok"],
        found["error_rate_ok"],
        found["load_held"]["ok"],
        found["memory"]["ok"],
        found["store"]["ok"],
    ]
    if "overload" in report:
        # Only when the phase ran (lot L8-b): the workflows always run it.
        found["overload"] = {"ok": bool(report["overload"]["ok"])}
        checks.append(found["overload"]["ok"])
    found["met"] = all(checks)
    return found


def run(settings: BenchSettings) -> dict[str, Any]:
    report: dict[str, Any] = {"environment": environment(settings)}
    report["load"] = load(settings)
    if settings.drop_caches:
        report["environment"]["os_cache_dropped"] = _drop_os_caches()
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    server = start_server(settings.home, port)
    try:
        report["start_seconds"] = round(
            wait_ready(base, server, READY_TIMEOUT_SECONDS, server_log(settings.home)), 2
        )
        cold = drive(base, rate=settings.rate, count=settings.cold_requests, seed=settings.seed)
        warm = drive(
            base,
            rate=settings.rate,
            count=max(1, int(settings.rate * settings.duration)),
            seed=settings.seed + 1,
        )
        report["cold"] = {k: cold.summary(k) for k in ("simple", "faceted")}
        report["warm"] = {k: warm.summary(k) for k in ("simple", "faceted")}
        report["cold"]["late_starts"] = cold.late_starts
        report["warm"]["late_starts"] = warm.late_starts
        if settings.overload_seconds > 0:
            report["overload"] = overload(base, settings, cold.samples + warm.samples)
        report["server_peak_memory_kib"] = peak_memory_kib(server.pid)
    finally:
        server.terminate()
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
    report["verdict"] = assess(report)
    return report


def markdown(report: dict[str, Any]) -> str:
    env, load_ = report["environment"], report["load"]
    lines = [
        "# Silene performance report — own store (decision I-14)",
        "",
        f"> **{env['label']}.** A measurement on this machine only; spec V1 §15.1"
        " asks for the reference workstation, which stays a human step (L8).",
        "",
        "## Environment",
        "",
        f"- Python {env['python']}, SQLite {env['sqlite']}, {env['platform']}",
        f"- {env['cpus']} CPUs, {env['memory_kib']} KiB of memory",
        f"- Corpus: {env['records']} synthetic records, seed {env['seed']}",
        f"- Load: {env['rate_per_second']} requests/s for {env['duration_seconds']} s,"
        f" {env['cold_requests']} cold requests first;"
        f" OS cache dropped: {env['os_cache_dropped']}",
        "",
        "## Load into the store",
        "",
        f"- {load_['records']} records in {load_['seconds']} s"
        f" ({load_['records_per_second']} records/s)",
        f"- Store size: {load_['store_bytes']} bytes; record JSON median"
        f" {load_['record_bytes_median']} bytes, p95 {load_['record_bytes_p95']} bytes",
        f"- Server ready in {report.get('start_seconds')} s;"
        f" peak memory {report.get('server_peak_memory_kib')} KiB",
        "",
        "## Latency (ms)",
        "",
        "| Phase | Search | Requests | Errors | p50 | p95 | p99 | max |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for phase in ("cold", "warm"):
        for kind in ("simple", "faceted"):
            s = report[phase][kind]
            lines.append(
                f"| {phase} | {kind} | {s['requests']} | {s['errors']} | {s['p50_ms']} |"
                f" {s['p95_ms']} | {s['p99_ms']} | {s['max_ms']} |"
            )
    lines += [
        "",
        "Latency counts from when each request was due (no coordinated omission);"
        f" requests started late: cold {report['cold'].get('late_starts')},"
        f" warm {report['warm'].get('late_starts')}.",
    ]
    v = report["verdict"]

    def said(ok: bool) -> str:
        return "met" if ok else "NOT met"

    lines += [
        "",
        "## Against the proposed V1 targets (warm)",
        "",
        f"- Warm requests of each kind ≥ {v['scale']['required_per_kind']}"
        f" ({WARM_SAMPLE_SECONDS:.0f} s at the rate): simple {v['scale']['simple']},"
        f" faceted {v['scale']['faceted']} — {said(v['scale']['ok'])}",
        f"- OS cache dropped as asked (asked: {v['os_cache']['requested']},"
        f" dropped: {v['os_cache']['dropped']}) — {said(v['os_cache']['ok'])}",
        f"- Simple search p95 ≤ {v['simple_p95']['target_ms']:.0f} ms:"
        f" {v['simple_p95']['value_ms']} ms — {said(v['simple_p95']['ok'])}",
        f"- Search with facets p95 ≤ {v['faceted_p95']['target_ms']:.0f} ms:"
        f" {v['faceted_p95']['value_ms']} ms — {said(v['faceted_p95']['ok'])}",
        f"- Unexpected errors < {ERROR_RATE_TARGET:.0%}: {v['error_rate']:.2%} —"
        f" {said(v['error_rate_ok'])}",
        f"- Load held (requests started late: {v['load_held']['late_starts']} of"
        f" {v['load_held']['requests']}, at most {LATE_START_TOLERANCE:.0%}) —"
        f" {said(v['load_held']['ok'])}",
        f"- Peak memory ≤ {v['memory']['budget_kib']} KiB (a quarter of the reference"
        f" machine's 8 GiB; {BUDGET_BASIS}): {v['memory']['peak_kib']} KiB —"
        f" {said(v['memory']['ok'])}",
        f"- Store size ≤ {v['store']['budget_bytes']} bytes (three times in the reference"
        f" machine's 10 GiB free; {BUDGET_BASIS}): {v['store']['bytes']} bytes —"
        f" {said(v['store']['ok'])}",
        "",
    ]
    if "overload" in report:
        o = report["overload"]
        lines += [
            "## Overload (lot L8-b)",
            "",
            f"- {o['clients']} clients in a closed loop for {o['seconds']} s, public quota"
            f" {o['quota']} per {o['window_seconds']} s, of which {o['prior_in_window']}"
            " taken by the measured phases still in the window",
            f"- {o['requests']} answers ({o['answered_per_second']} per second): {o['served']}"
            f" served, {o['refused']} refused, {o['unexpected']} unexpected;"
            f" statuses {o['statuses']}",
            f"- p95 served {o['served_p95_ms']} ms (at most {o['served_p95_target_ms']:.0f}),"
            f" refused {o['refused_p95_ms']} ms (at most {o['refused_p95_target_ms']:.0f});"
            f" refusals without Retry-After: {o['refusals_without_retry_after']}",
            f"- Checks: {o['checks']} — {said(o['ok'])}",
            "",
        ]
    lines += [
        f"**Verdict: {'all targets met' if v['met'] else 'a target is NOT met'}.**",
        "",
    ]
    return "\n".join(lines)


def write_report(report: dict[str, Any], out: Path) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    as_json = out / "perf-report.json"
    as_md = out / "perf-report.md"
    as_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    as_md.write_text(markdown(report), encoding="utf-8")
    return as_json, as_md
