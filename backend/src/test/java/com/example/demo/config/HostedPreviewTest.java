package com.example.demo.config;

import com.example.demo.service.fpl.*;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import static org.mockito.Mockito.*;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(properties = {
        "hosted.squad.enabled=true", "HOSTED_FPL_PREVIEW_ENABLED=true",
        "SUPABASE_ISSUER=https://project.example/auth/v1", "HOSTED_FRONTEND_ORIGIN=https://ui.example",
        "spring.datasource.url=jdbc:h2:mem:preview;MODE=PostgreSQL",
        "spring.datasource.driver-class-name=org.h2.Driver",
        "spring.datasource.hikari.driver-class-name=org.h2.Driver",
        "spring.datasource.username=sa", "spring.datasource.password="})
@ActiveProfiles("hosted")
@AutoConfigureMockMvc
class HostedPreviewTest {
    @Autowired MockMvc mvc;
    @Autowired JdbcTemplate db;
    @MockBean FplApiClient client;

    @Test
    void onlyMappedOwnerCanReadAndRequestsAreThrottled() throws Exception {
        String path = "/api/v1/me/squad/preview";
        UUID owner = UUID.randomUUID();
        var token = jwt().jwt(j -> j.subject(owner.toString()));
        db.execute("create schema private");
        db.execute("create table private.hosted_owner(auth_subject uuid)");
        mvc.perform(options(path).header("Origin","https://ui.example")
                .header("Access-Control-Request-Method","GET")
                .header("Access-Control-Request-Headers","authorization,x-fpl-entry-id"))
                .andExpect(status().isOk());
        mvc.perform(get(path).with(token).header("X-FPL-Entry-ID","123").param("userId","1"))
                .andExpect(status().isForbidden());
        db.update("insert into private.hosted_owner values(?)", owner);
        mvc.perform(get(path).with(token)).andExpect(status().isBadRequest());
        verifyNoInteractions(client);
        when(client.preview(123)).thenReturn(new FplPreview(7, 1.5, null, java.util.List.of()));
        mvc.perform(get(path).with(token).header("X-FPL-Entry-ID","123"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.gameweek").value(7));
        mvc.perform(get(path).with(token).header("X-FPL-Entry-ID","123"))
                .andExpect(status().isTooManyRequests());
        verify(client).preview(123);
    }
}
