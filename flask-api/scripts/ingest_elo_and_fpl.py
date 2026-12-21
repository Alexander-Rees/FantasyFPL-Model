#!/usr/bin/env python3
"""
Bootstrap UPSERT of current-season players (source of truth: FPL elements + teams).

Identity: season + fpl_id. Elo merge is optional and must not block ingest.

Usage (from flask-api/):
    python scripts/ingest_elo_and_fpl.py
"""

import logging
import os
import sys

import pandas as pd
import psycopg2
import requests
from psycopg2 import Error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from fpl_season import CURRENT_SEASON  # noqa: E402
from ingest_core import map_bootstrap_players, upsert_tuple  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD"),
    "database": os.getenv("DB_NAME", "postgres"),
    "port": int(os.getenv("DB_PORT", "5432")),
}

FPL_BASE_URL = "https://fantasy.premierleague.com/api"
ELO_DATA_PATH = os.getenv("ELO_DATA_PATH", "../temp-elo-data/data")


def get_db_connection():
    if not DB_CONFIG["password"]:
        raise ValueError("DB_PASSWORD is required but not set")
    connection = psycopg2.connect(
        host=DB_CONFIG["host"],
        port=DB_CONFIG["port"],
        user=DB_CONFIG["user"],
        password=DB_CONFIG["password"],
        database=DB_CONFIG["database"],
        sslmode=os.getenv("DB_SSLMODE", "prefer"),
        connect_timeout=10,
        keepalives=1,
        keepalives_idle=30,
        keepalives_interval=10,
        keepalives_count=5,
    )
    logger.info("Connected to PostgreSQL %s:%s/%s", DB_CONFIG["host"], DB_CONFIG["port"], DB_CONFIG["database"])
    return connection


def fetch_bootstrap():
    logger.info("Fetching bootstrap-static (season=%s)...", CURRENT_SEASON)
    response = requests.get(f"{FPL_BASE_URL}/bootstrap-static/", timeout=30)
    response.raise_for_status()
    return response.json()


def load_elo_data():
    """Optional. Returns None if the Elo checkout is missing or unreadable."""
    try:
        if not os.path.exists(ELO_DATA_PATH):
            logger.info("Elo path missing (%s) — continuing without Elo", ELO_DATA_PATH)
            return None
        season_dirs = [
            item
            for item in os.listdir(ELO_DATA_PATH)
            if os.path.isdir(os.path.join(ELO_DATA_PATH, item)) and item.startswith("20")
        ]
        if not season_dirs:
            logger.info("No Elo season directories — continuing without Elo")
            return None
        latest_season = sorted(season_dirs)[-1]
        season_path = os.path.join(ELO_DATA_PATH, latest_season)
        playerstats_file = os.path.join(season_path, "playerstats.csv")
        players_file = os.path.join(season_path, "players.csv")
        if os.path.exists(playerstats_file):
            elo_df = pd.read_csv(playerstats_file)
            if "id" in elo_df.columns:
                elo_df = elo_df.rename(columns={"id": "player_code"})
        elif os.path.exists(players_file):
            elo_df = pd.read_csv(players_file)
        else:
            logger.info("No Elo CSV found — continuing without Elo")
            return None
        logger.info("Loaded %s Elo rows from %s (not persisted; optional only)", len(elo_df), latest_season)
        return elo_df
    except Exception as exc:
        logger.warning("Elo load failed (non-blocking): %s", exc)
        return None


def update_database(players):
    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor()
        upsert_query = """
        INSERT INTO player (name, position, team, fpl_id, value, total_points, weekly_points, season)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (fpl_id) DO UPDATE SET
            name = EXCLUDED.name,
            position = EXCLUDED.position,
            team = EXCLUDED.team,
            value = EXCLUDED.value,
            total_points = EXCLUDED.total_points,
            weekly_points = EXCLUDED.weekly_points,
            season = EXCLUDED.season
        """
        player_data = [upsert_tuple(player) for player in players]
        batch_size = 100
        for i in range(0, len(player_data), batch_size):
            cursor.executemany(upsert_query, player_data[i : i + batch_size])
        connection.commit()
        logger.info("Upserted %s players for season %s (fpl_id identity)", len(player_data), CURRENT_SEASON)
    except Error as exc:
        logger.error("Database error: %s", exc)
        if connection:
            connection.rollback()
        raise
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


def main():
    try:
        if not DB_CONFIG["password"]:
            logger.error("DB_PASSWORD environment variable is required")
            sys.exit(1)
        bootstrap = fetch_bootstrap()
        players = map_bootstrap_players(bootstrap, season=CURRENT_SEASON)
        load_elo_data()  # optional, never blocks
        update_database(players)
        logger.info("Data ingestion completed successfully!")
    except Exception as exc:
        logger.error("Ingestion failed: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
