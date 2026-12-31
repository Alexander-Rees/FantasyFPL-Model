package com.example.demo.controller;

import com.example.demo.service.optimization.OptimizationRequest;
import com.example.demo.service.optimization.OptimizationStore;
import com.example.demo.service.optimization.OptimizationWorker;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.util.Map;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.dao.DataAccessException;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.transaction.TransactionException;
import org.springframework.web.bind.annotation.*;

/** Recommendations only. Nothing here can change a saved squad. The owner is always the token subject. */
@RestController
@Profile("hosted")
@ConditionalOnProperty(name = "hosted.squad.enabled", havingValue = "true")
@RequestMapping("/api/v1/me/optimizations")
public class HostedOptimizationController {
    private static final Map<String, String> MESSAGES = Map.ofEntries(
            Map.entry("INFEASIBLE", "No legal team fits these settings. Raise the budget or relax a limit."),
            Map.entry("SOLVER_TIMEOUT", "The optimizer ran out of time. Try again or fix a formation."),
            Map.entry("SOLVER_FAILED", "The optimizer stopped unexpectedly. Try again."),
            Map.entry("WORKER_LOST", "The server restarted too many times during this run. Try again."),
            Map.entry("INVALID_INPUT", "The saved player data could not be used. Refresh it and try again."),
            Map.entry("INTERNAL", "The optimizer stopped unexpectedly. Try again."),
            Map.entry("EXPIRED", "This request waited too long and expired. Start a new one."),
            Map.entry("CANCELLED", "Optimization cancelled."),
            Map.entry("SUPERSEDED", "A newer request replaced this one."),
            Map.entry("SQUAD_CHANGED", "Your saved squad changed. Reload it and optimize again."),
            Map.entry("SEASON_MISMATCH", "This request is for another season. Reload and try again."),
            Map.entry("PREDICTIONS_CHANGED", "Predictions were updated. Reload and optimize again."),
            Map.entry("GAMEWEEK_CHANGED", "The prediction gameweek changed. Reload and optimize again."),
            Map.entry("PREDICTIONS_UNAVAILABLE", "No complete set of predictions is available yet."),
            Map.entry("SQUAD_PREDICTIONS_MISSING", "Some of your players have no prediction for this season yet."),
            Map.entry("SQUAD_PRICES_MISSING", "Some of your players have no price, so transfers cannot be costed."),
            Map.entry("SQUAD_INCOMPLETE", "Save a full squad with 2 GK, 5 DEF, 5 MID and 3 FWD first."),
            Map.entry("BANK_REQUIRED", "Enter your bank balance. It is not saved for this squad."),
            Map.entry("UNKNOWN_PLAYER", "A locked or excluded player is not in the current player list."),
            Map.entry("IDEMPOTENCY_KEY_REUSED", "This request key was already used with other settings."),
            Map.entry("TOO_MANY_JOBS", "Too many recent optimizations. Try again later."));

    private static final int BODY_LIMIT = 8 * 1024;

    private final OptimizationStore store;
    private final OptimizationWorker worker;
    private final ObjectMapper json;
    private final String season;

    public HostedOptimizationController(OptimizationStore store, OptimizationWorker worker, ObjectMapper json,
            @Value("${FPL_SEASON:2026-27}") String season) {
        this.store = store;
        this.worker = worker;
        this.json = json;
        this.season = season;
    }

    /** Values a request must echo back, plus the latest job so any browser can resume it. */
    @GetMapping
    public ResponseEntity<?> context(@AuthenticationPrincipal Jwt jwt) {
        if (!worker.available()) return ResponseEntity.notFound().build();
        JsonNode context = store.context(subject(jwt), season);
        if (context == null) return ResponseEntity.status(403).build();
        explain(context.path("latestJob"));
        resume(context.path("latestJob"));
        return json(200, context);
    }

    @GetMapping("/market")
    public ResponseEntity<?> market(@AuthenticationPrincipal Jwt jwt) {
        if (store.context(subject(jwt), season) == null) return ResponseEntity.status(403).build();
        JsonNode snapshot = store.liveMarket(season);
        return snapshot == null ? ResponseEntity.noContent().build() : json(200, snapshot);
    }

