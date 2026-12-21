# FPL AI Optimization System

A microservices application for Fantasy Premier League team optimization with ML-powered recommendations.

## Architecture

```mermaid
graph TB
    subgraph "Frontend"
        UI[React App<br/>Port 3000]
    end
    
    subgraph "Backend Services"
        SB[Spring Boot API<br/>Port 8081<br/>Job submission]
        WK[Spring Boot Worker]
        FL[Flask ML Service<br/>Port 5001<br/>ML Models]
    end
    
    subgraph "Infrastructure"
        DB[(PostgreSQL)]
        RD[(Redis 7<br/>Port 6379)]
    end
    
    UI -->|REST API v1| SB
    WK -->|X-Internal-Token| FL
    WK -->|Read players| DB
    SB -->|JPA| DB
    SB -->|Queue and status| RD
    WK -->|Claim and complete| RD
    FL -->|Read| DB
    FL -->|Cache| RD
```

## Tech Stack

- **Frontend**: React 18, Redux, React Router
- **Backend**: Spring Boot 3.2, Java 17, Spring Data JPA, Resilience4j
- **ML Service**: Python 3.11, Flask, Pandas, Scikit-learn, PuLP
- **Database**: PostgreSQL, Flyway migrations
- **Cache**: Redis 7
- **Containerization**: Docker, Docker Compose
- **Observability**: Spring Boot Actuator, Prometheus metrics
- **CI/CD**: GitHub Actions

## Quick Start

### Prerequisites

- Docker & Docker Compose
- (Optional) Java 17, Maven, Node 20, Python 3.11 for local dev

### One-Command Deployment

```bash
# Clone repository
git clone https://github.com/Alexander-Rees/FantasyFPL-Model.git
cd FantasyFPL-Model

# For a new installation, preserve any existing .env
cp -n env.example .env
# Configure PostgreSQL and replace placeholder secrets before starting

# Start all services
make up

# Check services
curl http://localhost:8081/actuator/health
curl http://localhost:5001/health
```

### Access Points

- **Frontend**: http://localhost:3000
- **Backend API**: http://localhost:8081
- **Swagger UI**: http://localhost:8081/swagger-ui.html
- **Flask ML**: http://localhost:5001
- **Prometheus Metrics**: http://localhost:8081/actuator/prometheus

## API Endpoints

### Public Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/auth/login` | JWT authentication |
| GET | `/api/v1/players?page=&size=&team=&position=&gw=` | Paginated player list |

### Team optimization

Send a bearer token with both requests. The API checks the user ID against
the signed token. Each submission creates a distinct job.

1. POST `/api/v1/team/optimize?userId=1` with JSON such as
   `{"budget":100,"freeTransfers":1,"formation":"3-4-3"}`. HTTP 202 returns
   `jobId` and status `queued`.
2. GET `/api/v1/jobs/{jobId}` until `succeeded` or `failed`. The response
   includes the squad in `result` or a message in `error`. Missing, expired
   and other users' jobs return 404. The UI stops waiting after two minutes.

Compose runs a separate `backend-worker` with no published port. Outside
Compose the API consumes jobs by default. Use `OPTIMIZE_WORKER_ENABLED=false`
for an API-only process. Both processes need the same Redis and PostgreSQL.

The [gameweek poller](flask-api/GAMEWEEK_JOBS.md) is opt-in. The signed-in
`/news` page shows public FPL availability independently of the
[season article index](llm-service/VECTOR_STORE.md).

### Monitoring Endpoints

| Endpoint | Service | Description |
|----------|---------|-------------|
| `/actuator/health` | Backend | Health check with dependencies |
| `/actuator/metrics` | Backend | Application metrics |
| `/actuator/prometheus` | Backend | Prometheus metrics export |
| `/health` | Flask | Health check |
| `/metrics` | Flask | Prometheus metrics |

## Environment Variables

Use [env.example](env.example) for local configuration. Compose expects an
external PostgreSQL instance. Set `DB_*` for Python and `SPRING_DATASOURCE_*`
for Spring to the same database. Set a shared internal token and a random JWT
secret of at least 32 bytes. Keep credentials in the ignored `.env` file.

