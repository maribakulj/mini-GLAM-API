"""``python -m app.perf``: load, serve and measure Silene's own store (I-14)."""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from app.perf.bench import CI_LABEL, BenchSettings, run, verdict, write_report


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
        "--enforce", action="store_true", help="exit 1 when a proposed target is missed"
    )
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="silene-perf-") as scratch:
        home = args.home or Path(scratch)
        report = run(
            BenchSettings(
                home=home,
                records=args.records,
                seed=args.seed,
                rate=args.rate,
                duration=args.duration,
                cold_requests=args.cold_requests,
                label=args.label,
                drop_caches=args.drop_caches,
            )
        )
    as_json, as_md = write_report(report, args.out)
    print(as_md.read_text(encoding="utf-8"))
    print(f"wrote {as_json} and {as_md}")
    checks = verdict(report["warm"])
    met = checks["simple_p95"]["ok"] and checks["faceted_p95"]["ok"] and checks["error_rate_ok"]
    return 0 if met or not args.enforce else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
