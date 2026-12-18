"""Current-season identity and versioned model paths.

Player identity is season + fpl_id. The DB is single-season for now
(unique fpl_id is enough), but every new path stamps FPL_SEASON.
"""

import os

CURRENT_SEASON = os.getenv("FPL_SEASON", "2026-27")
DEFAULT_MODEL_VERSION = os.getenv("MODEL_VERSION", "2026-27-v1")

POSITION_MAP = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}


def model_dir(base="models"):
    """Directory that contains joblib + feature_columns for the active version.

    Prefers ``models/{MODEL_VERSION}/``. Falls back to ``models/`` when an
    unversioned artifact still exists so local/dev does not break mid-cutover.
    """
    version = os.getenv("MODEL_VERSION", DEFAULT_MODEL_VERSION)
    versioned = os.path.join(base, version)
    if os.path.isdir(versioned) and os.path.isfile(
        os.path.join(versioned, "enhanced_feature_columns.json")
    ):
        return versioned
    legacy_cols = os.path.join(base, "enhanced_feature_columns.json")
    if os.path.isfile(legacy_cols):
        return base
    return versioned


def model_write_dir(base="models"):
    version = os.getenv("MODEL_VERSION", DEFAULT_MODEL_VERSION)
    path = os.path.join(base, version)
    os.makedirs(path, exist_ok=True)
    return path


def model_paths(base="models"):
    directory = model_dir(base)
    return {
        "dir": directory,
        "model": os.path.join(directory, "enhanced_random_forest_model.joblib"),
        "team_encoder": os.path.join(directory, "enhanced_team_encoder.joblib"),
        "position_encoder": os.path.join(directory, "enhanced_position_encoder.joblib"),
        "feature_columns": os.path.join(directory, "enhanced_feature_columns.json"),
        "metrics": os.path.join(directory, "metrics.json"),
        "version": os.path.basename(directory) if directory != base else os.getenv(
            "MODEL_VERSION", DEFAULT_MODEL_VERSION
        ),
    }
