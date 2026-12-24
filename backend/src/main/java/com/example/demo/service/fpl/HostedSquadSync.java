package com.example.demo.service.fpl;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.UUID;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

@Service
@Profile("hosted")
@ConditionalOnProperty(name = "hosted.squad.enabled", havingValue = "true")
public class HostedSquadSync {
    private final JdbcTemplate db;
    private final TransactionTemplate transaction;
    private final ObjectMapper mapper;

    public HostedSquadSync(JdbcTemplate db, PlatformTransactionManager manager, ObjectMapper mapper) {
        this.db = db;
        this.transaction = new TransactionTemplate(manager);
        this.mapper = mapper;
    }

    public boolean save(UUID owner, long revision, String season, FplPreview preview) throws JsonProcessingException {
        String snapshot = mapper.writeValueAsString(preview);
        return Boolean.TRUE.equals(transaction.execute(status -> {
            // Both the pool and login default to read-only. Override only this transaction.
            db.execute("SET TRANSACTION READ WRITE");
            return db.queryForObject("select private.sync_squad(?, ?, ?, cast(? as jsonb))",
                    Boolean.class, owner, revision, season, snapshot);
        }));
    }
}
