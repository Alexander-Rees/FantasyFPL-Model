package com.example.demo.service.optimization;

import static com.example.demo.service.optimization.OptimizationDb.*;
import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/** Job state in real Postgres, through the restricted login. */
class OptimizationJobIT {
    private static final UUID WORKER = UUID.randomUUID();
    private static final JsonNode RESULT = JSON.createObjectNode().put("predictedPoints", 61.5);

    @BeforeEach
    void clean() {
        reset();
    }

    private static UUID claimed(JsonNode claim) {
        return UUID.fromString(claim.path("job").path("id").textValue());
    }

    private static <T> List<T> together(int count, Callable<T> action) throws Exception {
        ExecutorService pool = Executors.newFixedThreadPool(count);
        CyclicBarrier barrier = new CyclicBarrier(count);
        try {
            List<Future<T>> futures = new ArrayList<>();
            for (int i = 0; i < count; i++) {
                futures.add(pool.submit(() -> {
                    barrier.await();
                    return action.call();
                }));
            }
            List<T> results = new ArrayList<>();
            for (Future<T> future : futures) results.add(future.get());
            return results;
        } finally {
            pool.shutdownNow();
        }
    }

    private static void lapse(UUID job) {
        ADMIN.update("update private.optimization_job set lease_until = clock_timestamp() - interval '1 second' where id = ?", job);
    }

    private static void require(String code, ObjectNode body) {
        assertEquals(code, submit(body).path("code").asText(), body.toString());
        assertEquals(0, ADMIN.queryForObject("select count(*) from private.optimization_job where status = 'queued'", Integer.class));
    }

    @Test
    void lifecyclePersistsTimestampsAndNinetyMinuteRetention() {
        UUID job = submitted(request("TRANSFERS"));
        JsonNode queued = find(job);
        assertEquals("queued", queued.path("status").asText());
        assertTrue(queued.path("startedAt").isNull());
        JsonNode claim = STORE.claim(WORKER, 60);
        assertEquals(job, claimed(claim));
        assertEquals(700, claim.path("job").path("input").path("players").size());
        assertEquals("running", status(job));
        assertTrue(STORE.heartbeat(job, WORKER, 1, 60));
        assertEquals("completed", STORE.finish(job, WORKER, 1, "completed", RESULT, null));
        JsonNode done = OptimizationDb.store().find(OWNER, job); // a new instance sees it, as after a restart
        assertEquals(61.5, done.path("result").path("predictedPoints").doubleValue());
        assertEquals(Duration.ofMinutes(90), Duration.between(OffsetDateTime.parse(done.path("finishedAt").asText()),
                OffsetDateTime.parse(done.path("expiresAt").asText())));
        assertEquals("fixture-v1", done.path("predictionVersion").asText());
        for (String hidden : List.of("input", "leaseOwner", "userId", "idempotencyKey")) assertFalse(done.has(hidden));
        assertNull(ADMIN.queryForObject("select input::text from private.optimization_job", String.class));
        assertEquals("{}", STORE.claim(WORKER, 60).toString());
        assertEquals("stale", STORE.finish(job, WORKER, 1, "failed", null, "INTERNAL"));
    }

    @Test
    void onlyOneOfManySimultaneousClaimsWins() throws Exception {
        for (int round = 0; round < 5; round++) {
            reset();
            UUID job = submitted(request("LINEUP"));
            List<JsonNode> claims = together(8, () -> STORE.claim(UUID.randomUUID(), 60));
            assertEquals(1, claims.stream().filter(claim -> claim.has("job")).count());
            assertEquals(1, find(job).path("attempts").intValue());
            assertTrue(claims.stream().filter(claim -> !claim.has("job")).allMatch(claim -> claim.path("waitMs").longValue() > 0));
        }
    }

    @Test
    void duplicateSubmissionsShareOneJobAndDeliberateRepeatsDoNot() throws Exception {
        ObjectNode body = request("TRANSFERS");
        Set<UUID> ids = new HashSet<>();
        together(8, () -> id(submit(body, "same-key-0001"))).forEach(ids::add);
        assertEquals(1, ids.size());
        ObjectNode reordered = JSON.createObjectNode().put("bankTenths", 15).put("maxTransfers", 1);
        reordered.setAll(body);
        assertTrue(ids.contains(id(submit(reordered, "same-key-0001"))));
        assertEquals("IDEMPOTENCY_KEY_REUSED", submit(body.deepCopy().put("maxTransfers", 2), "same-key-0001").path("code").asText());
        UUID repeat = id(submit(body, "same-key-0002"));
        assertFalse(ids.contains(repeat));
        // A retry after completion still returns the original job instead of solving again.
        STORE.claim(WORKER, 60);
        STORE.finish(repeat, WORKER, 1, "completed", RESULT, null);
        assertEquals("completed", submit(body, "same-key-0002").path("job").path("status").asText());
    }

