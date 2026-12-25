package com.example.demo.service.optimization;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.TimeUnit;
import java.util.stream.Stream;

/**
 * Runs one solver child with a fixed command, an empty environment and its own temporary directory.
 * JSON goes in through stdin, which stays open while solving so the child notices if this process dies.
 */
class SolverProcess {
    private static final int OUTPUT_LIMIT = 64 * 1024;
    private final List<String> command;
    private final String cbc;
    private final Duration timeout;
    private final ObjectMapper json;
    private Process current;
    private boolean stopped;

    SolverProcess(Path python, Path script, Path cbc, Duration timeout, ObjectMapper json) {
        this.command = List.of(python.toAbsolutePath().toString(), "-I", "-B", script.toAbsolutePath().toString());
        this.cbc = cbc.toAbsolutePath().toString();
        this.timeout = timeout;
        this.json = json;
    }

    /** Clear an earlier stop. Call before publishing the run to anyone who might stop it. */
    synchronized void arm() {
        stopped = false;
    }

    /** Safe from any thread, before, during or after a run. */
    synchronized void stop() {
        stopped = true;
        if (current != null) current.destroy();
    }

    private synchronized Process start(Path directory) throws IOException, SolverException {
        if (stopped) throw new SolverException("CANCELLED", false);
        ProcessBuilder builder = new ProcessBuilder(command).directory(directory.toFile())
                .redirectError(ProcessBuilder.Redirect.DISCARD);
        builder.environment().clear(); // The parent holds database credentials.
        builder.environment().put("FPL_CBC", cbc);
        return current = builder.start();
    }

    JsonNode run(JsonNode input) throws SolverException {
        Path directory = null;
        Process child = null;
        try {
            directory = Files.createTempDirectory("fpl-solve-");
            child = start(directory);
            Process running = child;
            boolean[] late = {false};
            Thread watchdog = new Thread(() -> {
                try {
                    if (!running.waitFor(timeout.toMillis(), TimeUnit.MILLISECONDS)) {
                        late[0] = true;
                        terminate(running);
                    }
                } catch (InterruptedException finished) {
                    // The run ended first.
                }
            }, "solver-watchdog");
            watchdog.setDaemon(true);
            watchdog.start();
            byte[] output;
            try {
                OutputStream stdin = child.getOutputStream();
                stdin.write(json.writeValueAsBytes(input));
                stdin.write('\n');
                stdin.flush();
                try (InputStream stdout = child.getInputStream()) {
                    output = stdout.readNBytes(OUTPUT_LIMIT + 1);
                }
                if (output.length <= OUTPUT_LIMIT) child.waitFor(5, TimeUnit.SECONDS);
            } catch (IOException broken) {
                output = new byte[0];
            } finally {
                watchdog.interrupt();
                watchdog.join();
            }
            synchronized (this) {
                if (stopped) throw new SolverException("CANCELLED", false);
            }
            if (late[0]) throw new SolverException("SOLVER_TIMEOUT", false);
            if (output.length == 0 || output.length > OUTPUT_LIMIT || child.isAlive() || child.exitValue() != 0) {
                throw new SolverException("SOLVER_FAILED", true);
            }
            JsonNode answer = json.readTree(output);
            if (answer != null && "optimal".equals(answer.path("status").textValue())) return answer;
            throw rejection(answer == null ? "" : answer.path("code").asText());
        } catch (IOException unusable) {
            // Covers a missing executable and malformed JSON. Neither message is safe to publish.
            throw new SolverException("SOLVER_FAILED", true);
        } catch (InterruptedException shutdown) {
            Thread.currentThread().interrupt();
            throw new SolverException("CANCELLED", false);
        } finally {
            if (child != null) terminate(child);
            synchronized (this) {
                current = null;
            }
            delete(directory);
        }
    }

    private static SolverException rejection(String code) {
        return switch (code) {
            case "INFEASIBLE", "INVALID_INPUT", "SOLVER_TIMEOUT" -> new SolverException(code, false);
            default -> new SolverException("SOLVER_FAILED", true);
        };
    }

    /** SIGTERM lets the wrapper reap CBC. Force both if it does not. */
    private static void terminate(Process child) {
        if (!child.isAlive()) return;
        List<ProcessHandle> descendants;
        try {
            descendants = child.descendants().toList();
        } catch (RuntimeException unavailable) {
            // Sandboxed hosts may deny process enumeration. Still signal the wrapper.
            descendants = List.of();
        }
        child.destroy();
        boolean interrupted = Thread.interrupted();
        try {
            if (!child.waitFor(5, TimeUnit.SECONDS)) {
                descendants.forEach(ProcessHandle::destroyForcibly);
                child.destroyForcibly().waitFor(5, TimeUnit.SECONDS);
            }
        } catch (InterruptedException again) {
            descendants.forEach(ProcessHandle::destroyForcibly);
            child.destroyForcibly();
            interrupted = true;
        }
        if (interrupted) Thread.currentThread().interrupt();
    }

    private static void delete(Path directory) {
        if (directory == null) return;
        try (Stream<Path> files = Files.list(directory)) {
            for (Path file : files.toList()) Files.deleteIfExists(file);
            Files.deleteIfExists(directory);
        } catch (IOException ignored) {
            // The container's temporary files disappear with it.
        }
    }
}
