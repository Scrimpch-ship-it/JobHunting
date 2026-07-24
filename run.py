"""Pipeline entry point: fetch -> match -> digest.

Usage:
    python run.py --once             Run the full pipeline once and exit.
    python run.py --schedule         Run now, then on a daily schedule (blocks).
    python run.py --schedule --at 07:30
    python run.py --fetch-only       Fetch + store, skip digest.
    python run.py --digest-only      Regenerate/send digest from existing data.

Designed to run on your own machine. For unattended running, prefer a single
`--once` invocation driven by cron / Task Scheduler (see README) rather than
leaving `--schedule` running, but both work.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

import yaml
from dotenv import load_dotenv

import storage
import matcher
from digest import generate_digest
from fetchers import build_fetchers

CONFIG_PATH = Path(__file__).resolve().parent / "config.yaml"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("run")


def load_config(path: Path = CONFIG_PATH) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def run_pipeline(config: dict, *, do_digest: bool = True) -> None:
    """One full pass: fetch every source, store, score, (optionally) digest."""
    storage.init_db()

    fetchers = build_fetchers(config)
    if not fetchers:
        log.warning(
            "No sources active. Add API keys to .env or enable regional "
            "sources in config.yaml."
        )

    all_jobs = []
    for fetcher in fetchers:
        jobs = fetcher.safe_fetch()  # never raises; logs + returns [] on error
        all_jobs.extend(jobs)

    if all_jobs:
        stats = storage.save_jobs(all_jobs)
        log.info(
            "Stored jobs: %d new, %d updated (%d fetched total)",
            stats["new"], stats["updated"], len(all_jobs),
        )
    else:
        log.info("No jobs fetched this run.")

    scored = matcher.score_all(config)
    log.info("Scored %d job(s) in the database.", scored)

    if do_digest:
        generate_digest(config)


def schedule_loop(config: dict, at_time: str) -> None:
    """Run once now, then every day at ``at_time`` (HH:MM). Blocks."""
    try:
        import schedule
    except ImportError:
        log.error("The 'schedule' package is required for --schedule. "
                  "Install it: pip install schedule")
        sys.exit(1)

    log.info("Running initial pass now, then daily at %s. Ctrl-C to stop.", at_time)
    run_pipeline(config)

    schedule.every().day.at(at_time).do(run_pipeline, config)
    while True:
        schedule.run_pending()
        time.sleep(30)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Personal job aggregator")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true",
                      help="Fetch, match, generate digest, then exit.")
    mode.add_argument("--schedule", action="store_true",
                      help="Run now, then daily (blocks). Use --at to set time.")
    mode.add_argument("--fetch-only", action="store_true",
                      help="Fetch + match only; skip the digest.")
    mode.add_argument("--digest-only", action="store_true",
                      help="Regenerate/send the digest from existing data.")
    parser.add_argument("--at", default="07:30", metavar="HH:MM",
                        help="Time of day for --schedule (default 07:30).")
    args = parser.parse_args(argv)

    load_dotenv()
    config = load_config()

    if args.schedule:
        schedule_loop(config, args.at)
    elif args.fetch_only:
        run_pipeline(config, do_digest=False)
    elif args.digest_only:
        storage.init_db()
        generate_digest(config)
    else:
        # Default (and --once): full single pass.
        run_pipeline(config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
