"""Leakage-safe feature engineering keyed by fpl_id (not name)."""

import numpy as np
import pandas as pd

CUMSUM_COLS = [
    "minutes",
    "goals_scored",
    "assists",
    "clean_sheets",
    "goals_conceded",
    "saves",
    "bonus",
    "bps",
    "influence",
    "creativity",
    "threat",
    "ict_index",
    "expected_goals",
    "expected_assists",
    "expected_goal_involvements",
    "expected_goals_conceded",
]

FEATURE_COLUMNS = [
    "value",
    "form",
    "points_per_game",
    "selected_by_percent",
    "transfers_in",
    "transfers_out",
    "chance_of_playing_next_round",
    "minutes",
    "goals_scored",
    "assists",
    "clean_sheets",
    "goals_conceded",
    "saves",
    "bonus",
    "bps",
    "influence",
    "creativity",
    "threat",
    "ict_index",
    "expected_goals",
    "expected_assists",
    "expected_goal_involvements",
    "expected_goals_conceded",
    "team_encoded",
    "position_encoded",
    "value_per_point",
    "form_per_value",
    "points_per_minute",
    "goals_per_minute",
    "assists_per_minute",
    "is_gk",
    "is_def",
    "is_mid",
    "is_fwd",
    "is_available",
    "is_injured",
    "is_suspended",
    "elo_rating",
    "elo_per_value",
    "team_strength",
    "strength_per_value",
    "clean_sheets_per_minute",
    "xg_per_minute",
    "xa_per_minute",
    "xgi_per_minute",
    "ict_per_value",
    "influence_per_minute",
    "creativity_per_minute",
    "threat_per_minute",
    "net_transfers",
    "transfer_ratio",
    "ownership_tier",
    "form_consistency",
]


def _require_fpl_id(df):
    if "fpl_id" not in df.columns:
        raise ValueError("Feature frames must include fpl_id — do not key on player name")
    out = df.copy()
    out["fpl_id"] = pd.to_numeric(out["fpl_id"], errors="coerce")
    out = out.dropna(subset=["fpl_id"])
    out["fpl_id"] = out["fpl_id"].astype(int)
    return out


def _ensure_numeric(df, cols):
    for col in cols:
        if col not in df.columns:
            df[col] = 0
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)
    return df


def _add_rates(feature_df):
    minutes = feature_df["minutes"] + 1
    value = feature_df["value"] + 0.1
    feature_df["points_per_game"] = feature_df["total_points"] / (
        feature_df.get("games_played", 0) + 1e-6
    )
    feature_df["points_per_minute"] = feature_df["total_points"] / minutes
    feature_df["goals_per_minute"] = feature_df["goals_scored"] / minutes
    feature_df["assists_per_minute"] = feature_df["assists"] / minutes
    feature_df["value_per_point"] = feature_df["total_points"] / value
    feature_df["form_per_value"] = feature_df["form"] / value
    feature_df["is_gk"] = (feature_df["position"] == "GK").astype(int)
    feature_df["is_def"] = (feature_df["position"] == "DEF").astype(int)
    feature_df["is_mid"] = (feature_df["position"] == "MID").astype(int)
    feature_df["is_fwd"] = (feature_df["position"] == "FWD").astype(int)
    feature_df["elo_rating"] = feature_df.get("elo_rating", 1500)
    if "elo_rating" not in feature_df.columns or feature_df["elo_rating"].isna().all():
        feature_df["elo_rating"] = 1500
    feature_df["elo_per_value"] = feature_df["elo_rating"] / value
    feature_df["team_strength"] = 3
    feature_df["strength_per_value"] = 3 / value
    feature_df["clean_sheets_per_minute"] = feature_df["clean_sheets"] / minutes
    feature_df["xg_per_minute"] = feature_df["expected_goals"] / minutes
    feature_df["xa_per_minute"] = feature_df["expected_assists"] / minutes
    feature_df["xgi_per_minute"] = feature_df["expected_goal_involvements"] / minutes
    feature_df["ict_per_value"] = feature_df["ict_index"] / value
    feature_df["influence_per_minute"] = feature_df["influence"] / minutes
    feature_df["creativity_per_minute"] = feature_df["creativity"] / minutes
    feature_df["threat_per_minute"] = feature_df["threat"] / minutes
    feature_df["net_transfers"] = feature_df["transfers_in"] - feature_df["transfers_out"]
    feature_df["transfer_ratio"] = feature_df["transfers_in"] / (feature_df["transfers_out"] + 1)
    feature_df["ownership_tier"] = 1
    feature_df["form_consistency"] = 1
    return feature_df


