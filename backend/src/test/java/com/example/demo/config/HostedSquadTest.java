package com.example.demo.config;

import java.time.Instant;
import java.util.Date;
import java.util.UUID;

import com.nimbusds.jose.*;
import com.nimbusds.jose.crypto.ECDSASigner;
import com.nimbusds.jose.jwk.*;
import com.nimbusds.jose.jwk.gen.ECKeyGenerator;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.oauth2.jose.jws.SignatureAlgorithm;
import org.springframework.security.oauth2.jwt.JwtException;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.test.web.servlet.MockMvc;

import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(properties = {
        "hosted.squad.enabled=true", "SUPABASE_ISSUER=https://project.example/auth/v1",
        "HOSTED_FRONTEND_ORIGIN=https://ui.example",
        "spring.datasource.url=jdbc:h2:mem:hosted;MODE=PostgreSQL",
        "spring.datasource.driver-class-name=org.h2.Driver",
        "spring.datasource.hikari.driver-class-name=org.h2.Driver",
        "spring.datasource.username=sa", "spring.datasource.password="})
@ActiveProfiles("hosted")
@AutoConfigureMockMvc
class HostedSquadTest {
    private static final String PATH = "/api/v1/me/squad";
    private static final String ISSUER = "https://project.example/auth/v1";
    private static final String OWNER = UUID.randomUUID().toString();
    @Autowired MockMvc mvc;
    @Autowired JdbcTemplate db;

    @Test
    void scopedBySubjectAndRecheckedOnEachRequest() throws Exception {
        db.execute("create schema private");
        db.execute("create table private.hosted_owner(user_id bigint, auth_subject uuid)");
        db.execute("create table team(id bigint, user_id bigint)");
        db.execute("create table team_players(team_id bigint, player_id bigint)");
        db.execute("create table player(id bigint, name varchar, position varchar, team varchar)");
        db.update("insert into private.hosted_owner values(1, ?)", UUID.fromString(OWNER));
        db.execute("insert into team values(10,1),(20,2)");
        db.execute("insert into team_players values(10,5),(20,6)");
        db.execute("insert into player values(5,'A','MID','XYZ'),(6,'B','GK','ABC')");
        mvc.perform(get(PATH)).andExpect(status().isUnauthorized());
        mvc.perform(get(PATH).with(jwt().jwt(j -> j.subject(UUID.randomUUID().toString()))).param("userId","1"))
                .andExpect(status().isForbidden());
        mvc.perform(get(PATH).with(jwt().jwt(j -> j.subject(OWNER))).param("userId","2"))
                .andExpect(status().isOk())
                .andExpect(content().json("""
                        {"players":[{"id":5,"name":"A","position":"MID","team":"XYZ"}]}
                        """, true));
        db.execute("delete from private.hosted_owner");
        mvc.perform(get(PATH).with(jwt().jwt(j -> j.subject(OWNER)))).andExpect(status().isForbidden());
    }

    @Autowired java.util.List<org.springframework.security.web.SecurityFilterChain> chains;

    @Test
    void exactlyOneChainMatchesEachRouteRegardlessOfRegistrationOrder() throws Exception {
        for (String path : java.util.List.of(PATH, PATH + "/preview", "/api/v1/players", "/actuator/health/liveness")) {
            for (String method : java.util.List.of("GET", "OPTIONS", "POST")) {
                var request = new org.springframework.mock.web.MockHttpServletRequest(method, path);
                request.setServletPath(path);
                assertEquals(1, chains.stream().filter(chain -> chain.matches(request)).count(), path);
            }
        }
        mvc.perform(get(PATH).header("Origin", "https://ui.example"))
                .andExpect(status().isUnauthorized())
                .andExpect(header().string("Access-Control-Allow-Origin", "https://ui.example"));
    }

    @Test
    void exactCorsAndNoLegacyApi() throws Exception {
        mvc.perform(options(PATH).header("Origin","https://ui.example")
                        .header("Access-Control-Request-Method","GET").header("Access-Control-Request-Headers","authorization"))
                .andExpect(status().isOk()).andExpect(header().string("Access-Control-Allow-Origin","https://ui.example"));
        mvc.perform(options(PATH).header("Origin","https://other.example").header("Access-Control-Request-Method","GET"))
                .andExpect(status().isForbidden());
        mvc.perform(get(PATH + "/preview")).andExpect(status().isUnauthorized());
        mvc.perform(get(PATH + "/preview").with(jwt().jwt(j -> j.subject(OWNER))))
                .andExpect(status().isNotFound());
        mvc.perform(post(PATH).with(jwt())).andExpect(status().isForbidden());
        mvc.perform(get("/api/v1/players").with(jwt())).andExpect(status().isForbidden());
    }

    @Test
    void signedAccessTokenRequiresProjectKeyAndClaims() throws Exception {
        ECKey key = new ECKeyGenerator(Curve.P_256).keyID("test").generate();
        var builder = new RestTemplateBuilder().additionalCustomizers(rest ->
                MockRestServiceServer.bindTo(rest).build().expect(requestTo(ISSUER + "/.well-known/jwks.json"))
                        .andRespond(withSuccess(new JWKSet(key.toPublicJWK()).toString(), MediaType.APPLICATION_JSON)));
        var decoder = new HostedSquadSecurity().squadDecoder(ISSUER, SignatureAlgorithm.ES256, builder);
        var claims = new JWTClaimsSet.Builder().subject(OWNER).issuer(ISSUER).audience("authenticated")
                .claim("role","authenticated").expirationTime(Date.from(Instant.now().plusSeconds(120)));
        assertEquals(OWNER, decoder.decode(sign(key, claims)).getSubject());
        ECKey other = new ECKeyGenerator(Curve.P_256).keyID("test").generate();
        assertThrows(JwtException.class, () -> decoder.decode(sign(other, claims)));
        assertThrows(JwtException.class, () -> decoder.decode(sign(key, claims.issuer("https://other.example"))));
        assertThrows(JwtException.class, () -> decoder.decode(sign(key, claims.issuer(ISSUER).audience("other"))));
        assertThrows(JwtException.class, () -> decoder.decode(sign(key, claims.audience("authenticated").subject("invalid"))));
        assertThrows(JwtException.class, () -> decoder.decode(sign(key, claims.subject(OWNER).expirationTime(new Date(0)))));
        assertThrows(JwtException.class, () -> decoder.decode(sign(key, claims.expirationTime(null))));
    }

    private String sign(ECKey key, JWTClaimsSet.Builder claims) throws Exception {
        var token = new SignedJWT(new JWSHeader.Builder(JWSAlgorithm.ES256).keyID("test").build(), claims.build());
        token.sign(new ECDSASigner(key));
        return token.serialize();
    }
}
