package com.example.demo.controller;

import java.util.List;
import java.util.UUID;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@Profile("hosted")
@ConditionalOnProperty(name = "hosted.squad.enabled", havingValue = "true")
public class HostedSquadController {
    private final JdbcTemplate db;
    private final com.example.demo.service.optimization.OptimizationWorker optimizer;

    public HostedSquadController(JdbcTemplate db, com.example.demo.service.optimization.OptimizationWorker optimizer) {
        this.db = db;
        this.optimizer = optimizer;
    }

    record Player(long id, String name, String position, String team) {}
    @org.springframework.beans.factory.annotation.Value("${HOSTED_FPL_PREVIEW_ENABLED:false}")
    private boolean previewEnabled;

    record Squad(List<Player> players,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_DEFAULT)
            boolean previewEnabled,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_DEFAULT)
            boolean optimizationEnabled) {}

    @GetMapping("/api/v1/me/squad")
    public ResponseEntity<Squad> squad(@AuthenticationPrincipal Jwt jwt) {
        // Keep the mapping check and read in the same statement, including empty squads.
        List<Player> rows = db.query("""
                select p.id, p.name, p.position, p.team
                from private.hosted_owner o
                left join public.team t on t.user_id = o.user_id
                left join public.team_players tp on tp.team_id = t.id
                left join public.player p on p.id = tp.player_id
                where o.auth_subject = ?
                order by p.id
                """, (rs, i) -> rs.getObject(1) == null ? null :
                new Player(rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4)),
                UUID.fromString(jwt.getSubject()));
        if (rows.isEmpty()) return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
        rows.removeIf(java.util.Objects::isNull);
        return ResponseEntity.ok(new Squad(rows, previewEnabled, optimizer.available()));
    }
}
