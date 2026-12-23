package com.example.demo.service;

import com.example.demo.dto.ImportedLineupDTO;
import com.example.demo.model.Player;
import com.example.demo.model.Team;
import com.example.demo.model.User;
import com.example.demo.repository.PlayerRepository;
import com.example.demo.repository.TeamRepository;
import com.example.demo.repository.UserRepository;
import com.example.demo.service.fpl.FplApiClient;
import com.example.demo.service.fpl.FplImportException;
import com.example.demo.service.fpl.FplImportException.Reason;
import com.example.demo.service.fpl.FplSquadWriter;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.mockito.junit.jupiter.MockitoSettings;
import org.mockito.quality.Strictness;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.HttpServerErrorException;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestTemplate;

import java.net.ConnectException;
import java.net.SocketTimeoutException;
import java.util.*;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * Import validation against synthetic FPL JSON. No network or database: the RestTemplate and
 * repositories are mocks, while the real client, parser and writer run. Every failure must
 * leave the saved team neither saved nor mutated.
 */
@ExtendWith(MockitoExtension.class)
@MockitoSettings(strictness = Strictness.LENIENT)
class FplImportServiceTest {

    private static final long USER_ID = 1L;
    private static final long ENTRY_ID = 42L;
    private static final int GAMEWEEK = 7;
    private static final String SEASON = "2026-27";
    private static final String BASE = "https://fpl.test/api";
    private static final ObjectMapper JSON = new ObjectMapper();

    /**
     * Synthetic squad in squad-position order. FPL IDs 101-102 GK, 103-107 DEF, 108-112 MID,
     * 113-115 FWD; internal ID = FPL ID - 100. XI is 4-4-2, bench is GK, DEF, MID, FWD.
     */
    private static final List<Integer> SQUAD =
            List.of(101, 103, 104, 105, 106, 108, 109, 110, 111, 113, 114, 102, 107, 112, 115);
    private static final int CAPTAIN = 108;
    private static final int VICE = 113;

    @Mock
    private PlayerRepository playerRepository;
    @Mock
    private TeamRepository teamRepository;
    @Mock
    private UserRepository userRepository;
    @Mock
    private RestTemplate restTemplate;

    private FplImportService service;
    private Team existingTeam;
    private List<Player> originalPlayers;

