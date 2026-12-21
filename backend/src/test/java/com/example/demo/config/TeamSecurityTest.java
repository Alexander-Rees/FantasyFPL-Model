package com.example.demo.config;

import com.example.demo.controller.JobController;
import com.example.demo.controller.TeamController;
import com.example.demo.model.Team;
import com.example.demo.service.FplImportService;
import com.example.demo.service.JobService;
import com.example.demo.service.TeamService;
import com.example.demo.util.JwtUtil;
import java.util.List;
import java.util.Map;
import com.example.demo.model.User;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.context.annotation.Import;
import org.springframework.data.redis.core.HashOperations;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.http.MediaType;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@WebMvcTest(controllers = {TeamController.class, JobController.class})
@Import({SecurityConfig.class, JwtUtil.class, JobService.class})
@TestPropertySource(properties = "jwt.secret=test-jwt-secret-not-for-production-use")
class TeamSecurityTest {

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private JwtUtil jwtUtil;

    @MockBean
    private TeamService teamService;

    @MockBean
    private FplImportService fplImportService;


    @MockBean
    private StringRedisTemplate redisTemplate;

    @MockBean
    private RestTemplateBuilder restTemplateBuilder;

    @Test
    void teamRequiresJwt() throws Exception {
        mockMvc.perform(get("/api/v1/team").param("userId", "1"))
                .andExpect(status().isUnauthorized());
    }

    @Test
    void optimizeRequiresJwt() throws Exception {
        mockMvc.perform(post("/api/v1/team/optimize")
                        .param("userId", "1")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"budget\":100.0,\"freeTransfers\":1,\"formation\":\"3-4-3\"}"))
                .andExpect(status().isUnauthorized());
    }

    @Test
    void teamAllowsValidJwt() throws Exception {
        when(teamService.getTeamByUserId(anyLong())).thenReturn(new Team());
        String token = jwtUtil.generateToken("manager@example.com", 1L);

        mockMvc.perform(get("/api/v1/team")
                        .param("userId", "1")
                        .header("Authorization", "Bearer " + token))
                .andExpect(status().isOk());
    }

    @Test
    void jobStatusUsesJwtOwnerAndNeverExposesInput() throws Exception {
        UUID id = UUID.randomUUID();
        String url = "/api/v1/jobs/" + id;
        HashOperations<String, Object, Object> hashes = mock(HashOperations.class);
        when(redisTemplate.opsForHash()).thenReturn(hashes);
        when(hashes.entries("job:" + id)).thenReturn(Map.of(
                "owner", "1", "status", "queued", "request", "private",
                "createdAt", "2026-12-18T12:00:00Z", "updatedAt", "2026-12-18T12:00:00Z"));
        mockMvc.perform(get(url)).andExpect(status().isUnauthorized());
        mockMvc.perform(get(url).param("userId", "1")
                        .header("Authorization", "Bearer " + jwtUtil.generateToken("other@example.com", 2L)))
                .andExpect(status().isNotFound());
        String token = "Bearer " + jwtUtil.generateToken("manager@example.com", 1L);
        mockMvc.perform(get(url).header("Authorization", token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.jobId").value(id.toString()))
                .andExpect(jsonPath("$.status").value("queued"))
                .andExpect(jsonPath("$.request").doesNotExist())
                .andExpect(jsonPath("$.owner").doesNotExist());
        mockMvc.perform(get("/api/v1/jobs/invalid").header("Authorization", token))
                .andExpect(status().isBadRequest());
    }

    @Test
    void optimizationReturnsAcceptedAndRejectsSpoofedOwners() throws Exception {
        String token = "Bearer " + jwtUtil.generateToken("manager@example.com", 1L);
        String url = "/api/v1/team/optimize";
        mockMvc.perform(post(url).param("userId", "1").header("Authorization", token)
                        .contentType(MediaType.APPLICATION_JSON).content("{\"budget\":100}"))
                .andExpect(status().isAccepted())
                .andExpect(jsonPath("$.status").value("queued"))
                .andExpect(jsonPath("$.jobId").isString());
        mockMvc.perform(post(url).param("userId", "2").header("Authorization", token)
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isForbidden());
        mockMvc.perform(post(url).param("userId", "1").header("Authorization", token)
                        .contentType(MediaType.APPLICATION_JSON).content("{\"userId\":2}"))
                .andExpect(status().isForbidden());
    }

    @Test
    void cannotAccessOrModifyAnotherManagersTeam() throws Exception {
        String token = "Bearer " + jwtUtil.generateToken("manager@example.com", 1L);
        String url = "/api/v1/team";
        for (var request : List.of(get(url), get(url + "/players"), post(url).param("playerId", "7"),
                delete(url + "/7"), post(url + "/import/fpl-entry").content("{\"entryId\":7}"),
                get(url + "/optimal_team"), get(url + "/top_players"), get(url + "/test"))) {
            mockMvc.perform(request.param("userId", "2").header("Authorization", token)
                            .contentType(MediaType.APPLICATION_JSON))
                    .andExpect(status().isForbidden());
        }
        mockMvc.perform(post(url + "/create").header("Authorization", token)
                        .contentType(MediaType.APPLICATION_JSON).content("{\"userId\":2}"))
                .andExpect(status().isForbidden());
        verifyNoInteractions(teamService, fplImportService);
    }

    @Test
    void ownerCanImportAndReadPlayersWithoutExposingPassword() throws Exception {
        String token = "Bearer " + jwtUtil.generateToken("manager@example.com", 1L);
        Team team = new Team();
        User owner = new User(1L);
        owner.setPassword("Password1");
        team.setUser(owner);
        when(fplImportService.importTeamFromFpl(1L, 7L)).thenReturn(team);
        mockMvc.perform(post("/api/v1/team/import/fpl-entry").param("userId", "1")
                        .header("Authorization", token).contentType(MediaType.APPLICATION_JSON)
                        .content("{\"entryId\":7}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.user.id").value(1))
                .andExpect(jsonPath("$.user.password").doesNotExist());
        mockMvc.perform(get("/api/v1/team/players").param("userId", "1").header("Authorization", token))
                .andExpect(status().isOk());
    }
}
