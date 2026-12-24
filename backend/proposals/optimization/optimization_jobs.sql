-- PROPOSAL ONLY. Not in any Flyway location. The lead assigns the private version number.
-- Requires private V12 (hosted_owner.squad_revision, squad_history, fpl_squad_reader).
--
-- The API login keeps its read-only default and gets no table access here. It can only
-- execute the functions below, each inside an explicit read-write transaction.

-- Which gameweek the current predictions are for. Nothing in public.player records this.
-- The fingerprint ties the label to the exact numbers, so a later silent refresh
-- shows "unknown" instead of an old date.
CREATE TABLE private.prediction_release (
    season text NOT NULL,
    version text NOT NULL,
    gameweek integer NOT NULL CHECK (gameweek BETWEEN 1 AND 38),
    published_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    fingerprint text NOT NULL,
    PRIMARY KEY (season, version)
);

CREATE TABLE private.optimization_job (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    seq bigint GENERATED ALWAYS AS IDENTITY,            -- newest first without clock ties
    user_id bigint NOT NULL REFERENCES private.hosted_owner(user_id) ON DELETE CASCADE,
    idempotency_key text NOT NULL CHECK (idempotency_key ~ '^[A-Za-z0-9_-]{8,64}$'),
    request jsonb NOT NULL CHECK (octet_length(request::text) <= 8192),
    season text NOT NULL,
    gameweek integer CHECK (gameweek BETWEEN 1 AND 38), -- null while the release is unlabelled
    prediction_version text NOT NULL,
    predictions_published_at timestamptz,
    squad_revision bigint NOT NULL,
    input jsonb,                                        -- immutable snapshot, dropped when finished
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','running','completed','failed','cancelled','expired')),
    result jsonb CHECK (octet_length(result::text) <= 65536),
    error_code text CHECK (error_code ~ '^[A-Z_]{3,40}$'),
    attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    lease_owner uuid,
    lease_until timestamptz,
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    started_at timestamptz,
    finished_at timestamptz,
    expires_at timestamptz NOT NULL DEFAULT clock_timestamp() + interval '90 minutes',
    UNIQUE (user_id, idempotency_key),
    CHECK ((status = 'running') = (lease_owner IS NOT NULL AND lease_until IS NOT NULL)),
    CHECK ((status = 'completed') = (result IS NOT NULL)),
    CHECK ((status IN ('queued','running')) = (finished_at IS NULL)),
    CHECK ((status IN ('queued','running')) = (input IS NOT NULL)),
    CHECK (status NOT IN ('failed','expired') OR error_code IS NOT NULL)
);
-- At most one solver runs, and an owner has at most one unfinished job, whatever the callers do.
CREATE UNIQUE INDEX optimization_one_running ON private.optimization_job ((true)) WHERE status = 'running';
CREATE UNIQUE INDEX optimization_one_active ON private.optimization_job (user_id) WHERE status IN ('queued','running');
CREATE INDEX optimization_latest ON private.optimization_job (user_id, seq DESC);
CREATE INDEX optimization_expiry ON private.optimization_job (expires_at);

ALTER TABLE private.prediction_release ENABLE ROW LEVEL SECURITY;
ALTER TABLE private.optimization_job ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON private.prediction_release, private.optimization_job
    FROM PUBLIC, anon, authenticated, fpl_squad_reader;

-- ---------------------------------------------------------------- internal helpers

CREATE FUNCTION private.prediction_fingerprint(active_season text) RETURNS text
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT md5(string_agg(concat_ws(':', id, coalesce(predicted_points::text,'-'),
                                    coalesce(predicted_points_version,'-')), ',' ORDER BY id))
    FROM public.player WHERE season = active_season
$$;

