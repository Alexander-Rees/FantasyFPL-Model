"""Run without Chroma, a network connection or model downloads."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.core.corpus import collection_name, metadata_filter
from app.core.ingestion import article_chunks, chunk_text


class CorpusTests(unittest.TestCase):
    def test_scope(self):
        self.assertEqual(collection_name("fpl_articles", "2026-27"), "fpl_articles_2026_27")
        with self.assertRaises(ValueError):
            collection_name("fpl_articles", "../")
        self.assertEqual(metadata_filter("2026-27", "transfers", 12), {"$and": [
            {"season": "2026-27"}, {"category": "transfers"}, {"gameweek": 12},
        ]})
        self.assertEqual(metadata_filter("2026-27"), {"season": "2026-27"})

    def test_overlap(self):
        self.assertEqual(chunk_text("a b c d e", 3, 1), ["a b c", "c d e"])
        with self.assertRaises(ValueError):
            chunk_text("a b c d", 3, 3)

    def test_season_and_week_boundaries(self):
        with TemporaryDirectory() as root:
            folder = Path(root) / "2026-27" / "gw15"
            folder.mkdir(parents=True)
            content = """---
season: 2026-27
gameweek: 15
title: Captain picks
source: Scout
url: https://example.org/picks
category: captaincy
scraped_at: 2026-12-12T12:30:00Z
---
""" + "article " * 40
            (folder / "valid.md").write_text(content)
            (folder / "old.md").write_text(content.replace("2026-27", "2025-26"))
            (folder / "other.md").write_text(content.replace("gameweek: 15", "gameweek: 14"))
            (folder / "legacy.md").write_text(content.replace("season: 2026-27", ""))
            (Path(root) / "unscoped.md").write_text(content)
            rows = list(article_chunks(root, "2026-27", None, 30, 5))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows, list(article_chunks(root, "2026-27", 15, 30, 5)))
            self.assertEqual([], list(article_chunks(root, "2026-27", 14, 30, 5)))
            self.assertEqual(rows[0][2]["gameweek"], 15)
            self.assertEqual(rows[0][2]["season"], "2026-27")
