"""``python -m app.perf``: load, serve and measure Silene's own store (I-14)."""

from __future__ import annotations

import argparse
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from app.perf.bench import (
    CI_LABEL,
    QUOTA_WINDOW_SECONDS,
    SPEC_RATE_PER_SECOND,
    BenchSettings,
    measured_in_window,
    run,
    write_report,
)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.perf", description=__doc__)
    parser.add_argument("--records", type=int, default=250_000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--rate", type=float, default=5.0, help="requests per second")
    parser.add_argument("--duration", type=float, default=600.0, help="warm phase, seconds")
    parser.add_argument("--cold-requests", type=int, default=50)
    parser.add_argument("--out", type=Path, default=Path("perf-report"))
    parser.add_argument("--home", type=Path, help="a fresh SILENE_HOME (default: temporary)")
    parser.add_argument("--label", default=CI_LABEL, help="what machine this is")
    parser.add_argument("--drop-caches", action="store_true", help="empty the OS cache (root)")
    parser.add_argument(
        "--enforce", action="store_true", help="exit 1 when a target or budget is missed"
    )
    parser.add_argument(
        "--public-quota",
        type=int,
        help="public requests a minute (default: four times the rate)",
    )
    parser.add_argument(
        "--overload-seconds",
        type=float,
        default=0.0,
        help="closed-loop phase past the quota, under a minute (0: not run)",
    )
    parser.add_argument("--overload-clients", type=int, default=16)
    args = parser.parse_args(argv)
    settings = BenchSettings(
        home=Path("."),
        records=args.records,
        seed=args.seed,
        rate=args.rate,
        duration=args.duration,
        cold_requests=args.cold_requests,
        label=args.label,
        drop_caches=args.drop_caches,
        public_quota=args.public_quota,
        overload_seconds=args.overload_seconds,
        overload_clients=args.overload_clients,
    )
    # Explicit refusals (lot L8-b): a quota the measured phases reach would
    # measure 429s, not latency; an overload as long as the window cannot
    # bound what it serves.
    if measured_in_window(settings) >= settings.quota():
        parser.error(
            f"--public-quota {settings.quota()} is reached by the measured phases"
            f" ({measured_in_window(settings)} requests in one minute)"
        )
    if args.enforce and args.rate < SPEC_RATE_PER_SECOND:
        # A verdict at a lower rate than the spec's proves less than it says
        # (second review of L8, F5).
        parser.error(f"--enforce needs --rate {SPEC_RATE_PER_SECOND:g} at least (spec V1 §15.1)")
    if not 0 <= args.overload_seconds < QUOTA_WINDOW_SECONDS:
        parser.error(f"--overload-seconds must be under {QUOTA_WINDOW_SECONDS}")
    if args.overload_clients < 1:
        parser.error("--overload-clients must be at least 1")

    with tempfile.TemporaryDirectory(prefix="silene-perf-") as scratch:
        home = args.home or Path(scratch)
        report = run(replace(settings, home=home))
    as_json, as_md = write_report(report, args.out)
    print(as_md.read_text(encoding="utf-8"))
    print(f"wrote {as_json} and {as_md}")
    # Every target of §15.1 and the derived budgets (lot L8-a).
    return 0 if report["verdict"]["met"] or not args.enforce else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
