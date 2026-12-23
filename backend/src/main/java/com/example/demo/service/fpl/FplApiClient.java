package com.example.demo.service.fpl;

import com.example.demo.dto.FplSquadSnapshot;
import com.example.demo.service.fpl.FplImportException.Reason;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.web.client.RestTemplateBuilder;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpStatusCodeException;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestTemplate;

import java.net.SocketTimeoutException;
import java.time.Duration;

/**
 * Read-only client for the public FPL API with explicit timeouts and no retries.
 *
 * <p>Uses its own RestTemplate so the shared application RestTemplate keeps its settings.
 * Logs only the endpoint name, HTTP status and failure class: never URLs with entry IDs,
 * response bodies or exception messages, which can embed response bodies.
 */
@Component
public class FplApiClient {

    private static final Logger log = LoggerFactory.getLogger(FplApiClient.class);

    private final RestTemplate restTemplate;
    private final ObjectMapper objectMapper;
    private final String baseUrl;

    @Autowired
    public FplApiClient(RestTemplateBuilder builder, ObjectMapper objectMapper,
            @Value("${fpl.api.base-url:https://fantasy.premierleague.com/api}") String baseUrl,
            @Value("${fpl.api.connect-timeout:5s}") Duration connectTimeout,
            @Value("${fpl.api.read-timeout:10s}") Duration readTimeout) {
        this(builder.setConnectTimeout(connectTimeout).setReadTimeout(readTimeout)
                .additionalInterceptors((request, bytes, execution) -> {
                    var response = execution.execute(request, bytes);
                    int limit = request.getURI().getPath().endsWith("/picks/") ? 128 * 1024 : 8 * 1024 * 1024;
                    return new org.springframework.http.client.ClientHttpResponse() {
                        public org.springframework.http.HttpStatusCode getStatusCode() throws java.io.IOException {
                            return response.getStatusCode();
                        }
                        public String getStatusText() throws java.io.IOException { return response.getStatusText(); }
                        public org.springframework.http.HttpHeaders getHeaders() { return response.getHeaders(); }
                        public java.io.InputStream getBody() throws java.io.IOException {
                            return new java.io.FilterInputStream(response.getBody()) {
                                int remaining = limit;
                                private int count(int n) throws java.io.IOException {
                                    if (n > 0 && (remaining -= n) < 0) throw new java.io.IOException("FPL body too large");
                                    return n;
                                }
                                public int read() throws java.io.IOException {
                                    int b = super.read();
                                    if (b >= 0) count(1);
                                    return b;
                                }
                                public int read(byte[] b, int off, int len) throws java.io.IOException {
                                    return count(super.read(b, off, Math.min(len, remaining + 1)));
                                }
                            };
                        }
                        public void close() { response.close(); }
                    };
                }).build(), objectMapper, baseUrl);
    }

    /** For tests and callers that supply a pre-configured RestTemplate. */
    public FplApiClient(RestTemplate restTemplate, ObjectMapper objectMapper, String baseUrl) {
        this.restTemplate = restTemplate;
        this.objectMapper = objectMapper;
        this.baseUrl = baseUrl.endsWith("/") ? baseUrl.substring(0, baseUrl.length() - 1) : baseUrl;
    }

    public FplPreview preview(long entryId) {
        JsonNode data = get(baseUrl + "/bootstrap-static/", "bootstrap", "FPL game data");
        int week = FplResponseParser.currentGameweek(data);
        return FplPreview.from(data, fetchPicks(entryId, week));
    }

    public int currentGameweek() {
        return FplResponseParser.currentGameweek(get(baseUrl + "/bootstrap-static/", "bootstrap", "FPL game data"));
    }

    /** Validated picks for exactly the requested gameweek. */
    public FplSquadSnapshot fetchPicks(long entryId, int gameweek) {
        String url = baseUrl + "/entry/" + entryId + "/event/" + gameweek + "/picks/";
        return FplResponseParser.picks(get(url, "picks", "FPL picks for gameweek " + gameweek), gameweek);
    }

    private JsonNode get(String url, String endpoint, String what) {
        ResponseEntity<String> response;
        try {
            response = restTemplate.getForEntity(url, String.class);
        } catch (HttpStatusCodeException e) {
            throw statusFailure(endpoint, what, e.getStatusCode().value(),
                    e.getResponseHeaders() == null ? null : e.getResponseHeaders().getFirst("Retry-After"));
        } catch (ResourceAccessException e) {
            boolean timeout = hasCause(e, SocketTimeoutException.class);
            log.warn("FPL {} request failed: {}", endpoint, timeout ? "timeout" : "connection error");
            throw timeout
                    ? new FplImportException(Reason.UPSTREAM_TIMEOUT,
                            "FPL took too long to respond. Your saved team was not changed.")
                    : new FplImportException(Reason.UPSTREAM_ERROR,
                            "Could not reach " + what + ". Your saved team was not changed.");
        } catch (RestClientException e) {
            log.warn("FPL {} request failed: {}", endpoint, e.getClass().getSimpleName());
            throw new FplImportException(Reason.UPSTREAM_ERROR,
                    "Could not load " + what + ". Your saved team was not changed.");
        }
        if (response == null || !response.getStatusCode().is2xxSuccessful()) {
            throw statusFailure(endpoint, what, response == null ? 0 : response.getStatusCode().value(), null);
        }
        String body = response.getBody();
        if (body == null || body.isBlank()) {
            log.warn("FPL {} request returned an empty body", endpoint);
            throw new FplImportException(Reason.MALFORMED_RESPONSE,
                    "FPL returned no data for " + what + ". Your saved team was not changed.");
        }
        try {
            return objectMapper.readTree(body);
        } catch (JsonProcessingException e) {
            log.warn("FPL {} response is not valid JSON", endpoint);
            throw new FplImportException(Reason.MALFORMED_RESPONSE,
                    "FPL returned unreadable data for " + what + ". Your saved team was not changed.");
        }
    }

    private FplImportException statusFailure(String endpoint, String what, int status, String retryAfter) {
        log.warn("FPL {} request failed: status={}", endpoint, status);
        if (status == HttpStatus.TOO_MANY_REQUESTS.value()) {
            return new FplImportException(Reason.RATE_LIMITED,
                    "FPL is limiting requests. Try again in a few minutes. Your saved team was not changed.",
                    parseRetryAfter(retryAfter));
        }
        if (status == HttpStatus.NOT_FOUND.value() && "picks".equals(endpoint)) {
            return new FplImportException(Reason.ENTRY_NOT_FOUND,
                    "FPL has no picks for that entry this gameweek. Check the entry ID. "
                            + "Your saved team was not changed.");
        }
        return new FplImportException(Reason.UPSTREAM_ERROR,
                "Could not load " + what + ". Your saved team was not changed.");
    }

    private static Integer parseRetryAfter(String value) {
        if (value == null) {
            return null;
        }
        try {
            int seconds = Integer.parseInt(value.trim());
            return seconds >= 0 ? seconds : null;
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static boolean hasCause(Throwable error, Class<? extends Throwable> type) {
        for (Throwable t = error; t != null; t = t.getCause()) {
            if (type.isInstance(t)) {
                return true;
            }
        }
        return false;
    }
}
