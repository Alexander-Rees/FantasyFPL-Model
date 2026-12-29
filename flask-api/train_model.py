"""Train a versioned model from fpl_id-keyed GW facts. Old name pickles are not used."""

import hashlib
import json
import logging
import os

import joblib
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import LabelEncoder

from features import FEATURE_COLUMNS, calculate_recency_weights, encode_categoricals, prepare_training_features
from fpl_season import CURRENT_SEASON, DEFAULT_MODEL_VERSION, model_write_dir

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

DEFAULT_FACTS = os.getenv("HISTORY_PATH", "data/player_gw_facts.csv")


def load_history(path=None):
    path = path or DEFAULT_FACTS
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"No training facts at {path}. Run: python scripts/extract_gw_history.py"
        )
    df = pd.read_csv(path)
    if "fpl_id" not in df.columns:
        raise ValueError("History must include fpl_id — name-keyed pickles are not supported")
    if "season" not in df.columns or not df["season"].eq(CURRENT_SEASON).fillna(False).all():
        raise ValueError(f"History must contain only season {CURRENT_SEASON}")
    logger.info("Loaded %s fact rows from %s", len(df), path)
    return df


def verified_history(df, bootstrap, cutoff):
    """Only opt-in, reconciled, single-fixture facts can produce a publishable bundle."""
    players = {p["id"]: p for p in bootstrap["elements"]}
    if (type(cutoff) is not int or not 1 <= cutoff < 38
            or set(df["gw"]) != set(range(1, cutoff + 1))
            or df.duplicated(["fpl_id", "gw"]).any()
            or df.isna().any().any() or not set(df["fpl_id"]) <= players.keys()):
        raise ValueError("Invalid history coverage")
    totals = df.groupby("fpl_id")[["minutes", "total_points"]].sum().to_dict("index")
    for pid, player in players.items():
        for field in ("minutes", "total_points"):
            if totals.get(pid, {}).get(field, 0) != player[field]:
                raise ValueError("History does not reconcile to bootstrap")
    canonical = df.sort_values(["fpl_id", "gw"]).sort_index(axis=1).to_csv(index=False)
    return {"cutoff": cutoff, "history_hash": hashlib.sha256(canonical.encode()).hexdigest()}


def train_model(history_path=None, output_base="models", n_estimators=100, *, bootstrap=None, cutoff=None):
    df = load_history(history_path)
    provenance = verified_history(df, bootstrap, cutoff) if bootstrap is not None else {}
    data = prepare_training_features(df)
    if data.empty:
        raise ValueError("No training rows after leakage-safe feature prep")
    logger.info("Prepared %s training rows keyed by fpl_id", len(data))

    team_encoder = LabelEncoder()
    position_encoder = LabelEncoder()
    data = encode_categoricals(data, team_encoder, position_encoder, fit=True)

    model_dir = model_write_dir(output_base)
    joblib.dump(team_encoder, os.path.join(model_dir, "enhanced_team_encoder.joblib"))
    joblib.dump(position_encoder, os.path.join(model_dir, "enhanced_position_encoder.joblib"))
    with open(os.path.join(model_dir, "enhanced_feature_columns.json"), "w") as handle:
        json.dump(FEATURE_COLUMNS, handle)

    X = data[FEATURE_COLUMNS].fillna(0)
    y = data["target_points"].fillna(0)
    sample_weights = calculate_recency_weights(data)

    if len(data) >= 8:
        X_train, X_test, y_train, y_test, w_train, _w_test = train_test_split(
            X, y, sample_weights, test_size=0.2, random_state=42
        )
    else:
        X_train, X_test, y_train, y_test, w_train = X, X, y, y, sample_weights

    model = RandomForestRegressor(n_estimators=n_estimators, random_state=42, n_jobs=-1)
    model.fit(X_train, y_train, sample_weight=w_train)

    y_pred = model.predict(X_test)
    metrics = {
        **provenance,
        "season": CURRENT_SEASON,
        "version": os.getenv("MODEL_VERSION", DEFAULT_MODEL_VERSION),
        "rows": int(len(data)),
        "mae": float(mean_absolute_error(y_test, y_pred)),
        "r2": float(r2_score(y_test, y_pred)),
        "identity": "season+fpl_id",
    }
    with open(os.path.join(model_dir, "metrics.json"), "w") as handle:
        json.dump(metrics, handle, indent=2)

    model_path = os.path.join(model_dir, "enhanced_random_forest_model.joblib")
    joblib.dump(model, model_path)
    logger.info("Saved model to %s (MAE=%.3f R2=%.3f)", model_path, metrics["mae"], metrics["r2"])
    return metrics


if __name__ == "__main__":
    train_model()