## Development

### Backend (Spring Boot)

```bash
cd backend
./mvnw spring-boot:run
```

### Flask ML Service

```bash
cd flask-api
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app_with_db.py
```

### Frontend

```bash
cd frontend
npm install
npm start
```

## Performance

### Caching

- **Player Data**: 5-minute TTL, ~80% cache hit rate on warm cache
- **Optimization Results**: 30-minute TTL, ~70% cache hit rate
- **Expected Improvement**: -50% p95 latency on cached endpoints

### Resilience

- **Circuit Breaker**: Opens at 50% failure rate over 10 requests
- **Retry**: Max 2 attempts with 100ms backoff
- **Bulkhead**: Max 10 concurrent Flask calls

## Testing

### Unit tests (no Docker / kind)

```bash
make test
# or
./scripts/test-unit.sh
```

Runs backend JUnit, Flask pytest, and frontend Jest. Fails closed on any failure.

### Integration smoke (kind + ephemeral Postgres)

```bash
make test-integration
# or
./scripts/test-integration-kind.sh
```

Creates a kind cluster, applies `infra/k8s/overlays/ci` (Postgres + Redis + backend + flask), and runs health/auth/players/optimize smoke checks. Does **not** use prod Supabase.

Leave the cluster up while iterating:

```bash
KEEP_CLUSTER=1 ./scripts/test-integration-kind.sh
```

### Branch protection

`main` is already protected by the GitHub repository ruleset **Protect main**. It requires `unit_backend`, `unit_flask`, `unit_frontend`, and `integration_kind`; PRs are required; force-push and deleting `main` are blocked. There is no separate `docs/BRANCH_PROTECTION.md`.

### Season refresh (local / manual)

Player identity is **`fpl_id`** (plus `season` on the row). Do not join production logic on player name.

```bash
# Hits live FPL — not used in PR CI. Needs DB_* env for ingest/score.
make season-refresh
```

Sequence: bootstrap UPSERT → `fpl_id`-keyed GW history extract → train versioned model → write `predicted_points` by `fpl_id`.

Apply migrations through V10 before running the refresh. The live extract downloads
fresh histories each time. To reuse a local snapshot during development, run
`python scripts/extract_gw_history.py --from-cache-only` from `flask-api`
(the player list still comes from FPL).

Scoring rolls back its prediction writes if the current-season IDs differ from
the FPL roster or any player is missed. Earlier ingestion commits separately.
Investigate extra rows and saved team references before removing stale players.

## CI/CD

GitHub Actions workflows:

- **CI Pipeline** (`.github/workflows/ci.yml`): Build, test, Docker image builds
- **Security** (`.github/workflows/security.yml`): CodeQL analysis, dependency checks

## Documentation

- **Architecture**: See `docs/ARCHITECTURE.md`
- **API Documentation**: Swagger UI at `/swagger-ui.html`
- **OpenAPI Spec**: `/v3/api-docs`

## Project Structure

```
.
├── backend/              # Spring Boot API
│   ├── src/
│   │   ├── main/java/    # Java source
│   │   └── resources/    # Config, migrations
│   └── Dockerfile
├── flask-api/            # Flask ML Service
│   ├── app_with_db.py    # Main Flask app
│   ├── cache_utils.py    # Redis caching
│   └── Dockerfile
├── frontend/             # React frontend
│   └── Dockerfile
├── infra/                # Docker Compose
│   └── docker-compose.yml
├── docs/                 # Documentation
│   └── ARCHITECTURE.md
└── Makefile              # Orchestration commands
```

## Makefile Commands

- `make up` - Start all services
- `make down` - Stop all services
- `make logs` - View service logs
- `make ps` - List running containers
- `make build` - Rebuild all images

## Security

- ✅ JWT authentication
- ✅ Service-to-service authentication (`X-Internal-Token`)
- ✅ Secrets via environment variables (never in code)
- ✅ CORS configured for specific origins
- ✅ Non-root containers
- ✅ Input validation with Jakarta Validation
- ✅ Problem Details (RFC 7807) error responses

## License

MIT