    @Test
    void newerRequestSupersedesTheRunningOne() {
        UUID first = submitted(request("LINEUP"));
        STORE.claim(WORKER, 60);
        UUID second = submitted(request("TRANSFERS"));
        assertEquals("cancelled", status(first));
        assertEquals("SUPERSEDED", find(first).path("errorCode").asText());
        assertFalse(STORE.heartbeat(first, WORKER, 1, 60));
        assertEquals("stale", STORE.finish(first, WORKER, 1, "completed", RESULT, null));
        assertEquals(second.toString(), STORE.context(OWNER, SEASON).path("latestJob").path("jobId").asText());
        assertEquals(second, claimed(STORE.claim(WORKER, 60)));
    }

    @Test
    void lapsedLeaseIsReclaimedAndTheStaleWorkerCannotPublish() {
        UUID job = submitted(request("LINEUP"));
        STORE.claim(WORKER, 60);
        lapse(job);
        // Even before anyone reclaims it, a lapsed lease cannot publish or be revived.
        assertEquals("stale", STORE.finish(job, WORKER, 1, "completed", RESULT, null));
        assertFalse(STORE.heartbeat(job, WORKER, 1, 60));
        UUID other = UUID.randomUUID();
        assertEquals(2, STORE.claim(other, 60).path("job").path("attempt").intValue());
        assertEquals("stale", STORE.finish(job, WORKER, 1, "completed", RESULT, null));
        assertEquals("stale", STORE.finish(job, WORKER, 2, "completed", RESULT, null));
        assertEquals("stale", STORE.finish(job, other, 1, "completed", RESULT, null));
        assertEquals("completed", STORE.finish(job, other, 2, "completed", RESULT, null));
    }

    @Test
    void retriesAreBounded() {
        UUID crashed = submitted(request("LINEUP"));
        for (int attempt = 1; attempt <= 3; attempt++) {
            assertEquals(attempt, STORE.claim(WORKER, 60).path("job").path("attempt").intValue());
            lapse(crashed);
        }
        assertFalse(STORE.claim(WORKER, 60).has("job"));
        assertEquals("WORKER_LOST", find(crashed).path("errorCode").asText());

        UUID failing = submitted(request("LINEUP"));
        for (int attempt = 1; attempt <= 3; attempt++) {
            ADMIN.execute("update private.optimization_job set available_at = clock_timestamp()");
            STORE.claim(WORKER, 60);
            assertEquals(attempt < 3 ? "queued" : "failed", STORE.finish(failing, WORKER, attempt, "retry", null, "SOLVER_FAILED"));
            if (attempt == 1) assertTrue(STORE.claim(WORKER, 60).path("waitMs").longValue() > 1000, "backs off");
        }
        assertEquals("SOLVER_FAILED", find(failing).path("errorCode").asText());
    }

    @Test
    void cancellationWinsOverCompletion() {
        UUID queued = submitted(request("LINEUP"));
        assertEquals("cancelled", STORE.cancel(OWNER, queued).path("status").asText());
        assertFalse(STORE.claim(WORKER, 60).has("job"));
        UUID running = submitted(request("LINEUP"));
        STORE.claim(WORKER, 60);
        assertEquals("CANCELLED", STORE.cancel(OWNER, running).path("errorCode").asText());
        assertFalse(STORE.heartbeat(running, WORKER, 1, 60));
        assertEquals("stale", STORE.finish(running, WORKER, 1, "completed", RESULT, null));
        UUID done = submitted(request("LINEUP"));
        STORE.claim(WORKER, 60);
        STORE.finish(done, WORKER, 1, "completed", RESULT, null);
        assertEquals("completed", STORE.cancel(OWNER, done).path("status").asText());
    }

