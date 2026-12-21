package com.example.demo.service;

import org.springframework.context.annotation.Profile;
import io.github.resilience4j.bulkhead.annotation.Bulkhead;
import io.github.resilience4j.circuitbreaker.annotation.CircuitBreaker;
import io.github.resilience4j.retry.annotation.Retry;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.*;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestTemplate;

import java.time.Duration;
import java.util.Map;

@Service
@Profile("!hosted")
public class FlaskOptimizationClient {
    private final RestTemplate rest;
    private final String url;
    private final String token;

    public FlaskOptimizationClient(RestTemplateBuilder builder, @Value("${flask.api.url}") String flaskUrl,
                                   @Value("${internal.api.token}") String token) {
        if (token.isBlank() || token.equals("dev-internal-token") || token.startsWith("replace-me")) {
            throw new IllegalStateException("Configure INTERNAL_API_TOKEN");
        }
        this.rest = builder.setConnectTimeout(Duration.ofSeconds(3)).setReadTimeout(Duration.ofSeconds(25)).build();
        this.url = flaskUrl + "/api/optimize";
        this.token = token;
    }

    @CircuitBreaker(name = "flaskMl")
    @Retry(name = "flaskMl")
    @Bulkhead(name = "flaskMl")
    public Map<String, Object> optimize(Map<String, Object> payload) {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        headers.set("X-Internal-Token", token);
        ResponseEntity<Map<String, Object>> response = rest.exchange(url, HttpMethod.POST,
                new HttpEntity<>(payload, headers), new ParameterizedTypeReference<>() {});
        if (!response.getStatusCode().is2xxSuccessful() || response.getBody() == null) {
            throw new IllegalStateException("No response from optimizer");
        }
        return response.getBody();
    }
}
