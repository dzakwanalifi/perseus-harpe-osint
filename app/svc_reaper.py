"""Service 6: Lease Reaper & Live Queue Monitor (crash recovery for resumable execution)."""

from __future__ import annotations

import argparse
import time

from app.config import get_settings
from app.queue_db import get_stats, init_db, reap_stale_leases


def run_once() -> None:
    s = get_settings()
    init_db(s.db_path)
    reaped = reap_stale_leases(s.db_path, timeout_minutes=s.lease_timeout_min)
    st = get_stats(s.db_path)
    print(f"[svc_reaper] reaped={reaped} stats={st}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=30)
    args = parser.parse_args()

    while True:
        run_once()
        if args.once:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
