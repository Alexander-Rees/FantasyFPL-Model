package com.example.demo.service.optimization;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.Set;
import java.util.TreeSet;

/** Strict request parsing. No type coercion and no unknown fields, so a client userId is an error. */
public final class OptimizationRequest {
    static final Set<String> FORMATIONS = Set.of("3-4-3", "3-5-2", "4-3-3", "4-4-2", "4-5-1", "5-2-3", "5-3-2", "5-4-1");
    private static final Set<String> FIELDS = Set.of("mode", "formation", "season", "gameweek", "predictionVersion",
            "squadRevision", "maxTransfers", "bankTenths", "budgetTenths", "lockedPlayerIds", "excludedPlayerIds");

    public static final class Invalid extends RuntimeException {
        Invalid(String message) {
            super(message);
        }
    }

    private OptimizationRequest() {}

    /** One canonical form, so an idempotent retry compares equal however the client orders fields. */
    public static ObjectNode parse(JsonNode body) {
        if (body == null || !body.isObject()) throw new Invalid("Send a JSON object.");
        body.fieldNames().forEachRemaining(name -> {
            if (!FIELDS.contains(name)) throw new Invalid("Remove unsupported fields.");
        });
        String mode = text(body, "mode", 16);
        boolean transfers = mode.equals("TRANSFERS");
        boolean fresh = mode.equals("NEW_SQUAD");
        if (!transfers && !fresh && !mode.equals("LINEUP")) throw new Invalid("Choose a supported mode.");
        String formation = present(body, "formation") ? text(body, "formation", 5) : "AUTO";
        if (!formation.equals("AUTO") && !FORMATIONS.contains(formation)) throw new Invalid("Choose a legal formation.");
        ObjectNode request = JsonNodeFactory.instance.objectNode();
        request.put("mode", mode).put("formation", formation).put("season", text(body, "season", 16))
                .put("predictionVersion", text(body, "predictionVersion", 64))
                .put("squadRevision", integer(body, "squadRevision", 0, Long.MAX_VALUE));
        optional(body, request, "gameweek", true, false, 1, 38);
        optional(body, request, "maxTransfers", transfers, transfers, 0, 15);
        optional(body, request, "bankTenths", transfers, false, 0, 2000);
        optional(body, request, "budgetTenths", fresh, fresh, 1, 2000);
        Set<Long> locked = ids(body, "lockedPlayerIds", 15);
        Set<Long> excluded = ids(body, "excludedPlayerIds", 100);
        if (mode.equals("LINEUP") && !locked.isEmpty()) throw new Invalid("Locked players need a transfer mode.");
        if (locked.stream().anyMatch(excluded::contains)) throw new Invalid("A player is both locked and excluded.");
        locked.forEach(request.putArray("lockedPlayerIds")::add);
        excluded.forEach(request.putArray("excludedPlayerIds")::add);
        return request;
    }

    private static boolean present(JsonNode body, String field) {
        return body.hasNonNull(field);
    }

    private static String text(JsonNode body, String field, int limit) {
        JsonNode value = body.path(field);
        if (!value.isTextual() || value.textValue().isBlank() || value.textValue().length() > limit) {
            throw new Invalid("Check " + field + ".");
        }
        return value.textValue();
    }

    private static long integer(JsonNode body, String field, long low, long high) {
        JsonNode value = body.path(field);
        if (!value.isIntegralNumber() || !value.canConvertToLong() || value.longValue() < low || value.longValue() > high) {
            throw new Invalid("Check " + field + ".");
        }
        return value.longValue();
    }

    private static void optional(JsonNode body, ObjectNode request, String field, boolean allowed, boolean required,
            long low, long high) {
        if (!present(body, field) && !required) {
            request.putNull(field);
        } else if (!allowed) {
            throw new Invalid(field + " does not apply to this mode.");
        } else {
            request.put(field, integer(body, field, low, high));
        }
    }

    private static Set<Long> ids(JsonNode body, String field, int limit) {
        Set<Long> ids = new TreeSet<>();
        if (!present(body, field)) return ids;
        JsonNode values = body.path(field);
        if (!values.isArray() || values.size() > limit) throw new Invalid("Check " + field + ".");
        for (JsonNode value : values) {
            if (!value.isIntegralNumber() || !value.canConvertToLong() || value.longValue() < 1
                    || !ids.add(value.longValue())) throw new Invalid("Check " + field + ".");
        }
        return ids;
    }
}