    @PostMapping
    public ResponseEntity<?> submit(@AuthenticationPrincipal Jwt jwt, HttpServletRequest http,
            @RequestHeader(value = "Idempotency-Key", required = false) String key) throws IOException {
        if (!worker.available()) return ResponseEntity.notFound().build();
        if (key == null || !key.matches("[A-Za-z0-9_-]{8,64}")) {
            return error(400, "IDEMPOTENCY_KEY_REQUIRED", "Send an Idempotency-Key header of 8 to 64 characters.");
        }
        // Read a bounded body directly. Mapping it first would buffer any size.
        byte[] body = http.getInputStream().readNBytes(BODY_LIMIT + 1);
        if (body.length > BODY_LIMIT) return error(413, "INVALID_REQUEST", "Request is too large.");
        JsonNode outcome = store.submit(subject(jwt), key, season, OptimizationRequest.parse(json.readTree(body)));
        if (outcome == null) return ResponseEntity.status(403).build();
        if (outcome.has("code")) {
            String code = outcome.path("code").textValue();
            return error(switch (code) {
                case "TOO_MANY_JOBS" -> 429;
                case "BANK_REQUIRED", "UNKNOWN_PLAYER" -> 422;
                default -> 409;
            }, code, MESSAGES.get(code));
        }
        worker.wake();
        explain(outcome.path("job"));
        return json(202, outcome.path("job"));
    }

    @GetMapping("/{jobId}")
    public ResponseEntity<?> status(@AuthenticationPrincipal Jwt jwt, @PathVariable String jobId) {
        if (!worker.available()) return ResponseEntity.notFound().build();
        UUID id = uuid(jobId);
        return found(id == null ? null : store.find(subject(jwt), id));
    }

    @PostMapping("/{jobId}/cancel")
    public ResponseEntity<?> cancel(@AuthenticationPrincipal Jwt jwt, @PathVariable String jobId) {
        if (!worker.available()) return ResponseEntity.notFound().build();
        UUID id = uuid(jobId);
        JsonNode job = id == null ? null : store.cancel(subject(jwt), id);
        if (job != null) worker.wake();
        return found(job);
    }

    @ExceptionHandler(OptimizationRequest.Invalid.class)
    ResponseEntity<?> invalid(OptimizationRequest.Invalid problem) {
        return error(400, "INVALID_REQUEST", problem.getMessage());
    }

    @ExceptionHandler(JsonProcessingException.class)
    ResponseEntity<?> unreadable() {
        return error(400, "INVALID_REQUEST", "Send a JSON object.");
    }

    @ExceptionHandler({DataAccessException.class, TransactionException.class})
    ResponseEntity<?> unavailable() {
        return error(503, "QUEUE_UNAVAILABLE", "Optimization is temporarily unavailable. Try again.");
    }

    /** One answer for missing, malformed, expired and foreign IDs. */
    private ResponseEntity<?> found(JsonNode job) {
        if (job == null) return error(404, "JOB_NOT_FOUND", "That optimization is unavailable or has expired.");
        explain(job);
        resume(job);
        return json(200, job);
    }

    private void resume(JsonNode job) {
        if (job.path("finishedAt").isNull() && !job.path("status").asText().equals("expired")) worker.nudge();
    }

    private static void explain(JsonNode job) {
        if (job instanceof ObjectNode view && view.hasNonNull("errorCode")) {
            view.put("message", MESSAGES.getOrDefault(view.path("errorCode").textValue(), MESSAGES.get("INTERNAL")));
        }
    }

    private static ResponseEntity<?> json(int status, JsonNode body) {
        return ResponseEntity.status(status).cacheControl(CacheControl.noStore()).body(body);
    }

    private static ResponseEntity<?> error(int status, String code, String message) {
        var response = ResponseEntity.status(status).cacheControl(CacheControl.noStore());
        if (status == 429) response.header("Retry-After", "600");
        return response.body(Map.of("code", code, "message", message));
    }

    private static UUID subject(Jwt jwt) {
        return UUID.fromString(jwt.getSubject());
    }

    private static UUID uuid(String value) {
        try {
            UUID id = UUID.fromString(value);
            return id.toString().equalsIgnoreCase(value) ? id : null;
        } catch (IllegalArgumentException malformed) {
            return null;
        }
    }
}
