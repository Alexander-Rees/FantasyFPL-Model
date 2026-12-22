package com.example.demo.config;

import java.util.Optional;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.util.matcher.NegatedRequestMatcher;

@Configuration
@Profile("hosted")
public class HostedSecurityConfig {
    @Bean
    SecurityFilterChain hostedSecurity(HttpSecurity http, Optional<HostedSquadSecurity> squad) throws Exception {
        // Keep the chains disjoint even if AOT changes their registration order.
        // With squad access disabled the fallback still covers every request.
        squad.ifPresent(owner -> http.securityMatcher(new NegatedRequestMatcher(owner.route)));
        return http.sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(auth -> auth
                        .requestMatchers(HttpMethod.GET, "/actuator/health/liveness",
                                "/actuator/health/readiness").permitAll()
                        .anyRequest().denyAll())
                .build();
    }
}
