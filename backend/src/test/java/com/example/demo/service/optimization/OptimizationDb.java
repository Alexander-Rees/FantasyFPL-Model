package com.example.demo.service.optimization;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.zaxxer.hikari.HikariDataSource;
import java.util.List;
import java.util.Objects;
import java.util.UUID;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;

/** Connections to the disposable database from scripts/test-optimization.sh. Fails if it is missing. */
final class OptimizationDb {
    static final UUID OWNER = UUID.fromString("11111111-1111-4111-8111-111111111111");
    static final UUID STRANGER = UUID.fromString("33333333-3333-4333-8333-333333333333");
    static final String SEASON = "2026-27";
    static final ObjectMapper JSON = new ObjectMapper();
    static final String URL = Objects.requireNonNull(System.getenv("TEST_DB_URL"), "Run scripts/test-optimization.sh");

    /** Superuser access for arranging and inspecting state. */
    static final JdbcTemplate ADMIN = new JdbcTemplate(pool("postgres", false));
    /** The restricted login the application uses, read-only by default like production. */
    static final JdbcTemplate API = new JdbcTemplate(pool("fpl_api", true));
    static final OptimizationStore STORE = store();

    private OptimizationDb() {}

    private static HikariDataSource pool(String user, boolean readOnly) {
        HikariDataSource source = new HikariDataSource();
        source.setJdbcUrl(URL);
        source.setUsername(user);
        source.setPassword("fpl-ci-password");
        source.setReadOnly(readOnly);
        source.setMaximumPoolSize(10);
        return source;
    }

    static OptimizationStore store() {
        return new OptimizationStore(API, new DataSourceTransactionManager(Objects.requireNonNull(API.getDataSource())), JSON);
    }

    /** Back to the fixture: no jobs or labels, a never-synced squad and complete predictions. */
    static void reset() {
        ADMIN.execute("truncate private.optimization_job, private.prediction_release, private.squad_history");
        ADMIN.execute("update private.hosted_owner set squad_revision = 0");
        ADMIN.execute("update player set predicted_points_version = 'fixture-v1', season = '2026-27', value = coalesce(value, 5)");
    }

    /** Sync the current picks through the real V12 function, giving a known bank and lineup. */
    static long sync(double bank) {
        long revision = revision();
        ADMIN.execute("""
                do $$
                declare snapshot jsonb;
                begin
                    with picks as (select p.fpl_id, p.position, row_number() over (partition by p.position order by p.id) n
                                   from team_players tp join player p on p.id = tp.player_id where tp.team_id = 10),
                    slots as (select *, row_number() over (order by case position
                                  when 'GK' then n > 1 when 'DEF' then n > 4 when 'MID' then n > 4 else n > 2 end,
                                  array_position(array['GK','DEF','MID','FWD'], position::text), n) slot from picks)
                    select jsonb_build_object('gameweek', 16, 'bank', %s, 'players', jsonb_agg(jsonb_build_object(
                        'id', fpl_id, 'position', position, 'slot', slot, 'captain', slot = 2, 'viceCaptain', slot = 3)
                        order by slot)) into snapshot from slots;
                    if not private.sync_squad('%s', %d, '2026-27', snapshot) then raise exception 'sync failed'; end if;
                end $$""".formatted(bank, OWNER, revision));
        return revision + 1;
    }

    static long revision() {
        return ADMIN.queryForObject("select squad_revision from private.hosted_owner where auth_subject = ?", Long.class, OWNER);
    }

    static ObjectNode request(String mode) {
        ObjectNode body = JSON.createObjectNode();
        body.put("mode", mode).put("season", SEASON).put("predictionVersion", "fixture-v1").put("squadRevision", revision());
        if (mode.equals("TRANSFERS")) body.put("maxTransfers", 1).put("bankTenths", 15);
        if (mode.equals("NEW_SQUAD")) body.put("budgetTenths", 1000);
        return body;
    }

    static JsonNode submit(ObjectNode body) {
        return submit(body, UUID.randomUUID().toString());
    }

    static JsonNode submit(ObjectNode body, String key) {
        return STORE.submit(OWNER, key, SEASON, OptimizationRequest.parse(body));
    }

    static UUID submitted(ObjectNode body) {
        JsonNode outcome = submit(body);
        if (!outcome.has("job")) throw new AssertionError(outcome.toString());
        return id(outcome);
    }

    static UUID id(JsonNode outcome) {
        return UUID.fromString(outcome.path("job").path("jobId").textValue());
    }

    static JsonNode find(UUID job) {
        return STORE.find(OWNER, job);
    }

    static String status(UUID job) {
        return find(job).path("status").textValue();
    }

    static List<Long> picks() {
        return ADMIN.queryForList("select player_id from team_players where team_id = 10 order by player_id", Long.class);
    }
}
