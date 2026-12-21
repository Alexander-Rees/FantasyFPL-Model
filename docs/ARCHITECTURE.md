# FPL AI Optimization System - Architecture

## Overview

A microservices architecture for Fantasy Premier League team optimization with ML-powered recommendations.

## System Components

### Services

1. **backend-api** (Spring Boot 3.2, Java 17)
   - Port: 8081
   - Responsibilities: User authentication, team management, player data, optimization orchestration
   - Database: PostgreSQL (via JPA/Hibernate)
   - Cache: Redis

2. **flask-ml** (Python 3.11, Flask)
   - Port: 5001
   - Responsibilities: ML model inference, optimization algorithms
   - Database: PostgreSQL (ingestion and scoring)
   - Cache: Redis

3. **frontend** (React, Node 20)
   - Port: 3000 (dev) / 80 (docker)
   - Responsibilities: User interface, team visualization

4. **PostgreSQL** (external in Compose)
   - Default port: 5432
   - Single source of truth for users, teams, players

5. **redis** (Redis 7-alpine)
   - Port: 6379
   - Optimization queue, job states and cached results

## API Contracts

### Versioning

All public APIs use `/api/v1/*` prefix. Legacy endpoints (`/api/*`) are deprecated.

### Endpoints

**Public:**
- `POST /api/v1/auth/login` - JWT authentication
- `GET /api/v1/players?page=&size=&team=&position=&gw=` - Paginated player list

**Authenticated**
- `POST /api/v1/team/optimize?userId=1` returns a queued job and HTTP 202
- `GET /api/v1/jobs/{jobId}` returns job status and result to its owner

**Internal (backend-worker → flask-ml):**
- `POST http://flask-ml:5001/api/optimize` - ML optimization (requires `X-Internal-Token`)

**Monitoring:**
- Backend: `/actuator/health`, `/actuator/metrics`, `/actuator/prometheus`
- Flask: `/health`, `/metrics`

## Request flow

1. Spring validates the JWT owner and atomically stores a Redis job hash and queues its ID.
2. A worker claims a queued ID, reads the squad and player predictions from PostgreSQL and calls Flask.
3. Flask checks a 30-minute cache keyed by owner and optimization inputs including player predictions.
4. The worker records the result or a failure. The client polls with increasing intervals.
5. A polling worker marks abandoned jobs failed after 110 seconds. Queued jobs survive worker downtime until their 90-minute expiry. Completed jobs expire after 90 minutes.

Compose uses separate API and worker processes built from the same Spring application.
Local Spring runs consume jobs by default. The Redis Lua scripts target a standalone Redis instance.

## Resilience Patterns

### Circuit Breaker (Resilience4j)

- **Name**: `flaskMl`
- **Failure Threshold**: 50% over 10 requests
- **Wait Duration**: 30s
- **Fallback**: The worker records a failed job when the optimizer is unavailable

### Retry

- **Max Attempts**: 2
- **Wait Duration**: 100ms
- **Retry On**: `ResourceAccessException`, `SocketTimeoutException`

### Bulkhead

- **Max Concurrent Calls**: 10
- Prevents thread pool exhaustion

## Security Model

### Authentication

- **JWT Tokens**: User authentication via `/api/v1/auth/login`
- **Service-to-Service**: `X-Internal-Token` header for backend-api ↔ flask-ml

### CORS

- Allowed Origins: `CORS_ALLOWED_ORIGINS` env var (default: localhost:3000, localhost:8081)
- Allowed Headers: `Authorization`, `Content-Type`, `X-Request-Id`, `Idempotency-Key`

### Secrets Management

All secrets via environment variables:
- `DB_PASSWORD`, `JWT_SECRET`, `INTERNAL_API_TOKEN`, `REDIS_PASSWORD`
- Never committed to git (`.env` in `.gitignore`)

## Failure Modes & Resilience

### Flask ML Unavailable

1. Circuit breaker opens after 50% failures
2. Fallback to `createFallbackOptimization` (basic heuristic)
3. Returns valid response without ML optimization

### Redis Unavailable

- Services degrade gracefully (cache misses)
- All requests hit database/Flask directly
- No data loss, only performance impact

### Database Unavailable

- Health checks fail
- Circuit breaker prevents cascading failures
- Services report DOWN status via Actuator

## Observability

### Health Checks

- **Liveness**: `/actuator/health` - Is service running?
- **Readiness**: Includes DB, Redis, Flask dependency checks

### Metrics

- **Backend**: Prometheus format at `/actuator/prometheus`
- **Flask**: Prometheus format at `/metrics`
- Cache hits/misses, request latency, circuit breaker state

### Logging

- Structured JSON logs (Logback)
- `X-Request-Id` propagated across services
- Correlation IDs in MDC for tracing

## Deployment

### Local Development

```bash
make up  # Starts all services via docker-compose
```

### Production

- Services containerized (multi-stage Dockerfiles)
- Non-root users in containers
- Environment-specific configs (`application-docker.properties`)
- Health checks for orchestration (K8s/Docker Swarm ready)

## Schema Migrations

- **Flyway**: Versioned migrations in `src/main/resources/db/migration/`
- **Baseline**: `V1__init.sql` creates user, player, team tables
- **DDL Auto**: Disabled in production profiles (use `validate`)

