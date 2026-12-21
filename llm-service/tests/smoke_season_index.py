"""Standalone retrieval check using a cached MiniLM model and temporary Chroma."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


def run(root):
    # Isolate settings from local .env files and persistent collections.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.chdir(root)
    os.environ.update(
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", ANONYMIZED_TELEMETRY="False",
        FPL_SEASON="2026-27", SCRAPED_DATA_PATH=str(root / "articles"),
        VECTOR_DB_PATH=str(root / "vectors"), COLLECTION_NAME="smoke_articles",
        LLM_API_PROVIDER="", LLM_API_KEY="", EMBEDDING_MODEL_NAME="all-MiniLM-L6-v2",
    )
    from app.core.ingestion import ingest_scraped_articles
    from app.core.rag import RAGPipeline

    for season, week in [("2025-26", 11), ("2026-27", 15), ("2026-27", 16)]:
        folder = root / "articles" / season / f"gw{week}"
        folder.mkdir(parents=True)
        (folder / "picks.md").write_text(f"""---
season: {season}
gameweek: {week}
title: Example captain picks
source: Test
url: https://example.org/{season}/{week}
category: captaincy
scraped_at: 2026-12-12T12:30:00Z
---
The captain has a favourable home fixture this week. The forward is expected to start and takes penalties for the home team.
""")
    assert ingest_scraped_articles() == 2
    assert ingest_scraped_articles() == 2
    rag = RAGPipeline()
    assert rag.vector_store.get_count() == 2
    hits = rag.retrieve_context("Who should I captain?", top_k=2)
    assert {hit["metadata"]["gameweek"] for hit in hits} == {15, 16}
    filtered = rag.retrieve_context("Captain", category="captaincy", gameweek=15, top_k=1)
    assert filtered[0]["metadata"]["url"] == "https://example.org/2026-27/15"
    assert not rag.retrieve_context("Captain", gameweek=11, top_k=1)
    print("Verified repeated imports, season isolation, gameweek filtering and source URLs.")


if __name__ == "__main__":
    previous = Path.cwd()
    with TemporaryDirectory() as directory:
        try:
            run(Path(directory))
        finally:
            os.chdir(previous)
