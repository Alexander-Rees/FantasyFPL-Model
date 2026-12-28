-- PROPOSAL ONLY. Turn HOSTED_OPTIMIZATION_ENABLED off first. Squads, history and players are untouched.
-- Emergency stop without dropping anything: run only the REVOKE.
REVOKE EXECUTE ON FUNCTION private.optimization_context(uuid,text), private.optimization_submit(uuid,text,text,jsonb),
    private.optimization_find(uuid,uuid), private.optimization_cancel(uuid,uuid),
    private.optimization_claim(uuid,integer), private.optimization_heartbeat(uuid,uuid,integer,integer),
    private.optimization_finish(uuid,uuid,integer,text,jsonb,text) FROM fpl_squad_reader;
DROP FUNCTION private.optimization_context(uuid,text), private.optimization_submit(uuid,text,text,jsonb),
    private.optimization_find(uuid,uuid), private.optimization_cancel(uuid,uuid),
    private.optimization_claim(uuid,integer), private.optimization_heartbeat(uuid,uuid,integer,integer),
    private.optimization_finish(uuid,uuid,integer,text,jsonb,text), private.optimization_sweep(),
    private.optimization_view(private.optimization_job), private.optimization_snapshot(bigint,text),
    private.prediction_fingerprint(text);
DROP TABLE private.optimization_job, private.prediction_release;
