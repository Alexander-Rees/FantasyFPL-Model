package com.example.demo.service;

import org.springframework.context.annotation.Profile;
import com.example.demo.dto.PlayerDTO;
import com.example.demo.model.Player;
import com.example.demo.model.Team;
import com.example.demo.model.User;
import com.example.demo.repository.PlayerRepository;
import com.example.demo.repository.TeamRepository;
import com.example.demo.repository.UserRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestTemplate;

import java.util.*;
import java.util.stream.Collectors;

/**
 * Imports a squad from the official FPL API.
 *
 * <p>The whole squad is fetched and validated before the saved team is touched:
 * exactly 15 distinct picks from the current gameweek, each resolving to a player
 * of the active season. Any upstream failure or invalid pick aborts the import and
 * leaves the existing team unchanged. The lineup is then replaced in one transaction.
 */
@Service
@Profile("!hosted")
public class FplImportService {

    static final int SQUAD_SIZE = 15;
    private static final Logger log = LoggerFactory.getLogger(FplImportService.class);
    private static final String FPL_BASE_URL = "https://fantasy.premierleague.com/api";

    @Autowired
    private PlayerRepository playerRepository;

    @Autowired
    private TeamRepository teamRepository;

    @Autowired
    private UserRepository userRepository;

    @Value("${FPL_SEASON:2026-27}")
    private String currentSeason = "2026-27";

    private final RestTemplate restTemplate;

    @Autowired
    public FplImportService(RestTemplate restTemplate) {
        this.restTemplate = restTemplate;
    }

    /** Import failure with a message that is safe to show to the user. */
    public static class FplImportException extends RuntimeException {
        public FplImportException(String message) {
            super(message);
        }
    }

    @Transactional
    public Team importTeamFromFpl(Long userId, Long entryId) {
        if (entryId == null || entryId <= 0) {
            throw new FplImportException("FPL entry ID must be a positive number");
        }
        User user = userRepository.findById(userId)
                .orElseThrow(() -> new FplImportException("User not found. Please log in again."));

        int gameweek = currentGameweek();
        List<Map<String, Object>> picks = fetchPicks(entryId, gameweek);
        List<Player> squad = resolveSquad(picks);

        Team team = teamRepository.findByUserId(userId);
        if (team == null) {
            team = new Team();
            team.setUser(user);
            team.setName("FPL Team " + entryId + " (GW" + gameweek + ")");
        }
        team.setPlayers(new ArrayList<>(squad));
        team.setBudget(100.0 - squad.stream().mapToDouble(Player::getValue).sum());
        Team saved = teamRepository.save(team);
        log.info("Imported FPL entry {} gameweek {} into team {}", entryId, gameweek, saved.getId());
        return saved;
    }

    /** Current gameweek from bootstrap-static {@code events[].is_current}. No guessing on failure. */
    private int currentGameweek() {
        Map<String, Object> body = getJson(FPL_BASE_URL + "/bootstrap-static/", "FPL game data");
        if (body.get("events") instanceof List<?> events) {
            for (Object item : events) {
                if (item instanceof Map<?, ?> event && Boolean.TRUE.equals(event.get("is_current"))) {
                    Long id = asPositiveLong(event.get("id"));
                    if (id != null) {
                        return id.intValue();
                    }
                }
            }
        }
        throw new FplImportException("FPL has no current gameweek yet. Try again after the first deadline.");
    }

    private List<Map<String, Object>> fetchPicks(Long entryId, int gameweek) {
        String url = String.format("%s/entry/%d/event/%d/picks/", FPL_BASE_URL, entryId, gameweek);
        Map<String, Object> body = getJson(url, "FPL picks for gameweek " + gameweek);
        if (!(body.get("picks") instanceof List<?> raw)) {
            throw new FplImportException("FPL returned no picks for gameweek " + gameweek);
        }
        List<Map<String, Object>> picks = new ArrayList<>();
        for (Object item : raw) {
            if (!(item instanceof Map<?, ?> pick)) {
                throw new FplImportException("FPL returned a malformed pick");
            }
            @SuppressWarnings("unchecked")
            Map<String, Object> typed = (Map<String, Object>) pick;
            picks.add(typed);
        }
        return picks;
    }

    /** Resolve picks to active-season players. Rejects partial, duplicate or unknown squads. */
    private List<Player> resolveSquad(List<Map<String, Object>> picks) {
        if (picks.size() != SQUAD_SIZE) {
            throw new FplImportException(
                    "Expected " + SQUAD_SIZE + " picks from FPL but received " + picks.size());
        }
        Set<Long> seen = new HashSet<>();
        List<Long> missing = new ArrayList<>();
        List<Long> wrongSeason = new ArrayList<>();
        List<Player> squad = new ArrayList<>();
        for (Map<String, Object> pick : picks) {
            Long fplId = asPositiveLong(pick.get("element"));
            if (fplId == null) {
                throw new FplImportException("FPL returned a pick without a valid player ID");
            }
            if (!seen.add(fplId)) {
                throw new FplImportException("FPL returned player " + fplId + " more than once");
            }
            Optional<Player> player = playerRepository.findByFplId(fplId);
            if (player.isEmpty()) {
                missing.add(fplId);
            } else if (!currentSeason.equals(player.get().getSeason())) {
                wrongSeason.add(fplId);
            } else {
                squad.add(player.get());
            }
        }
        if (!missing.isEmpty()) {
            throw new FplImportException("Players not found for FPL IDs " + missing
                    + ". Refresh player data and try again.");
        }
        if (!wrongSeason.isEmpty()) {
            throw new FplImportException("Players " + wrongSeason + " are not from the "
                    + currentSeason + " season. Refresh player data and try again.");
        }
        if (squad.stream().map(Player::getId).distinct().count() != SQUAD_SIZE) {
            throw new FplImportException("FPL picks resolved to duplicate players");
        }
        return squad;
    }

    private Map<String, Object> getJson(String url, String what) {
        ResponseEntity<Map> response;
        try {
            response = restTemplate.getForEntity(url, Map.class);
        } catch (RestClientException e) {
            log.warn("FPL request failed for {}: {}", url, e.getMessage());
            throw new FplImportException("Could not reach " + what + ". Your saved team was not changed.");
        }
        if (response == null || !response.getStatusCode().is2xxSuccessful() || response.getBody() == null) {
            throw new FplImportException("Could not load " + what + ". Your saved team was not changed.");
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> body = response.getBody();
        return body;
    }

    private static Long asPositiveLong(Object value) {
        if (value instanceof Integer || value instanceof Long || value instanceof Short) {
            long id = ((Number) value).longValue();
            return id > 0 ? id : null;
        }
        return null;
    }

    public List<PlayerDTO> getTeamPlayers(Long userId) {
        Team team = teamRepository.findByUserId(userId);
        if (team == null) {
            return new ArrayList<>();
        }

        return team.getPlayers().stream()
                .map(this::convertToDTO)
                .collect(Collectors.toList());
    }

    private PlayerDTO convertToDTO(Player player) {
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
    }
}
