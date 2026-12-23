package com.example.demo.service.fpl;

/**
 * FPL import failure. The message is safe to show to the owner: it never contains
 * upstream response bodies, credentials or other users' data. Every failure leaves
 * the saved squad unchanged.
 */
public class FplImportException extends RuntimeException {

    /** Stable failure codes for API mapping. Proposed HTTP status in brackets. */
    public enum Reason {
        /** Bad entry ID or other caller input [400]. */
        INVALID_REQUEST,
        /** Local user record missing [404]. */
        USER_NOT_FOUND,
        /** FPL entry or gameweek picks do not exist [404]. */
        ENTRY_NOT_FOUND,
        /** FPL has not started a gameweek yet [409]. */
        NO_CURRENT_GAMEWEEK,
        /** FPL answered 429 [503 with Retry-After]. */
        RATE_LIMITED,
        /** Connect or read timeout [504]. */
        UPSTREAM_TIMEOUT,
        /** Connection refused, DNS failure, 5xx or other non-2xx [502]. */
        UPSTREAM_ERROR,
        /** Body is not the JSON shape FPL documents [502]. */
        MALFORMED_RESPONSE,
        /** entry_history.event missing, invalid or not the requested gameweek [502]. */
        GAMEWEEK_MISMATCH,
        /** entry_history.bank missing or invalid [502]. */
        INVALID_BANK,
        /** Picks violate FPL squad rules: size, positions, captaincy, formation [422]. */
        INVALID_SQUAD,
        /** One or more picks are not in the player table [409, refresh player data]. */
        UNKNOWN_PLAYER,
        /** Matched players belong to another season [409, refresh player data]. */
        WRONG_SEASON
    }

    private final Reason reason;
    private final Integer retryAfterSeconds;

    public FplImportException(Reason reason, String message) {
        this(reason, message, null);
    }

    public FplImportException(Reason reason, String message, Integer retryAfterSeconds) {
        super(message);
        this.reason = reason;
        this.retryAfterSeconds = retryAfterSeconds;
    }

    public Reason getReason() {
        return reason;
    }

    /** Seconds from FPL's Retry-After header when rate limited, otherwise null. */
    public Integer getRetryAfterSeconds() {
        return retryAfterSeconds;
    }
}
