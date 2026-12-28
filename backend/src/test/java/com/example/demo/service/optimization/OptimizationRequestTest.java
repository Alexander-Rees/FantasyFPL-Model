package com.example.demo.service.optimization;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class OptimizationRequestTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String BASE = "\"season\":\"2026-27\",\"predictionVersion\":\"v1\",\"squadRevision\":3";

    private static JsonNode parse(String extra) throws Exception {
        return OptimizationRequest.parse(JSON.readTree("{" + BASE + "," + extra + "}"));
    }

    @Test
    void canonicalFormIgnoresOrderAndFillsNulls() throws Exception {
        JsonNode request = parse("\"mode\":\"TRANSFERS\",\"maxTransfers\":2,\"excludedPlayerIds\":[9,4]");
        assertEquals(request, parse("\"excludedPlayerIds\":[4,9],\"maxTransfers\":2,\"mode\":\"TRANSFERS\",\"gameweek\":null"));
        assertEquals("AUTO", request.path("formation").textValue());
        assertTrue(request.path("bankTenths").isNull() && request.path("budgetTenths").isNull());
        assertEquals(1000, parse("\"mode\":\"NEW_SQUAD\",\"budgetTenths\":1000").path("budgetTenths").intValue());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "\"mode\":\"OTHER\"", "\"mode\":null", "\"mode\":\"LINEUP\",\"userId\":2", "\"mode\":\"LINEUP\",\"formation\":\"2-5-3\"",
            "\"mode\":\"TRANSFERS\"", "\"mode\":\"TRANSFERS\",\"maxTransfers\":16", "\"mode\":\"TRANSFERS\",\"maxTransfers\":-1",
            "\"mode\":\"TRANSFERS\",\"maxTransfers\":\"1\"", "\"mode\":\"TRANSFERS\",\"maxTransfers\":1.0",
            "\"mode\":\"TRANSFERS\",\"maxTransfers\":1,\"bankTenths\":1.5", "\"mode\":\"NEW_SQUAD\"",
            "\"mode\":\"NEW_SQUAD\",\"budgetTenths\":99999999999", "\"mode\":\"LINEUP\",\"budgetTenths\":1000",
            "\"mode\":\"LINEUP\",\"maxTransfers\":1", "\"mode\":\"LINEUP\",\"lockedPlayerIds\":[1]",
            "\"mode\":\"LINEUP\",\"excludedPlayerIds\":[1,1]", "\"mode\":\"LINEUP\",\"excludedPlayerIds\":[0]",
            "\"mode\":\"LINEUP\",\"excludedPlayerIds\":\"1\"", "\"mode\":\"LINEUP\",\"gameweek\":39",
            "\"mode\":\"TRANSFERS\",\"maxTransfers\":1,\"lockedPlayerIds\":[1],\"excludedPlayerIds\":[1]",
            "\"mode\":\"TRANSFERS\",\"maxTransfers\":1,\"lockedPlayerIds\":[1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16]"})
    void rejectsInvalidFields(String extra) {
        assertThrows(OptimizationRequest.Invalid.class, () -> parse(extra));
    }

    @Test
    void echoedValuesAreRequired() {
        for (String body : new String[] {"null", "[]", "3", "{\"mode\":\"LINEUP\"}",
                "{\"mode\":\"LINEUP\",\"season\":\"\",\"predictionVersion\":\"v1\",\"squadRevision\":0}",
                "{\"mode\":\"LINEUP\",\"season\":\"2026-27\",\"predictionVersion\":\"v1\"}"}) {
            assertThrows(OptimizationRequest.Invalid.class, () -> OptimizationRequest.parse(JSON.readTree(body)), body);
        }
        assertThrows(OptimizationRequest.Invalid.class, () -> OptimizationRequest.parse(null));
    }
}
