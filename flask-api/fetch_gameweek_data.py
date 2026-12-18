"""Backward-compatible wrapper. Prefer scripts/extract_gw_history.py."""

import logging
import sys

from fpl_season import CURRENT_SEASON
from history_extract import default_facts_path, extract_facts, fetch_bootstrap, write_facts_csv

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def main():
    bootstrap = fetch_bootstrap()
    rows = extract_facts(bootstrap, season=CURRENT_SEASON, cache_dir="data/cache/element-summary")
    if not rows:
        logger.error("No GW facts extracted")
        return 1
    dest = write_facts_csv(rows, default_facts_path())
    logger.info("Wrote %s rows to %s", len(rows), dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
