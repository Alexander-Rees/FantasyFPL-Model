package com.example.demo.service.fpl;

import com.example.demo.dto.FplSquadSnapshot;
import com.example.demo.model.Player;
import com.example.demo.model.Team;
import com.example.demo.model.User;
import com.example.demo.repository.PlayerRepository;
import com.example.demo.repository.TeamRepository;
import com.example.demo.repository.UserRepository;
import com.example.demo.service.FplImportService;
import com.example.demo.service.fpl.FplImportException.Reason;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.aop.support.AopUtils;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.jdbc.AutoConfigureTestDatabase;
import org.springframework.boot.test.autoconfigure.orm.jpa.DataJpaTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.boot.test.mock.mockito.SpyBean;
import org.springframework.context.annotation.Import;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

/**
 * Transaction behaviour against a disposable in-memory H2 database (test profile).
 * Test methods run without a surrounding transaction so the writer's own transaction
 * commits or rolls back for real.
 */
@DataJpaTest
@ActiveProfiles("test")
@AutoConfigureTestDatabase(replace = AutoConfigureTestDatabase.Replace.NONE)
@Import({FplSquadWriter.class, FplImportService.class})
@Transactional(propagation = Propagation.NOT_SUPPORTED)
class FplSquadWriterTransactionTest {

    private static final long ENTRY_ID = 42L;
    /** FPL IDs in squad-position order: 4-4-2 XI then bench GK, DEF, MID, FWD. */
    private static final List<Integer> SQUAD =
            List.of(101, 103, 104, 105, 106, 108, 109, 110, 111, 113, 114, 102, 107, 112, 115);

    @Autowired
    private FplSquadWriter writer;
    @Autowired
    private FplImportService importService;
    @Autowired
    private UserRepository users;
    @Autowired
    private PlayerRepository players;
    @SpyBean
    private TeamRepository teams;
    @MockBean
    private FplApiClient fplApi;
    /** DemoApplication declares a RestTemplate bean; the JPA slice has no RestTemplateBuilder. */
    @MockBean
    private org.springframework.web.client.RestTemplate restTemplate;
    @Autowired
    private PlatformTransactionManager transactionManager;

    private Long userId;
    private Long teamId;
    private List<Long> originalPlayerIds;

    @BeforeEach
    void seed() {
        for (int fplId = 101; fplId <= 115; fplId++) {
            players.save(player(fplId, position(fplId), "2026-27"));
        }
        Player old1 = players.save(player(201, "MID", "2026-27"));
        Player old2 = players.save(player(202, "DEF", "2026-27"));
        originalPlayerIds = List.of(old1.getId(), old2.getId());

        User user = new User();
        user.setName("Owner");
        user.setEmail("owner@example.test");
        user.setPassword("Password1");
        userId = users.save(user).getId();

        // Persist with managed players: Team cascades PERSIST to its players.
        teamId = new TransactionTemplate(transactionManager).execute(status -> {
            Team team = new Team();
            team.setUser(users.findById(userId).orElseThrow());
            team.setName("Saved team");
            team.setBudget(2.5);
            team.setPlayers(new ArrayList<>(players.findAllById(originalPlayerIds)));
            return teams.save(team).getId();
        });
        clearInvocations(teams);
    }

    @AfterEach
    void clean() {
        reset(teams);
        teams.deleteAll();
        players.deleteAll();
        users.deleteAll();
    }

    @Test
    void writerIsTransactionalProxyAndServiceIsNot() {
        assertTrue(AopUtils.isAopProxy(writer), "replaceSquad would run without a transaction");
        assertFalse(AopUtils.isAopProxy(importService), "import service must not open a transaction");
    }

    @Test
    void fplRequestsRunOutsideTransactionAndWriteRunsInside() {
        AtomicBoolean txDuringFetch = new AtomicBoolean(true);
        AtomicBoolean txDuringSave = new AtomicBoolean(false);
        when(fplApi.currentGameweek()).thenAnswer(inv -> {
            txDuringFetch.set(TransactionSynchronizationManager.isActualTransactionActive());
            return 7;
        });
        when(fplApi.fetchPicks(ENTRY_ID, 7)).thenAnswer(inv -> {
            txDuringFetch.compareAndSet(false, TransactionSynchronizationManager.isActualTransactionActive());
            return snapshot();
        });
        doAnswer(inv -> {
            txDuringSave.set(TransactionSynchronizationManager.isActualTransactionActive());
            return delegate(inv);
        }).when(teams).save(any(Team.class));

        importService.importTeamFromFpl(userId, ENTRY_ID);

        assertFalse(txDuringFetch.get(), "FPL request ran inside a database transaction");
        assertTrue(txDuringSave.get(), "squad save ran outside a transaction");
    }

