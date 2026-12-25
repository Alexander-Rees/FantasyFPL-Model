package com.example.demo.service.optimization;

import static com.example.demo.service.optimization.OptimizationDb.*;
import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.JsonNode;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.function.BooleanSupplier;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

/** The real worker, solver script and CBC against real Postgres, plus forced failures. */
class OptimizationWorkerIT {
    private static final Path PYTHON = Path.of("/usr/bin/python3");
    private static final Path SCRIPT = Path.of("solver/fpl_solver.py").toAbsolutePath();
    private static final Path CBC = Path.of("/usr/bin/cbc");
    @TempDir Path temp;
    private final List<OptimizationWorker> workers = new ArrayList<>();
    private List<Long> savedPicks;

    @BeforeEach
    void clean() {
        reset();
        savedPicks = picks();
    }

    @AfterEach
    void nothingLeftBehind() throws Exception {
        workers.forEach(OptimizationWorker::stop);
        await(() -> solvers() == 0);
        assertEquals(savedPicks, picks(), "optimization must never change the saved squad");
        try (var files = Files.list(Path.of(System.getProperty("java.io.tmpdir")))) {
            assertTrue(files.noneMatch(file -> file.getFileName().toString().startsWith("fpl-solve-")));
        }
    }

    private OptimizationWorker worker(Path cbc, int lease, int timeout) {
        return worker(STORE, cbc, lease, timeout);
    }

    private OptimizationWorker worker(OptimizationStore store, Path cbc, int lease, int timeout) {
        OptimizationWorker worker = new OptimizationWorker(store, JSON, true, PYTHON, SCRIPT, cbc, lease, timeout);
        workers.add(worker);
        assertTrue(worker.available());
        worker.start();
        return worker;
    }

    private Path fakeCbc(String body) throws Exception {
        Path script = Files.writeString(temp.resolve("cbc"), "#!/bin/sh\n" + body + "\n");
        assertTrue(script.toFile().setExecutable(true));
        return script;
    }

    private static long solvers() {
        return ProcessHandle.allProcesses().filter(ProcessHandle::isAlive).filter(process -> process.info().commandLine()
                .filter(line -> line.contains("fpl_solver.py") || line.contains("model.lp")).isPresent()).count();
    }

    private static void await(BooleanSupplier condition) throws InterruptedException {
        long deadline = System.nanoTime() + Duration.ofSeconds(20).toNanos();
        while (!condition.getAsBoolean()) {
            assertTrue(System.nanoTime() < deadline, "timed out");
            Thread.sleep(20);
        }
    }

    private static void awaitStatus(UUID job, String status) throws InterruptedException {
        await(() -> status(job).equals(status));
    }

    @ParameterizedTest
    @ValueSource(strings = {"LINEUP", "TRANSFERS", "NEW_SQUAD"})
    void solvesEachModeAfterASync(String mode) throws Exception {
        sync(1.5);
        OptimizationWorker worker = worker(CBC, 60, 60);
        UUID job = submitted(request(mode));
        worker.wake();
        awaitStatus(job, "completed");
        JsonNode result = find(job).path("result");
        assertEquals(11, result.path("startingXi").size());
        assertEquals(4, result.path("bench").size());
        assertEquals("GK", result.path("bench").path(0).path("position").asText());
        double current = result.path("comparison").path("currentLineupPoints").doubleValue();
        double best = result.path("comparison").path("currentSquadBestPoints").doubleValue();
        assertTrue(current > 0 && best >= current && result.path("predictedPoints").doubleValue() >= best);
        assertEquals(mode.equals("LINEUP"), result.path("budget").isMissingNode());
        assertEquals(mode.equals("TRANSFERS") ? 1 : 0, result.path("transfers").size());
    }

    @Test
    void picksUpWorkQueuedBeforeItStarted() throws Exception {
        UUID job = submitted(request("TRANSFERS"));
        worker(CBC, 60, 60);
        awaitStatus(job, "completed");
        assertTrue(find(job).path("result").path("comparison").path("currentLineupPoints").isNull());
    }

    @Test
    void cancellationStopsTheSolverPromptly() throws Exception {
        OptimizationWorker worker = worker(fakeCbc("exec sleep 60 # model.lp"), 60, 60);
        UUID job = submitted(request("TRANSFERS"));
        worker.wake();
        await(() -> solvers() >= 1 && status(job).equals("running"));
        STORE.cancel(OWNER, job);
        long cancelled = System.nanoTime();
        worker.wake();
        await(() -> solvers() == 0);
        assertTrue(System.nanoTime() - cancelled < Duration.ofSeconds(8).toNanos());
        assertEquals("CANCELLED", find(job).path("errorCode").asText());
        // The same worker then serves the next request.
        UUID next = submitted(request("LINEUP"));
        worker.wake();
        awaitStatus(next, "completed");
    }

    @Test
    void newerRequestReplacesARunningSolve() throws Exception {
        OptimizationWorker worker = worker(fakeCbc("exec sleep 60"), 60, 60);
        UUID first = submitted(request("TRANSFERS"));
        worker.wake();
        awaitStatus(first, "running");
        UUID second = submitted(request("LINEUP"));
        worker.wake();
        awaitStatus(second, "completed");
        assertEquals("SUPERSEDED", find(first).path("errorCode").asText());
    }

