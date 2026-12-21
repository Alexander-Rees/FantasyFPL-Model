package com.example.demo.service;

import org.springframework.context.annotation.Profile;
import com.example.demo.dto.OptimizeRequestDTO;
import com.example.demo.dto.OptimizeResponseDTO;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

@Service
@Profile("!hosted")
public class JobService {
    private static final String QUEUE = "jobs:optimize";
    private static final String RUNNING = "jobs:optimize:running";
    private static final String TTL = Long.toString(Duration.ofMinutes(90).toSeconds());

    public record Status(UUID jobId, String type, String status, Instant createdAt,
                         Instant updatedAt, OptimizeResponseDTO result, String error) {}
    public record Work(UUID jobId, long owner, OptimizeRequestDTO request) {}

    // Publish the ID only after its owner, input and expiry are visible.
    private static final DefaultRedisScript<Long> ENQUEUE = new DefaultRedisScript<>("""
            redis.call('HSET', KEYS[1], 'owner', ARGV[1], 'request', ARGV[2],
                       'status', 'queued', 'createdAt', ARGV[3], 'updatedAt', ARGV[3])
            redis.call('EXPIRE', KEYS[1], ARGV[4])
            return redis.call('LPUSH', KEYS[2], ARGV[5])
            """, Long.class);

    // Bound the work per poll even after a long outage with expired jobs.
    private static final DefaultRedisScript<String> CLAIM = new DefaultRedisScript<>("""
            -- Expire abandoned work before claiming more. Never publish a late result.
            local now = tonumber(redis.call('TIME')[1])
            local stale = redis.call('ZRANGEBYSCORE', KEYS[2], '-inf', now, 'LIMIT', 0, 32)
            for _, id in ipairs(stale) do
                local key = 'job:' .. id
                if redis.call('HGET', key, 'status') == 'running' then
                    redis.call('HSET', key, 'status', 'failed', 'updatedAt', ARGV[1],
                               'error', 'Optimization timed out. Please try again.')
                    redis.call('HDEL', key, 'request')
                    redis.call('EXPIRE', key, ARGV[2])
                end
                redis.call('ZREM', KEYS[2], id)
            end
            for i = 1, 32 do
                local id = redis.call('RPOP', KEYS[1])
                if not id then return nil end
                local key = 'job:' .. id
                if redis.call('HGET', key, 'status') == 'queued' then
                    redis.call('HSET', key, 'status', 'running', 'updatedAt', ARGV[1])
                    redis.call('EXPIRE', key, ARGV[2])
                    redis.call('ZADD', KEYS[2], now + 110, id)
                    return id
                end
            end
            return nil
            """, String.class);

    private static final DefaultRedisScript<Long> FINISH = new DefaultRedisScript<>("""
            if redis.call('HGET', KEYS[1], 'status') ~= 'running' then return 0 end
            redis.call('HSET', KEYS[1], 'status', ARGV[1], ARGV[2], ARGV[3], 'updatedAt', ARGV[4])
            redis.call('HDEL', KEYS[1], 'request')
            redis.call('ZREM', KEYS[2], ARGV[6])
            return redis.call('EXPIRE', KEYS[1], ARGV[5])
            """, Long.class);

    private final StringRedisTemplate redis;
    private final ObjectMapper json;

    public JobService(StringRedisTemplate redis, ObjectMapper json) {
        this.redis = redis;
        this.json = json;
    }

    public UUID enqueue(long owner, OptimizeRequestDTO request) {
        UUID id = UUID.randomUUID();
        request.setUserId(owner);
        redis.execute(ENQUEUE, List.of("job:" + id, QUEUE), Long.toString(owner),
                encode(request), Instant.now().toString(), TTL, id.toString());
        return id;
    }

    public Optional<Status> find(UUID id, long owner) {
        Map<Object, Object> job = redis.opsForHash().entries("job:" + id);
        if (!Long.toString(owner).equals(job.get("owner"))) return Optional.empty();
        return Optional.of(new Status(id, "optimize", (String) job.get("status"),
                Instant.parse((String) job.get("createdAt")), Instant.parse((String) job.get("updatedAt")),
                decode((String) job.get("result"), OptimizeResponseDTO.class), (String) job.get("error")));
    }

    public Optional<Work> claim() {
        String id = redis.execute(CLAIM, List.of(QUEUE, RUNNING), Instant.now().toString(), TTL);
        if (id == null) return Optional.empty();
        Map<Object, Object> job = redis.opsForHash().entries("job:" + id);
        if (job.isEmpty()) return Optional.empty();
        return Optional.of(new Work(UUID.fromString(id), Long.parseLong((String) job.get("owner")),
                decode((String) job.get("request"), OptimizeRequestDTO.class)));
    }

    public boolean succeed(UUID id, OptimizeResponseDTO result) {
        return finish(id, "succeeded", "result", encode(result));
    }

    public boolean fail(UUID id) {
        return finish(id, "failed", "error", "Team optimization failed. Please try again.");
    }

    private boolean finish(UUID id, String state, String field, String value) {
        return Long.valueOf(1).equals(redis.execute(FINISH, List.of("job:" + id, RUNNING),
                state, field, value, Instant.now().toString(), TTL, id.toString()));
    }

    private String encode(Object value) {
        try {
            return json.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("Cannot serialize job data", e);
        }
    }

    private <T> T decode(String value, Class<T> type) {
        if (value == null) return null;
        try {
            return json.readValue(value, type);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("Cannot read job data", e);
        }
    }
}
