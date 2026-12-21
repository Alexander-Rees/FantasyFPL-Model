package com.example.demo.service;

import com.example.demo.dto.OptimizeRequestDTO;
import com.example.demo.dto.OptimizeResponseDTO;
import com.example.demo.dto.PlayerDTO;
import com.example.demo.model.Player;
import com.example.demo.model.Team;
import com.example.demo.repository.PlayerRepository;
import com.example.demo.repository.TeamRepository;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.web.client.RestClientException;

import java.util.*;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class TeamOptimizationServiceTest {
    @Mock TeamRepository teams;
    @Mock PlayerRepository players;
    @Mock PlayerDataService data;
    @Mock FlaskOptimizationClient flask;
    @Mock JobService jobs;

    private UUID queue() {
        Player p = new Player();
        Team team = new Team();
        team.setPlayers(List.of(p));
        when(teams.findWithPlayersByUserId(1L)).thenReturn(team);
        when(players.findAll()).thenReturn(List.of(p));
        when(data.convertToDTO(p)).thenReturn(new PlayerDTO());
        UUID id = UUID.randomUUID();
        OptimizeRequestDTO request = new OptimizeRequestDTO();
        request.setGw(12);
        when(jobs.claim()).thenReturn(Optional.of(new JobService.Work(id, 1, request)));
        return id;
    }

    private void poll() {
        new OptimizationWorker(jobs, new TeamOptimizationService(teams, players, data, flask)).poll();
    }

    @Test
    void unavailableFlaskMarksJobFailedInsteadOfReturningFallback() {
        UUID id = queue();
        when(flask.optimize(anyMap())).thenThrow(new RestClientException("flask down"));
        poll();
        verify(jobs).fail(id);
        verify(jobs, never()).succeed(any(), any());
    }

    @Test
    void returnsFullSquadAndSendsUserAndGameweek() {
        UUID id = queue();
        var p = Map.of("id", 1, "value", 5, "total_points", 15, "weekly_points", 2,
                "fplId", 42, "predicted_points", 4.5);
        when(flask.optimize(anyMap())).thenReturn(Map.of("optimal_team", Collections.nCopies(11, p),
                "bench", Collections.nCopies(4, p), "formation", "3-4-3"));
        poll();
        verify(flask).optimize(argThat(payload -> payload.get("user_id").equals(1L)
                && payload.get("gw").equals(12) && ((List<?>) payload.get("current_team")).size() == 1));
        verify(jobs).succeed(eq(id), argThat(result -> result.getOptimalTeam().size() == 11
                && result.getBench().size() == 4 && result.getBench().get(0).getPredictedPoints() == 4.5));
    }

    @Test
    void malformedResponseFails() {
        UUID id = queue();
        when(flask.optimize(anyMap())).thenReturn(Map.of());
        poll();
        verify(jobs).fail(id);
    }

    @Test
    void emptyQueueDoesNotTouchDatabaseOrFlask() {
        poll();
        verifyNoInteractions(teams, players, flask);
    }
}
