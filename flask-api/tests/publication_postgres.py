"""Only run from scripts/test-prediction-publication.sh against disposable loopback PG."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta

import psycopg2
import pytest
from psycopg2.extras import Json

from gameweek_decision import digest, utc
from manual_refresh import run, scheduled_baseline
from prediction_publish import publish, restore, roster, scalar
from prediction_stage import Candidate, Player

OWNER = "11111111-1111-4111-8111-111111111111"
SEASON = "2026-27"


@pytest.fixture(scope="module", autouse=True)
def database_clock():
    global START
    with closing(connect("postgres")) as admin:
        START = scalar(admin.cursor(), "SELECT clock_timestamp()") - timedelta(minutes=5)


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
        with pytest.raises(ValueError, match="Manual first"):
            scheduled_baseline(writer)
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
            assert live["livePrices"] is None
            assert live["forecastDeadline"] == one["deadline"]
            assert live["gameweek"] == 18 and live["predictionVersion"] == one["release"]
            assert live["season"] == SEASON and live["publishedAt"]
            one["published"] = live["publishedAt"]
        assert saved(c) == initial[0]
        assert utc(publish(writer, first)["published"]) == utc(one["published"])
        with closing(connect("postgres")) as recovery:
            restore(recovery, one["release"])
        assert snapshot(c) == initial
        one = publish(writer, first, approved_baseline=baseline)
        with closing(connect("market_test")) as market:
            stamp = scalar(c, "SELECT clock_timestamp()")
            ids = scalar(c, "SELECT array_agg(fpl_id) FROM public.player WHERE season=%s", (SEASON,))
            facts = Json(dict(roster={str(k): dict(ep=0) for k in ids}))
            with market:
                mc = market.cursor()
                mc.execute("INSERT INTO private.live_feed VALUES (%s,'fixtures',%s,%s,%s)",
                           (SEASON, stamp, stamp, Json(dict(deadlines=[one["deadline"]]*18))))
                query = "SELECT private.capture_forecast(%s,%s,%s,%s)"
                args = (stamp, 18, one["deadline"], facts)
                assert not scalar(mc, query, (stamp, 17, one["deadline"], facts))
                assert scalar(mc, query, args)
                assert not scalar(mc, query, args)
            assert scalar(c, "SELECT payload->'officialCount' FROM private.live_feed WHERE kind='performance'") == len(ids)
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                market.cursor().execute("SELECT * FROM private.forecast_snapshot")
            c.execute("DELETE FROM private.live_feed")
        before = snapshot(c)
        c.execute("""CREATE OR REPLACE FUNCTION abort_write() RETURNS trigger LANGUAGE plpgsql AS $$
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
        assert utc(publish(writer, first)["published"]) == utc(one["published"])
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


def test_reviewed_admission():
    with closing(connect("postgres")) as admin, closing(connect("fixture_writer")) as writer:
        admin.autocommit = True
        c = admin.cursor()
        c.execute("""CREATE OR REPLACE FUNCTION abort_write() RETURNS trigger LANGUAGE plpgsql AS $$
                     BEGIN RAISE EXCEPTION 'injected'; END $$""")
        # The synthetic fixture uses explicit internal IDs. Production uses a sequence.
        c.execute("SELECT setval('player_id_seq', (SELECT max(id) FROM player))")
        original = snapshot(c)
        rows = original[1]
        new = (99999, 692, "Robinson", "DEF", "Hull City", 4.0, 0, 0, 0.0, None)
        additions = [new,
                     (100000, 693, "Ezenwata", "FWD", "Chelsea", 4.5, 0, 0, 1.0, None),
                     (100001, 694, "Kindon", "DEF", "Sunderland", 4.0, 0, 0, 0.0, None),
                     (100002, 695, "Scott", "MID", "Sunderland", 4.5, 0, 0, 0.0, None)]
        clubs = {"Club 1": "Hull City", "Club 2": "Chelsea", "Club 3": "Sunderland"}
        mapped = [(*r[:4], clubs.get(r[4], r[4]), *r[5:]) for r in rows]
        raw = candidate(mapped + additions, 4)
        added = Candidate(raw.metadata, raw.players, ((692, 669042), (693, 630811), (694, 578589), (695, 610820)))
        with pytest.raises(ValueError, match="code"):
            run(writer, raw, "compare")
        wrong = Candidate(raw.metadata, raw.players[:-1] + (raw.players[-1]._replace(team="Other"),), added.codes)
        with pytest.raises(ValueError, match="Unapproved"):
            run(writer, wrong, "compare")
        with pytest.raises(ValueError, match="Unapproved"):
            run(writer, candidate(rows + [(99999, 696, *new[2:])], 4), "compare")
        c.execute("INSERT INTO player(fpl_id,season) VALUES (692,'2025-26')")
        with pytest.raises(ValueError, match="another season"):
            run(writer, added, "compare")
        c.execute("DELETE FROM player WHERE season='2025-26' AND fpl_id=692")
        run(writer, added, "compare")
        assert snapshot(c) == original
        c.execute("""CREATE TRIGGER fail BEFORE INSERT ON private.prediction_release
                     FOR EACH STATEMENT EXECUTE FUNCTION abort_write()""")
        with pytest.raises(psycopg2.errors.RaiseException):
            run(writer, added, "publish", digest(rows), "18")
        c.execute("DROP TRIGGER fail ON private.prediction_release")
        assert snapshot(c) == original
        run(writer, added, "publish", digest(rows), "18")
        after = roster(c)
        assert len(after) == len(rows) + len(additions) and saved(c) == original[0]
        assert [r[:2] for r in after[:len(rows)]] == [r[:2] for r in rows]
        local_id = after[-1][0]
        assert [r[1:5] for r in after[len(rows):]] == [r[1:5] for r in additions]
        version = json.loads(added.metadata)["release"]
        assert after[-1][-1] == version
        c.execute("UPDATE private.squad_history SET previous_ids=array_append(previous_ids,%s)", (local_id,))
        with closing(connect("postgres")) as recovery, pytest.raises(ValueError, match="referenced"):
            restore(recovery, version)
        assert roster(c) == after
        c.execute("UPDATE private.squad_history SET previous_ids=array_remove(previous_ids,%s)", (local_id,))
        with closing(connect("postgres")) as recovery:
            restore(recovery, version)
        restored = snapshot(c)
        assert restored[:3] == original[:3]
        if original[3]:
            # Recovery consumes the single previous image, retaining the restored release metadata.
            assert restored[3] == [dict(original[3][0], previous={})]
        else:
            assert restored[3] is None
        for query in ("INSERT INTO player(fpl_id) VALUES (693)",
                      "UPDATE private.player_admission SET player_code=1"):
            with writer, pytest.raises(psycopg2.errors.InsufficientPrivilege):
                writer.cursor().execute(query)


