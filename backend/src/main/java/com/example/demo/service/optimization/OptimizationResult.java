package com.example.demo.service.optimization;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Translates between the stored snapshot and the solver, and rechecks every rule on the way back.
 * The solver only returns IDs. Names, prices and points always come from the snapshot.
 */
final class OptimizationResult {
    private static final Map<String, Integer> SQUAD = Map.of("GK", 2, "DEF", 5, "MID", 5, "FWD", 3);
    private static final int CLUB_LIMIT = 3;

    private OptimizationResult() {}

    static ObjectNode solverInput(JsonNode request, JsonNode input, int timeLimitSeconds) {
        String mode = request.path("mode").textValue();
        Set<Long> squad = new HashSet<>(longs(input.path("squad")));
        ObjectNode data = JsonNodeFactory.instance.objectNode();
        data.put("mode", mode).put("formation", request.path("formation").textValue())
                .put("timeLimitSeconds", timeLimitSeconds);
        ArrayNode players = data.putArray("players");
        for (JsonNode player : input.path("players")) {
            boolean priced = player.path("price").isInt();
            if (mode.equals("LINEUP") ? !squad.contains(player.path("id").longValue()) : !priced) continue;
            players.addObject().put("id", player.path("id").longValue()).put("position", player.path("position").textValue())
                    .put("club", player.path("club").textValue()).put("price", player.path("price").asInt(0))
                    .put("points", player.path("points").doubleValue());
        }
        // A new squad is solved from scratch. Only its unpriced owned players could be missing from the pool.
        Set<Long> listed = new HashSet<>();
        players.forEach(player -> listed.add(player.path("id").longValue()));
        if (listed.containsAll(squad)) data.set("squad", input.path("squad"));
        data.set("locked", request.path("lockedPlayerIds"));
        data.set("excluded", restrict(request.path("excludedPlayerIds"), listed));
        if (mode.equals("TRANSFERS")) {
            data.set("maxTransfers", request.path("maxTransfers"));
            data.put("budget", bank(request, input) + value(input.path("squad"), index(input)));
        } else if (mode.equals("NEW_SQUAD")) {
            data.set("budget", request.path("budgetTenths"));
        }
        return data;
    }

    static ObjectNode build(JsonNode request, JsonNode input, JsonNode answer) throws SolverException {
        try {
            return checked(request, input, answer);
        } catch (IllegalStateException wrong) {
            // Never publish an answer that breaks a rule, whatever the solver claimed.
            throw new SolverException("SOLVER_FAILED", true);
        }
    }

    private static ObjectNode checked(JsonNode request, JsonNode input, JsonNode answer) {
        String mode = request.path("mode").textValue();
        Map<Long, JsonNode> players = index(input);
        List<Long> squad = longs(input.path("squad"));
        List<Long> xi = longs(answer.path("startingXi"));
        List<Long> bench = longs(answer.path("bench"));
        Set<Long> chosen = new HashSet<>(xi);
        chosen.addAll(bench);
        require(xi.size() == 11 && bench.size() == 4 && chosen.size() == 15 && players.keySet().containsAll(chosen));
        SQUAD.forEach((role, count) -> require(count(chosen, players, role) == count));
        String formation = count(xi, players, "DEF") + "-" + count(xi, players, "MID") + "-" + count(xi, players, "FWD");
        String wanted = request.path("formation").textValue();
        require(OptimizationRequest.FORMATIONS.contains(formation) && count(xi, players, "GK") == 1
                && formation.equals(answer.path("formation").textValue())
                && (wanted.equals("AUTO") || wanted.equals(formation)));
        require("GK".equals(players.get(bench.get(0)).path("position").textValue()));
        long captain = answer.path("captain").asLong();
        long vice = answer.path("viceCaptain").asLong();
        require(captain != vice && xi.contains(captain) && xi.contains(vice));
        List<Long> excluded = longs(request.path("excludedPlayerIds"));
        require(excluded.stream().noneMatch(mode.equals("LINEUP") ? xi::contains : chosen::contains)
                && chosen.containsAll(longs(request.path("lockedPlayerIds"))));

        ObjectNode result = JsonNodeFactory.instance.objectNode();
        result.put("mode", mode).put("formation", formation);
        append(result.putArray("startingXi"), xi, players);
        append(result.putArray("bench"), bench, players);
        result.put("captainId", captain).put("viceCaptainId", vice);
        result.put("predictedPoints", points(xi, captain, players));
        ObjectNode comparison = result.putObject("comparison");
        put(comparison, "currentLineupPoints", currentLineup(input, players));
        put(comparison, "currentSquadBestPoints", baseline(answer.path("baseline"), squad, players));

        Set<Long> kept = new HashSet<>(squad);
        ArrayNode transfers = result.putArray("transfers");
        for (JsonNode move : answer.path("transfers")) {
            long out = move.path("out").asLong();
            long in = move.path("in").asLong();
            require(mode.equals("TRANSFERS") && kept.remove(out) && kept.add(in) && !squad.contains(in)
                    && players.get(in).path("position").equals(players.get(out).path("position")));
            ObjectNode transfer = transfers.addObject();
            transfer.set("out", describe(players.get(out)));
            transfer.set("in", describe(players.get(in)));
            transfer.put("costTenths", price(players.get(in)) - price(players.get(out)));
        }
        if (!mode.equals("NEW_SQUAD")) require(kept.equals(chosen));
        if (!mode.equals("LINEUP")) {
            Map<String, Integer> clubs = clubs(chosen, players);
            Map<String, Integer> held = mode.equals("TRANSFERS") ? clubs(squad, players) : Map.of();
            clubs.forEach((club, count) -> require(count <= CLUB_LIMIT || count <= held.getOrDefault(club, 0)));
            require(transfers.size() <= request.path("maxTransfers").asInt(0));
            int cost = chosen.stream().mapToInt(id -> price(players.get(id))).sum();
            int limit = mode.equals("NEW_SQUAD") ? request.path("budgetTenths").asInt()
                    : bank(request, input) + value(input.path("squad"), players);
            require(cost <= limit);
            ObjectNode budget = result.putObject("budget");
            budget.put("limitTenths", limit).put("squadValueTenths", cost).put("remainingTenths", limit - cost);
            if (mode.equals("TRANSFERS")) {
                budget.put("bankTenths", bank(request, input));
                budget.put("bankSource", request.path("bankTenths").isNull() ? "SAVED_SQUAD" : "REQUEST");
                // Selling prices are private to the FPL account, so sales are valued at the listed price.
                budget.put("saleValues", "LISTED_PRICE_ESTIMATE");
            }
        }
        result.putObject("data").put("unusablePlayers", input.path("unusablePlayers").asInt())
                .put("availability", "NOT_RECORDED");
        return result;
    }

