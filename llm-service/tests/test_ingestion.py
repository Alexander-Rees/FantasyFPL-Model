"""Compatibility entry point for the weekly workflow. Never reset live collections."""
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.core.ingestion import ingest_scraped_articles

    count = ingest_scraped_articles()
    if not count:
        raise SystemExit("No eligible current-season articles found")
    print(f"Indexed {count} chunks")
