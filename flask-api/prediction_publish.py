"""Transactional publication on a caller-supplied, dedicated idle writer connection."""
import json
import logging
from datetime import datetime, timezone

from psycopg2.extensions import TRANSACTION_STATUS_IDLE
from psycopg2.extras import Json, execute_values

from fpl_season import CURRENT_SEASON
from gameweek_decision import digest, utc
from prediction_stage import validate

logger = logging.getLogger(__name__)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def scalar(cur, query, params=()):
    cur.execute(query, params)
    return cur.fetchone()[0]


def lock(cur):
    cur.execute("SET LOCAL lock_timeout='5s'")
    cur.execute("SET LOCAL statement_timeout='15s'")
    cur.execute("SET LOCAL search_path=pg_catalog,pg_temp")
    cur.execute("SET LOCAL TIME ZONE 'UTC'")
    cur.execute("SELECT pg_advisory_xact_lock(14001, 1)")
    cur.execute("SELECT private.lock_prediction_roster()")


def roster(cur):
    cur.execute("""SELECT id,fpl_id,name,position,team,value,total_points,weekly_points,
                          predicted_points,predicted_points_version
                   FROM public.player WHERE season=%s ORDER BY id""", (CURRENT_SEASON,))
    return cur.fetchall()


def context(cur):
    result = scalar(cur, "SELECT private.publication_context(%s)", (CURRENT_SEASON,))
    check(result and result["valid"], "Missing owner or saved player")
    return result


def verify(cur, rows, meta):
    version = meta["release"]
    check(rows and all(r[-1] == version and r[-2] is not None for r in rows), "Mixed predictions")
    stamp = scalar(cur, """SELECT max(published_at) FROM private.prediction_release
        WHERE season=%s AND version=%s AND gameweek=%s
        AND fingerprint=private.prediction_fingerprint(season)""",
        (CURRENT_SEASON, version, meta["target"]))
    ctx = context(cur)
    check(stamp and ctx["version"] == version and ctx["week"] == meta["target"]
          and datetime.fromisoformat(ctx["published"]) == stamp == utc(meta["published"])
          and ctx["excluded"] == ctx["missing"] == ctx["prices"] == 0, "Inconsistent release")


def write_rows(cur, rows):
    # IDs, season and position are immutable. Never insert, delete or reassign a player.
    execute_values(cur, """UPDATE public.player p SET name=v.name,team=v.team,value=v.price,
        total_points=v.total,weekly_points=v.weekly
        FROM (VALUES %s) AS v(id,name,team,price,total,weekly)
        WHERE p.id=v.id AND p.season='2026-27'""",
        [(r[0], r[2], r[4], r[5], r[6], r[7]) for r in rows], page_size=len(rows))
    check(cur.rowcount == len(rows), "Roster count mismatch")
    execute_values(cur, """UPDATE public.player p SET predicted_points=v.score,
        predicted_points_version=v.version FROM (VALUES %s) AS v(id,score,version)
        WHERE p.id=v.id AND p.season='2026-27'""",
        [(r[0], r[8], r[9]) for r in rows], page_size=len(rows))
    check(cur.rowcount == len(rows) and digest(roster(cur)) == digest(rows), "Score readback mismatch")


def publish(conn, candidate, *, approved_baseline=None, expected_baseline=None):
    """The first run requires the reviewed hash of the unlabelled DB snapshot."""
    metadata = json.loads(candidate.metadata)
    audit = {k: metadata[k] for k in ("run_id", "source_hash", "model_hash", "code_sha", "cutoff",
                                      "observed", "players", "scores", "release")}
    try:
        result = _publish(conn, candidate, approved_baseline, expected_baseline)
    except Exception:
        logger.error("Publication %s", json.dumps(dict(audit, outcome="failed",
                                                       finished=datetime.now(timezone.utc).isoformat())))
        raise
    logger.info("Publication %s", json.dumps(dict(audit, outcome=result["outcome"],
                                                  published=result["published"],
                                                  finished=datetime.now(timezone.utc).isoformat())))
    return result


