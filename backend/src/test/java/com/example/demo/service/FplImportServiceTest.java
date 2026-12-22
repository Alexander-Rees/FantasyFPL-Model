package com.example.demo.service;

import com.example.demo.model.Player;
import com.example.demo.model.Team;
import com.example.demo.model.User;
import com.example.demo.repository.PlayerRepository;
import com.example.demo.repository.TeamRepository;
import com.example.demo.repository.UserRepository;
import com.example.demo.service.FplImportService.FplImportException;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.mockito.junit.jupiter.MockitoSettings;
import org.mockito.quality.Strictness;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.client.HttpServerErrorException;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestTemplate;

import java.util.*;
import java.util.stream.IntStream;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * Import validation against synthetic FPL responses. No network or database is used:
 * the FPL API and repositories are mocks, and every failure must leave the saved team untouched.
 */
@ExtendWith(MockitoExtension.class)
@MockitoSettings(strictness = Strictness.LENIENT)
class FplImportServiceTest {

    private static final long USER_ID = 1L;
    private static final long ENTRY_ID = 42L;
    private static final int GAMEWEEK = 7;
    private static final String SEASON = "2026-27";
    /** Synthetic FPL element IDs 101..115 map to internal player IDs 1..15. */
    private static final List<Integer> SQUAD = IntStream.rangeClosed(101, 115).boxed().toList();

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
        service = new FplImportService(restTemplate);
        ReflectionTestUtils.setField(service, "playerRepository", playerRepository);
        ReflectionTestUtils.setField(service, "teamRepository", teamRepository);
        ReflectionTestUtils.setField(service, "userRepository", userRepository);
        ReflectionTestUtils.setField(service, "currentSeason", SEASON);

        User user = new User();
        user.setId(USER_ID);
        when(userRepository.findById(USER_ID)).thenReturn(Optional.of(user));
        when(teamRepository.save(any(Team.class))).thenAnswer(invocation -> {
            Team team = invocation.getArgument(0);
            if (team.getId() == null) {
                team.setId(99L);
            }
            return team;
        });
        for (int fplId = 101; fplId <= 130; fplId++) {
            Player player = player(fplId - 100L, fplId, SEASON, 5.0);
            when(playerRepository.findByFplId((long) fplId)).thenReturn(Optional.of(player));
        }

        originalPlayers = List.of(player(500L, 900, SEASON, 4.0), player(501L, 901, SEASON, 4.5));
        existingTeam = new Team();
        existingTeam.setId(2L);
        existingTeam.setName("Saved team");
        existingTeam.setBudget(91.5);
        existingTeam.setPlayers(new ArrayList<>(originalPlayers));

