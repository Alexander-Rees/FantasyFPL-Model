package com.example.demo.controller;

import com.example.demo.service.fpl.*;
import java.util.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.*;

@org.springframework.aot.hint.annotation.RegisterReflectionForBinding(FplPreview.class)
@RestController
@Profile("hosted")
@ConditionalOnProperty(name = "hosted.squad.enabled", havingValue = "true")
public class HostedPreviewController {
    private final JdbcTemplate db;
    private final FplApiClient client;
    private final boolean enabled;
    private final HostedSquadSync writer;
    @Value("${HOSTED_SQUAD_SYNC_ENABLED:false}")
    private boolean syncEnabled;
    @Value("${FPL_SEASON:2026-27}")
    private String season;
    private record Pending(UUID owner, UUID confirmation, long revision, long expires, FplPreview preview) {}
    // One hosted owner. A restart or another preview invalidates the previous confirmation.
    private final java.util.concurrent.atomic.AtomicReference<Pending> pending =
            new java.util.concurrent.atomic.AtomicReference<>();
    private final Map<UUID, Long> nextRequest = new HashMap<>();

    public HostedPreviewController(JdbcTemplate db, FplApiClient client, HostedSquadSync writer,
            @Value("${HOSTED_FPL_PREVIEW_ENABLED:false}") boolean enabled) {
        this.db = db;
        this.client = client;
        this.enabled = enabled;
        this.writer = writer;
    }

    private synchronized boolean reserve(UUID owner) {
        long now = System.currentTimeMillis();
        nextRequest.values().removeIf(until -> until <= now);
        return nextRequest.putIfAbsent(owner, now + 30_000) == null;
    }

    @GetMapping("/api/v1/me/squad/preview")
    public ResponseEntity<?> preview(@AuthenticationPrincipal Jwt jwt,
            @RequestHeader(value = "X-FPL-Entry-ID", required = false) String entry) {
        if (!enabled) return ResponseEntity.notFound().build();
        UUID owner = UUID.fromString(jwt.getSubject());
        if (!Boolean.TRUE.equals(db.queryForObject(
                "select exists(select 1 from private.hosted_owner where auth_subject = ?)", Boolean.class, owner))) {
            return ResponseEntity.status(403).build();
        }
        if (entry == null || !entry.matches("[1-9][0-9]{0,9}")) {
            return ResponseEntity.badRequest().body(Map.of("code","INVALID_REQUEST","message","Enter a valid FPL entry ID."));
        }
        if (!reserve(owner)) return ResponseEntity.status(429).header("Retry-After","30")
                .body(Map.of("code","RATE_LIMITED","message","Wait 30 seconds before another preview."));
        try {
            FplPreview result = client.preview(Long.parseLong(entry));
            if (!syncEnabled) return ResponseEntity.ok(result);
            Long revision = db.queryForObject(
                    "select squad_revision from private.hosted_owner where auth_subject = ?", Long.class, owner);
            UUID confirmation = UUID.randomUUID();
            pending.set(new Pending(owner, confirmation, revision, System.currentTimeMillis() + 300_000, result));
            return ResponseEntity.ok().header("X-Squad-Confirmation", confirmation.toString()).body(result);
        } catch (FplImportException e) {
            int status = switch (e.getReason()) {
                case ENTRY_NOT_FOUND, USER_NOT_FOUND -> 404;
                case NO_CURRENT_GAMEWEEK, WRONG_SEASON, UNKNOWN_PLAYER -> 409;
                case RATE_LIMITED -> 503;
                case UPSTREAM_TIMEOUT -> 504;
                case INVALID_SQUAD -> 422;
                case INVALID_REQUEST -> 400;
                default -> 502;
            };
            var response = ResponseEntity.status(status);
            if (e.getRetryAfterSeconds() != null) response.header("Retry-After", e.getRetryAfterSeconds().toString());
            return response.body(Map.of("code", e.getReason().name(), "message", e.getMessage()));
        }
    }

    @PostMapping("/api/v1/me/squad/sync")
    public ResponseEntity<?> sync(@AuthenticationPrincipal Jwt jwt,
            @RequestHeader(value = "X-Squad-Confirmation", required = false) String confirmation)
            throws com.fasterxml.jackson.core.JsonProcessingException {
        if (!enabled || !syncEnabled) return ResponseEntity.notFound().build();
        UUID owner = UUID.fromString(jwt.getSubject());
        Pending candidate = pending.get();
        if (candidate == null || !candidate.owner().equals(owner)
                || !candidate.confirmation().toString().equals(confirmation)
                || candidate.expires() <= System.currentTimeMillis()
                || !pending.compareAndSet(candidate, null)) {
            return ResponseEntity.status(409).body(Map.of("message","Preview the squad again before saving."));
        }
        if (!writer.save(owner, candidate.revision(), season, candidate.preview())) {
            return ResponseEntity.status(409).body(Map.of("message",
                    "The saved squad or player data has changed. Check the roster and preview again."));
        }
        return ResponseEntity.noContent().build();
    }
}
