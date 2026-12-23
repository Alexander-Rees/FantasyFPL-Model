package com.example.demo.service.fpl;

import com.example.demo.dto.FplSquadSnapshot;
import com.example.demo.service.fpl.FplImportException.Reason;
import com.fasterxml.jackson.databind.JsonNode;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Validates FPL JSON without trusting its shape. Pure functions: no I/O or database access.
 */
final class FplResponseParser {

    static final int SQUAD_SIZE = 15;
    static final int STARTERS = 11;
    /** Sanity ceiling for bank and squad value, in tenths (£200m). */
    private static final int MAX_TENTHS = 2000;

    private FplResponseParser() {
    }

    /** The single gameweek flagged is_current in bootstrap-static events. */
    static int currentGameweek(JsonNode bootstrap) {
        JsonNode events = bootstrap.get("events");
        if (events == null || !events.isArray()) {
            throw malformed("FPL game data has no gameweek list");
        }
        Integer current = null;
        for (JsonNode event : events) {
            if (!event.isObject()) {
                throw malformed("FPL game data has a malformed gameweek");
            }
            JsonNode flag = event.get("is_current");
            if (flag != null && flag.isBoolean() && flag.booleanValue()) {
                Integer id = positiveInt(event.get("id"));
                if (id == null) {
                    throw malformed("FPL game data has a current gameweek without a valid ID");
                }
                if (current != null) {
                    throw malformed("FPL game data reports more than one current gameweek");
                }
                current = id;
            }
        }
        if (current == null) {
            throw new FplImportException(Reason.NO_CURRENT_GAMEWEEK,
                    "FPL has no current gameweek yet. Try again after the first deadline.");
        }
        return current;
    }

    /** Validates an entry/{id}/event/{gw}/picks/ body for the requested gameweek. */
    static FplSquadSnapshot picks(JsonNode body, int requestedGameweek) {
        if (!body.isObject()) {
            throw malformed("FPL picks response is not an object");
        }
        JsonNode history = body.get("entry_history");
        if (history == null || !history.isObject()) {
            throw new FplImportException(Reason.GAMEWEEK_MISMATCH,
                    "FPL picks have no gameweek information. Your saved team was not changed.");
        }
        Integer event = positiveInt(history.get("event"));
        if (event == null) {
            throw new FplImportException(Reason.GAMEWEEK_MISMATCH,
                    "FPL picks have an invalid gameweek. Your saved team was not changed.");
        }
        if (event != requestedGameweek) {
            throw new FplImportException(Reason.GAMEWEEK_MISMATCH, "FPL returned picks for gameweek " + event
                    + " instead of gameweek " + requestedGameweek + ". Your saved team was not changed.");
        }
        Integer bank = tenths(history.get("bank"));
        if (bank == null) {
            throw new FplImportException(Reason.INVALID_BANK,
                    "FPL picks have missing or invalid bank information. Your saved team was not changed.");
        }
        Integer value = null;
        if (history.hasNonNull("value")) {
            value = tenths(history.get("value"));
            if (value == null || value == 0) {
                throw new FplImportException(Reason.INVALID_BANK,
                        "FPL picks have an invalid squad value. Your saved team was not changed.");
            }
        }
        String chip = null;
        JsonNode chipNode = body.get("active_chip");
        if (chipNode != null && !chipNode.isNull()) {
            if (!chipNode.isTextual() || chipNode.textValue().isBlank() || chipNode.textValue().length() > 32) {
                throw malformed("FPL picks have an invalid active chip");
            }
            chip = chipNode.textValue();
        }

        JsonNode picksNode = body.get("picks");
        if (picksNode == null || !picksNode.isArray()) {
            throw malformed("FPL returned no picks for gameweek " + requestedGameweek);
        }
        List<FplSquadSnapshot.Pick> picks = new ArrayList<>();
        for (JsonNode node : picksNode) {
            picks.add(pick(node));
        }
        validateSquad(picks);
        picks.sort(Comparator.comparingInt(FplSquadSnapshot.Pick::position));
        return new FplSquadSnapshot(event, bank, value, chip, picks);
    }

    private static FplSquadSnapshot.Pick pick(JsonNode node) {
        if (!node.isObject()) {
            throw malformed("FPL returned a malformed pick");
        }
        Integer element = positiveInt(node.get("element"));
        if (element == null) {
            throw invalid("FPL returned a pick without a valid player ID");
        }
        Integer position = positiveInt(node.get("position"));
        if (position == null || position > SQUAD_SIZE) {
            throw invalid("FPL returned a pick without a valid squad position");
        }
        JsonNode multiplierNode = node.get("multiplier");
        if (multiplierNode == null || !multiplierNode.isIntegralNumber() || !multiplierNode.canConvertToInt()
                || multiplierNode.intValue() < 0 || multiplierNode.intValue() > 3) {
            throw invalid("FPL returned a pick with an invalid multiplier");
        }
        JsonNode captain = node.get("is_captain");
        JsonNode vice = node.get("is_vice_captain");
        if (captain == null || !captain.isBoolean() || vice == null || !vice.isBoolean()) {
            throw invalid("FPL returned a pick without captaincy flags");
        }
        return new FplSquadSnapshot.Pick(element, position, multiplierNode.intValue(),
                captain.booleanValue(), vice.booleanValue());
    }

    private static void validateSquad(List<FplSquadSnapshot.Pick> picks) {
        if (picks.size() != SQUAD_SIZE) {
            throw invalid("Expected " + SQUAD_SIZE + " picks from FPL but received " + picks.size());
        }
        Set<Long> elements = new HashSet<>();
        Set<Integer> positions = new HashSet<>();
        int captains = 0;
        int vices = 0;
        for (FplSquadSnapshot.Pick pick : picks) {
            if (!elements.add(pick.element())) {
                throw invalid("FPL returned player " + pick.element() + " more than once");
            }
            if (!positions.add(pick.position())) {
                throw invalid("FPL returned squad position " + pick.position() + " more than once");
            }
            if (pick.captain()) {
                captains++;
                if (!pick.starter()) {
                    throw invalid("FPL captain is on the bench");
                }
            }
            if (pick.viceCaptain()) {
                vices++;
                if (!pick.starter()) {
                    throw invalid("FPL vice-captain is on the bench");
                }
            }
            if (pick.captain() && pick.viceCaptain()) {
                throw invalid("FPL captain and vice-captain are the same player");
            }
        }
        if (captains != 1 || vices != 1) {
            throw invalid("FPL picks need exactly one captain and one vice-captain");
        }
    }

    /** Non-negative integer amount in tenths, within the sanity ceiling. */
    private static Integer tenths(JsonNode node) {
        if (node == null || !node.isIntegralNumber() || !node.canConvertToInt()) {
            return null;
        }
        int value = node.intValue();
        return value >= 0 && value <= MAX_TENTHS ? value : null;
    }

    private static Integer positiveInt(JsonNode node) {
        if (node == null || !node.isIntegralNumber() || !node.canConvertToInt() || node.intValue() <= 0) {
            return null;
        }
        return node.intValue();
    }

    private static FplImportException malformed(String message) {
        return new FplImportException(Reason.MALFORMED_RESPONSE, message + ". Your saved team was not changed.");
    }

    private static FplImportException invalid(String message) {
        return new FplImportException(Reason.INVALID_SQUAD, message + ". Your saved team was not changed.");
    }
}
