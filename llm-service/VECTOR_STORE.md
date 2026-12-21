# Refreshing the article index

Run from `llm-service` with its Python dependencies installed. Use the same
`FPL_SEASON` in the scraper, ingestion command and serving process.

```sh
export FPL_SEASON=2026-27
python scraper/weekly_scraper.py --no-db
python -m app.core.ingestion
```

The scraper detects the current gameweek. Pass `--gameweek 15` to both commands
to target one week. Omit `--no-db` only when the article metadata database is
configured. The first embedding run may download the configured model.

Only stamped Markdown under `scraper/data/raw/scraped/2026-27/gw*/` enters
`fpl_articles_2026_27`. Old collections and legacy files are left alone.
Each article is split into overlapping passages. The embedding model maps
each passage and question to vectors, and Chroma retrieves nearby passages.
Try `GET /api/v1/retrieve?query=captain&gameweek=15&top_k=3` and inspect source
URLs and dates. Without a gameweek filter, all indexed weeks this season qualify.

Upserts reuse IDs based on season, week, URL and chunk position. To remove
withdrawn articles or leftover chunks after text shrinks, build a clean index
by setting a fresh `COLLECTION_NAME` prefix before ingestion. Verify retrieval
with that prefix before switching service instances. Roll back by restoring
the previous prefix. The service and ingestion must share the persisted
vector directory. A CI runner's local database is temporary.

Offline checks from this folder use
`python -m unittest discover -s tests -p test_corpus_offline.py`.

For a real Chroma check with temporary sample articles, run
`python tests/smoke_season_index.py` with the service dependencies and cached
`all-MiniLM-L6-v2` model. This runs offline, verifies repeated upserts and
week filtering, and leaves the configured article collection alone.

Compose mounts `llm-service/data/season_index` at `/app/data/vector_db`.
Set `VECTOR_DB_PATH=data/season_index` for the equivalent local CLI.
For a dedicated kind cluster, copy only the season folder and run ingestion
on the single assistant replica so it writes to the serving PVC. Run these
commands from `llm-service` after scraping.

```sh
kubectl -n fpl exec deploy/llm-service -- mkdir -p /app/scraper/data/raw/scraped
tar -C scraper/data/raw/scraped -cf - 2026-27 | kubectl -n fpl exec -i deploy/llm-service -- tar -C /app/scraper/data/raw/scraped -xf -
kubectl -n fpl exec deploy/llm-service -- python -m app.core.ingestion
kubectl -n fpl rollout restart deploy/llm-service
```