def _publish(conn, candidate, approved_baseline, expected_baseline):
    check(conn.get_transaction_status() == TRANSACTION_STATUS_IDLE and not conn.autocommit, "Idle connection required")
    validate(candidate.players)
    m = json.loads(candidate.metadata)
    version = m["release"]
    check(m["season"] == CURRENT_SEASON == "2026-27" and m["target"] == m["cutoff"] + 1
          and m["players"] == m["scores"] == len(candidate.players)
          and version == digest([CURRENT_SEASON, m["target"], m["cutoff"], m["source_hash"],
                                 m["model"], m["model_hash"], m["feature_version"]]), "Invalid candidate")
    with conn, conn.cursor() as cur:
        lock(cur)
        check(scalar(cur, "SELECT pg_has_role(current_user, 'fpl_prediction_writer', 'USAGE') "
                          "AND NOT pg_has_role(current_user, 'fpl_squad_reader', 'USAGE')"),
              "Dedicated writer required")
        before = roster(cur)
        check(expected_baseline is None or expected_baseline == digest(before), "Reviewed roster changed")
        ctx = context(cur)
        cur.execute("SELECT metadata,roster_hash FROM private.prediction_state WHERE season=%s FOR UPDATE",
                    (CURRENT_SEASON,))
        state = cur.fetchone()
        old = state[0] if state else None
        if old:
            check(state[1] == digest(before), "Roster drift")
            verify(cur, before, old)
        else:
            check(ctx["published"] is None and approved_baseline == digest(before)
                  and not scalar(cur, "SELECT EXISTS(SELECT FROM private.prediction_release WHERE season=%s)",
                                 (CURRENT_SEASON,)), "Unreviewed baseline")
        incoming = {p.fpl_id: p for p in candidate.players}
        check(before and set(incoming) == {r[1] for r in before}
              and all(incoming[r[1]].position == r[3] for r in before), "Roster identity mismatch")
        rows = [(r[0], *incoming[r[1]], version) for r in before]
        if old and old["release"] == version:
            check(digest(rows) == digest(before), "Non-reproducible release")
            return dict(m, outcome="unchanged", published=old["published"])
        now = scalar(cur, "SELECT clock_timestamp()")
        check(utc(m["observed"]) <= now < utc(m["deadline"]), "Expired or future input")
        if old:
            check(m["target"] >= old["target"] and utc(m["observed"]) > utc(old["observed"]),
                  "Stale input")
        write_rows(cur, rows)
        cur.execute("""INSERT INTO private.prediction_release(season,version,gameweek,fingerprint)
            SELECT %s,%s,%s,private.prediction_fingerprint(%s)
            WHERE clock_timestamp() < %s::timestamptz RETURNING published_at""",
            (CURRENT_SEASON, version, m["target"], CURRENT_SEASON, m["deadline"]))
        check(cur.rowcount == 1, "Deadline passed")
        m.update(published=cur.fetchone()[0].isoformat(), outcome="published")
        verify(cur, rows, m)
        cur.execute("""INSERT INTO private.prediction_state(season,metadata,roster_hash,previous)
            VALUES (%s,%s,%s,%s) ON CONFLICT (season) DO UPDATE SET
            metadata=excluded.metadata,roster_hash=excluded.roster_hash,previous=excluded.previous""",
            (CURRENT_SEASON, Json(m), digest(rows), Json(dict(players=before, metadata=old))))
        check(cur.rowcount == 1, "Missing publication state")
        return m


def restore(conn, expected_version):
    """Migration owner only. Restore one generation without touching saved squads."""
    check(conn.get_transaction_status() == TRANSACTION_STATUS_IDLE and not conn.autocommit, "Idle connection required")
    with conn, conn.cursor() as cur:
        lock(cur)
        cur.execute("""SELECT metadata,roster_hash,previous FROM private.prediction_state
                       WHERE season=%s FOR UPDATE""", (CURRENT_SEASON,))
        state = cur.fetchone()
        check(state and state[0]["release"] == expected_version and state[2], "No matching recovery image")
        current = roster(cur)
        check(digest(current) == state[1], "Unexpected roster drift")
        rows, old = state[2]["players"], state[2]["metadata"]
        write_rows(cur, rows)
        cur.execute("DELETE FROM private.prediction_release WHERE season=%s AND version=%s",
                    (CURRENT_SEASON, expected_version))
        check(cur.rowcount == 1, "Missing release")
        if old:
            verify(cur, rows, old)
            cur.execute("""UPDATE private.prediction_state SET metadata=%s,roster_hash=%s,
                           previous='{}' WHERE season=%s""", (Json(old), digest(rows), CURRENT_SEASON))
        else:
            check(context(cur)["published"] is None, "Unexpected baseline release")
            cur.execute("DELETE FROM private.prediction_state WHERE season=%s", (CURRENT_SEASON,))
        check(cur.rowcount == 1, "Recovery state mismatch")