        bootstrapReturns(bootstrap(GAMEWEEK));
        picksReturn(GAMEWEEK, picks(SQUAD));
    }

    // --- Happy paths ---

    @Test
    void importsAllFifteenPicksForNewTeamAndSetsBudget() {
        when(teamRepository.findByUserId(USER_ID)).thenReturn(null);

        Team result = service.importTeamFromFpl(USER_ID, ENTRY_ID);

        assertEquals(List.of(1L, 2L, 3L, 4L, 5L, 6L, 7L, 8L, 9L, 10L, 11L, 12L, 13L, 14L, 15L),
                result.getPlayers().stream().map(Player::getId).toList());
        assertEquals(100.0 - 15 * 5.0, result.getBudget(), 0.001);
        assertEquals("FPL Team 42 (GW7)", result.getName());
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

        verify(restTemplate).getForEntity(contains("/entry/42/event/7/picks/"), eq(Map.class));
        verify(restTemplate, never()).getForEntity(contains("/event/6/picks/"), eq(Map.class));
    }

    @Test
    void acceptsLongElementIds() {
        when(teamRepository.findByUserId(USER_ID)).thenReturn(existingTeam);
        List<Map<String, Object>> picks = picks(SQUAD);
        picks.set(0, new HashMap<>(Map.of("element", 101L, "position", 1)));
        picksReturn(GAMEWEEK, picks);

        assertEquals(15, service.importTeamFromFpl(USER_ID, ENTRY_ID).getPlayers().size());
    }

    // --- Duplicates ---

    @Test
    void rejectsDuplicateFplElement() {
        List<Integer> ids = new ArrayList<>(SQUAD);
        ids.set(14, 101);
        picksReturn(GAMEWEEK, picks(ids));

        assertRejectedUnchanged("more than once");
    }

    @Test
    void rejectsDistinctElementsResolvingToSamePlayer() {
        Player shared = player(1L, 101, SEASON, 5.0);
        when(playerRepository.findByFplId(115L)).thenReturn(Optional.of(shared));

        assertRejectedUnchanged("duplicate players");
    }

    // --- Missing or malformed IDs and incomplete squads ---

    @Test
    void rejectsUnknownFplIdAndNamesIt() {
        when(playerRepository.findByFplId(115L)).thenReturn(Optional.empty());

        FplImportException ex = assertRejectedUnchanged("not found");
        assertTrue(ex.getMessage().contains("115"));
    }

    @Test
    void rejectsPickWithoutElement() {
        List<Map<String, Object>> picks = picks(SQUAD);
        picks.get(3).remove("element");
        picksReturn(GAMEWEEK, picks);

        assertRejectedUnchanged("valid player ID");
    }

    @Test
    void rejectsNonNumericOrNonPositiveElement() {
        for (Object bad : List.of("101", 0, -5, 101.0)) {
            List<Map<String, Object>> picks = picks(SQUAD);
            picks.get(0).put("element", bad);
            picksReturn(GAMEWEEK, picks);

            assertRejectedUnchanged("valid player ID");
        }
    }

    @Test
    void rejectsPartialSquad() {
        picksReturn(GAMEWEEK, picks(SQUAD.subList(0, 14)));

        assertRejectedUnchanged("received 14");
    }

    @Test
    void rejectsOversizedSquad() {
        List<Integer> ids = new ArrayList<>(SQUAD);
        ids.add(116);
        picksReturn(GAMEWEEK, picks(ids));

        assertRejectedUnchanged("received 16");
    }

    @Test
    void rejectsEmptyOrMissingPicks() {
        picksReturn(GAMEWEEK, picks(List.of()));
        assertRejectedUnchanged("received 0");

        picksBody(GAMEWEEK, Map.of("entry_history", Map.of("event", GAMEWEEK)));
        assertRejectedUnchanged("no picks");
    }

    @Test
    void rejectsMalformedPickEntry() {
        Map<String, Object> body = new HashMap<>();
        List<Object> picks = new ArrayList<>(picks(SQUAD));
        picks.set(2, 103);
        body.put("picks", picks);
        picksBody(GAMEWEEK, body);

        assertRejectedUnchanged("malformed");
    }

    @Test
    void rejectsInvalidEntryIdWithoutCallingFpl() {
        assertThrows(FplImportException.class, () -> service.importTeamFromFpl(USER_ID, 0L));
        assertThrows(FplImportException.class, () -> service.importTeamFromFpl(USER_ID, null));
        verifyNoInteractions(restTemplate);
        verify(teamRepository, never()).save(any());
    }

    // --- Wrong season ---

    @Test
    void rejectsPlayersFromAnotherSeason() {
        when(playerRepository.findByFplId(110L)).thenReturn(Optional.of(player(10L, 110, "2025-26", 5.0)));
        when(playerRepository.findByFplId(111L)).thenReturn(Optional.of(player(11L, 111, null, 5.0)));

        FplImportException ex = assertRejectedUnchanged("2026-27 season");
        assertTrue(ex.getMessage().contains("110") && ex.getMessage().contains("111"));
    }

    @Test
    void honoursConfiguredSeason() {
        ReflectionTestUtils.setField(service, "currentSeason", "2027-28");

        assertRejectedUnchanged("2027-28 season");
    }

    // --- Failed or unusable upstream fetches ---

    @Test
    void failsWhenBootstrapUnreachableWithoutGuessingGameweek() {
        when(restTemplate.getForEntity(contains("/bootstrap-static/"), eq(Map.class)))
                .thenThrow(new ResourceAccessException("timeout"));

        assertRejectedUnchanged("not changed");
        verify(restTemplate, never()).getForEntity(contains("/picks/"), eq(Map.class));
    }

    @Test
    void failsWhenNoGameweekIsCurrent() {
        bootstrapReturns(Map.of("events", List.of(
                Map.of("id", 1, "is_current", false), Map.of("id", 2, "is_current", false))));

        assertRejectedUnchanged("no current gameweek");
    }

    @Test
    void ignoresLegacyCurrentEventField() {
        bootstrapReturns(Map.of("current-event", Map.of("id", GAMEWEEK)));

        assertRejectedUnchanged("no current gameweek");
    }

    @Test
    void failsOnPicksServerErrorWithoutFallingBackToOlderGameweek() {
        when(restTemplate.getForEntity(contains("/event/7/picks/"), eq(Map.class)))
                .thenThrow(new HttpServerErrorException(HttpStatus.SERVICE_UNAVAILABLE));
        picksReturn(6, picks(SQUAD));

        assertRejectedUnchanged("not changed");
        verify(restTemplate, never()).getForEntity(contains("/event/6/picks/"), eq(Map.class));
    }

    @Test
    void failsOnNon2xxOrEmptyBody() {
        when(restTemplate.getForEntity(contains("/event/7/picks/"), eq(Map.class)))
                .thenReturn(new ResponseEntity<>(HttpStatus.NO_CONTENT));
        assertRejectedUnchanged("not changed");

        when(restTemplate.getForEntity(contains("/bootstrap-static/"), eq(Map.class)))
                .thenReturn(new ResponseEntity<>(Map.of(), HttpStatus.FOUND));
        assertRejectedUnchanged("not changed");
    }

    @Test
    void failsWhenUserMissingBeforeCallingFpl() {
        when(userRepository.findById(99L)).thenReturn(Optional.empty());

        FplImportException ex = assertThrows(FplImportException.class,
                () -> service.importTeamFromFpl(99L, ENTRY_ID));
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

    /** Every failure must be a user-safe error that never saves or mutates the existing team. */
    private FplImportException assertRejectedUnchanged(String expectedMessage) {
        when(teamRepository.findByUserId(USER_ID)).thenReturn(existingTeam);
        clearInvocations(teamRepository);

        FplImportException ex = assertThrows(FplImportException.class,
                () -> service.importTeamFromFpl(USER_ID, ENTRY_ID));

        assertTrue(ex.getMessage().contains(expectedMessage),
                () -> "Expected '" + expectedMessage + "' in: " + ex.getMessage());
        verify(teamRepository, never()).save(any());
        assertEquals(originalPlayers, existingTeam.getPlayers());
        assertEquals(91.5, existingTeam.getBudget(), 0.0);
        return ex;
    }

    private void bootstrapReturns(Map<String, Object> body) {
        when(restTemplate.getForEntity(contains("/bootstrap-static/"), eq(Map.class)))
                .thenReturn(new ResponseEntity<>(body, HttpStatus.OK));
    }

    private void picksReturn(int gameweek, List<Map<String, Object>> picks) {
        Map<String, Object> body = new HashMap<>();
        body.put("picks", picks);
        body.put("entry_history", Map.of("event", gameweek));
        picksBody(gameweek, body);
    }

    private void picksBody(int gameweek, Map<String, Object> body) {
        when(restTemplate.getForEntity(contains("/entry/" + ENTRY_ID + "/event/" + gameweek + "/picks/"),
                eq(Map.class))).thenReturn(new ResponseEntity<>(body, HttpStatus.OK));
    }

    /** Synthetic bootstrap-static: gameweeks 1..current with only the current one flagged. */
    private static Map<String, Object> bootstrap(int current) {
        List<Map<String, Object>> events = new ArrayList<>();
        for (int gw = 1; gw <= current + 1; gw++) {
            events.add(Map.of("id", gw, "is_current", gw == current, "is_next", gw == current + 1));
        }
        return Map.of("events", events);
    }

    /** Synthetic picks in FPL's shape: element, squad position 1..n, captain on the first pick. */
    private static List<Map<String, Object>> picks(List<Integer> elements) {
        List<Map<String, Object>> picks = new ArrayList<>();
        for (int i = 0; i < elements.size(); i++) {
            Map<String, Object> pick = new HashMap<>();
            pick.put("element", elements.get(i));
            pick.put("position", i + 1);
            pick.put("multiplier", i == 0 ? 2 : (i < 11 ? 1 : 0));
            pick.put("is_captain", i == 0);
            picks.add(pick);
        }
        return picks;
    }

    private static Player player(Long id, long fplId, String season, double value) {
        Player player = new Player();
        player.setId(id);
        player.setFplId(fplId);
        player.setName("Player " + fplId);
        player.setSeason(season);
        player.setValue(value);
        player.setPosition("MID");
        player.setTeam("Club");
        return player;
    }
}
