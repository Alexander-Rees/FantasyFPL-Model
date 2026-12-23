package com.example.demo.service;

import com.example.demo.dto.FplSquadSnapshot;
import com.example.demo.dto.PlayerDTO;
import com.example.demo.model.Team;
import com.example.demo.repository.TeamRepository;
import com.example.demo.repository.UserRepository;
import com.example.demo.service.fpl.FplApiClient;
import com.example.demo.service.fpl.FplImportException;
import com.example.demo.service.fpl.FplImportException.Reason;
import com.example.demo.service.fpl.FplSquadWriter;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.List;
import java.util.stream.Collectors;

/**
 * Imports a squad from the official FPL API.
 *
 * <p>Deliberately not transactional: FPL requests run first with no database transaction
 * open. The validated snapshot is then resolved and written by {@link FplSquadWriter}
 * in one transaction. Any failure leaves the saved squad unchanged.
 */
@Service
@Profile("!hosted")
public class FplImportService {

    private static final Logger log = LoggerFactory.getLogger(FplImportService.class);

    private final FplApiClient fplApi;
    private final FplSquadWriter squadWriter;
    private final TeamRepository teamRepository;
    private final UserRepository userRepository;

    public FplImportService(FplApiClient fplApi, FplSquadWriter squadWriter,
            TeamRepository teamRepository, UserRepository userRepository) {
        this.fplApi = fplApi;
        this.squadWriter = squadWriter;
        this.teamRepository = teamRepository;
        this.userRepository = userRepository;
    }

    /** Existing controller contract: returns the saved team. */
    public Team importTeamFromFpl(Long userId, Long entryId) {
        return importSquad(userId, entryId).team();
    }

    /** Saved team plus the imported lineup metadata (XI, bench, captaincy, bank). */
    public FplSquadWriter.Result importSquad(Long userId, Long entryId) {
        if (userId == null) {
            throw new FplImportException(Reason.USER_NOT_FOUND, "User not found. Please log in again.");
        }
        if (entryId == null || entryId <= 0) {
            throw new FplImportException(Reason.INVALID_REQUEST, "FPL entry ID must be a positive number");
        }
        // Fail fast before calling FPL; the writer re-checks inside its transaction.
        if (!userRepository.existsById(userId)) {
            throw new FplImportException(Reason.USER_NOT_FOUND, "User not found. Please log in again.");
        }
        int gameweek = fplApi.currentGameweek();
        FplSquadSnapshot snapshot = fplApi.fetchPicks(entryId, gameweek);
        FplSquadWriter.Result result = squadWriter.replaceSquad(userId, entryId, snapshot);
        log.info("Imported FPL squad for gameweek {} into team {}", gameweek, result.team().getId());
        return result;
    }

    public List<PlayerDTO> getTeamPlayers(Long userId) {
        Team team = teamRepository.findByUserId(userId);
        if (team == null) {
            return new ArrayList<>();
        }
        return team.getPlayers().stream()
                .map(player -> {
                    PlayerDTO dto = new PlayerDTO();
                    dto.setId(player.getId());
                    dto.setName(player.getName());
                    dto.setPosition(player.getPosition());
                    dto.setTeam(player.getTeam());
                    dto.setValue(player.getValue());
                    dto.setTotalPoints(player.getTotalPoints());
                    dto.setWeeklyPoints(player.getWeeklyPoints());
                    dto.setPredictedPoints(player.getPredictedPoints());
                    return dto;
                })
                .collect(Collectors.toList());
    }
}
