package com.example.demo.service.optimization;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.Timeout;
import org.junit.jupiter.api.io.TempDir;

/** Process handling with shell scripts standing in for Python. */
@Timeout(20)
class SolverProcessTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    @TempDir Path temp;

    private SolverProcess process(String body, Duration timeout) throws Exception {
        Path script = Files.writeString(temp.resolve("python"), "#!/bin/sh\n" + body + "\n");
        assertTrue(script.toFile().setExecutable(true));
        return new SolverProcess(script, Path.of("/fixed.py"), Path.of("/fixed-cbc"), timeout, JSON);
    }

    private String failure(String body, Duration timeout, boolean retryable) throws Exception {
        SolverException failure = assertThrows(SolverException.class, () -> process(body, timeout).run(JSON.createObjectNode()));
        assertEquals(retryable, failure.retryable(), failure.code());
        return failure.code();
    }

    private void assertStopped() throws Exception {
        long pid = Long.parseLong(Files.readString(temp.resolve("pid")).trim());
        for (int i = 0; i < 200 && ProcessHandle.of(pid).filter(ProcessHandle::isAlive).isPresent(); i++) Thread.sleep(10);
        assertTrue(ProcessHandle.of(pid).filter(ProcessHandle::isAlive).isEmpty());
    }

    @Test
    void passesFixedArgumentsJsonAndNoInheritedEnvironment() throws Exception {
        String script = "read line; printf '%s' \"$line\" > " + temp + "/in; echo \"$*\" > " + temp + "/args; /usr/bin/env > "
                + temp + "/env; pwd > " + temp + "/cwd; echo '{\"status\":\"optimal\"}'";
        JsonNode answer = process(script, Duration.ofSeconds(10)).run(JSON.createObjectNode().put("club", "Çlub; $(id)"));
        assertEquals("optimal", answer.path("status").asText());
        assertEquals("{\"club\":\"Çlub; $(id)\"}", Files.readString(temp.resolve("in")));
        assertEquals("-I -B /fixed.py", Files.readString(temp.resolve("args")).trim());
        String environment = Files.readString(temp.resolve("env"));
        assertTrue(environment.contains("FPL_CBC=/fixed-cbc"));
        assertFalse(environment.contains("HOME=") || environment.contains("PASSWORD"));
        assertFalse(Files.exists(Path.of(Files.readString(temp.resolve("cwd")).trim())), "working directory is removed");
    }

    @Test
    void malformedCrashedOrOversizedOutputIsRetryable() throws Exception {
        Duration limit = Duration.ofSeconds(10);
        for (String body : new String[] {"echo nonsense", "exit 0", "echo '{\"status\":\"optimal\"}'; exit 3", "echo '{}'",
                "echo '[1]'", "echo secret >&2; exit 1", "kill -9 $$", "echo '{\"status\":\"rejected\",\"code\":\"else\"}'",
                "head -c 200000 /dev/zero | tr '\\0' 'x'; sleep 30"}) {
            assertEquals("SOLVER_FAILED", failure(body, limit, true), body);
        }
        SolverProcess missing = new SolverProcess(temp.resolve("none"), Path.of("/x"), Path.of("/x"), limit, JSON);
        assertEquals("SOLVER_FAILED", assertThrows(SolverException.class, () -> missing.run(JSON.createObjectNode())).code());
    }

    @Test
    void solverAnswersAreTerminal() throws Exception {
        for (String code : new String[] {"INFEASIBLE", "INVALID_INPUT", "SOLVER_TIMEOUT"}) {
            assertEquals(code, failure("read -r request && echo '{\"status\":\"rejected\",\"code\":\"" + code + "\"}'", Duration.ofSeconds(10), false));
        }
    }

    @Test
    void timeoutKillsAProcessThatIgnoresItsInput() throws Exception {
        assertEquals("SOLVER_TIMEOUT", failure("echo $$ > " + temp + "/pid; exec sleep 60", Duration.ofSeconds(2), false));
        assertStopped();
    }

    @Test
    void forcesAProcessThatIgnoresTermination() throws Exception {
        String stubborn = "trap '' TERM; echo $$ > " + temp + "/pid; while :; do sleep 0.1; done";
        assertEquals("SOLVER_TIMEOUT", failure(stubborn, Duration.ofSeconds(2), false));
        assertStopped();
    }

    @Test
    void stopWorksBeforeAndDuringARun() throws Exception {
        SolverProcess process = process("echo $$ > " + temp + "/pid; exec sleep 60", Duration.ofSeconds(30));
        process.stop();
        assertEquals("CANCELLED", assertThrows(SolverException.class, () -> process.run(JSON.createObjectNode())).code());
        assertFalse(Files.exists(temp.resolve("pid")));
        process.arm();
        var run = CompletableFuture.supplyAsync(() -> {
            try {
                return process.run(JSON.createObjectNode());
            } catch (SolverException stopped) {
                throw new CompletionException(stopped);
            }
        });
        while (!Files.exists(temp.resolve("pid")) || Files.size(temp.resolve("pid")) == 0) Thread.sleep(10);
        process.stop();
        var failure = assertThrows(java.util.concurrent.ExecutionException.class, () -> run.get(10, TimeUnit.SECONDS));
        assertEquals("CANCELLED", ((SolverException) failure.getCause()).code());
        assertStopped();
    }
}
