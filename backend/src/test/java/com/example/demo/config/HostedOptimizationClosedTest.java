package com.example.demo.config;

import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.example.demo.service.optimization.OptimizationWorker;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;

/** Until the lead enables it, optimization stays off and unreachable in the hosted profile. */
@SpringBootTest(properties = {
        "hosted.squad.enabled=true", "SUPABASE_ISSUER=https://project.example/auth/v1",
        "HOSTED_FRONTEND_ORIGIN=https://ui.example",
        "spring.datasource.url=jdbc:h2:mem:closed;MODE=PostgreSQL",
        "spring.datasource.driver-class-name=org.h2.Driver",
        "spring.datasource.hikari.driver-class-name=org.h2.Driver",
        "spring.datasource.username=sa", "spring.datasource.password="})
@ActiveProfiles("hosted")
@AutoConfigureMockMvc
class HostedOptimizationClosedTest {
    @Autowired MockMvc mvc;
    @Autowired OptimizationWorker worker;

    @Test
    void disabledByDefault() throws Exception {
        assertFalse(worker.available());
        assertFalse(worker.isRunning());
        String path = "/api/v1/me/optimizations";
        var owner = jwt().jwt(token -> token.subject(UUID.randomUUID().toString()));
        // 403 from the production chains as they are, or 404 from the flag once the route is opened.
        for (var request : new org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder[] {
                get(path), post(path), get(path + "/" + UUID.randomUUID()), post(path + "/" + UUID.randomUUID() + "/cancel")}) {
            int status = mvc.perform(request.with(owner)).andReturn().getResponse().getStatus();
            assertTrue(status == 403 || status == 404, "status " + status);
        }
    }
}
