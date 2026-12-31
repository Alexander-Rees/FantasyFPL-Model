package com.example.demo.service.optimization;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.UUID;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/** Thin calls to the private job functions. Every state change is one short transaction in Postgres. */
@Repository
@Profile("hosted")
@ConditionalOnProperty(name = "hosted.squad.enabled", havingValue = "true")
public class OptimizationStore {
    private final JdbcTemplate db;
    private final TransactionTemplate transaction;
    private final ObjectMapper json;

    public OptimizationStore(JdbcTemplate db, PlatformTransactionManager manager, ObjectMapper json) {
        this.db = db;
        this.transaction = new TransactionTemplate(manager);
        this.json = json;
    }

    /** Null when the subject is not linked, here and in submit. */
    public JsonNode context(UUID subject, String season) {
        return read(db.queryForObject("select private.optimization_context(?, ?)::text", String.class, subject, season));
    }

    public JsonNode liveMarket(String season) {
        return read(db.queryForObject("""
                select jsonb_object_agg(kind, payload || jsonb_build_object(
                    'checked', checked, 'changed', changed))::text
                from private.live_feed where season = ?
                """, String.class, season));
    }

    public JsonNode submit(UUID subject, String key, String season, JsonNode request) {
        return read(write("select private.optimization_submit(?, ?, ?, ?::jsonb)::text", String.class,
                subject, key, season, request.toString()));
    }

    /** Null when missing, expired or someone else's. */
    public JsonNode find(UUID subject, UUID job) {
        return read(db.queryForObject("select private.optimization_find(?, ?)::text", String.class, subject, job));
    }

    public JsonNode cancel(UUID subject, UUID job) {
        return read(write("select private.optimization_cancel(?, ?)::text", String.class, subject, job));
    }

    JsonNode claim(UUID worker, int leaseSeconds) {
        return read(write("select private.optimization_claim(?, ?)::text", String.class, worker, leaseSeconds));
    }

    boolean heartbeat(UUID job, UUID worker, int attempt, int leaseSeconds) {
        return Boolean.TRUE.equals(write("select private.optimization_heartbeat(?, ?, ?, ?)", Boolean.class,
                job, worker, attempt, leaseSeconds));
    }

    /** Returns the resulting state, or "stale" when this attempt no longer holds the lease. */
    String finish(UUID job, UUID worker, int attempt, String outcome, JsonNode result, String code) {
        return write("select private.optimization_finish(?, ?, ?, ?, ?::jsonb, ?)", String.class,
                job, worker, attempt, outcome, result == null ? null : result.toString(), code);
    }

    private <T> T write(String sql, Class<T> type, Object... arguments) {
        return transaction.execute(status -> {
            // The pool and login default to read-only. Override only this transaction.
            db.execute("SET TRANSACTION READ WRITE");
            return db.queryForObject(sql, type, arguments);
        });
    }

    private JsonNode read(String value) {
        try {
            return value == null ? null : json.readTree(value);
        } catch (JsonProcessingException corrupt) {
            throw new IllegalStateException("Unreadable job data");
        }
    }
}
