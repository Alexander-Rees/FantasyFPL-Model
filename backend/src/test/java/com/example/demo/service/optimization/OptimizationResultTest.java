package com.example.demo.service.optimization;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.function.Consumer;
import org.junit.jupiter.api.Test;

/** IDs 1-2 GK, 3-7 DEF, 8-12 MID, 13-15 FWD are owned. IDs 16-18 are DEF, MID and FWD to buy. */
class OptimizationResultTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String[] ROLES = {"GK", "GK", "DEF", "DEF", "DEF", "DEF", "DEF", "MID", "MID", "MID", "MID", "MID",
            "FWD", "FWD", "FWD", "DEF", "MID", "FWD"};

    private static ObjectNode input() {
        ObjectNode input = JSON.createObjectNode().put("bankTenths", 10).put("unusablePlayers", 4);
        ArrayNode players = input.putArray("players");
        ArrayNode squad = input.putArray("squad");
        ArrayNode lineup = input.putArray("currentLineup");
        for (int id = 1; id <= 18; id++) {
            players.addObject().put("id", id).put("name", "P" + id).put("position", ROLES[id - 1]).put("club", "C" + (id % 6))
                    .put("price", 50).put("points", id == 17 ? 9.0 : 2.0).put("totalPoints", id);
            if (id <= 15) squad.add(id);
        }
        int slot = 1;
        for (int id : new int[] {1, 3, 4, 5, 8, 9, 10, 11, 13, 14, 15, 2, 6, 7, 12}) {
            lineup.addObject().put("id", id).put("slot", slot++).put("captain", id == 13);
        }
        return input;
    }

    private static ObjectNode request(String mode) {
        ObjectNode request = JSON.createObjectNode().put("mode", mode).put("formation", "AUTO");
        request.putNull("bankTenths").putNull("budgetTenths").putNull("maxTransfers");
        request.putArray("lockedPlayerIds");
        request.putArray("excludedPlayerIds");
        if (mode.equals("TRANSFERS")) request.put("maxTransfers", 1);
        if (mode.equals("NEW_SQUAD")) request.put("budgetTenths", 750);
        return request;
    }

    /** Sells 8 and buys 17, who captains. */
    private static ObjectNode answer() throws Exception {
        return (ObjectNode) JSON.readTree("""
                {"status":"optimal","formation":"3-4-3","startingXi":[1,3,4,5,17,9,10,11,13,14,15],"bench":[2,6,7,12],
                 "captain":17,"viceCaptain":9,"transfers":[{"out":8,"in":17}],
                 "baseline":{"startingXi":[1,3,4,5,8,9,10,11,13,14,15],"captain":3}}""");
    }

    private static JsonNode build(Consumer<ObjectNode> requests, Consumer<ObjectNode> inputs, Consumer<ObjectNode> answers)
            throws Exception {
        ObjectNode request = request("TRANSFERS");
        ObjectNode input = input();
        ObjectNode answer = answer();
        requests.accept(request);
        inputs.accept(input);
        answers.accept(answer);
        return OptimizationResult.build(request, input, answer);
    }

    private static void rejected(Consumer<ObjectNode> requests, Consumer<ObjectNode> inputs, Consumer<ObjectNode> answers) {
        assertEquals("SOLVER_FAILED", assertThrows(SolverException.class, () -> build(requests, inputs, answers)).code());
    }

    @Test
    void addsUpPointsMoneyAndComparisons() throws Exception {
        JsonNode result = build(r -> {}, i -> {}, a -> {});
        assertEquals(38.0, result.path("predictedPoints").doubleValue()); // 10 x 2 + 9 + captain 9
        assertEquals(24.0, result.path("comparison").path("currentLineupPoints").doubleValue());
        assertEquals(24.0, result.path("comparison").path("currentSquadBestPoints").doubleValue());
        assertEquals(760, result.path("budget").path("limitTenths").intValue());
        assertEquals(10, result.path("budget").path("remainingTenths").intValue());
        assertEquals("SAVED_SQUAD", result.path("budget").path("bankSource").asText());
        assertEquals("LISTED_PRICE_ESTIMATE", result.path("budget").path("saleValues").asText());
        assertEquals("P17", result.path("transfers").path(0).path("in").path("name").asText());
        assertEquals("NOT_RECORDED", result.path("data").path("availability").asText());
        // No captain or a partial lineup means no comparison, not a guess.
        JsonNode unknown = build(r -> r.put("bankTenths", 0), i -> i.putArray("currentLineup"), a -> a.putNull("baseline"));
        assertTrue(unknown.path("comparison").path("currentLineupPoints").isNull());
        assertTrue(unknown.path("comparison").path("currentSquadBestPoints").isNull());
        assertEquals("REQUEST", unknown.path("budget").path("bankSource").asText());
    }

    @Test
    void neverPublishesAnAnswerThatBreaksARule() {
        rejected(r -> {}, i -> {}, a -> ((ArrayNode) a.path("startingXi")).remove(0));
        rejected(r -> {}, i -> {}, a -> ((ArrayNode) a.path("startingXi")).set(1, 4));
        rejected(r -> {}, i -> {}, a -> ((ArrayNode) a.path("startingXi")).set(1, 999));
        rejected(r -> {}, i -> {}, a -> a.put("formation", "4-4-2"));
        rejected(r -> r.put("formation", "4-4-2"), i -> {}, a -> {});
        rejected(r -> {}, i -> {}, a -> ((ArrayNode) a.path("bench")).insert(0, ((ArrayNode) a.path("bench")).remove(3)));
        rejected(r -> {}, i -> {}, a -> a.put("captain", 2));
        rejected(r -> {}, i -> {}, a -> a.put("viceCaptain", 17));
        rejected(r -> {}, i -> {}, a -> a.putArray("transfers"));
        rejected(r -> {}, i -> {}, a -> ((ObjectNode) a.path("transfers").path(0)).put("out", 9));
        rejected(r -> r.put("maxTransfers", 0), i -> {}, a -> {});
        rejected(r -> ((ArrayNode) r.path("excludedPlayerIds")).add(17), i -> {}, a -> {});
        rejected(r -> ((ArrayNode) r.path("lockedPlayerIds")).add(8), i -> {}, a -> {});
        rejected(r -> {}, i -> ((ObjectNode) i.path("players").path(16)).put("price", 61), a -> {});
        rejected(r -> {}, i -> i.path("players").forEach(p -> ((ObjectNode) p).put("club", p.path("id").asInt() > 12 ? "X" : "C" + p.path("id"))), a -> {});
        rejected(r -> r.put("mode", "LINEUP"), i -> {}, a -> {});
        rejected(r -> r.put("mode", "NEW_SQUAD").put("budgetTenths", 700), i -> {}, a -> a.putArray("transfers"));
        rejected(r -> {}, i -> {}, a -> a.withObject("/baseline").put("captain", 12));
    }

    @Test
    void solverInputCarriesOnlyWhatTheModeNeeds() {
        ObjectNode input = input();
        ((ObjectNode) input.path("players").path(17)).putNull("price");
        ((ObjectNode) input.path("players").path(0)).putNull("price");
        JsonNode lineup = OptimizationResult.solverInput(request("LINEUP"), input, 50);
        assertEquals(15, lineup.path("players").size());
        assertFalse(lineup.has("budget") || lineup.path("players").path(0).has("name"));
        JsonNode fresh = OptimizationResult.solverInput(request("NEW_SQUAD"), input, 50);
        assertEquals(16, fresh.path("players").size());
        assertFalse(fresh.has("squad"), "an unpriced owned player leaves no baseline squad");
        assertEquals(750, fresh.path("budget").intValue());
        assertEquals(760, OptimizationResult.solverInput(request("TRANSFERS"), input(), 50).path("budget").intValue());
    }
}
