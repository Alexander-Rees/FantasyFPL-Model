package com.example.demo.service.fpl;

import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import com.example.demo.service.fpl.FplImportException.Reason;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.boot.web.client.RestTemplateBuilder;

import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Real HTTP against a disposable loopback server: timeouts, status handling, no retries
 * and log hygiene. No external network is used.
 */
class FplApiClientHttpTest {

    private static final long ENTRY_ID = 7654321L;
    private static final String SECRET_BODY = "upstream-secret-body-value";

    private HttpServer server;
    private FplApiClient client;
    private ListAppender<ILoggingEvent> logs;
    private final AtomicInteger picksRequests = new AtomicInteger();
    private volatile int status = 200;
    private volatile String body = "{}";
    private volatile String contentType = "application/json";
    private volatile String retryAfter;
    private volatile long delayMillis;

    @BeforeEach
    void start() throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/api/", exchange -> {
            if (exchange.getRequestURI().getPath().endsWith("/picks/")) {
                picksRequests.incrementAndGet();
            }
            try {
                Thread.sleep(delayMillis);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", contentType);
            if (retryAfter != null) {
                exchange.getResponseHeaders().set("Retry-After", retryAfter);
            }
            try {
                exchange.sendResponseHeaders(status, bytes.length == 0 ? -1 : bytes.length);
                if (bytes.length > 0) {
                    try (OutputStream out = exchange.getResponseBody()) {
                        out.write(bytes);
                    }
                }
            } catch (IOException clientGone) {
                // The client timed out and closed the connection.
            } finally {
                exchange.close();
            }
        });
        server.setExecutor(Executors.newCachedThreadPool());
        server.start();
        client = client(Duration.ofMillis(300));

        logs = new ListAppender<>();
        logs.start();
        ((Logger) LoggerFactory.getLogger(FplApiClient.class)).addAppender(logs);
    }

    @AfterEach
    void stop() {
        ((Logger) LoggerFactory.getLogger(FplApiClient.class)).detachAppender(logs);
        server.stop(0);
    }

    @Test
    void readTimeoutFailsFastWithoutRetry() {
        delayMillis = 3_000;
        long started = System.nanoTime();

        FplImportException ex = assertThrows(FplImportException.class, () -> client.fetchPicks(ENTRY_ID, 7));

        assertEquals(Reason.UPSTREAM_TIMEOUT, ex.getReason());
        assertTrue(Duration.ofNanos(System.nanoTime() - started).toMillis() < 2_500, "read timeout was not applied");
        assertEquals(1, picksRequests.get());
    }

    @Test
    void rateLimitCarriesRetryAfterWithoutRetry() {
        status = 429;
        retryAfter = "120";
        body = SECRET_BODY;

        FplImportException ex = assertThrows(FplImportException.class, () -> client.fetchPicks(ENTRY_ID, 7));

        assertEquals(Reason.RATE_LIMITED, ex.getReason());
        assertEquals(120, ex.getRetryAfterSeconds());
        assertEquals(1, picksRequests.get());
    }

    @Test
    void unparseableRetryAfterIsIgnored() {
        status = 429;
        retryAfter = "Wed, 23 Dec 2026 10:00:00 GMT";

        FplImportException ex = assertThrows(FplImportException.class, () -> client.currentGameweek());

        assertEquals(Reason.RATE_LIMITED, ex.getReason());
        assertNull(ex.getRetryAfterSeconds());
    }

    @Test
    void serverErrorAndNotFoundMapToReasons() {
        status = 503;
        body = SECRET_BODY;
        assertEquals(Reason.UPSTREAM_ERROR,
                assertThrows(FplImportException.class, () -> client.fetchPicks(ENTRY_ID, 7)).getReason());

        status = 404;
        assertEquals(Reason.ENTRY_NOT_FOUND,
                assertThrows(FplImportException.class, () -> client.fetchPicks(ENTRY_ID, 7)).getReason());
        assertEquals(Reason.UPSTREAM_ERROR,
                assertThrows(FplImportException.class, () -> client.currentGameweek()).getReason());
    }

    @Test
    void htmlMaintenancePageIsMalformed() {
        contentType = "text/html";
        body = "<html><body>The game is being updated.</body></html>";

        FplImportException ex = assertThrows(FplImportException.class, () -> client.currentGameweek());

        assertEquals(Reason.MALFORMED_RESPONSE, ex.getReason());
    }

    @Test
    void connectionRefusedIsUpstreamError() throws IOException {
        int closedPort;
        try (ServerSocket socket = new ServerSocket(0)) {
            closedPort = socket.getLocalPort();
        }
        FplApiClient refused = new FplApiClient(new RestTemplateBuilder()
                .setConnectTimeout(Duration.ofMillis(300)).setReadTimeout(Duration.ofMillis(300)),
                new ObjectMapper(), "http://127.0.0.1:" + closedPort + "/api", Duration.ofMillis(300),
                Duration.ofMillis(300));

        FplImportException ex = assertThrows(FplImportException.class, refused::currentGameweek);

        assertEquals(Reason.UPSTREAM_ERROR, ex.getReason());
    }

    @Test
    void parsesRealHttpResponse() {
        body = "{\"events\":[{\"id\":6,\"is_current\":false},{\"id\":7,\"is_current\":true}]}";

        assertEquals(7, client.currentGameweek());
    }

    @Test
    void logsNeverContainEntryIdBodyOrUrl() {
        status = 500;
        body = SECRET_BODY;
        assertThrows(FplImportException.class, () -> client.fetchPicks(ENTRY_ID, 7));
        status = 429;
        assertThrows(FplImportException.class, () -> client.fetchPicks(ENTRY_ID, 7));
        status = 200;
        body = "not json " + SECRET_BODY;
        assertThrows(FplImportException.class, () -> client.fetchPicks(ENTRY_ID, 7));
        delayMillis = 1_000;
        assertThrows(FplImportException.class, () -> client.fetchPicks(ENTRY_ID, 7));

        assertFalse(logs.list.isEmpty());
        for (ILoggingEvent event : logs.list) {
            String line = event.getFormattedMessage();
            assertFalse(line.contains(String.valueOf(ENTRY_ID)), line);
            assertFalse(line.contains(SECRET_BODY), line);
            assertFalse(line.contains("127.0.0.1"), line);
            assertNull(event.getThrowableProxy(), "stack traces can embed response bodies");
        }
    }

    @Test
    void exceptionMessagesNeverContainBody() {
        status = 500;
        body = SECRET_BODY;
        FplImportException ex = assertThrows(FplImportException.class, () -> client.fetchPicks(ENTRY_ID, 7));

        assertFalse(ex.getMessage().contains(SECRET_BODY));
        assertNull(ex.getCause());
    }

    @Test
    void oversizedPicksFailBeforeParsing() {
        body = " ".repeat(140000) + "{}";
        assertEquals(Reason.UPSTREAM_ERROR, assertThrows(FplImportException.class,
                () -> client.fetchPicks(ENTRY_ID, 7)).getReason());
    }

    private FplApiClient client(Duration timeout) {
        return new FplApiClient(new RestTemplateBuilder(), new ObjectMapper(),
                "http://127.0.0.1:" + server.getAddress().getPort() + "/api/", timeout, timeout);
    }
}