def test_scheduled_transition(monkeypatch, tmp_path):
    import manual_refresh as runner

    with closing(connect("postgres")) as admin, closing(connect("fixture_writer")) as writer:
        admin.autocommit = True
        c = admin.cursor()
        original = snapshot(c)
        baseline, previous = scheduled_baseline(writer)
        assert previous == 18
        raw = candidate(original[1], 10)
        meta = dict(json.loads(raw.metadata), target=19, cutoff=18)
        meta["release"] = digest([SEASON, 19, 18, meta["source_hash"], "fixture", "a"*64, "fixture-v1"])
        payload = json.dumps([json.dumps(meta), raw.players, []]).encode()
        (tmp_path / "forecast.json").write_bytes(payload)
        import hashlib
        for key, value in dict(GITHUB_EVENT_NAME="schedule", GITHUB_REF="refs/heads/main",
                               GITHUB_REF_PROTECTED="true", SCHEDULE_ENABLED="true", RUNNER_TEMP=str(tmp_path),
                               GITHUB_RUN_ID="10", GITHUB_SHA="b"*40, PREVIOUS="18", SCHEDULE_BASELINE=baseline,
                               CANDIDATE_HASH=hashlib.sha256(payload).hexdigest()).items():
            monkeypatch.setenv(key, value)
        monkeypatch.setattr("sys.argv", ["manual_refresh.py", "database"])
        monkeypatch.setattr(runner, "database_step", lambda env, fn: fn(writer))
        assert runner.main() == 0
        assert scheduled_baseline(writer)[1] == 19
        with pytest.raises(ValueError, match="baseline changed"):
            runner.main()
        with closing(connect("postgres")) as recovery:
            restore(recovery, meta["release"])
        assert snapshot(c)[:3] == original[:3]
        assert scheduled_baseline(writer) == (baseline, previous)


def test_market_isolation():
    import gzip
    from pathlib import Path
    from market_refresh import publish as poll

    data, games = json.loads(gzip.decompress(Path("tests/fixtures/market19.json.gz").read_bytes()))
    with closing(connect("market_test")) as writer, closing(connect("postgres")) as admin:
        cur = admin.cursor()
        fingerprint = "select private.prediction_fingerprint('2026-27')"
        prior = scalar(cur, fingerprint)
        poll(writer, START, data, games)
        data["elements"][0]["now_cost"] += 1
        games[0]["event"] = None
        for minutes in (1, 1, 2):
            poll(writer, START + timedelta(minutes=minutes), data, games)
        assert scalar(cur, "select count(*) from private.live_change") == 2
        assert scalar(cur, "select bool_and(checked > changed) from private.live_feed")
        with pytest.raises(ValueError):
            poll(writer, START, data, games)
        assert scalar(cur, fingerprint) == prior
        # The synthetic roster uses FPL IDs offset by 5000. Match just one internal ID.
        cur.execute("UPDATE public.player SET fpl_id=1 WHERE id=2")
        query = "SELECT private.optimization_context(%s,%s)"
        live = scalar(cur, query, (OWNER, SEASON))
        assert live["livePrices"]["byPlayer"] == {"2": 63}
        assert scalar(cur, query, ("33333333-3333-4333-8333-333333333333", SEASON)) is None
        admin.rollback()
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            writer.cursor().execute("select * from public.player")


def test_deadline_minutes_archive():
    # The market runner can supply current facts but cannot edit the archive.
    with closing(connect("market_test")) as writer, closing(connect("postgres")) as admin:
        cur = admin.cursor()
        now = scalar(cur, "select clock_timestamp()")
        payload = dict(status="ok", week=19, deadline=(now + timedelta(hours=2)).isoformat(),
                       published=(now - timedelta(minutes=5)).isoformat(), values={"10": {"90": 72}})
        with writer:
            writer.cursor().execute("""INSERT INTO private.live_feed VALUES (%s,'minutes',%s,%s,%s)
                ON CONFLICT (season,kind) DO UPDATE SET checked=excluded.checked,
                changed=excluded.changed,payload=excluded.payload""", (SEASON, now, now, Json(payload)))
        with writer:
            for status, age in (("ok", 10), ("stale", 1), ("ok", 5)):
                revision = dict(payload, status=status, published=(now-timedelta(minutes=age)).isoformat(),
                                values={"10": {"90": 25}})
                writer.cursor().execute("UPDATE private.live_feed SET payload=%s WHERE kind='minutes'",
                                        (Json(revision),))
        assert scalar(cur, "select payload from private.deadline_minutes where gameweek=19") == payload
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            writer.cursor().execute("select * from private.deadline_minutes")