    @Test
    void successfulImportCommitsAllFifteenPlayersAndBank() {
        when(fplApi.currentGameweek()).thenReturn(7);
        when(fplApi.fetchPicks(ENTRY_ID, 7)).thenReturn(snapshot());

        importService.importTeamFromFpl(userId, ENTRY_ID);

        Team saved = reload();
        assertEquals(15, saved.getPlayers().size());
        assertEquals(SQUAD.stream().map(Long::valueOf).sorted().toList(),
                saved.getPlayers().stream().map(Player::getFplId).sorted().toList());
        assertEquals(1.5, saved.getBudget(), 0.0);
        assertEquals("Saved team", saved.getName());
    }

    @Test
    void failureAfterLineupFlushRollsBackToOriginalSquad() {
        // Save and flush the new lineup to the database, then fail. Without the writer's
        // transaction the flushed rows would already be committed.
        doAnswer(inv -> {
            Team saved = (Team) delegate(inv);
            teams.flush();
            throw new DataIntegrityViolationException("simulated failure after flush");
        }).when(teams).save(any(Team.class));

        assertThrows(DataIntegrityViolationException.class,
                () -> writer.replaceSquad(userId, ENTRY_ID, snapshot()));

        assertOriginalSquad();
    }

    @Test
    void validationFailureLeavesSquadUnchanged() {
        players.findByFplId(115L).ifPresent(players::delete);
        when(fplApi.currentGameweek()).thenReturn(7);
        when(fplApi.fetchPicks(ENTRY_ID, 7)).thenReturn(snapshot());

        FplImportException ex = assertThrows(FplImportException.class,
                () -> importService.importTeamFromFpl(userId, ENTRY_ID));

        assertEquals(Reason.UNKNOWN_PLAYER, ex.getReason());
        assertOriginalSquad();
    }

    @Test
    void upstreamFailureLeavesSquadUnchangedAndNeverWrites() {
        when(fplApi.currentGameweek()).thenReturn(7);
        when(fplApi.fetchPicks(ENTRY_ID, 7)).thenThrow(
                new FplImportException(Reason.UPSTREAM_TIMEOUT, "FPL took too long to respond."));

        assertThrows(FplImportException.class, () -> importService.importTeamFromFpl(userId, ENTRY_ID));

        verify(teams, never()).save(any());
        assertOriginalSquad();
    }

    /** Calls the real repository behind the spy; Spring Data repositories are interface proxies. */
    private Object delegate(org.mockito.invocation.InvocationOnMock inv) throws Throwable {
        return mockingDetails(teams).getMockCreationSettings().getDefaultAnswer().answer(inv);
    }

    private void assertOriginalSquad() {
        Team saved = reload();
        assertEquals(originalPlayerIds.stream().sorted().toList(),
                saved.getPlayers().stream().map(Player::getId).sorted().toList());
        assertEquals(2.5, saved.getBudget(), 0.0);
    }

    /** Fresh read in its own transaction so lazy players load from the database. */
    private Team reload() {
        return new TransactionTemplate(transactionManager).execute(status -> {
            Team team = teams.findById(teamId).orElseThrow();
            team.getPlayers().size();
            return team;
        });
    }

    private static FplSquadSnapshot snapshot() {
        List<FplSquadSnapshot.Pick> picks = new ArrayList<>();
        for (int i = 0; i < SQUAD.size(); i++) {
            int element = SQUAD.get(i);
            picks.add(new FplSquadSnapshot.Pick(element, i + 1, element == 108 ? 2 : (i < 11 ? 1 : 0),
                    element == 108, element == 113));
        }
        return new FplSquadSnapshot(7, 15, 1000, null, picks);
    }

    private static Player player(long fplId, String position, String season) {
        Player player = new Player();
        player.setFplId(fplId);
        player.setName("Player " + fplId);
        player.setPosition(position);
        player.setTeam("Club");
        player.setSeason(season);
        player.setValue(5.0);
        return player;
    }

    private static String position(int fplId) {
        if (fplId <= 102) {
            return "GK";
        }
        if (fplId <= 107) {
            return "DEF";
        }
        return fplId <= 112 ? "MID" : "FWD";
    }
}
