package com.example.demo.service;

import org.springframework.context.annotation.Profile;
import com.example.demo.dto.*;
import com.example.demo.model.Player;
import com.example.demo.model.Team;
import com.example.demo.repository.PlayerRepository;
import com.example.demo.repository.TeamRepository;
import org.springframework.stereotype.Service;

import java.util.*;
import java.util.stream.Collectors;

@Service
@Profile("!hosted")
public class TeamOptimizationService {
    private final TeamRepository teamRepository;
    private final PlayerRepository playerRepository;
    private final PlayerDataService playerDataService;
    private final FlaskOptimizationClient flask;

    public TeamOptimizationService(TeamRepository teamRepository, PlayerRepository playerRepository,
                                   PlayerDataService playerDataService, FlaskOptimizationClient flask) {
        this.teamRepository = teamRepository;
        this.playerRepository = playerRepository;
        this.playerDataService = playerDataService;
        this.flask = flask;
    }

    public OptimizeResponseDTO optimizeTeam(Long userId, OptimizeRequestDTO request) {
        Team team = teamRepository.findWithPlayersByUserId(userId);
        List<Player> players = playerRepository.findAll();
        if (players.isEmpty()) throw new IllegalStateException("No player data available");
        Map<String, Object> flaskRequest = new HashMap<>();
        flaskRequest.put("user_id", userId);
        flaskRequest.put("gw", request.getGw());
        flaskRequest.put("players", players.stream().map(playerDataService::convertToDTO).toList());
        flaskRequest.put("current_team", team == null ? List.of() :
                team.getPlayers().stream().map(playerDataService::convertToDTO).toList());
        flaskRequest.put("budget", request.getBudget() != null ? request.getBudget() : 100.0);
        flaskRequest.put("free_transfers", request.getFreeTransfers() != null ? request.getFreeTransfers() : 1);
        flaskRequest.put("locked_players",
                request.getLockedPlayers() != null ? request.getLockedPlayers() : new ArrayList<>());
        flaskRequest.put("avoid_players",
                request.getAvoidPlayers() != null ? request.getAvoidPlayers() : new ArrayList<>());
        flaskRequest.put("formation", request.getFormation() != null ? request.getFormation() : "3-4-3");

        return parseFlaskResponse(flask.optimize(flaskRequest));
    }

    private OptimizeResponseDTO parseFlaskResponse(Map<String, Object> response) {


        // Parse the response from Flask ML API with null checks
        List<Map<String, Object>> optimalTeamData = (List<Map<String, Object>>) response.get("optimal_team");
        List<Map<String, Object>> benchData = (List<Map<String, Object>>) response.get("bench");
        Map<String, Object> captainData = (Map<String, Object>) response.get("captain");
        Map<String, Object> viceCaptainData = (Map<String, Object>) response.get("vice_captain");
        List<Map<String, Object>> transfersData = (List<Map<String, Object>>) response.get("transfers");

        List<PlayerDTO> optimalTeam = optimalTeamData != null ? convertToPlayerDTOs(optimalTeamData)
                : new ArrayList<>();
        List<PlayerDTO> bench = benchData != null ? convertToPlayerDTOs(benchData) : new ArrayList<>();
        PlayerDTO captain = captainData != null ? convertToPlayerDTO(captainData) : null;
        PlayerDTO viceCaptain = viceCaptainData != null ? convertToPlayerDTO(viceCaptainData) : null;
        List<TransferDTO> transfers = transfersData != null ? convertToTransferDTOs(transfersData) : new ArrayList<>();

        Double totalValue = response.get("total_value") != null ? ((Number) response.get("total_value")).doubleValue()
                : 0.0;
        Integer totalPoints = response.get("total_points") != null ? ((Number) response.get("total_points")).intValue()
                : 0;
        String formation = (String) response.get("formation");

        if (optimalTeam.size() != 11 || bench.size() != 4) {
            throw new IllegalStateException("Invalid squad returned by optimizer");
        }

        return new OptimizeResponseDTO(optimalTeam, bench, captain, viceCaptain,
                transfers, totalValue, totalPoints, formation);
    }

    private List<PlayerDTO> convertToPlayerDTOs(List<Map<String, Object>> playerData) {
        if (playerData == null)
            return new ArrayList<>();

        return playerData.stream()
                .map(this::convertToPlayerDTO)
                .filter(Objects::nonNull)
                .collect(Collectors.toList());
    }

    private PlayerDTO convertToPlayerDTO(Map<String, Object> playerData) {
        if (playerData == null)
            return null;

        PlayerDTO dto = new PlayerDTO();
        dto.setId(((Number) playerData.get("id")).longValue());
        dto.setName((String) playerData.get("name"));
        dto.setTeam((String) playerData.get("team"));
        dto.setPosition((String) playerData.get("position"));
        dto.setValue(((Number) playerData.get("value")).doubleValue());
        dto.setTotalPoints(((Number) playerData.get("total_points")).intValue());
        dto.setWeeklyPoints(((Number) playerData.get("weekly_points")).intValue());
        if (playerData.get("fplId") instanceof Number id) dto.setFplId(id.longValue());
        dto.setPredictedPointsVersion((String) playerData.get("predictedPointsVersion"));
        // Handle potential null for predicted_points if Flask doesn't return it
        if (playerData.containsKey("predicted_points") && playerData.get("predicted_points") != null) {
            dto.setPredictedPoints(((Number) playerData.get("predicted_points")).doubleValue());
        }
        return dto;
    }

    private List<TransferDTO> convertToTransferDTOs(List<Map<String, Object>> transfersData) {
        if (transfersData == null)
            return new ArrayList<>();

        return transfersData.stream()
                .map(this::convertToTransferDTO)
                .filter(Objects::nonNull)
                .collect(Collectors.toList());
    }

    private TransferDTO convertToTransferDTO(Map<String, Object> transferData) {
        if (transferData == null)
            return null;

        PlayerDTO playerOut = convertToPlayerDTO((Map<String, Object>) transferData.get("player_out"));
        PlayerDTO playerIn = convertToPlayerDTO((Map<String, Object>) transferData.get("player_in"));
        Double cost = ((Number) transferData.get("cost")).doubleValue();
        String reason = (String) transferData.get("reason");

        return new TransferDTO(playerOut, playerIn, cost, reason);
    }
}
