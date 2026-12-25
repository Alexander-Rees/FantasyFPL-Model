package com.example.demo.config;

import java.net.URI;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.oauth2.core.DelegatingOAuth2TokenValidator;
import org.springframework.security.oauth2.core.OAuth2TokenValidator;
import org.springframework.security.oauth2.jose.jws.SignatureAlgorithm;
import org.springframework.security.oauth2.jwt.*;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.util.matcher.AntPathRequestMatcher;
import org.springframework.security.web.util.matcher.RequestMatcher;
import org.springframework.web.cors.CorsConfiguration;
import org.springframework.web.cors.UrlBasedCorsConfigurationSource;

@Configuration
@Profile("hosted")
@ConditionalOnProperty(name = "hosted.squad.enabled", havingValue = "true")
public class HostedSquadSecurity {
    private static final String PATH = "/api/v1/me/squad";

    private static final String PREVIEW = PATH + "/preview";
    private static final String SYNC = PATH + "/sync";
    private static final String OPTIMIZATIONS = "/api/v1/me/optimizations";
    private static final String OPTIMIZATION = OPTIMIZATIONS + "/*";
    private static final String CANCEL = OPTIMIZATION + "/cancel";
    final RequestMatcher route = new org.springframework.security.web.util.matcher.OrRequestMatcher(
            new AntPathRequestMatcher(PATH), new AntPathRequestMatcher(PREVIEW), new AntPathRequestMatcher(SYNC),
            new AntPathRequestMatcher(OPTIMIZATIONS), new AntPathRequestMatcher(OPTIMIZATION),
            new AntPathRequestMatcher(CANCEL));

    @Bean
    SecurityFilterChain squadSecurity(HttpSecurity http, JwtDecoder decoder,
            @Value("${HOSTED_FRONTEND_ORIGIN}") String origin) throws Exception {
        URI uri = URI.create(origin);
        if (uri.getHost() == null || !origin.equals("https://" + uri.getHost())) {
            throw new IllegalArgumentException("Expected one HTTPS frontend origin");
        }
        CorsConfiguration cors = new CorsConfiguration();
        cors.setAllowedOrigins(List.of(origin));
        cors.setAllowedMethods(List.of("GET"));
        cors.setAllowedHeaders(List.of("Authorization", "X-FPL-Entry-ID"));
        var source = new UrlBasedCorsConfigurationSource();
        source.registerCorsConfiguration(PATH, cors);
        source.registerCorsConfiguration(PREVIEW, cors);
        CorsConfiguration sync = new CorsConfiguration(cors);
        sync.setAllowedMethods(List.of("POST"));
        sync.setAllowedHeaders(List.of("Authorization", "X-Squad-Confirmation"));
        source.registerCorsConfiguration(SYNC, sync);
        cors.setExposedHeaders(List.of("X-Squad-Confirmation"));
        CorsConfiguration read = new CorsConfiguration();
        read.setAllowedOrigins(List.of(origin));
        read.setAllowedMethods(List.of("GET"));
        read.setAllowedHeaders(List.of("Authorization"));
        source.registerCorsConfiguration(OPTIMIZATION, read);
        CorsConfiguration cancel = new CorsConfiguration(read);
        cancel.setAllowedMethods(List.of("POST"));
        source.registerCorsConfiguration(CANCEL, cancel);
        CorsConfiguration submit = new CorsConfiguration(read);
        submit.setAllowedMethods(List.of("GET", "POST"));
        submit.setAllowedHeaders(List.of("Authorization", "Content-Type", "Idempotency-Key"));
        source.registerCorsConfiguration(OPTIMIZATIONS, submit);
        return http.securityMatcher(route)
                .csrf(csrf -> csrf.ignoringRequestMatchers(new AntPathRequestMatcher(SYNC, "POST"),
                        new AntPathRequestMatcher(OPTIMIZATIONS, "POST"), new AntPathRequestMatcher(CANCEL, "POST")))
                .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .cors(c -> c.configurationSource(source))
                .oauth2ResourceServer(o -> o.jwt(j -> j.decoder(decoder)))
                .authorizeHttpRequests(a -> a.requestMatchers(HttpMethod.GET, PATH, PREVIEW, OPTIMIZATIONS, OPTIMIZATION).authenticated()
                        .requestMatchers(HttpMethod.POST, SYNC, OPTIMIZATIONS, CANCEL).authenticated()
                        .anyRequest().denyAll())
                .build();
    }

    @Bean
    JwtDecoder squadDecoder(@Value("${SUPABASE_ISSUER}") String issuer,
            @Value("${SUPABASE_JWT_ALGORITHM:ES256}") SignatureAlgorithm algorithm,
            RestTemplateBuilder builder) {
        URI uri = URI.create(issuer);
        if (uri.getHost() == null || !issuer.equals("https://" + uri.getHost() + "/auth/v1")
                || (algorithm != SignatureAlgorithm.ES256 && algorithm != SignatureAlgorithm.RS256)) {
            throw new IllegalArgumentException("Invalid Supabase issuer or algorithm");
        }
        var rest = builder.setConnectTimeout(Duration.ofSeconds(3)).setReadTimeout(Duration.ofSeconds(5)).build();
        var decoder = NimbusJwtDecoder.withJwkSetUri(issuer + "/.well-known/jwks.json")
                .jwsAlgorithm(algorithm).restOperations(rest).build();
        decoder.setJwtValidator(validator(issuer));
        return decoder;
    }

    static OAuth2TokenValidator<Jwt> validator(String issuer) {
        return new DelegatingOAuth2TokenValidator<>(
                JwtValidators.createDefaultWithIssuer(issuer),
                new JwtClaimValidator<java.util.Collection<String>>("aud", aud -> aud != null && aud.contains("authenticated")),
                new JwtClaimValidator<String>("role", "authenticated"::equals),
                new JwtClaimValidator<Instant>("exp", exp -> exp != null && exp.isAfter(Instant.now())),
                new JwtClaimValidator<String>("sub", HostedSquadSecurity::isUuid));
    }

    private static boolean isUuid(String subject) {
        if (subject == null) return false;
        try {
            return UUID.fromString(subject).toString().equalsIgnoreCase(subject);
        } catch (IllegalArgumentException ex) {
            return false;
        }
    }
}
