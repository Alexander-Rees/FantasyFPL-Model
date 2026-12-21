"""
Document Ingestion - Load scraped articles into vector store
"""
from pathlib import Path
from app.core.corpus import collection_name
import logging
from datetime import datetime
import hashlib


logger = logging.getLogger(__name__)


def parse_markdown_frontmatter(content: str) -> tuple[dict, str]:
    """
    Parse YAML frontmatter from markdown
    
    Args:
        content: Markdown content with frontmatter
        
    Returns:
        Tuple of (metadata dict, content without frontmatter)
    """
    metadata = {}
    
    # Check for frontmatter
    if not content.startswith('---'):
        return metadata, content
    
    # Split frontmatter and content
    parts = content.split('---', 2)
    if len(parts) < 3:
        return metadata, content
    
    frontmatter = parts[1].strip()
    content_body = parts[2].strip()
    
    # Parse frontmatter (simple key: value parsing)
    for line in frontmatter.split('\n'):
        if ':' in line:
            key, value = line.split(':', 1)
            metadata[key.strip()] = value.strip()
    
    return metadata, content_body


def chunk_text(text: str, chunk_size: int = None, overlap: int = None) -> list[str]:
    """
    Split text into overlapping chunks
    
    Args:
        text: Text to chunk
        chunk_size: Target chunk size in words
        overlap: Overlap size in words
        
    Returns:
        List of text chunks
    """
    if chunk_size is None or overlap is None:
        from app.core.config import settings
        chunk_size = settings.CHUNK_SIZE if chunk_size is None else chunk_size
        overlap = settings.CHUNK_OVERLAP if overlap is None else overlap
    if not 0 <= overlap < chunk_size:
        raise ValueError("Expected 0 <= overlap < chunk size")

    # Split into words
    words = text.split()
    
    if len(words) <= chunk_size:
        return [text]
    
    chunks = []
    start = 0
    
    while start < len(words):
        end = start + chunk_size
        chunk = ' '.join(words[start:end])
        chunks.append(chunk)
        if end >= len(words):
            break
        start = end - overlap
    
    return chunks


def article_chunks(root, season, gameweek, chunk_size, overlap):
    """Read only explicitly season-stamped documents. Legacy files stay untouched."""
    collection_name("fpl_articles", season)
    season_dir = Path(root) / season
    files = season_dir.glob("gw*/*.md") if gameweek is None else (season_dir / f"gw{gameweek}").glob("*.md")
    for path in sorted(files):
        metadata, body = parse_markdown_frontmatter(path.read_text(encoding="utf-8"))
        if metadata.get("season") != season or len(body) < 100:
            continue
        try:
            gw = int(metadata["gameweek"])
            if not 1 <= gw <= 38 or path.parent.name != f"gw{gw}":
                raise ValueError("Gameweek mismatch")
            datetime.fromisoformat(metadata["scraped_at"].replace("Z", "+00:00"))
            if not all(metadata.get(k) for k in ("url", "source", "title", "category")):
                raise ValueError("Missing source fields")
        except (ValueError, KeyError) as exc:
            logger.warning("Skipping %s: %s", path, exc)
            continue
        chunks = chunk_text(body, chunk_size, overlap)
        for index, text in enumerate(chunks):
            key = f"{season}:{gw}:{metadata['url']}:{index}"
            yield hashlib.sha256(key.encode()).hexdigest(), text, {
                **metadata, "gameweek": gw, "file_path": str(path.relative_to(root)),
                "chunk_index": index, "total_chunks": len(chunks),
            }


def ingest_scraped_articles(reset=False, gameweek=None):
    from app.core.config import settings
    from app.models.vector_store import get_vector_store

    rows = {key: (text, meta) for key, text, meta in article_chunks(
        settings.SCRAPED_DATA_PATH, settings.FPL_SEASON, gameweek,
        settings.CHUNK_SIZE, settings.CHUNK_OVERLAP,
    )}
    if not rows:
        logger.warning("No eligible articles found for %s", settings.FPL_SEASON)
        return 0
    store = get_vector_store()
    store.initialize()
    if reset:
        if gameweek is not None:
            raise ValueError("Cannot reset the season from a single gameweek")
        store.reset()
    documents, metadata = zip(*rows.values())
    store.add_documents(list(documents), list(metadata), list(rows))
    return len(rows)


def ingest_gameweek_articles(gameweek: int) -> int:
    return ingest_scraped_articles(gameweek=gameweek)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Upsert current season articles")
    parser.add_argument("--gameweek", type=int, choices=range(1, 39))
    args = parser.parse_args()
    count = ingest_scraped_articles(gameweek=args.gameweek)
    if not count:
        raise SystemExit("No eligible articles found")
    print(f"Indexed {count} chunks")