    @Test
    void restartHandsTheJobToTheNextInstance() throws Exception {
        OptimizationWorker first = worker(fakeCbc("exec sleep 60"), 60, 60);
        UUID job = submitted(request("TRANSFERS"));
        first.wake();
        awaitStatus(job, "running");
        first.stop();
        assertEquals("queued", status(job));
        assertEquals(0, solvers());
        worker(CBC, 60, 60);
        awaitStatus(job, "completed");
        assertEquals(2, find(job).path("attempts").intValue());
    }

    @Test
    void sleepingInstanceTakesOverWhenAClientLooks() throws Exception {
        OptimizationWorker replacement = worker(CBC, 60, 60);
        Thread.sleep(500); // An overlapping deployment: the new instance is idle before the old one stops.
        UUID job = submitted(request("TRANSFERS"));
        STORE.finish(job, claimed(job), 1, "release", null, null);
        Thread.sleep(500);
        assertEquals("queued", status(job));
        replacement.nudge();
        awaitStatus(job, "completed");
    }

    private static UUID claimed(UUID job) {
        UUID old = UUID.randomUUID();
        assertEquals(job.toString(), STORE.claim(old, 60).path("job").path("id").asText());
        return old;
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void finishedSolveSurvivesADatabaseBlip(boolean committed) throws Exception {
        var failures = new java.util.concurrent.atomic.AtomicInteger();
        var source = new org.springframework.jdbc.datasource.DataSourceTransactionManager(API.getDataSource());
        OptimizationStore flaky = new OptimizationStore(API, source, JSON) {
            @Override
            String finish(UUID job, UUID worker, int attempt, String outcome, JsonNode result, String code) {
                if (failures.incrementAndGet() > 2) return super.finish(job, worker, attempt, outcome, result, code);
                // The reply is lost, either before or after the commit.
                if (committed) super.finish(job, worker, attempt, outcome, result, code);
                throw new org.springframework.dao.DataAccessResourceFailureException("blip");
            }
        };
        OptimizationWorker worker = worker(flaky, CBC, 60, 60);
        UUID job = submitted(request("TRANSFERS"));
        worker.wake();
        awaitStatus(job, "completed");
        assertEquals(1, find(job).path("attempts").intValue());
        await(() -> failures.get() == 3);
        UUID next = submitted(request("LINEUP"));
        worker.wake();
        awaitStatus(next, "completed");
    }

    @Test
    void crashedInstanceIsRecoveredWithoutAnotherRequest() throws Exception {
        UUID job = submitted(request("TRANSFERS"));
        STORE.claim(UUID.randomUUID(), 2); // claimed, then the process vanished
        worker(CBC, 60, 60);
        assertEquals("running", status(job));
        awaitStatus(job, "completed");
        assertEquals(2, find(job).path("attempts").intValue());
    }

    @Test
    void solverCrashesAreRetriedThenReported() throws Exception {
        worker(fakeCbc("exit 1"), 60, 60);
        UUID job = submitted(request("TRANSFERS"));
        workers.get(0).wake();
        awaitStatus(job, "failed");
        assertEquals("SOLVER_FAILED", find(job).path("errorCode").asText());
        assertEquals(3, find(job).path("attempts").intValue());
    }

    @Test
    void hungSolverTimesOutOnce() throws Exception {
        worker(fakeCbc("exec sleep 60"), 60, 2);
        UUID job = submitted(request("TRANSFERS"));
        workers.get(0).wake();
        awaitStatus(job, "failed");
        assertEquals("SOLVER_TIMEOUT", find(job).path("errorCode").asText());
        assertEquals(1, find(job).path("attempts").intValue());
    }

    @Test
    void infeasibleSettingsAreATerminalAnswer() throws Exception {
        worker(CBC, 60, 60);
        UUID job = submitted(request("NEW_SQUAD").put("budgetTenths", 300));
        workers.get(0).wake();
        awaitStatus(job, "failed");
        assertEquals("INFEASIBLE", find(job).path("errorCode").asText());
        assertEquals(1, find(job).path("attempts").intValue());
    }

    @Test
    void heartbeatKeepsALongSolveAlive() throws Exception {
        worker(fakeCbc("sleep 5; exec /usr/bin/cbc \"$@\""), 3, 60);
        UUID job = submitted(request("TRANSFERS"));
        workers.get(0).wake();
        awaitStatus(job, "completed");
        assertEquals(1, find(job).path("attempts").intValue());
    }

    @Test
    void idleWorkerDoesNotPollTheDatabase() throws Exception {
        worker(CBC, 60, 60);
        Thread.sleep(500);
        long before = claims();
        Thread.sleep(3000);
        assertEquals(before, claims());
    }

    private static long claims() {
        return ADMIN.queryForObject("""
                select coalesce(max(extract(epoch from query_start) * 1000)::bigint, 0) from pg_stat_activity
                where usename = 'fpl_api' and query like '%optimization_claim%'""", Long.class);
    }
}
