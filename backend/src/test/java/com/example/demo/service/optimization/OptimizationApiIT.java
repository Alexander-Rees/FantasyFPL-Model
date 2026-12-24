package com.example.demo.service.optimization;

import static com.example.demo.service.optimization.OptimizationDb.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

/** Full hosted application with proposals/optimization/security.patch applied by the script. */
@SpringBootTest(properties = {"hosted.squad.enabled=true", "HOSTED_OPTIMIZATION_ENABLED=true",
        "SUPABASE_ISSUER=https://project.example/auth/v1", "HOSTED_FRONTEND_ORIGIN=https://ui.example",
        "hosted.optimization.script=solver/fpl_solver.py", "SPRING_DATASOURCE_URL=${TEST_DB_URL}",
        "SPRING_DATASOURCE_USERNAME=fpl_api", "SPRING_DATASOURCE_PASSWORD=fpl-ci-password"})
@ActiveProfiles("hosted")
@AutoConfigureMockMvc
class OptimizationApiIT {
    private static final String PATH = "/api/v1/me/optimizations";
    @Autowired MockMvc mvc;
    @Autowired List<SecurityFilterChain> chains;

    @BeforeEach
    void clean() {
        reset();
    }

    private static MockHttpServletRequestBuilder as(UUID subject, MockHttpServletRequestBuilder request) {
        return request.with(jwt().jwt(token -> token.subject(subject.toString())));
    }

    private static MockHttpServletRequestBuilder post(JsonNode body, String key) {
        var request = as(OWNER, org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post(PATH))
                .contentType("application/json").content(body.toString());
        return key == null ? request : request.header("Idempotency-Key", key);
    }

    private JsonNode body(MockHttpServletRequestBuilder request, int status) throws Exception {
        return JSON.readTree(mvc.perform(request).andExpect(status().is(status)).andReturn().getResponse().getContentAsString());
    }

    @Test
    void submitPollReloadAndCancel() throws Exception {
        sync(1.5);
        JsonNode context = body(as(OWNER, get(PATH)), 200);
        assertEquals(15, context.path("bankTenths").intValue());
        assertTrue(context.path("latestJob").isNull() && context.path("gameweek").isNull() && !context.has("players"));
        var request = JSON.createObjectNode().put("mode", "TRANSFERS").put("maxTransfers", 2);
        for (String echoed : List.of("season", "predictionVersion", "squadRevision", "gameweek")) request.set(echoed, context.path(echoed));
        JsonNode job = body(post(request, "api-key-0001"), 202);
        assertEquals("queued", job.path("status").asText());
        String id = job.path("jobId").asText();
        for (int i = 0; i < 500 && !job.path("status").asText().equals("completed"); i++) {
            Thread.sleep(20);
            job = body(as(OWNER, get(PATH + "/" + id)), 200);
        }
        assertEquals(11, job.path("result").path("startingXi").size());
        // A reloaded page finds it without any stored ID. A repeated POST does not start again.
        assertEquals(job, body(as(OWNER, get(PATH)), 200).path("latestJob"));
        assertEquals(id, body(post(request, "api-key-0001"), 202).path("jobId").asText());
        assertEquals("completed", body(as(OWNER, org.springframework.test.web.servlet.request.MockMvcRequestBuilders
                .post(PATH + "/" + id + "/cancel")), 200).path("status").asText());
        mvc.perform(as(OWNER, get("/api/v1/me/squad"))).andExpect(status().isOk())
                .andExpect(jsonPath("$.optimizationEnabled").value(true)).andExpect(jsonPath("$.players.length()").value(15));
    }

    @Test
    void authenticationAndOwnership() throws Exception {
        mvc.perform(get(PATH)).andExpect(status().isUnauthorized());
        UUID job = submitted(request("LINEUP"));
        String cancel = PATH + "/" + job + "/cancel";
        for (String path : List.of(PATH + "/" + job, PATH + "/" + UUID.randomUUID(), PATH + "/not-a-uuid", PATH + "/1-1-1-1-1")) {
            mvc.perform(get(path)).andExpect(status().isUnauthorized());
            // Foreign, missing and malformed IDs are indistinguishable.
            assertEquals("{\"code\":\"JOB_NOT_FOUND\",\"message\":\"That optimization is unavailable or has expired.\"}",
                    JSON.writeValueAsString(JSON.convertValue(body(as(STRANGER, get(path)), 404), java.util.TreeMap.class)));
        }
        var post = org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post(cancel);
        body(as(STRANGER, post), 404);
        assertNotEquals("cancelled", status(job));
        mvc.perform(as(STRANGER, get(PATH))).andExpect(status().isForbidden());
        mvc.perform(as(STRANGER, org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post(PATH))
                .header("Idempotency-Key", "stranger-key").content(request("LINEUP").toString())).andExpect(status().isForbidden());
    }

    @Test
    void rejectsBadRequestsWithSafeCodes() throws Exception {
        assertEquals("IDEMPOTENCY_KEY_REQUIRED", body(post(request("LINEUP"), null), 400).path("code").asText());
        assertEquals("INVALID_REQUEST", body(post(request("LINEUP").put("userId", 2), "bad-key-0001"), 400).path("code").asText());
        assertEquals("INVALID_REQUEST", body(post(JSON.getNodeFactory().textNode("x".repeat(9000)), "bad-key-0002"), 413).path("code").asText());
        var malformed = as(OWNER, org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post(PATH))
                .header("Idempotency-Key", "bad-key-0003").content("{oops");
        JsonNode error = body(malformed, 400);
        assertEquals("Send a JSON object.", error.path("message").asText());
        assertEquals("SQUAD_CHANGED", body(post(request("LINEUP").put("squadRevision", 9), "bad-key-0004"), 409).path("code").asText());
        var noBank = request("TRANSFERS");
        noBank.remove("bankTenths");
        assertEquals("BANK_REQUIRED", body(post(noBank, "bad-key-0005"), 422).path("code").asText());
    }

    @Test
    void corsAllowsOnlyTheFrontendAndNeededHeaders() throws Exception {
        for (String[] route : new String[][] {{PATH, "GET"}, {PATH, "POST"}, {PATH + "/" + UUID.randomUUID(), "GET"},
                {PATH + "/" + UUID.randomUUID() + "/cancel", "POST"}}) {
            boolean submit = route[1].equals("POST") && route[0].equals(PATH);
            var preflight = options(route[0]).header("Access-Control-Request-Method", route[1])
                    .header("Access-Control-Request-Headers", submit ? "authorization,content-type,idempotency-key" : "authorization");
            mvc.perform(preflight.header("Origin", "https://ui.example")).andExpect(status().isOk());
            mvc.perform(options(route[0]).header("Access-Control-Request-Method", route[1])
                    .header("Origin", "https://other.example")).andExpect(status().isForbidden());
            mvc.perform(options(route[0]).header("Access-Control-Request-Method", "DELETE")
                    .header("Origin", "https://ui.example")).andExpect(status().isForbidden());
        }
        for (String path : List.of(PATH, PATH + "/x", PATH + "/x/cancel", PATH + "/x/other", "/api/v1/me/squad", "/api/v1/jobs/x")) {
            for (String method : List.of("GET", "POST", "OPTIONS", "DELETE")) {
                var request = new MockHttpServletRequest(method, path);
                request.setServletPath(path);
                assertEquals(1, chains.stream().filter(chain -> chain.matches(request)).count(), method + " " + path);
            }
        }
        mvc.perform(as(OWNER, delete(PATH))).andExpect(status().isForbidden());
        mvc.perform(as(OWNER, get(PATH + "/x/other"))).andExpect(status().isForbidden());
    }
}
