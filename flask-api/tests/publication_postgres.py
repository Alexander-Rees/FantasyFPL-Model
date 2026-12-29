"""Only run from scripts/test-prediction-publication.sh against disposable loopback PG."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone

import psycopg2
import pytest
from psycopg2.extras import Json

from gameweek_decision import digest
from manual_refresh import run
from prediction_publish import publish, restore, roster, scalar
from prediction_stage import Candidate, Player

OWNER = "11111111-1111-4111-8111-111111111111"
SEASON = "2026-27"
START = datetime.now(timezone.utc) - timedelta(minutes=5)


def connect(user):
    return psycopg2.connect(host="127.0.0.1", port=int(os.environ["PUBLICATION_TEST_PORT"]),
                            dbname="postgres", user=user, password="fpl-ci-password", sslmode="disable")


def candidate(rows, n):
    players = [Player(*r[1:-1]) for r in rows]
    players[0] = players[0]._replace(value=5 + n / 10)
    source = digest(players)
    version = digest([SEASON, 18, 17, source, "fixture", "a"*64, "fixture-v1"])
    meta = dict(season=SEASON, target=18, cutoff=17, source_hash=source, model="fixture",
                model_hash="a"*64, feature_version="fixture-v1", release=version,
                observed=(START + timedelta(seconds=n)).isoformat(), players=len(rows), scores=len(rows),
                deadline=(START + timedelta(hours=1)).isoformat(), zero_scores=sum(p.points == 0 for p in players),
                run_id=str(n), code_sha="b"*40)
    return Candidate(json.dumps(meta), tuple(players))


def saved(c):
    return scalar(c, """SELECT jsonb_build_array(
        (SELECT jsonb_agg(t ORDER BY player_id) FROM team_players t),
        (SELECT jsonb_agg(h) FROM private.squad_history h),
        (SELECT squad_revision FROM private.hosted_owner))""")


def snapshot(c):
    return (saved(c), roster(c), scalar(c, "SELECT jsonb_agg(r ORDER BY version) FROM private.prediction_release r"),
            scalar(c, "SELECT jsonb_agg(s) FROM private.prediction_state s"))


def submit(c, key, version):
    request = dict(season=SEASON, squadRevision=1, mode="LINEUP", predictionVersion=version,
                   gameweek=18, lockedPlayerIds=[], excludedPlayerIds=[])
    return scalar(c, "SELECT private.optimization_submit(%s,%s,%s,%s)", (OWNER, key, SEASON, Json(request)))


def test_transaction():
    with closing(connect("postgres")) as admin, closing(connect("fixture_writer")) as writer:
        admin.autocommit = True
        c = admin.cursor()
        initial = snapshot(c)
        rows = initial[1]
        baseline = digest(rows)
        first, second = candidate(rows, 1), candidate(rows, 2)
        with pytest.raises(ValueError, match="baseline"):
            publish(writer, first)
        bad = Candidate(first.metadata, (first.players[0]._replace(fpl_id=99999), *first.players[1:]))
        with pytest.raises(ValueError, match="identity"):
            publish(writer, bad, approved_baseline=baseline)
        expired = dict(json.loads(first.metadata), deadline=START.isoformat())
        with pytest.raises(ValueError, match="Expired"):
            publish(writer, Candidate(json.dumps(expired), first.players), approved_baseline=baseline)
        c.execute("UPDATE private.squad_history SET previous_ids=array_append(previous_ids,99999)")
        with pytest.raises(ValueError, match="saved player"):
            publish(writer, first, approved_baseline=baseline)
        c.execute("UPDATE private.squad_history SET previous_ids=array_remove(previous_ids,99999)")
        assert snapshot(c) == initial
        run(writer, first, "compare")
        with pytest.raises(ValueError, match="Review required"):
            run(writer, first, "publish", baseline, "19")
        with pytest.raises(ValueError, match="Reviewed roster changed"):
            publish(writer, first, approved_baseline=baseline, expected_baseline="wrong")
        assert snapshot(c) == initial
        run(writer, first, "publish", baseline, "18")
        one = json.loads(first.metadata)
        with closing(connect("fpl_api")) as api:
            live = scalar(api.cursor(), "SELECT private.optimization_context(%s,%s)", (OWNER, SEASON))
            assert live["forecastDeadline"] == one["deadline"]
            assert live["gameweek"] == 18 and live["predictionVersion"] == one["release"]
            assert live["season"] == SEASON and live["publishedAt"]
            one["published"] = live["publishedAt"]
        assert saved(c) == initial[0]
        assert publish(writer, first)["published"] == one["published"]
        with closing(connect("postgres")) as recovery:
            restore(recovery, one["release"])
        assert snapshot(c) == initial
        one = publish(writer, first, approved_baseline=baseline)
        before = snapshot(c)
        c.execute("""CREATE FUNCTION abort_write() RETURNS trigger LANGUAGE plpgsql AS $$
                     BEGIN RAISE EXCEPTION 'injected'; END $$""")
        for trigger in (
            "CREATE TRIGGER fail AFTER UPDATE OF team ON player FOR EACH STATEMENT EXECUTE FUNCTION abort_write()",
            "CREATE TRIGGER fail AFTER UPDATE OF predicted_points ON player FOR EACH STATEMENT EXECUTE FUNCTION abort_write()",
            "CREATE TRIGGER fail BEFORE INSERT ON private.prediction_release FOR EACH STATEMENT EXECUTE FUNCTION abort_write()",
            "CREATE TRIGGER fail BEFORE INSERT ON private.prediction_state FOR EACH STATEMENT EXECUTE FUNCTION abort_write()",
        ):
            c.execute(trigger)
            with pytest.raises(psycopg2.errors.RaiseException, match="injected"):
                publish(writer, second)
            c.execute("DROP TRIGGER IF EXISTS fail ON player; DROP TRIGGER IF EXISTS fail ON private.prediction_release; DROP TRIGGER IF EXISTS fail ON private.prediction_state")
            assert snapshot(c) == before
        assert "job" in submit(c, "fixture-queued", one["release"])
        queued = scalar(c, "SELECT input FROM private.optimization_job")
        two = publish(writer, second)
        assert two["release"] != one["release"]
        assert submit(c, "fixture-stale", one["release"])["code"] == "PREDICTIONS_CHANGED"
        assert scalar(c, "SELECT input FROM private.optimization_job") == queued
        with pytest.raises(ValueError, match="Stale"):
            publish(writer, first)
        for bad in (None, "other"):
            c.execute("UPDATE player SET predicted_points_version=%s WHERE id=1", (bad,))
            with pytest.raises(ValueError, match="drift"):
                publish(writer, second)
            c.execute("UPDATE player SET predicted_points_version=%s WHERE id=1", (two["release"],))
        c.execute("UPDATE private.prediction_release SET fingerprint='bad' WHERE version=%s", (two["release"],))
        with pytest.raises(ValueError, match="Inconsistent"):
            publish(writer, second)
        with closing(connect("postgres")) as recovery:
            restore(recovery, two["release"])
        assert roster(c) == before[1] and saved(c) == initial[0]
        assert publish(writer, first)["published"] == one["published"]
        with closing(connect("fixture_writer")) as other, ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(publish, conn, second) for conn in (writer, other)]
            assert sorted(f.result()["outcome"] for f in futures) == ["published", "unchanged"]
        assert saved(c) == initial[0]
        for user, statement in (
            ("fpl_api", "UPDATE player SET value=1"),
            ("fpl_api", "INSERT INTO private.prediction_release DEFAULT VALUES"),
            ("fixture_writer", "DELETE FROM player"),
            ("fixture_writer", "UPDATE player SET fpl_id=1"),
            ("fixture_writer", "SELECT * FROM private.squad_history"),
        ):
            with closing(connect(user)) as denied, pytest.raises(psycopg2.errors.InsufficientPrivilege):
                denied.set_session(readonly=False)
                denied.cursor().execute(statement)