def prepare_training_features(df):
    """Past-only shifted stats grouped by fpl_id. Target is this GW's points."""
    df = _require_fpl_id(df)
    if "gw" not in df.columns:
        if "gameweek" in df.columns:
            df["gw"] = df["gameweek"]
        elif "GW" in df.columns:
            df["gw"] = df["GW"]
        elif "round" in df.columns:
            df["gw"] = df["round"]
        else:
            raise ValueError("History frame needs gw / gameweek / GW / round")

    df["gw"] = pd.to_numeric(df["gw"], errors="coerce")
    df = df.dropna(subset=["gw"])
    df["gw"] = df["gw"].astype(int)
    df["value"] = pd.to_numeric(df.get("value", 0), errors="coerce").fillna(0)
    df = _ensure_numeric(df, CUMSUM_COLS + ["total_points", "transfers_in", "transfers_out", "selected_by_percent"])
    if "position" not in df.columns:
        df["position"] = "MID"
    if "team" not in df.columns:
        df["team"] = "UNK"

    df = df.sort_values(["fpl_id", "gw"])
    grouped = df.groupby("fpl_id", sort=False)

    for col in CUMSUM_COLS:
        df[f"cum_{col}"] = grouped[col].transform(lambda x: x.cumsum().shift(1)).fillna(0)

    df["cum_points"] = grouped["total_points"].transform(lambda x: x.cumsum().shift(1)).fillna(0)
    df["games_played"] = grouped["minutes"].transform(
        lambda x: (x > 0).astype(int).cumsum().shift(1)
    ).fillna(0)
    df["form"] = grouped["total_points"].transform(
        lambda x: x.rolling(window=5, min_periods=1).mean().shift(1)
    ).fillna(0)

    feature_df = pd.DataFrame(
        {
            "fpl_id": df["fpl_id"].values,
            "season": df["season"].values if "season" in df.columns else "",
            "team": df["team"].values,
            "position": df["position"].values,
            "value": df["value"].values,
            "target_points": df["total_points"].values,
            "gw": df["gw"].values,
            "gameweek": df["gw"].values,
            "games_played": df["games_played"].values,
            "form": df["form"].values,
            "total_points": df["cum_points"].values,
            "transfers_in": df["transfers_in"].values,
            "transfers_out": df["transfers_out"].values,
            "selected_by_percent": df["selected_by_percent"].values,
            "chance_of_playing_next_round": 100,
            "status": "a",
        }
    )
    for col in CUMSUM_COLS:
        feature_df[col] = df[f"cum_{col}"].values

    feature_df["is_available"] = 1
    feature_df["is_injured"] = 0
    feature_df["is_suspended"] = 0
    feature_df = _add_rates(feature_df)

    if feature_df["gw"].max() > 0:
        feature_df = feature_df[feature_df["games_played"] > 0]
    else:
        feature_df = feature_df[feature_df["target_points"].notna()]

    return feature_df.reset_index(drop=True)


def add_serve_features(df):
    """Season-to-date snapshot features for scoring current bootstrap players."""
    df = _require_fpl_id(df)
    df = _ensure_numeric(
        df,
        CUMSUM_COLS
        + [
            "total_points",
            "value",
            "form",
            "points_per_game",
            "selected_by_percent",
            "transfers_in",
            "transfers_out",
            "chance_of_playing_next_round",
        ],
    )
    if "position" not in df.columns:
        df["position"] = "MID"
    if "status" not in df.columns:
        df["status"] = "a"
    df["chance_of_playing_next_round"] = df["chance_of_playing_next_round"].fillna(100)
    games = (df["minutes"] / 90.0).clip(lower=0)
    df["games_played"] = games
    if "form" not in df.columns or df["form"].eq(0).all():
        df["form"] = np.where(games > 0, df["total_points"] / (games + 1e-6), 0)
    df["is_available"] = (df["status"] == "a").astype(int)
    df["is_injured"] = (df["status"] == "i").astype(int)
    df["is_suspended"] = (df["status"] == "s").astype(int)
    return _add_rates(df)


def encode_categoricals(df, team_encoder, position_encoder, fit=False):
    teams = df["team"].astype(str)
    positions = df["position"].astype(str)
    if fit:
        df = df.copy()
        df["team_encoded"] = team_encoder.fit_transform(teams)
        df["position_encoded"] = position_encoder.fit_transform(positions)
        return df

    def _safe(encoder, series):
        known = set(encoder.classes_)
        fallback = encoder.classes_[0]
        mapped = [v if v in known else fallback for v in series]
        return encoder.transform(mapped)

    df = df.copy()
    df["team_encoded"] = _safe(team_encoder, teams)
    df["position_encoded"] = _safe(position_encoder, positions)
    return df


def calculate_recency_weights(data):
    gw = pd.to_numeric(data["gameweek"] if "gameweek" in data.columns else data["gw"], errors="coerce")
    max_gw = gw.max()
    gw_age = max_gw - gw
    weights = np.exp(-gw_age / 10.0)
    weights = weights / weights.mean()
    return weights.to_numpy()
