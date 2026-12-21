"""Score current bootstrap players and write predicted_points by fpl_id."""

from contextlib import closing
import json
import logging
import math
import os

import joblib
import pandas as pd
import psycopg2
import requests

from features import FEATURE_COLUMNS, add_serve_features, encode_categoricals
from fpl_season import CURRENT_SEASON, DEFAULT_MODEL_VERSION, model_paths
from ingest_core import map_bootstrap_players

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

FPL_URL = "https://fantasy.premierleague.com/api/bootstrap-static/"


def fetch_bootstrap():
    response = requests.get(FPL_URL, timeout=30)
    response.raise_for_status()
    return response.json()


def bootstrap_to_score_frame(bootstrap, season=None):
    """Build a scoring frame keyed by fpl_id from bootstrap-static."""
    rows = map_bootstrap_players(bootstrap, season=season or CURRENT_SEASON)
    elements = {el["id"]: el for el in bootstrap.get("elements") or []}
    enriched = []
    for row in rows:
        el = elements.get(row["fpl_id"], {})
        enriched.append(
            {
                **row,
                "form": float(el.get("form") or 0),
                "points_per_game": float(el.get("points_per_game") or 0),
                "selected_by_percent": float(el.get("selected_by_percent") or 0),
                "transfers_in": int(el.get("transfers_in_event") or el.get("transfers_in") or 0),
                "transfers_out": int(el.get("transfers_out_event") or el.get("transfers_out") or 0),
                "chance_of_playing_next_round": el.get("chance_of_playing_next_round")
                if el.get("chance_of_playing_next_round") is not None
                else 100,
                "minutes": el.get("minutes") or 0,
                "goals_scored": el.get("goals_scored") or 0,
                "assists": el.get("assists") or 0,
                "clean_sheets": el.get("clean_sheets") or 0,
                "goals_conceded": el.get("goals_conceded") or 0,
                "saves": el.get("saves") or 0,
                "bonus": el.get("bonus") or 0,
                "bps": el.get("bps") or 0,
                "influence": float(el.get("influence") or 0),
                "creativity": float(el.get("creativity") or 0),
                "threat": float(el.get("threat") or 0),
                "ict_index": float(el.get("ict_index") or 0),
                "expected_goals": float(el.get("expected_goals") or 0),
                "expected_assists": float(el.get("expected_assists") or 0),
                "expected_goal_involvements": float(el.get("expected_goal_involvements") or 0),
                "expected_goals_conceded": float(el.get("expected_goals_conceded") or 0),
                "status": el.get("status") or "a",
            }
        )
    return pd.DataFrame(enriched)


def load_model_bundle(base="models"):
    paths = model_paths(base)
    if paths["dir"] == base:
        raise ValueError("Refusing to publish predictions from an unversioned model")
    with open(paths["metrics"]) as handle:
        metrics = json.load(handle)
    if metrics.get("season") != CURRENT_SEASON or metrics.get("version") != paths["version"]:
        raise ValueError("Model season or version mismatch")
    model = joblib.load(paths["model"])
    team_encoder = joblib.load(paths["team_encoder"])
    position_encoder = joblib.load(paths["position_encoder"])
    return model, team_encoder, position_encoder, paths


def score_frame(df, model, team_encoder, position_encoder):
    featured = add_serve_features(df)
    featured = encode_categoricals(featured, team_encoder, position_encoder, fit=False)
    X = featured[FEATURE_COLUMNS].fillna(0)
    featured["predicted_points"] = model.predict(X)
    return featured


def predicted_points_updates(df, version=None):
    """Return (predicted_points, version, fpl_id) tuples. Identity is fpl_id."""
    version = version or os.getenv("MODEL_VERSION", DEFAULT_MODEL_VERSION)
    updates = []
    for _, row in df.iterrows():
        fpl_id = int(row["fpl_id"])
        pred = float(row["predicted_points"])
        chance = row.get("chance_of_playing_next_round", 100)
        minutes = row.get("minutes", 0)
        if minutes < 90 or (chance is not None and chance < 75):
            pred = 0.0
        updates.append((pred, version, fpl_id))
    return updates


def write_predictions(updates):
    password = os.getenv("DB_PASSWORD")
    if not password:
        raise ValueError("DB_PASSWORD is required to publish predictions")
    expected = {pid for _, _, pid in updates}
    if not expected or len(expected) != len(updates):
        raise ValueError("Expected nonempty, unique FPL IDs")
    if any(not math.isfinite(points) for points, _, _ in updates):
        raise ValueError("Expected finite predictions")
    conn = psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        database=os.getenv("DB_NAME", "postgres"),
        user=os.getenv("DB_USER", "postgres"),
        password=password,
        port=int(os.getenv("DB_PORT", "5432")),
        sslmode=os.getenv("DB_SSLMODE", "prefer"),
    )
    with closing(conn), conn, conn.cursor() as cursor:
        cursor.executemany(
            """
            UPDATE player
            SET predicted_points = %s, predicted_points_version = %s
            WHERE fpl_id = %s AND season = %s
            """,
            [(*update, CURRENT_SEASON) for update in updates],
        )
        count = cursor.rowcount
        cursor.execute("SELECT fpl_id FROM player WHERE season = %s", (CURRENT_SEASON,))
        actual = {row[0] for row in cursor.fetchall()}
        if count != len(expected) or actual != expected:
            raise RuntimeError(
                f"Season roster mismatch: updated {count}/{len(expected)}, "
                f"missing {len(expected - actual)}, extra {len(actual - expected)}"
            )
    logger.info("Updated predicted_points for %s players by fpl_id", count)
    return count


def predict(bootstrap=None, model_base="models", prediction_version=None):
    raw = bootstrap if bootstrap is not None else fetch_bootstrap()
    df = bootstrap_to_score_frame(raw)
    model, team_encoder, position_encoder, paths = load_model_bundle(model_base)
    scored = score_frame(df, model, team_encoder, position_encoder)
    updates = predicted_points_updates(scored, version=prediction_version or paths["version"])
    write_predictions(updates)
    scored["predicted_points"] = [points for points, _, _ in updates]
    scored = scored.sort_values("predicted_points", ascending=False)
    scored.to_csv("predictions.csv", index=False)
    logger.info("Top 5:\n%s", scored[["name", "fpl_id", "predicted_points"]].head(5).to_string(index=False))
    return scored


if __name__ == "__main__":
    predict()
