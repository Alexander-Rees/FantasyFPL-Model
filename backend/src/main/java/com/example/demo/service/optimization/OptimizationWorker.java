package com.example.demo.service.optimization;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.SmartLifecycle;
import org.springframework.context.annotation.Profile;
import org.springframework.dao.DataAccessException;
import org.springframework.stereotype.Component;
import org.springframework.transaction.TransactionException;

/**
 * One thread, one solver. It checks the queue at startup and when woken by a request, then sleeps
 * without polling while nothing is unfinished. A lost lease always wins over a finished solve.
 */
@Component("hostedOptimizationWorker")
@Profile("hosted")
@ConditionalOnProperty(name = "hosted.squad.enabled", havingValue = "true")
public class OptimizationWorker implements SmartLifecycle {
    private static final Logger log = LoggerFactory.getLogger(OptimizationWorker.class);

    private record Run(UUID job, int attempt) {}

    private final OptimizationStore store;
    private final SolverProcess solver;
    private final UUID id = UUID.randomUUID();
    private final Semaphore wake = new Semaphore(0);
    private final boolean available;
    private final int leaseSeconds;
    private final int solverSeconds;
    private volatile boolean running;
    private volatile boolean asleep;
    private volatile Run current;
    private Thread thread;
    private ScheduledExecutorService heartbeat;

    public OptimizationWorker(OptimizationStore store, ObjectMapper json,
            @Value("${HOSTED_OPTIMIZATION_ENABLED:false}") boolean enabled,
            @Value("${hosted.optimization.python:/usr/bin/python3}") Path python,
            @Value("${hosted.optimization.script:/app/solver/fpl_solver.py}") Path script,
            @Value("${hosted.optimization.cbc:/usr/bin/cbc}") Path cbc,
            @Value("${hosted.optimization.lease-seconds:90}") int leaseSeconds,
            @Value("${hosted.optimization.timeout-seconds:110}") int timeoutSeconds) {
        this.store = store;
        this.leaseSeconds = leaseSeconds;
        this.solverSeconds = Math.max(1, timeoutSeconds - 10);
        this.solver = new SolverProcess(python, script, cbc, Duration.ofSeconds(timeoutSeconds), json);
        this.available = enabled && Files.isExecutable(python) && Files.isReadable(script) && Files.isExecutable(cbc);
        // Squad reads must keep working if an image ships without the solver.
        if (enabled && !available) log.error("Optimization is enabled but the solver is missing. Keeping it off.");
    }

    /** Off by default. Requires the flag and a packaged solver. */
    public boolean available() {
        return available;
    }

    /** Call after a commit. Starts queued work and drops the current solve if its lease has gone. */
    public void wake() {
        wake.release();
        ScheduledExecutorService beats = heartbeat;
        if (running && beats != null && current != null) beats.execute(this::beat);
    }

    /**
     * Call when a client reads unfinished work. Another instance may have handed it back after this one
     * went to sleep, or a submission may have committed without its reply arriving. Costs nothing while busy.
     */
    public void nudge() {
        if (asleep) wake.release();
    }

    @Override
    public synchronized void start() {
        if (!available || running) return;
        running = true;
        heartbeat = Executors.newSingleThreadScheduledExecutor(task -> daemon(task, "optimization-heartbeat"));
        long interval = Math.max(1, leaseSeconds / 4);
        heartbeat.scheduleWithFixedDelay(this::beat, interval, interval, TimeUnit.SECONDS);
        thread = daemon(this::loop, "optimization-worker");
        thread.start();
    }

    /** Runs before the web server and connection pool close, so the job can be handed back. */
    @Override
    public synchronized void stop() {
        if (!running) return;
        running = false;
        solver.stop();
        wake.release();
        try {
            thread.join(15_000);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        }
        heartbeat.shutdownNow();
    }

    @Override
    public boolean isRunning() {
        return running;
    }

    private static Thread daemon(Runnable task, String name) {
        Thread thread = new Thread(task, name);
        thread.setDaemon(true);
        return thread;
    }

    private void beat() {
        Run run = current;
        if (run == null) return;
        try {
            // Rechecked after the call: the solve may have ended and another begun meanwhile.
            if (!store.heartbeat(run.job(), id, run.attempt(), leaseSeconds) && run.equals(current)) solver.stop();
        } catch (DataAccessException | TransactionException unavailable) {
            log.warn("Optimization heartbeat failed ({})", unavailable.getClass().getSimpleName());
        }
    }

    private void loop() {
        long failureDelay = 1000;
        while (running) {
            long wait;
            wake.drainPermits();
            try {
                JsonNode claim = store.claim(id, leaseSeconds);
                failureDelay = 1000;
                if (claim.has("job")) {
                    process(claim.path("job"));
                    continue;
                }
                // Only unfinished work earns another look. Otherwise wait for a request.
                wait = claim.has("waitMs") ? Math.min(5000, claim.path("waitMs").longValue()) : Long.MAX_VALUE;
            } catch (RuntimeException | Error failure) {
                // Even an exhausted heap must not end the only worker. The lease returns its job.
                log.warn("Optimization queue unavailable ({})", failure.getClass().getSimpleName());
                wait = failureDelay;
                failureDelay = Math.min(60_000, failureDelay * 2);
            }
            asleep = wait == Long.MAX_VALUE;
            try {
                wake.tryAcquire(wait, TimeUnit.MILLISECONDS);
            } catch (InterruptedException interrupted) {
                return;
            } finally {
                asleep = false;
            }
        }
    }

    /**
     * A finished solve is worth a few tries at saving it. Heartbeats continue meanwhile. Repeating is safe:
     * if an earlier try did commit, the next one is told "stale".
     */
    private String finish(Run run, String outcome, JsonNode result, String code) {
        for (long delay = 500; ; delay *= 2) {
            try {
                return store.finish(run.job(), id, run.attempt(), outcome, result, code);
            } catch (DataAccessException | TransactionException unavailable) {
                if (!running || delay > 8000) throw unavailable;
                log.warn("Optimization {} not saved yet ({})", run.job(), unavailable.getClass().getSimpleName());
            }
            try {
                Thread.sleep(delay);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            }
        }
    }

    private void process(JsonNode job) {
        Run run = new Run(UUID.fromString(job.path("id").textValue()), job.path("attempt").intValue());
        String outcome = "failed";
        JsonNode result = null;
        String code = null;
        long started = System.nanoTime();
        solver.arm();
        current = run;
        try {
            // Shutdown may have run between the claim and arm().
            if (!running) solver.stop();
            JsonNode request = job.path("request");
            JsonNode input = job.path("input");
            JsonNode answer = solver.run(OptimizationResult.solverInput(request, input, solverSeconds));
            result = OptimizationResult.build(request, input, answer);
            outcome = "completed";
        } catch (SolverException failure) {
            code = failure.code();
            if (failure.retryable()) outcome = "retry";
            if (code.equals("CANCELLED")) {
                outcome = "release";
                code = null;
            }
        } catch (RuntimeException unexpected) {
            code = "INTERNAL";
            log.error("Optimization {} failed ({})", run.job(), unexpected.getClass().getSimpleName());
        }
        String state;
        try {
            state = finish(run, outcome, result, code);
        } finally {
            current = null;
        }
        log.info("Optimization {} attempt {} {} after {} ms{}", run.job(), run.attempt(), state,
                (System.nanoTime() - started) / 1_000_000, code == null ? "" : " (" + code + ")");
    }
}
