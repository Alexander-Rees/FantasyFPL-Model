package com.example.demo.service;

import com.example.demo.dto.OptimizeRequestDTO;
import com.example.demo.dto.OptimizeResponseDTO;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.StringRedisTemplate;

import java.util.Set;
import java.util.concurrent.CompletableFuture;

import static org.junit.jupiter.api.Assertions.*;

// Run explicitly against a disposable Redis on localhost:56379.
class JobServiceIT {
    @Test
    void lifecycleAndOwnership() {
        var factory = new LettuceConnectionFactory("127.0.0.1", 56379);
        factory.afterPropertiesSet();
        try {
            var redis = new StringRedisTemplate(factory);
            var jobs = new JobService(redis, new ObjectMapper());
            var request = new OptimizeRequestDTO();
            request.setUserId(999L);
            request.setBudget(95.5);
            var expired = jobs.enqueue(1, request);
            redis.delete("job:" + expired);
            var first = jobs.enqueue(1, request);
            var second = jobs.enqueue(2, new OptimizeRequestDTO());
            assertNotEquals(first, second);
            assertEquals("queued", jobs.find(first, 1).orElseThrow().status());
            assertTrue(jobs.find(first, 2).isEmpty());
            assertFalse(jobs.fail(first));
            var work = jobs.claim().orElseThrow();
            assertEquals(first, work.jobId());
            assertEquals(1L, work.request().getUserId());
            assertEquals(95.5, work.request().getBudget());
            assertEquals("running", jobs.find(first, 1).orElseThrow().status());
            assertEquals(second, jobs.claim().orElseThrow().jobId());
            assertTrue(jobs.claim().isEmpty());
            var result = new OptimizeResponseDTO();
            result.setTotalPoints(71);
            assertTrue(jobs.succeed(first, result));
            assertFalse(jobs.fail(first));
            assertEquals(71, jobs.find(first, 1).orElseThrow().result().getTotalPoints());
            assertTrue(jobs.fail(second));
            assertEquals("failed", jobs.find(second, 2).orElseThrow().status());
            assertTrue(redis.getExpire("job:" + first) > 0);
            assertTrue(jobs.find(expired, 1).isEmpty());

            var abandoned = jobs.enqueue(1, request);
            assertEquals(abandoned, jobs.claim().orElseThrow().jobId());
            redis.opsForZSet().add("jobs:optimize:running", abandoned.toString(), 0);
            assertTrue(jobs.claim().isEmpty());
            assertEquals("failed", jobs.find(abandoned, 1).orElseThrow().status());
            assertFalse(jobs.succeed(abandoned, result));
            assertEquals(0L, redis.opsForZSet().size("jobs:optimize:running"));

            var a = CompletableFuture.supplyAsync(() -> jobs.enqueue(1, new OptimizeRequestDTO()));
            var b = CompletableFuture.supplyAsync(() -> jobs.enqueue(1, new OptimizeRequestDTO()));
            var submitted = Set.of(a.join(), b.join());
            var workerA = CompletableFuture.supplyAsync(() -> jobs.claim().orElseThrow().jobId());
            var workerB = CompletableFuture.supplyAsync(() -> jobs.claim().orElseThrow().jobId());
            assertEquals(submitted, Set.of(workerA.join(), workerB.join()));
            assertTrue(jobs.succeed(workerA.join(), result));
            assertTrue(jobs.succeed(workerB.join(), result));
            assertTrue(jobs.claim().isEmpty());
        } finally {
            factory.destroy();
        }
    }
}