    @BeforeEach
    void setUp() {
        useSeason(SEASON);

        User user = new User();
        user.setId(USER_ID);
        when(userRepository.existsById(USER_ID)).thenReturn(true);
        when(userRepository.findById(USER_ID)).thenReturn(Optional.of(user));
        when(teamRepository.save(any(Team.class))).thenAnswer(invocation -> {
            Team team = invocation.getArgument(0);
            if (team.getId() == null) {
                team.setId(99L);
            }
            return team;
        });
        for (int fplId = 101; fplId <= 130; fplId++) {
            when(playerRepository.findByFplId((long) fplId))
                    .thenReturn(Optional.of(player(fplId - 100L, fplId, SEASON, positionOf(fplId), 5.0)));
        }

        originalPlayers = List.of(player(500L, 900, SEASON, "MID", 4.0), player(501L, 901, SEASON, "DEF", 4.5));
        existingTeam = new Team();
        existingTeam.setId(2L);
        existingTeam.setName("Saved team");
        existingTeam.setBudget(91.5);
        existingTeam.setPlayers(new ArrayList<>(originalPlayers));

        bootstrapReturns(bootstrap(GAMEWEEK));
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks(SQUAD)));
    }

    // --- Happy paths ---

    @Test
    void importsAllFifteenPicksForNewTeamAndSetsBudget() {
        when(teamRepository.findByUserId(USER_ID)).thenReturn(null);

        Team result = service.importTeamFromFpl(USER_ID, ENTRY_ID);

        assertEquals(SQUAD.stream().map(id -> id - 100L).toList(),
                result.getPlayers().stream().map(Player::getId).toList());
        assertEquals(1.5, result.getBudget(), 0.0);
        assertEquals("FPL Team 42 (GW7)", result.getName());
        assertNotNull(result.getCreatedAt());
        verify(teamRepository).save(result);
    }

    @Test
    void replacesExistingLineupInOneSave() {
        when(teamRepository.findByUserId(USER_ID)).thenReturn(existingTeam);

        Team result = service.importTeamFromFpl(USER_ID, ENTRY_ID);

        assertSame(existingTeam, result);
        assertEquals("Saved team", result.getName());
        assertEquals(15, result.getPlayers().size());
        assertTrue(result.getPlayers().stream().noneMatch(originalPlayers::contains));
        verify(teamRepository, times(1)).save(any());
    }

    @Test
    void usesCurrentGameweekFromBootstrapEvents() {
        when(teamRepository.findByUserId(USER_ID)).thenReturn(existingTeam);

        service.importTeamFromFpl(USER_ID, ENTRY_ID);

        verify(restTemplate).getForEntity(eq(BASE + "/entry/42/event/7/picks/"), eq(String.class));
        verify(restTemplate, never()).getForEntity(contains("/event/6/picks/"), eq(String.class));
    }

    @Test
    void acceptsIntegralElementIdsAndUnorderedPicks() {
        when(teamRepository.findByUserId(USER_ID)).thenReturn(existingTeam);
        List<Map<String, Object>> shuffled = picks(SQUAD);
        Collections.reverse(shuffled);
        shuffled.get(0).put("element", 115L);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, shuffled));

        Team team = service.importTeamFromFpl(USER_ID, ENTRY_ID);

        assertEquals(SQUAD.stream().map(id -> id - 100L).toList(),
                team.getPlayers().stream().map(Player::getId).toList());
    }

    // --- Lineup metadata ---

    @Test
    void returnsStartingXiBenchCaptaincyBankAndChip() {
        when(teamRepository.findByUserId(USER_ID)).thenReturn(existingTeam);
        Map<String, Object> body = picksBody(GAMEWEEK, picks(SQUAD));
        body.put("active_chip", "bboost");
        ((Map<String, Object>) body.get("entry_history")).put("value", 1012);
        picksReturn(GAMEWEEK, body);

        ImportedLineupDTO lineup = service.importSquad(USER_ID, ENTRY_ID).lineup();

        assertEquals(GAMEWEEK, lineup.gameweek());
        assertEquals(15, lineup.bankTenths());
        assertEquals(1.5, lineup.bank(), 0.0);
        assertEquals(1012, lineup.squadValueTenths());
        assertEquals("bboost", lineup.activeChip());
        assertEquals(List.of(1L, 3L, 4L, 5L, 6L, 8L, 9L, 10L, 11L, 13L, 14L),
                lineup.startingXi().stream().map(ImportedLineupDTO.Slot::playerId).toList());
        assertEquals(List.of(2L, 7L, 12L, 15L),
                lineup.bench().stream().map(ImportedLineupDTO.Slot::playerId).toList());
        assertEquals(List.of(12, 13, 14, 15),
                lineup.bench().stream().map(ImportedLineupDTO.Slot::squadPosition).toList());
        assertEquals(8L, lineup.captainPlayerId());
        assertEquals(13L, lineup.viceCaptainPlayerId());
        assertEquals(2, lineup.startingXi().get(5).multiplier());
        assertEquals("GK", lineup.bench().get(0).position());
        assertEquals(101L, lineup.startingXi().get(0).fplId());
    }

    @Test
    void lineupHasNullValueAndChipWhenAbsent() {
        when(teamRepository.findByUserId(USER_ID)).thenReturn(existingTeam);

        ImportedLineupDTO lineup = service.importSquad(USER_ID, ENTRY_ID).lineup();

        assertNull(lineup.squadValueTenths());
        assertNull(lineup.activeChip());
    }

    @Test
    void rejectsDuplicateSquadPosition() {
        List<Map<String, Object>> picks = picks(SQUAD);
        picks.get(14).put("position", 14);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks));

        assertRejectedUnchanged(Reason.INVALID_SQUAD, "position 14 more than once");
    }

    @Test
    void rejectsMissingOrOutOfRangeSquadPosition() {
        for (Object bad : Arrays.asList(null, 0, 16, "3", 2.5)) {
            List<Map<String, Object>> picks = picks(SQUAD);
            picks.get(2).put("position", bad);
            picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks));

            assertRejectedUnchanged(Reason.INVALID_SQUAD, "valid squad position");
        }
    }

    @Test
    void rejectsMissingOrDuplicateCaptain() {
        List<Map<String, Object>> none = picks(SQUAD);
        none.get(5).put("is_captain", false);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, none));
        assertRejectedUnchanged(Reason.INVALID_SQUAD, "exactly one captain");

        List<Map<String, Object>> two = picks(SQUAD);
        two.get(1).put("is_captain", true);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, two));
        assertRejectedUnchanged(Reason.INVALID_SQUAD, "exactly one captain");
    }

    @Test
    void rejectsMissingOrDuplicateViceCaptain() {
        List<Map<String, Object>> none = picks(SQUAD);
        none.get(9).put("is_vice_captain", false);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, none));
        assertRejectedUnchanged(Reason.INVALID_SQUAD, "one vice-captain");

        List<Map<String, Object>> two = picks(SQUAD);
        two.get(2).put("is_vice_captain", true);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, two));
        assertRejectedUnchanged(Reason.INVALID_SQUAD, "one vice-captain");
    }

    @Test
    void rejectsCaptainOrViceOnBench() {
        List<Map<String, Object>> captain = picks(SQUAD);
        captain.get(5).put("is_captain", false);
        captain.get(13).put("is_captain", true);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, captain));
        assertRejectedUnchanged(Reason.INVALID_SQUAD, "captain is on the bench");

        List<Map<String, Object>> vice = picks(SQUAD);
        vice.get(9).put("is_vice_captain", false);
        vice.get(14).put("is_vice_captain", true);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, vice));
        assertRejectedUnchanged(Reason.INVALID_SQUAD, "vice-captain is on the bench");
    }

    @Test
    void rejectsSamePlayerAsCaptainAndVice() {
        List<Map<String, Object>> picks = picks(SQUAD);
        picks.get(9).put("is_vice_captain", false);
        picks.get(5).put("is_vice_captain", true);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks));

        assertRejectedUnchanged(Reason.INVALID_SQUAD, "same player");
    }

    @Test
    void rejectsMissingOrNonBooleanCaptaincyFlags() {
        for (String flag : List.of("is_captain", "is_vice_captain")) {
            for (Object bad : Arrays.asList(null, "true", 1)) {
                List<Map<String, Object>> picks = picks(SQUAD);
                picks.get(0).put(flag, bad);
                picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks));

                assertRejectedUnchanged(Reason.INVALID_SQUAD, "captaincy flags");
            }
        }
    }

    @Test
    void rejectsInvalidMultiplier() {
        for (Object bad : Arrays.asList(null, -1, 4, "2", 1.5)) {
            List<Map<String, Object>> picks = picks(SQUAD);
            picks.get(3).put("multiplier", bad);
            picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks));

            assertRejectedUnchanged(Reason.INVALID_SQUAD, "multiplier");
        }
    }

    @Test
    void rejectsInvalidActiveChip() {
        for (Object bad : List.of(3, "", "x".repeat(33), List.of("wildcard"))) {
            Map<String, Object> body = picksBody(GAMEWEEK, picks(SQUAD));
            body.put("active_chip", bad);
            picksReturn(GAMEWEEK, body);

            assertRejectedUnchanged(Reason.MALFORMED_RESPONSE, "active chip");
        }
    }

    @Test
    void rejectsInvalidStartingFormation() {
        // Swap bench GK 102 into the XI for DEF 103: two goalkeepers start.
        List<Integer> ids = new ArrayList<>(SQUAD);
        Collections.swap(ids, 1, 11);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks(ids)));

        assertRejectedUnchanged(Reason.INVALID_SQUAD, "invalid formation");
    }

    @Test
    void rejectsTooFewDefendersInXi() {
        // XI 1-2-5-3: swap DEF 103 and DEF 104 with bench MID 112 and FWD 115.
        List<Integer> ids = new ArrayList<>(SQUAD);
        Collections.swap(ids, 1, 13);
        Collections.swap(ids, 2, 14);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks(ids)));

        assertRejectedUnchanged(Reason.INVALID_SQUAD, "invalid formation");
    }

    @Test
    void rejectsWrongSquadComposition() {
        when(playerRepository.findByFplId(107L)).thenReturn(Optional.of(player(7L, 107, SEASON, "FWD", 5.0)));

        assertRejectedUnchanged(Reason.INVALID_SQUAD, "2 GK, 5 DEF, 5 MID and 3 FWD");
    }

    @Test
    void rejectsUnknownPlayerPosition() {
        when(playerRepository.findByFplId(101L)).thenReturn(Optional.of(player(1L, 101, SEASON, "GKP", 5.0)));

        assertRejectedUnchanged(Reason.INVALID_SQUAD, "unknown position");
    }

    // --- Gameweek validation ---

    @Test
    void rejectsMismatchedEntryHistoryGameweekWithoutFallback() {
        picksReturn(GAMEWEEK, picksBody(6, picks(SQUAD)));

        FplImportException ex = assertRejectedUnchanged(Reason.GAMEWEEK_MISMATCH, "gameweek 6 instead of gameweek 7");
        assertNotNull(ex);
        verify(restTemplate, times(1)).getForEntity(contains("/picks/"), eq(String.class));
    }

    @Test
    void rejectsMissingEntryHistory() {
        Map<String, Object> body = picksBody(GAMEWEEK, picks(SQUAD));
        body.remove("entry_history");
        picksReturn(GAMEWEEK, body);
        assertRejectedUnchanged(Reason.GAMEWEEK_MISMATCH, "no gameweek information");

        body.put("entry_history", "7");
        picksReturn(GAMEWEEK, body);
        assertRejectedUnchanged(Reason.GAMEWEEK_MISMATCH, "no gameweek information");
    }

    @Test
    void rejectsMissingOrInvalidEntryHistoryEvent() {
        for (Object bad : Arrays.asList(null, "7", 7.5, 0, -7)) {
            Map<String, Object> body = picksBody(GAMEWEEK, picks(SQUAD));
            history(body).put("event", bad);
            picksReturn(GAMEWEEK, body);

            assertRejectedUnchanged(Reason.GAMEWEEK_MISMATCH, "invalid gameweek");
        }
    }

    @Test
    void rejectsMultipleCurrentGameweeks() {
        bootstrapReturns(Map.of("events", List.of(
                Map.of("id", 6, "is_current", true), Map.of("id", 7, "is_current", true))));

        assertRejectedUnchanged(Reason.MALFORMED_RESPONSE, "more than one current gameweek");
    }

    @Test
    void rejectsCurrentGameweekWithInvalidId() {
        bootstrapReturns(Map.of("events", List.of(Map.of("id", "7", "is_current", true))));

        assertRejectedUnchanged(Reason.MALFORMED_RESPONSE, "without a valid ID");
    }

    @Test
    void rejectsBootstrapWithoutEventList() {
        bootstrapReturns(Map.of("events", "none"));

        assertRejectedUnchanged(Reason.MALFORMED_RESPONSE, "no gameweek list");
    }

    // --- Bank ---

    @Test
    void budgetIsBankInMillionsNotSquadPrices() {
        when(teamRepository.findByUserId(USER_ID)).thenReturn(existingTeam);
        for (int[] bankAndMillions : new int[][] {{0, 0}, {1, 1}, {123, 123}, {1000, 1000}}) {
            Map<String, Object> body = picksBody(GAMEWEEK, picks(SQUAD));
            history(body).put("bank", bankAndMillions[0]);
            picksReturn(GAMEWEEK, body);

            Team team = service.importTeamFromFpl(USER_ID, ENTRY_ID);

            assertEquals(bankAndMillions[1] / 10.0, team.getBudget(), 0.0);
        }
    }

    @Test
    void rejectsMissingOrInvalidBank() {
        for (Object bad : Arrays.asList(null, -1, "15", 1.5, 2001, 10_000_000_000L)) {
            Map<String, Object> body = picksBody(GAMEWEEK, picks(SQUAD));
            history(body).put("bank", bad);
            picksReturn(GAMEWEEK, body);

            assertRejectedUnchanged(Reason.INVALID_BANK, "bank information");
        }
        Map<String, Object> body = picksBody(GAMEWEEK, picks(SQUAD));
        history(body).remove("bank");
        picksReturn(GAMEWEEK, body);
        assertRejectedUnchanged(Reason.INVALID_BANK, "bank information");
    }

    @Test
    void rejectsInvalidSquadValue() {
        for (Object bad : Arrays.asList(0, -5, "1000", 99.5, 2001)) {
            Map<String, Object> body = picksBody(GAMEWEEK, picks(SQUAD));
            history(body).put("value", bad);
            picksReturn(GAMEWEEK, body);

            assertRejectedUnchanged(Reason.INVALID_BANK, "squad value");
        }
    }

    // --- Duplicates ---

    @Test
    void rejectsDuplicateFplElement() {
        List<Integer> ids = new ArrayList<>(SQUAD);
        ids.set(14, 101);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks(ids)));

        assertRejectedUnchanged(Reason.INVALID_SQUAD, "more than once");
    }

    @Test
    void rejectsDistinctElementsResolvingToSamePlayer() {
        when(playerRepository.findByFplId(115L)).thenReturn(Optional.of(player(1L, 101, SEASON, "FWD", 5.0)));

        assertRejectedUnchanged(Reason.INVALID_SQUAD, "duplicate players");
    }

    // --- Missing or malformed IDs and incomplete squads ---

    @Test
    void rejectsUnknownFplIdAndNamesIt() {
        when(playerRepository.findByFplId(115L)).thenReturn(Optional.empty());

        FplImportException ex = assertRejectedUnchanged(Reason.UNKNOWN_PLAYER, "not found");
        assertTrue(ex.getMessage().contains("115"));
    }

    @Test
    void rejectsPickWithoutElement() {
        List<Map<String, Object>> picks = picks(SQUAD);
        picks.get(3).remove("element");
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks));

        assertRejectedUnchanged(Reason.INVALID_SQUAD, "valid player ID");
    }

    @Test
    void rejectsNonNumericOrNonPositiveElement() {
        for (Object bad : List.of("101", 0, -5, 101.0, 10_000_000_000L)) {
            List<Map<String, Object>> picks = picks(SQUAD);
            picks.get(0).put("element", bad);
            picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks));

            assertRejectedUnchanged(Reason.INVALID_SQUAD, "valid player ID");
        }
    }

    @Test
    void rejectsPartialSquad() {
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks(SQUAD.subList(0, 14))));

        assertRejectedUnchanged(Reason.INVALID_SQUAD, "received 14");
    }

    @Test
    void rejectsOversizedSquad() {
        List<Map<String, Object>> picks = picks(SQUAD);
        Map<String, Object> extra = new HashMap<>(picks.get(14));
        extra.put("element", 116);
        picks.add(extra);
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, picks));

        assertRejectedUnchanged(Reason.INVALID_SQUAD, "received 16");
    }

    @Test
    void rejectsEmptyOrMissingPicks() {
        picksReturn(GAMEWEEK, picksBody(GAMEWEEK, List.of()));
        assertRejectedUnchanged(Reason.INVALID_SQUAD, "received 0");

        Map<String, Object> body = picksBody(GAMEWEEK, List.of());
        body.remove("picks");
        picksReturn(GAMEWEEK, body);
        assertRejectedUnchanged(Reason.MALFORMED_RESPONSE, "no picks");
    }

    @Test
    void rejectsMalformedPickEntry() {
        List<Object> picks = new ArrayList<>(picks(SQUAD));
        picks.set(2, 103);
        Map<String, Object> body = picksBody(GAMEWEEK, List.of());
        body.put("picks", picks);
        picksReturn(GAMEWEEK, body);

        assertRejectedUnchanged(Reason.MALFORMED_RESPONSE, "malformed");
    }

    @Test
    void rejectsInvalidEntryIdWithoutCallingFpl() {
        for (Long bad : Arrays.asList(0L, -1L, null)) {
            FplImportException ex = assertThrows(FplImportException.class,
                    () -> service.importTeamFromFpl(USER_ID, bad));
            assertEquals(Reason.INVALID_REQUEST, ex.getReason());
        }
        verifyNoInteractions(restTemplate);
        verify(teamRepository, never()).save(any());
    }

    // --- Wrong season ---

    @Test
    void rejectsPlayersFromAnotherSeason() {
        when(playerRepository.findByFplId(110L)).thenReturn(Optional.of(player(10L, 110, "2025-26", "MID", 5.0)));
        when(playerRepository.findByFplId(111L)).thenReturn(Optional.of(player(11L, 111, null, "MID", 5.0)));

        FplImportException ex = assertRejectedUnchanged(Reason.WRONG_SEASON, "2026-27 season");
        assertTrue(ex.getMessage().contains("110") && ex.getMessage().contains("111"));
    }

    @Test
    void honoursConfiguredSeason() {
        useSeason("2027-28");

        assertRejectedUnchanged(Reason.WRONG_SEASON, "2027-28 season");
    }

    // --- Failed or unusable upstream fetches ---

    @Test
    void failsWhenBootstrapUnreachableWithoutGuessingGameweek() {
        when(restTemplate.getForEntity(contains("/bootstrap-static/"), eq(String.class)))
                .thenThrow(new ResourceAccessException("I/O error", new ConnectException("refused")));

        assertRejectedUnchanged(Reason.UPSTREAM_ERROR, "not changed");
        verify(restTemplate, never()).getForEntity(contains("/picks/"), eq(String.class));
    }

    @Test
    void failsWhenNoGameweekIsCurrent() {
        bootstrapReturns(Map.of("events", List.of(
                Map.of("id", 1, "is_current", false), Map.of("id", 2, "is_current", false))));

        assertRejectedUnchanged(Reason.NO_CURRENT_GAMEWEEK, "no current gameweek");
    }

    @Test
    void ignoresLegacyCurrentEventField() {
        bootstrapReturns(Map.of("current-event", Map.of("id", GAMEWEEK), "events", List.of()));

        assertRejectedUnchanged(Reason.NO_CURRENT_GAMEWEEK, "no current gameweek");
    }

    @Test
    void failsOnPicksServerErrorWithoutFallingBackToOlderGameweek() {
        when(restTemplate.getForEntity(contains("/event/7/picks/"), eq(String.class)))
                .thenThrow(new HttpServerErrorException(HttpStatus.SERVICE_UNAVAILABLE));
        picksReturn(6, picksBody(6, picks(SQUAD)));

        assertRejectedUnchanged(Reason.UPSTREAM_ERROR, "not changed");
        verify(restTemplate, never()).getForEntity(contains("/event/6/picks/"), eq(String.class));
    }

    @Test
    void failsOnNon2xxOrEmptyBody() {
        when(restTemplate.getForEntity(contains("/event/7/picks/"), eq(String.class)))
                .thenReturn(new ResponseEntity<>(HttpStatus.NO_CONTENT));
        assertRejectedUnchanged(Reason.MALFORMED_RESPONSE, "not changed");

        when(restTemplate.getForEntity(contains("/bootstrap-static/"), eq(String.class)))
                .thenReturn(new ResponseEntity<>("{}", HttpStatus.FOUND));
        assertRejectedUnchanged(Reason.UPSTREAM_ERROR, "not changed");
    }

    @Test
    void failsOnTimeout() {
        when(restTemplate.getForEntity(contains("/event/7/picks/"), eq(String.class)))
                .thenThrow(new ResourceAccessException("Read timed out", new SocketTimeoutException("Read timed out")));

        assertRejectedUnchanged(Reason.UPSTREAM_TIMEOUT, "too long");
    }

    @Test
    void failsOnRateLimitWithRetryAfter() {
        HttpHeaders headers = new HttpHeaders();
        headers.set("Retry-After", "30");
        when(restTemplate.getForEntity(contains("/bootstrap-static/"), eq(String.class)))
                .thenThrow(HttpClientErrorException.create(HttpStatus.TOO_MANY_REQUESTS, "Too Many Requests",
                        headers, new byte[0], null));

        FplImportException ex = assertRejectedUnchanged(Reason.RATE_LIMITED, "limiting requests");
        assertEquals(30, ex.getRetryAfterSeconds());
    }

    @Test
    void failsOnUnknownEntry() {
        when(restTemplate.getForEntity(contains("/event/7/picks/"), eq(String.class)))
                .thenThrow(HttpClientErrorException.create(HttpStatus.NOT_FOUND, "Not Found",
                        new HttpHeaders(), new byte[0], null));

        assertRejectedUnchanged(Reason.ENTRY_NOT_FOUND, "Check the entry ID");
    }

    @Test
    void failsOnNonJsonOrWrongShapeBody() {
        when(restTemplate.getForEntity(contains("/event/7/picks/"), eq(String.class)))
                .thenReturn(new ResponseEntity<>("<html>The game is being updated</html>", HttpStatus.OK));
        assertRejectedUnchanged(Reason.MALFORMED_RESPONSE, "unreadable data");

        when(restTemplate.getForEntity(contains("/event/7/picks/"), eq(String.class)))
                .thenReturn(new ResponseEntity<>("[]", HttpStatus.OK));
        assertRejectedUnchanged(Reason.MALFORMED_RESPONSE, "not an object");

        when(restTemplate.getForEntity(contains("/event/7/picks/"), eq(String.class)))
                .thenReturn(new ResponseEntity<>("{\"picks\": [", HttpStatus.OK));
        assertRejectedUnchanged(Reason.MALFORMED_RESPONSE, "unreadable data");
    }

    @Test
    void failsWhenUserMissingBeforeCallingFpl() {
        when(userRepository.existsById(99L)).thenReturn(false);

        FplImportException ex = assertThrows(FplImportException.class,
                () -> service.importTeamFromFpl(99L, ENTRY_ID));
        assertEquals(Reason.USER_NOT_FOUND, ex.getReason());
        assertTrue(ex.getMessage().contains("User not found"));
        verifyNoInteractions(restTemplate);
        verify(teamRepository, never()).save(any());
    }

    @Test
    void getTeamPlayersReturnsEmptyWhenNoTeam() {
        when(teamRepository.findByUserId(5L)).thenReturn(null);
        assertTrue(service.getTeamPlayers(5L).isEmpty());
    }

    // --- Helpers ---

    private void useSeason(String season) {
        FplApiClient client = new FplApiClient(restTemplate, JSON, BASE);
        FplSquadWriter writer = new FplSquadWriter(playerRepository, teamRepository, userRepository, season);
        service = new FplImportService(client, writer, teamRepository, userRepository);
    }

    /** Every failure must be a user-safe error that never saves or mutates the existing team. */
    private FplImportException assertRejectedUnchanged(Reason reason, String expectedMessage) {
        when(teamRepository.findByUserId(USER_ID)).thenReturn(existingTeam);
        clearInvocations(teamRepository);

        FplImportException ex = assertThrows(FplImportException.class,
                () -> service.importTeamFromFpl(USER_ID, ENTRY_ID));

        assertEquals(reason, ex.getReason(), ex::getMessage);
        assertTrue(ex.getMessage().contains(expectedMessage),
                () -> "Expected '" + expectedMessage + "' in: " + ex.getMessage());
        verify(teamRepository, never()).save(any());
        assertEquals(originalPlayers, existingTeam.getPlayers());
        assertEquals(91.5, existingTeam.getBudget(), 0.0);
        return ex;
    }

    private void bootstrapReturns(Map<String, Object> body) {
        when(restTemplate.getForEntity(eq(BASE + "/bootstrap-static/"), eq(String.class)))
                .thenReturn(new ResponseEntity<>(json(body), HttpStatus.OK));
    }

    private void picksReturn(int gameweek, Map<String, Object> body) {
        when(restTemplate.getForEntity(eq(BASE + "/entry/" + ENTRY_ID + "/event/" + gameweek + "/picks/"),
                eq(String.class))).thenReturn(new ResponseEntity<>(json(body), HttpStatus.OK));
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> history(Map<String, Object> body) {
        return (Map<String, Object>) body.get("entry_history");
    }

    /** Synthetic picks response in FPL's shape with £1.5m in the bank. */
    private static Map<String, Object> picksBody(int event, List<? extends Object> picks) {
        Map<String, Object> history = new HashMap<>();
        history.put("event", event);
        history.put("bank", 15);
        Map<String, Object> body = new HashMap<>();
        body.put("active_chip", null);
        body.put("entry_history", history);
        body.put("picks", picks);
        return body;
    }

    /** Synthetic bootstrap-static: gameweeks 1..current+1 with only the current one flagged. */
    private static Map<String, Object> bootstrap(int current) {
        List<Map<String, Object>> events = new ArrayList<>();
        for (int gw = 1; gw <= current + 1; gw++) {
            events.add(Map.of("id", gw, "is_current", gw == current, "is_next", gw == current + 1));
        }
        return Map.of("events", events);
    }

    /** Picks in squad-position order 1..n; CAPTAIN doubled, VICE flagged, bench multiplier 0. */
    private static List<Map<String, Object>> picks(List<Integer> elements) {
        List<Map<String, Object>> picks = new ArrayList<>();
        for (int i = 0; i < elements.size(); i++) {
            int element = elements.get(i);
            Map<String, Object> pick = new HashMap<>();
            pick.put("element", element);
            pick.put("position", i + 1);
            pick.put("multiplier", element == CAPTAIN ? 2 : (i < 11 ? 1 : 0));
            pick.put("is_captain", element == CAPTAIN);
            pick.put("is_vice_captain", element == VICE);
            picks.add(pick);
        }
        return picks;
    }

    private static String json(Object value) {
        try {
            return JSON.writeValueAsString(value);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static String positionOf(int fplId) {
        if (fplId <= 102) {
            return "GK";
        }
        if (fplId <= 107) {
            return "DEF";
        }
        if (fplId <= 112 || fplId > 115) {
            return "MID";
        }
        return "FWD";
    }

    private static Player player(Long id, long fplId, String season, String position, double value) {
        Player player = new Player();
        player.setId(id);
        player.setFplId(fplId);
        player.setName("Player " + fplId);
        player.setSeason(season);
        player.setValue(value);
        player.setPosition(position);
        player.setTeam("Club");
        return player;
    }
}
