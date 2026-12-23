package com.example.demo.service.fpl;

import com.example.demo.dto.FplSquadSnapshot;
import com.example.demo.dto.ImportedLineupDTO;
import com.example.demo.model.Player;
import com.example.demo.model.Team;
import com.example.demo.model.User;
import com.example.demo.repository.PlayerRepository;
import com.example.demo.repository.TeamRepository;
import com.example.demo.repository.UserRepository;
import com.example.demo.service.fpl.FplImportException.Reason;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

/**
 * Resolves a validated FPL snapshot to active-season players and replaces the owner's
 * squad in one transaction. A separate bean from FplImportService so the transactional
 * proxy applies and no HTTP request runs while the transaction is open.
 */
@Component
@Profile("!hosted")
public class FplSquadWriter {

    /** FPL squad composition: 2 GK, 5 DEF, 5 MID, 3 FWD. */
    static final Map<String, Integer> SQUAD_COMPOSITION = Map.of("GK", 2, "DEF", 5, "MID", 5, "FWD", 3);
    /** FPL starting XI limits per position: {min, max}. */
    static final Map<String, int[]> XI_LIMITS = Map.of(
            "GK", new int[] {1, 1}, "DEF", new int[] {3, 5}, "MID", new int[] {2, 5}, "FWD", new int[] {1, 3});

    private final PlayerRepository playerRepository;
    private final TeamRepository teamRepository;
    private final UserRepository userRepository;
    private final String currentSeason;

    public FplSquadWriter(PlayerRepository playerRepository, TeamRepository teamRepository,
            UserRepository userRepository, @Value("${FPL_SEASON:2026-27}") String currentSeason) {
        this.playerRepository = playerRepository;
        this.teamRepository = teamRepository;
        this.userRepository = userRepository;
        this.currentSeason = currentSeason;
    }

    public record Result(Team team, ImportedLineupDTO lineup) {
    }

    @Transactional
    public Result replaceSquad(Long userId, long entryId, FplSquadSnapshot snapshot) {
        User user = userRepository.findById(userId)
                .orElseThrow(() -> new FplImportException(Reason.USER_NOT_FOUND, "User not found. Please log in again."));
        List<Player> players = resolvePlayers(snapshot.picks());
        ImportedLineupDTO lineup = lineup(snapshot, players);

        Team team = teamRepository.findByUserId(userId);
        LocalDateTime now = LocalDateTime.now();
        if (team == null) {
            team = new Team();
            team.setUser(user);
            team.setName("FPL Team " + entryId + " (GW" + snapshot.gameweek() + ")");
            team.setCreatedAt(now);
        }
        // Squad-position order; team_players does not persist order yet (see ImportedLineupDTO).
        team.setPlayers(new ArrayList<>(players));
        team.setBudget(snapshot.bankMillions());
        team.setUpdatedAt(now);
        return new Result(teamRepository.save(team), lineup);
    }

    /** Players in pick order. All validation happens before the team is touched. */
    private List<Player> resolvePlayers(List<FplSquadSnapshot.Pick> picks) {
        List<Long> missing = new ArrayList<>();
        List<Long> wrongSeason = new ArrayList<>();
        List<Player> players = new ArrayList<>();
        for (FplSquadSnapshot.Pick pick : picks) {
            Optional<Player> player = playerRepository.findByFplId(pick.element());
            if (player.isEmpty()) {
                missing.add(pick.element());
            } else if (!currentSeason.equals(player.get().getSeason())) {
                wrongSeason.add(pick.element());
            } else {
                players.add(player.get());
            }
        }
        if (!missing.isEmpty()) {
            throw new FplImportException(Reason.UNKNOWN_PLAYER, "Players not found for FPL IDs " + missing
                    + ". Refresh player data and try again. Your saved team was not changed.");
        }
        if (!wrongSeason.isEmpty()) {
            throw new FplImportException(Reason.WRONG_SEASON, "Players " + wrongSeason + " are not from the "
                    + currentSeason + " season. Refresh player data and try again. Your saved team was not changed.");
        }
        Set<Long> ids = new HashSet<>();
        for (Player player : players) {
            if (!ids.add(player.getId())) {
                throw new FplImportException(Reason.INVALID_SQUAD,
                        "FPL picks resolved to duplicate players. Your saved team was not changed.");
            }
        }
        validateFormation(picks, players);
        return players;
    }

    private static void validateFormation(List<FplSquadSnapshot.Pick> picks, List<Player> players) {
        Map<String, Integer> squad = new HashMap<>();
        Map<String, Integer> xi = new HashMap<>();
        for (int i = 0; i < picks.size(); i++) {
            String position = players.get(i).getPosition();
            if (!SQUAD_COMPOSITION.containsKey(position)) {
                throw new FplImportException(Reason.INVALID_SQUAD, "Player " + picks.get(i).element()
                        + " has an unknown position. Refresh player data. Your saved team was not changed.");
            }
            squad.merge(position, 1, Integer::sum);
            if (picks.get(i).starter()) {
                xi.merge(position, 1, Integer::sum);
            }
        }
        for (Map.Entry<String, Integer> rule : SQUAD_COMPOSITION.entrySet()) {
            if (!rule.getValue().equals(squad.getOrDefault(rule.getKey(), 0))) {
                throw new FplImportException(Reason.INVALID_SQUAD, "Squad needs 2 GK, 5 DEF, 5 MID and 3 FWD. "
                        + "Refresh player data and try again. Your saved team was not changed.");
            }
        }
        for (Map.Entry<String, int[]> rule : XI_LIMITS.entrySet()) {
            int count = xi.getOrDefault(rule.getKey(), 0);
            if (count < rule.getValue()[0] || count > rule.getValue()[1]) {
                throw new FplImportException(Reason.INVALID_SQUAD,
                        "Starting XI has an invalid formation. Your saved team was not changed.");
            }
        }
    }

    private static ImportedLineupDTO lineup(FplSquadSnapshot snapshot, List<Player> players) {
        List<ImportedLineupDTO.Slot> xi = new ArrayList<>();
        List<ImportedLineupDTO.Slot> bench = new ArrayList<>();
        long captain = 0;
        long vice = 0;
        for (int i = 0; i < players.size(); i++) {
            FplSquadSnapshot.Pick pick = snapshot.picks().get(i);
            Player player = players.get(i);
            ImportedLineupDTO.Slot slot = new ImportedLineupDTO.Slot(player.getId(), pick.element(),
                    player.getPosition(), pick.position(), pick.multiplier());
            (pick.starter() ? xi : bench).add(slot);
            if (pick.captain()) {
                captain = player.getId();
            }
            if (pick.viceCaptain()) {
                vice = player.getId();
            }
        }
        return new ImportedLineupDTO(snapshot.gameweek(), snapshot.bankTenths(), snapshot.bankMillions(),
                snapshot.squadValueTenths(), snapshot.activeChip(), xi, bench, captain, vice);
    }
}
