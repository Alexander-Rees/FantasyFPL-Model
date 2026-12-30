"""Build one immutable candidate outside the publication transaction."""
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple

from features import FEATURE_COLUMNS
from fpl_season import CURRENT_SEASON, DEFAULT_MODEL_VERSION, model_paths
from gameweek_decision import bundle, decide, utc
from ingest_core import map_bootstrap_players
from predict_current import bootstrap_to_score_frame, load_model_bundle, predicted_points_updates, score_frame


class Player(NamedTuple):
    fpl_id: int
    name: str
    position: str
    team: str
    value: float
    total_points: int
    weekly_points: int
    points: float


@dataclass(frozen=True)
class Candidate:
    metadata: str
    players: tuple[Player, ...]
    codes: tuple[tuple[int, int], ...] = ()


def validate(players):
    if (len(players) < 691 or len({p.fpl_id for p in players}) != len(players)
            or len({p.team for p in players}) != 20
            or {p.position for p in players} != {"GK", "DEF", "MID", "FWD"}):
        raise ValueError("Incomplete roster")
    for p in players:
        if not (p.name.strip() and p.team.strip() and p.fpl_id > 0
                and 0.1 <= p.value <= 100 and -100 <= p.points <= 100):
            raise ValueError("Unusable player")
    scores = [p.points for p in players]
    if len(set(scores)) < 3 or sum(v > 0 for v in scores) < len(scores) / 10:
        raise ValueError("Degenerate predictions")


def verified_model(base, expected):
    # Copy once before hashing. Never deserialize from mutable download paths.
    source = model_paths(base)
    if source["dir"] == base or not re.fullmatch(r"[A-Za-z0-9_-]+", DEFAULT_MODEL_VERSION):
        raise ValueError("Versioned model required")
    with TemporaryDirectory() as tmp:
        target = Path(tmp) / DEFAULT_MODEL_VERSION
        target.mkdir()
        for key in ("metrics", "feature_columns", "model", "team_encoder", "position_encoder"):
            path = Path(source[key])
            (target / path.name).write_bytes(path.read_bytes())
        identity = bundle(tmp)
        if (not identity or identity["digest"] != expected
                or not re.fullmatch("[a-f0-9]{64}", identity["history_hash"] or "")
                or json.loads((target / "enhanced_feature_columns.json").read_bytes()) != FEATURE_COLUMNS):
            raise ValueError("Unverified model")
        return identity, load_model_bundle(tmp)[:3]


def stage(recording: bytes, *, observed, base, expected_digest, run_id, code_sha):
    data, fixtures = json.loads(recording)
    identity, models = verified_model(base, expected_digest)
    decision = decide(data, fixtures, observed, CURRENT_SEASON, identity)
    if decision["action"] != "refresh":
        raise ValueError(decision["reason"])
    if not re.fullmatch("[a-f0-9]{40}", code_sha) or not re.fullmatch("[A-Za-z0-9_.-]{1,100}", run_id):
        raise ValueError("Invalid run metadata")
    frame = bootstrap_to_score_frame(data)
    for field, encoder in zip(("team", "position"), models[1:]):
        if not set(frame[field]) <= set(encoder.classes_):
            raise ValueError("Unseen category")
    scored = score_frame(frame, *models)
    if any(not math.isfinite(v) or not -100 <= v <= 100 for v in scored["predicted_points"]):
        raise ValueError("Invalid raw prediction")
    # Keep the existing explicit availability/minutes policy, never impute a missing prediction.
    updates = predicted_points_updates(scored)
    scores = {pid: points for points, _, pid in updates}
    roster = map_bootstrap_players(data)
    if len(scores) != len(updates) or scores.keys() != {r["fpl_id"] for r in roster}:
        raise ValueError("Score coverage mismatch")
    players = tuple(Player(*(r[k] for k in Player._fields[:-1]), scores[r["fpl_id"]]) for r in roster)
    validate(players)
    deadline = next(e["deadline_time"] for e in data["events"] if e["is_next"])
    decision.update(observed=observed.isoformat(), deadline=utc(deadline).isoformat(),
                    run_id=run_id, code_sha=code_sha, history_hash=identity["history_hash"],
                    scores=len(scores), zero_scores=sum(p.points == 0 for p in players))
    codes = tuple((p["id"], p["code"]) for p in data["elements"] if "code" in p)
    if any(type(code) is not int or code <= 0 for _, code in codes) or len({c for _, c in codes}) != len(codes):
        raise ValueError("Invalid player codes")
    return Candidate(json.dumps(decision, sort_keys=True), players, codes)
