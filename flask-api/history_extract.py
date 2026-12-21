"""Build season + fpl_id + gw training facts from element-summary history."""

import json
import logging
import time
from pathlib import Path

import pandas as pd
import requests

from fpl_season import CURRENT_SEASON, POSITION_MAP
from ingest_core import get_team_name

logger = logging.getLogger(__name__)

FPL_BASE = "https://fantasy.premierleague.com/api"

def history_rows_from_summary(fpl_id, season, element, summary, teams=None):
    """Flatten one element's ``history[]`` into fact rows keyed by fpl_id + gw."""
    teams = teams or []
    position = POSITION_MAP.get(element.get("element_type"), element.get("position") or "UNKNOWN")
    team = element.get("team_name") or get_team_name(element.get("team"), teams)
    name = element.get("web_name") or element.get("name") or ""
    selected = element.get("selected_by_percent") or 0
    rows = []
    for match in summary.get("history") or []:
        gw = match.get("round") or match.get("gw")
        if gw is None:
            continue
        value = match.get("value")
        if value is None:
            value = element.get("now_cost", 0)
        # FPL history value is 10x pounds (same as now_cost).
        value = float(value) / 10.0 if float(value) > 20 else float(value)
        rows.append(
            {
                "season": season,
                "fpl_id": int(fpl_id),
                "gw": int(gw),
                "name": name,
                "team": team,
                "position": position,
                "value": value,
                "total_points": match.get("total_points", 0),
                "minutes": match.get("minutes", 0),
                "goals_scored": match.get("goals_scored", 0),
                "assists": match.get("assists", 0),
                "clean_sheets": match.get("clean_sheets", 0),
                "goals_conceded": match.get("goals_conceded", 0),
                "saves": match.get("saves", 0),
                "bonus": match.get("bonus", 0),
                "bps": match.get("bps", 0),
                "influence": match.get("influence", 0),
                "creativity": match.get("creativity", 0),
                "threat": match.get("threat", 0),
                "ict_index": match.get("ict_index", 0),
                "expected_goals": match.get("expected_goals", 0),
                "expected_assists": match.get("expected_assists", 0),
                "expected_goal_involvements": match.get("expected_goal_involvements", 0),
                "expected_goals_conceded": match.get("expected_goals_conceded", 0),
                "transfers_in": match.get("transfers_in", 0),
                "transfers_out": match.get("transfers_out", 0),
                "selected_by_percent": selected,
            }
        )
    return rows


def write_facts_csv(rows, path):
    df = pd.DataFrame(rows)
    if df.empty:
        raise ValueError("No GW facts to write")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    return path


def load_cached_summary(cache_dir, fpl_id):
    path = Path(cache_dir) / f"{int(fpl_id)}.json"
    if not path.is_file():
        return None
    with path.open() as handle:
        return json.load(handle)


def save_cached_summary(cache_dir, fpl_id, payload):
    path = Path(cache_dir)
    path.mkdir(parents=True, exist_ok=True)
    dest = path / f"{int(fpl_id)}.json"
    dest.write_text(json.dumps(payload))
    return dest


def fetch_bootstrap(session=None):
    client = session or requests
    response = client.get(f"{FPL_BASE}/bootstrap-static/", timeout=30)
    response.raise_for_status()
    return response.json()


def fetch_element_summary(fpl_id, session=None, cache_dir=None, sleep_s=0.15):
    client = session or requests
    response = client.get(f"{FPL_BASE}/element-summary/{int(fpl_id)}/", timeout=30)
    response.raise_for_status()
    payload = response.json()
    if cache_dir:
        save_cached_summary(cache_dir, fpl_id, payload)
    if sleep_s:
        time.sleep(sleep_s)
    return payload


def extract_facts(
    bootstrap,
    summaries_by_id=None,
    season=None,
    cache_dir=None,
    session=None,
    sleep_s=0.15,
    max_players=None,
    cache_only=False,
):
    """Build fact rows from a bootstrap payload plus summaries (or live fetches)."""
    season = season or CURRENT_SEASON
    teams = bootstrap.get("teams") or []
    elements = bootstrap.get("elements") or []
    if max_players:
        elements = elements[: int(max_players)]
    rows = []
    for element in elements:
        fpl_id = element.get("id")
        if fpl_id is None:
            continue
        if summaries_by_id is not None:
            summary = summaries_by_id.get(int(fpl_id))
            if summary is None:
                continue
        elif cache_only:
            summary = load_cached_summary(cache_dir, fpl_id) if cache_dir else None
            if summary is None:
                continue
        else:
            summary = fetch_element_summary(
                fpl_id, session=session, cache_dir=cache_dir, sleep_s=sleep_s
            )
        rows.extend(history_rows_from_summary(fpl_id, season, element, summary, teams=teams))
    logger.info("Extracted %s GW fact rows for season %s", len(rows), season)
    return rows


def default_facts_path():
    return Path("data") / "player_gw_facts.csv"
