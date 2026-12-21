"""Pure bootstrap → player-row mapping. No network, no database."""

from fpl_season import CURRENT_SEASON, POSITION_MAP


def get_position_name(element_type):
    return POSITION_MAP.get(element_type, "UNKNOWN")


def get_team_name(team_id, teams):
    for team in teams:
        if team.get("id") == team_id:
            return team.get("name") or team.get("short_name") or "UNKNOWN"
    return "UNKNOWN"


def _to_float(value, default=0.0):
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _to_int(value, default=0):
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def map_bootstrap_players(bootstrap, season=None):
    """Map FPL ``/bootstrap-static/`` elements to player UPSERT rows.

    Identity is ``season + fpl_id`` (``id`` from the API). Never keyed on name.
    """
    season = season or CURRENT_SEASON
    teams = bootstrap.get("teams") or []
    rows = []
    for player in bootstrap.get("elements") or []:
        fpl_id = player.get("id")
        if fpl_id is None:
            continue
        rows.append(
            {
                "fpl_id": int(fpl_id),
                "name": player.get("web_name") or player.get("second_name") or "",
                "first_name": player.get("first_name") or "",
                "second_name": player.get("second_name") or "",
                "position": get_position_name(player.get("element_type")),
                "team": get_team_name(player.get("team"), teams),
                "value": player.get("now_cost", 0) / 10.0,
                "total_points": _to_int(player.get("total_points")),
                "weekly_points": _to_int(player.get("event_points")),
                "form": player.get("form"),
                "selected_by_percent": player.get("selected_by_percent"),
                "transfers_in": _to_int(player.get("transfers_in")),
                "transfers_out": _to_int(player.get("transfers_out")),
                "news": player.get("news") or "",
                "chance_of_playing_next_round": player.get("chance_of_playing_next_round"),
                "status": player.get("status") or "a",
                "season": season,
            }
        )
    return rows


def upsert_tuple(player):
    """Column order for INSERT ... ON CONFLICT (fpl_id)."""
    return (
        player.get("name"),
        player.get("position"),
        player.get("team"),
        player.get("fpl_id"),
        _to_float(player.get("value")),
        _to_int(player.get("total_points")),
        _to_int(player.get("weekly_points")),
        player.get("season") or CURRENT_SEASON,
    )