-- Everything a request is checked against and solved from, read in one statement snapshot.
-- Unusable rows are left out and counted. Nothing is defaulted or filled in.
CREATE FUNCTION private.optimization_snapshot(owner_id bigint, active_season text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
WITH owner AS (
    SELECT o.squad_revision, h.lineup
    FROM private.hosted_owner o
    LEFT JOIN public.team t ON t.user_id = o.user_id
    LEFT JOIN private.squad_history h ON h.team_id = t.id AND h.revision = o.squad_revision
        AND h.season = active_season
    WHERE o.user_id = owner_id
), picks AS (
    SELECT tp.player_id FROM public.team t JOIN public.team_players tp ON tp.team_id = t.id WHERE t.user_id = owner_id
), versions AS (
    SELECT min(predicted_points_version) AS version, count(DISTINCT predicted_points_version) AS found
    FROM public.player WHERE season = active_season
), rows AS (
    SELECT p.*, p.id IN (SELECT player_id FROM picks) AS owned,
           coalesce(p.season = active_season AND p.position IN ('GK','DEF','MID','FWD')
             AND btrim(p.team) <> '' AND btrim(p.name) <> '', false) AS valid,
           coalesce(p.predicted_points_version IS NOT NULL
             AND p.predicted_points BETWEEN -100 AND 100, false) AS predicted,
           coalesce(p.value BETWEEN 0.1 AND 100, false) AS priced
    FROM public.player p WHERE p.season = active_season OR p.id IN (SELECT player_id FROM picks)
), release AS (
    SELECT r.gameweek, r.published_at FROM private.prediction_release r JOIN versions v ON r.version = v.version
    WHERE r.season = active_season AND v.found = 1 AND r.fingerprint = private.prediction_fingerprint(active_season)
)
SELECT jsonb_build_object(
    'season', active_season,
    'squadRevision', o.squad_revision,
    'predictionVersion', CASE WHEN v.found = 1 THEN v.version END,
    'gameweek', (SELECT gameweek FROM release),
    'publishedAt', (SELECT published_at FROM release),
    -- Only a synced squad has a bank the owner confirmed. Legacy budgets mean something else.
    'bankTenths', round((o.lineup->>'bank')::numeric * 10)::integer,
    'squad', coalesce((SELECT jsonb_agg(id ORDER BY id) FROM rows WHERE owned AND valid), '[]'),
    'squadSize', (SELECT count(*) FROM picks),
    'squadShape', (SELECT jsonb_object_agg(position, n) FROM
                   (SELECT position, count(*) n FROM rows WHERE owned AND valid GROUP BY position) s),
    'squadMissingPredictions', (SELECT count(*) FROM rows WHERE owned AND NOT (valid AND predicted)),
    'squadMissingPrices', (SELECT count(*) FROM rows WHERE owned AND NOT priced),
    'unusablePlayers', (SELECT count(*) FROM rows WHERE NOT owned AND NOT (valid AND predicted AND priced)),
    'currentLineup', (SELECT jsonb_agg(jsonb_build_object('id', r.id, 'slot', (pick->>'slot')::int,
                             'captain', coalesce((pick->>'captain')::boolean, false)) ORDER BY (pick->>'slot')::int)
                      FROM jsonb_array_elements(o.lineup->'players') pick
                      JOIN rows r ON r.fpl_id = (pick->>'id')::bigint AND r.owned
                      WHERE pick->>'slot' IS NOT NULL),
    'players', coalesce((SELECT jsonb_agg(jsonb_build_object('id', id, 'name', name, 'position', position, 'club', team,
                             'price', CASE WHEN priced THEN round(value::numeric * 10)::integer END, 'points', round(predicted_points::numeric, 4),
                             'totalPoints', total_points) ORDER BY id)
                         FROM rows WHERE valid AND predicted AND (owned OR priced)), '[]'))
FROM owner o CROSS JOIN versions v
$$;

-- What a client may see. Never includes the snapshot, lease or numeric owner.
-- Overdue work reads as expired even before a sweep gets to it.
CREATE FUNCTION private.optimization_view(job private.optimization_job) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT jsonb_build_object('jobId', job.id, 'status', CASE WHEN job.status IN ('queued','running')
            AND job.expires_at <= clock_timestamp() THEN 'expired' ELSE job.status END, 'request', job.request, 'season', job.season,
        'gameweek', job.gameweek, 'predictionVersion', job.prediction_version,
        'predictionsPublishedAt', job.predictions_published_at, 'squadRevision', job.squad_revision,
        'attempts', job.attempts, 'createdAt', job.created_at, 'startedAt', job.started_at,
        'finishedAt', job.finished_at, 'expiresAt', job.expires_at, 'errorCode', job.error_code, 'result', job.result)
$$;

-- Expire, purge and recover. Runs inside claims and submissions, so no scheduler is needed.
-- Finished rows stay readable for 90 minutes, matching the Redis queue this replaces.
CREATE FUNCTION private.optimization_sweep() RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE instant timestamptz := clock_timestamp();
BEGIN
    DELETE FROM private.optimization_job WHERE id IN (SELECT id FROM private.optimization_job
        WHERE expires_at <= instant AND status NOT IN ('queued','running') FOR UPDATE SKIP LOCKED LIMIT 100);
    UPDATE private.optimization_job SET status = 'expired', error_code = 'EXPIRED', input = NULL, lease_owner = NULL,
           lease_until = NULL, finished_at = instant, expires_at = instant + interval '90 minutes'
      WHERE id IN (SELECT id FROM private.optimization_job WHERE status IN ('queued','running')
        AND expires_at <= instant FOR UPDATE SKIP LOCKED);
    -- A lapsed lease means the worker died or stalled. Retry it, up to three attempts.
    UPDATE private.optimization_job SET lease_owner = NULL, lease_until = NULL,
           status = CASE WHEN attempts < 3 THEN 'queued' ELSE 'failed' END,
           available_at = instant,
           error_code = CASE WHEN attempts < 3 THEN NULL ELSE 'WORKER_LOST' END,
           input = CASE WHEN attempts < 3 THEN input END,
           finished_at = CASE WHEN attempts < 3 THEN NULL ELSE instant END,
           expires_at = CASE WHEN attempts < 3 THEN expires_at ELSE instant + interval '90 minutes' END
      WHERE id IN (SELECT id FROM private.optimization_job WHERE status = 'running'
        AND lease_until <= instant FOR UPDATE SKIP LOCKED);
END $$;

-- ---------------------------------------------------------------- owner API

-- NULL means the subject is not linked. Read-only.
CREATE FUNCTION private.optimization_context(subject uuid, active_season text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT private.optimization_snapshot(o.user_id, active_season) - 'players' - 'squad' - 'currentLineup'
        || jsonb_build_object('latestJob', (SELECT private.optimization_view(j) FROM private.optimization_job j
            WHERE j.user_id = o.user_id AND (j.finished_at IS NULL OR j.expires_at > clock_timestamp()) ORDER BY j.seq DESC LIMIT 1))
    FROM private.hosted_owner o WHERE o.auth_subject = subject
$$;

-- Returns {"job": ...} or {"code": ...}. NULL means the subject is not linked.
CREATE FUNCTION private.optimization_submit(subject uuid, key text, active_season text, submitted jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    owner_id bigint;
    snapshot jsonb;
    job private.optimization_job;
    mode text := submitted->>'mode';
    ids bigint[];
BEGIN
    -- Serializes submissions with each other and with a squad sync for this owner.
    -- Always lock the owner before any job row.
    SELECT user_id INTO owner_id FROM private.hosted_owner WHERE auth_subject = subject FOR UPDATE;
    IF NOT FOUND THEN RETURN NULL; END IF;
    PERFORM private.optimization_sweep();

    SELECT * INTO job FROM private.optimization_job WHERE user_id = owner_id AND idempotency_key = key;
    IF FOUND THEN
        IF job.request = submitted THEN RETURN jsonb_build_object('job', private.optimization_view(job)); END IF;
        RETURN jsonb_build_object('code', 'IDEMPOTENCY_KEY_REUSED');
    END IF;

    snapshot := private.optimization_snapshot(owner_id, active_season);
    IF submitted->>'season' IS DISTINCT FROM active_season THEN
        RETURN jsonb_build_object('code', 'SEASON_MISMATCH');
    ELSIF submitted->'squadRevision' IS DISTINCT FROM snapshot->'squadRevision' THEN
        RETURN jsonb_build_object('code', 'SQUAD_CHANGED');
    ELSIF snapshot->>'predictionVersion' IS NULL THEN
        RETURN jsonb_build_object('code', 'PREDICTIONS_UNAVAILABLE');
    ELSIF submitted->'predictionVersion' IS DISTINCT FROM snapshot->'predictionVersion' THEN
        RETURN jsonb_build_object('code', 'PREDICTIONS_CHANGED');
    ELSIF submitted->'gameweek' IS DISTINCT FROM snapshot->'gameweek' THEN
        RETURN jsonb_build_object('code', 'GAMEWEEK_CHANGED');
    ELSIF (snapshot->>'squadMissingPredictions')::int > 0 THEN
        RETURN jsonb_build_object('code', 'SQUAD_PREDICTIONS_MISSING');
    ELSIF (snapshot->>'squadSize')::int <> 15
       OR snapshot->'squadShape' IS DISTINCT FROM '{"GK":2,"DEF":5,"MID":5,"FWD":3}'::jsonb THEN
        RETURN jsonb_build_object('code', 'SQUAD_INCOMPLETE');
    ELSIF mode = 'TRANSFERS' AND (snapshot->>'squadMissingPrices')::int > 0 THEN
        RETURN jsonb_build_object('code', 'SQUAD_PRICES_MISSING');
    ELSIF mode = 'TRANSFERS' AND coalesce(submitted->'bankTenths', 'null') = 'null'
       AND snapshot->'bankTenths' = 'null' THEN
        RETURN jsonb_build_object('code', 'BANK_REQUIRED');
    END IF;
    SELECT array_agg(value::bigint) INTO ids FROM jsonb_array_elements_text(
        submitted->'lockedPlayerIds' || (submitted->'excludedPlayerIds'));
    IF ids IS NOT NULL AND NOT ids <@ (SELECT array_agg((p->>'id')::bigint)
            FROM jsonb_array_elements(snapshot->'players') p) THEN
        RETURN jsonb_build_object('code', 'UNKNOWN_PLAYER');
    END IF;
    IF (SELECT count(*) FROM private.optimization_job WHERE user_id = owner_id) >= 20 THEN
        RETURN jsonb_build_object('code', 'TOO_MANY_JOBS');
    END IF;

    -- A deliberate new request replaces the unfinished one. Its worker finds the lease gone.
    UPDATE private.optimization_job SET status = 'cancelled', error_code = 'SUPERSEDED', input = NULL,
           lease_owner = NULL, lease_until = NULL, finished_at = clock_timestamp(),
           expires_at = clock_timestamp() + interval '90 minutes'
      WHERE user_id = owner_id AND status IN ('queued','running');
    INSERT INTO private.optimization_job(user_id, idempotency_key, request, season, gameweek, prediction_version,
                                         predictions_published_at, squad_revision, input)
      VALUES (owner_id, key, submitted, active_season, (snapshot->>'gameweek')::int, snapshot->>'predictionVersion',
              (snapshot->>'publishedAt')::timestamptz, (snapshot->>'squadRevision')::bigint, snapshot)
      RETURNING * INTO job;
    RETURN jsonb_build_object('job', private.optimization_view(job));
END $$;

-- NULL for missing, expired and other owners' jobs alike.
CREATE FUNCTION private.optimization_find(subject uuid, job_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT private.optimization_view(j) FROM private.optimization_job j
    JOIN private.hosted_owner o ON o.user_id = j.user_id
    WHERE o.auth_subject = subject AND j.id = job_id
      AND (j.finished_at IS NULL OR j.expires_at > clock_timestamp())
$$;

-- Idempotent. A finished job is returned unchanged.
CREATE FUNCTION private.optimization_cancel(subject uuid, job_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    UPDATE private.optimization_job j SET status = 'cancelled', error_code = 'CANCELLED', input = NULL,
           lease_owner = NULL, lease_until = NULL, finished_at = clock_timestamp(),
           expires_at = clock_timestamp() + interval '90 minutes'
      FROM private.hosted_owner o WHERE o.user_id = j.user_id AND o.auth_subject = subject
       AND j.id = job_id AND j.status IN ('queued','running') AND j.expires_at > clock_timestamp();
    RETURN private.optimization_find(subject, job_id);
END $$;

-- ---------------------------------------------------------------- worker API

-- {"job": {...}} with a new lease, or {"waitMs": n} until something could be claimable,
-- or {} when nothing is unfinished and the worker can sleep until it is woken.
CREATE FUNCTION private.optimization_claim(worker uuid, lease_seconds integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    job private.optimization_job;
    due timestamptz;
BEGIN
    IF lease_seconds NOT BETWEEN 1 AND 600 THEN RAISE EXCEPTION 'Invalid lease'; END IF;
    -- One claimer at a time. The unique index is the backstop.
    IF NOT pg_try_advisory_xact_lock(hashtext('private.optimization_claim')) THEN
        RETURN jsonb_build_object('waitMs', 1000);
    END IF;
    PERFORM private.optimization_sweep();
    IF NOT EXISTS (SELECT FROM private.optimization_job WHERE status = 'running') THEN
        UPDATE private.optimization_job SET status = 'running', attempts = attempts + 1, lease_owner = worker,
               lease_until = clock_timestamp() + make_interval(secs => lease_seconds),
               started_at = coalesce(started_at, clock_timestamp())
          WHERE id = (SELECT id FROM private.optimization_job WHERE status = 'queued'
                AND available_at <= clock_timestamp() ORDER BY seq FOR UPDATE SKIP LOCKED LIMIT 1)
          RETURNING * INTO job;
        IF FOUND THEN
            RETURN jsonb_build_object('job', jsonb_build_object('id', job.id, 'attempt', job.attempts,
                'request', job.request, 'input', job.input));
        END IF;
    END IF;
    SELECT min(CASE status WHEN 'running' THEN lease_until ELSE available_at END) INTO due
      FROM private.optimization_job WHERE status IN ('queued','running');
    IF due IS NULL THEN RETURN '{}'; END IF;
    RETURN jsonb_build_object('waitMs',
        greatest(250, ceil(extract(epoch FROM due - clock_timestamp()) * 1000))::bigint);
END $$;

-- False tells the worker to stop: cancelled, superseded, expired or reclaimed.
CREATE FUNCTION private.optimization_heartbeat(job_id uuid, worker uuid, attempt integer, lease_seconds integer)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF lease_seconds NOT BETWEEN 1 AND 600 THEN RAISE EXCEPTION 'Invalid lease'; END IF;
    UPDATE private.optimization_job SET lease_until = clock_timestamp() + make_interval(secs => lease_seconds)
      WHERE id = job_id AND status = 'running' AND lease_owner = worker AND attempts = attempt
        AND lease_until > clock_timestamp() AND expires_at > clock_timestamp();
    RETURN FOUND;
END $$;

-- The only way to publish. Requires the live lease from the same attempt and an unchanged squad.
-- outcome: completed | failed | retry (backs off, then fails) | release (clean shutdown).
CREATE FUNCTION private.optimization_finish(job_id uuid, worker uuid, attempt integer, outcome text,
    answer jsonb, code text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    job private.optimization_job;
    revision bigint;
    instant timestamptz := clock_timestamp();
BEGIN
    IF outcome NOT IN ('completed','failed','retry','release') THEN RAISE EXCEPTION 'Invalid outcome'; END IF;
    -- Lock the owner first, in the same order as submissions and squad syncs.
    SELECT o.squad_revision INTO revision FROM private.hosted_owner o
      WHERE o.user_id = (SELECT user_id FROM private.optimization_job WHERE id = job_id) FOR SHARE;
    SELECT * INTO job FROM private.optimization_job WHERE id = job_id AND status = 'running'
       AND lease_owner = worker AND attempts = attempt AND lease_until > instant FOR UPDATE;
    IF NOT FOUND THEN RETURN 'stale'; END IF;
    IF revision IS DISTINCT FROM job.squad_revision THEN
        outcome := 'failed'; answer := NULL; code := 'SQUAD_CHANGED';
    ELSIF outcome IN ('retry','release') AND job.attempts >= 3 THEN
        outcome := 'failed'; code := coalesce(code, 'WORKER_LOST');
    END IF;
    IF outcome IN ('retry','release') THEN
        UPDATE private.optimization_job SET status = 'queued', lease_owner = NULL, lease_until = NULL,
               available_at = instant + CASE outcome WHEN 'retry' THEN interval '2 seconds' * job.attempts
                                                     ELSE interval '0' END
          WHERE id = job_id;
        RETURN 'queued';
    END IF;
    UPDATE private.optimization_job SET status = outcome, input = NULL, lease_owner = NULL, lease_until = NULL,
           result = CASE outcome WHEN 'completed' THEN answer END,
           error_code = CASE outcome WHEN 'failed' THEN code END,
           finished_at = instant, expires_at = instant + interval '90 minutes'
      WHERE id = job_id;
    RETURN outcome;
END $$;

-- ---------------------------------------------------------------- privileges

REVOKE ALL ON FUNCTION private.prediction_fingerprint(text), private.optimization_snapshot(bigint,text),
    private.optimization_view(private.optimization_job), private.optimization_sweep(),
    private.optimization_context(uuid,text), private.optimization_submit(uuid,text,text,jsonb),
    private.optimization_find(uuid,uuid), private.optimization_cancel(uuid,uuid),
    private.optimization_claim(uuid,integer), private.optimization_heartbeat(uuid,uuid,integer,integer),
    private.optimization_finish(uuid,uuid,integer,text,jsonb,text)
  FROM PUBLIC, anon, authenticated;
-- The helpers stay ungranted. Only the migration owner can reach them.
GRANT EXECUTE ON FUNCTION private.optimization_context(uuid,text), private.optimization_submit(uuid,text,text,jsonb),
    private.optimization_find(uuid,uuid), private.optimization_cancel(uuid,uuid),
    private.optimization_claim(uuid,integer), private.optimization_heartbeat(uuid,uuid,integer,integer),
    private.optimization_finish(uuid,uuid,integer,text,jsonb,text)
  TO fpl_squad_reader;