    @Test
    void otherOwnersCannotSeeOrTouchAJob() {
        UUID job = submitted(request("LINEUP"));
        // Production allows a single owner. Relax that here to prove isolation does not depend on it.
        ADMIN.execute("alter table private.hosted_owner drop constraint hosted_owner_pkey");
        try {
            for (boolean linked : new boolean[] {false, true}) {
                if (linked) ADMIN.update("insert into private.hosted_owner(user_id, auth_subject) values (2, ?)", STRANGER);
                assertNull(STORE.find(STRANGER, job));
                assertNull(STORE.cancel(STRANGER, job));
                assertEquals("queued", status(job));
                assertEquals(!linked, STORE.context(STRANGER, SEASON) == null);
            }
            assertTrue(STORE.context(STRANGER, SEASON).path("latestJob").isNull());
            assertEquals("SQUAD_INCOMPLETE", STORE.submit(STRANGER, "stranger-key", SEASON,
                    OptimizationRequest.parse(request("LINEUP").put("squadRevision", 0))).path("code").asText());
            assertEquals("queued", status(job));
        } finally {
            ADMIN.update("delete from private.hosted_owner where auth_subject = ?", STRANGER);
            ADMIN.execute("alter table private.hosted_owner add primary key (singleton)");
        }
        assertNull(STORE.submit(STRANGER, "stranger-key", SEASON, OptimizationRequest.parse(request("LINEUP"))));
    }

    @Test
    void changedSquadRejectsSubmissionAndCompletion() {
        ObjectNode before = request("LINEUP");
        UUID job = submitted(before);
        STORE.claim(WORKER, 60);
        sync(1.5);
        assertEquals("failed", STORE.finish(job, WORKER, 1, "completed", RESULT, null));
        assertEquals("SQUAD_CHANGED", find(job).path("errorCode").asText());
        assertTrue(find(job).path("result").isNull());
        require("SQUAD_CHANGED", before);
    }

    @Test
    void savedBankAndLineupComeOnlyFromAConfirmedSync() {
        ADMIN.execute("update team set budget = 100 where id = 10"); // a legacy budget is not a bank
        assertTrue(STORE.context(OWNER, SEASON).path("bankTenths").isNull());
        ObjectNode body = request("TRANSFERS");
        body.remove("bankTenths");
        require("BANK_REQUIRED", body);
        sync(1.5);
        assertEquals(15, STORE.context(OWNER, SEASON).path("bankTenths").intValue());
        submitted(body.put("squadRevision", revision()));
        JsonNode input = STORE.claim(WORKER, 60).path("job").path("input");
        assertEquals(15, input.path("currentLineup").size());
        assertEquals(15, input.path("squad").size());
    }

    @Test
    void incompatibleOrIncompleteDataIsRejected() {
        require("SEASON_MISMATCH", request("LINEUP").put("season", "2025-26"));
        require("PREDICTIONS_CHANGED", request("LINEUP").put("predictionVersion", "fixture-v0"));
        require("GAMEWEEK_CHANGED", request("LINEUP").put("gameweek", 17));
        long owned = picks().get(0);
        ObjectNode locked = request("TRANSFERS");
        locked.putArray("lockedPlayerIds").add(999_999);
        require("UNKNOWN_PLAYER", locked);
        ADMIN.update("update player set predicted_points_version = 'fixture-v2' where id = ?", owned);
        require("PREDICTIONS_UNAVAILABLE", request("LINEUP"));
        ADMIN.update("update player set predicted_points_version = null where id = ?", owned);
        require("SQUAD_PREDICTIONS_MISSING", request("LINEUP"));
        reset();
        ADMIN.update("update player set season = '2025-26' where id = ?", owned);
        require("SQUAD_PREDICTIONS_MISSING", request("LINEUP"));
        reset();
        ADMIN.update("update player set value = null where id = ?", owned);
        require("SQUAD_PRICES_MISSING", request("TRANSFERS"));
        submitted(request("LINEUP")); // prices do not matter for a lineup
        reset();
        ADMIN.update("delete from team_players where team_id = 10 and player_id = ?", owned);
        try {
            require("SQUAD_INCOMPLETE", request("LINEUP"));
        } finally {
            ADMIN.update("insert into team_players values (10, ?)", owned);
        }
    }

    @Test
    void unusablePoolRowsAreCountedNotGuessed() {
        long other = ADMIN.queryForObject("select min(id) from player where id not in (select player_id from team_players)", Long.class);
        ADMIN.update("update player set predicted_points_version = null where id = ?", other);
        submitted(request("TRANSFERS"));
        JsonNode input = STORE.claim(WORKER, 60).path("job").path("input");
        assertEquals(1, input.path("unusablePlayers").intValue());
        assertEquals(699, input.path("players").size());
    }