    private static Double currentLineup(JsonNode input, Map<Long, JsonNode> players) {
        List<Long> starters = new ArrayList<>();
        Long captain = null;
        for (JsonNode pick : input.path("currentLineup")) {
            if (pick.path("slot").asInt() > 11) continue;
            starters.add(pick.path("id").longValue());
            if (pick.path("captain").asBoolean()) captain = pick.path("id").longValue();
        }
        return starters.size() == 11 && captain != null ? points(starters, captain, players) : null;
    }

    private static Double baseline(JsonNode baseline, List<Long> squad, Map<Long, JsonNode> players) {
        if (!baseline.isObject()) return null;
        List<Long> xi = longs(baseline.path("startingXi"));
        long captain = baseline.path("captain").asLong();
        require(xi.size() == 11 && new HashSet<>(xi).size() == 11 && squad.containsAll(xi) && xi.contains(captain));
        return points(xi, captain, players);
    }

    /** Starting XI with the captain counted twice, as FPL scores it. */
    private static double points(List<Long> xi, long captain, Map<Long, JsonNode> players) {
        double sum = xi.stream().mapToDouble(id -> players.get(id).path("points").doubleValue()).sum()
                + players.get(captain).path("points").doubleValue();
        return Math.round(sum * 100) / 100.0;
    }

    private static int bank(JsonNode request, JsonNode input) {
        return request.path("bankTenths").isNull() ? input.path("bankTenths").asInt() : request.path("bankTenths").asInt();
    }

    private static int value(JsonNode ids, Map<Long, JsonNode> players) {
        return longs(ids).stream().mapToInt(id -> price(players.get(id))).sum();
    }

    private static int price(JsonNode player) {
        require(player.path("price").isInt());
        return player.path("price").intValue();
    }

    private static long count(Iterable<Long> ids, Map<Long, JsonNode> players, String role) {
        long count = 0;
        for (long id : ids) if (role.equals(players.get(id).path("position").textValue())) count++;
        return count;
    }

    private static Map<String, Integer> clubs(Iterable<Long> ids, Map<Long, JsonNode> players) {
        Map<String, Integer> clubs = new HashMap<>();
        for (long id : ids) clubs.merge(players.get(id).path("club").textValue(), 1, Integer::sum);
        return clubs;
    }

    private static Map<Long, JsonNode> index(JsonNode input) {
        Map<Long, JsonNode> players = new HashMap<>();
        input.path("players").forEach(player -> players.put(player.path("id").longValue(), player));
        return players;
    }

    private static ArrayNode restrict(JsonNode ids, Set<Long> listed) {
        ArrayNode kept = JsonNodeFactory.instance.arrayNode();
        longs(ids).stream().filter(listed::contains).forEach(kept::add);
        return kept;
    }

    private static List<Long> longs(JsonNode ids) {
        List<Long> values = new ArrayList<>();
        for (JsonNode id : ids) {
            require(id.isIntegralNumber());
            values.add(id.longValue());
        }
        return values;
    }

    private static void append(ArrayNode target, List<Long> ids, Map<Long, JsonNode> players) {
        ids.forEach(id -> target.add(describe(players.get(id))));
    }

    private static ObjectNode describe(JsonNode player) {
        ObjectNode view = JsonNodeFactory.instance.objectNode();
        view.set("id", player.path("id"));
        view.set("name", player.path("name"));
        view.set("position", player.path("position"));
        view.set("team", player.path("club"));
        view.set("priceTenths", player.get("price"));
        view.set("totalPoints", player.get("totalPoints"));
        view.set("predictedPoints", player.path("points"));
        return view;
    }

    private static void put(ObjectNode target, String field, Double value) {
        if (value == null) target.putNull(field);
        else target.put(field, value);
    }

    private static void require(boolean rule) {
        if (!rule) throw new IllegalStateException("Invalid solver answer");
    }
}
