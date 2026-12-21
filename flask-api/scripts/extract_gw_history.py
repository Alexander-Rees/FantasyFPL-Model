#!/usr/bin/env python3
"""Extract current-season GW facts keyed by fpl_id (not name).

Live FPL is for local / make season-refresh only — unit tests pass fixtures.

Usage (from flask-api/):
    python scripts/extract_gw_history.py
    python scripts/extract_gw_history.py --max-players 20
    python scripts/extract_gw_history.py --from-cache-only
"""

import argparse
import json
import logging
import os
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from fpl_season import CURRENT_SEASON  # noqa: E402
from history_extract import (  # noqa: E402
    default_facts_path,
    extract_facts,
    fetch_bootstrap,
    write_facts_csv,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def load_summaries_dir(path):
    summaries = {}
    for file_path in Path(path).glob("*.json"):
        with file_path.open() as handle:
            summaries[int(file_path.stem)] = json.load(handle)
    return summaries


def main(argv=None):
    parser = argparse.ArgumentParser(description="Extract fpl_id-keyed GW history")
    parser.add_argument("--output", default=str(default_facts_path()))
    parser.add_argument("--cache-dir", default=f"data/cache/{CURRENT_SEASON}/element-summary")
    parser.add_argument("--fixture-bootstrap", default=None)
    parser.add_argument("--fixture-summaries-dir", default=None)
    parser.add_argument("--max-players", type=int, default=None)
    parser.add_argument("--from-cache-only", action="store_true")
    parser.add_argument("--sleep", type=float, default=0.15)
    args = parser.parse_args(argv)

    if args.fixture_bootstrap:
        with open(args.fixture_bootstrap) as handle:
            bootstrap = json.load(handle)
        summaries = load_summaries_dir(args.fixture_summaries_dir) if args.fixture_summaries_dir else {}
        rows = extract_facts(
            bootstrap,
            summaries_by_id=summaries,
            season=CURRENT_SEASON,
        )
    else:
        if args.from_cache_only and not Path(args.cache_dir).exists():
            logger.error("Cache dir missing and --from-cache-only set")
            return 1
        bootstrap = fetch_bootstrap()
        rows = extract_facts(
            bootstrap,
            season=CURRENT_SEASON,
            cache_dir=args.cache_dir,
            sleep_s=0 if args.from_cache_only else args.sleep,
            max_players=args.max_players,
            cache_only=args.from_cache_only,
        )

    if not rows:
        logger.error("No GW facts extracted")
        return 1
    dest = write_facts_csv(rows, args.output)
    logger.info("Wrote %s rows to %s", len(rows), dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