    @Test
    void queuedInputIsASnapshot() {
        submitted(request("LINEUP"));
        double before = ADMIN.queryForObject("select predicted_points from player where id = ?", Double.class, picks().get(0));
        ADMIN.update("update player set predicted_points = 99 where id = ?", picks().get(0));
        try {
            for (JsonNode player : STORE.claim(WORKER, 60).path("job").path("input").path("players")) {
                assertNotEquals(99, player.path("points").intValue());
            }
        } finally {
            ADMIN.update("update player set predicted_points = ? where id = ?", before, picks().get(0));
        }
    }

    @Test
    void gameweekLabelDisappearsWhenPredictionsChangeWithoutARelease() {
        ADMIN.execute("""
                insert into private.prediction_release(season, version, gameweek, fingerprint)
                values ('2026-27', 'fixture-v1', 17, private.prediction_fingerprint('2026-27'))""");
        JsonNode labelled = STORE.context(OWNER, SEASON);
        assertEquals(17, labelled.path("gameweek").intValue());
        assertTrue(labelled.path("publishedAt").isTextual());
        require("GAMEWEEK_CHANGED", request("LINEUP"));
        UUID job = submitted(request("LINEUP").put("gameweek", 17));
        assertTrue(find(job).path("predictionsPublishedAt").isTextual());
        long id = picks().get(0);
        ADMIN.update("update player set predicted_points = predicted_points + 1 where id = ?", id);
        try {
            assertTrue(STORE.context(OWNER, SEASON).path("gameweek").isNull());
            assertTrue(STORE.context(OWNER, SEASON).path("publishedAt").isNull());
        } finally {
            ADMIN.update("update player set predicted_points = predicted_points - 1 where id = ?", id);
        }
    }

    @Test
    void waitingWorkExpiresThenDisappears() {
        UUID job = submitted(request("LINEUP"));
        ADMIN.execute("update private.optimization_job set expires_at = clock_timestamp()");
        assertEquals("expired", status(job)); // reported before any sweep
        assertEquals("{}", STORE.claim(WORKER, 60).toString());
        assertEquals("EXPIRED", find(job).path("errorCode").asText());
        ADMIN.execute("update private.optimization_job set expires_at = clock_timestamp()");
        assertNull(find(job));
        STORE.claim(WORKER, 60);
        assertEquals(0, ADMIN.queryForObject("select count(*) from private.optimization_job", Integer.class));
    }

    @Test
    void retainedJobsAreCapped() {
        for (int i = 0; i < 20; i++) submitted(request("LINEUP"));
        assertEquals("TOO_MANY_JOBS", submit(request("LINEUP")).path("code").asText());
        assertEquals(1, ADMIN.queryForObject("select count(*) from private.optimization_job where input is not null", Integer.class));
    }

    @Test
    void cleanShutdownHandsTheJobBackImmediately() {
        UUID job = submitted(request("LINEUP"));
        STORE.claim(WORKER, 60);
        assertEquals("queued", STORE.finish(job, WORKER, 1, "release", null, null));
        assertEquals(job, claimed(STORE.claim(UUID.randomUUID(), 60)));
    }

    @ParameterizedTest
    @ValueSource(strings = {"select * from private.optimization_job", "select * from private.prediction_release",
            "select private.optimization_sweep()", "select private.optimization_snapshot(1, '2026-27')",
            "select private.prediction_fingerprint('2026-27')", "select predicted_points from player",
            "delete from private.optimization_job", "update team set budget = 1", "delete from team_players"})
    void apiLoginHasNoDirectAccess(String statement) {
        DataAccessException denied = assertThrows(DataAccessException.class, () -> new TransactionTemplate(
                new DataSourceTransactionManager(API.getDataSource())).executeWithoutResult(transaction -> {
                    API.execute("set transaction read write");
                    API.execute(statement);
                }));
        assertTrue(denied.getMostSpecificCause().getMessage().contains("permission denied"));
    }

    @Test
    void browserRolesCannotCallAnyFunction() {
        for (String role : List.of("anon", "authenticated")) {
            assertEquals(0, ADMIN.queryForObject("""
                    select count(*) from pg_proc where pronamespace = 'private'::regnamespace
                    and has_function_privilege(?, oid, 'execute')""", Integer.class, role));
        }
        assertEquals(7, ADMIN.queryForObject("""
                select count(*) from pg_proc where pronamespace = 'private'::regnamespace and proname like 'optimization%'
                and has_function_privilege('fpl_api', oid, 'execute')""", Integer.class));
    }
}
