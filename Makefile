COMPOSE=cd infra && docker compose --env-file ../.env

.PHONY: up down logs ps build test test-unit test-integration test-optimization bench-optimization season-refresh

up:
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=200

ps:
	$(COMPOSE) ps

build:
	$(COMPOSE) build --no-cache

test: test-unit

test-unit:
	./scripts/test-unit.sh

test-integration:
	./scripts/test-integration-kind.sh

# Hosted optimization against disposable Postgres. Needs Docker only.
test-optimization:
	./scripts/test-optimization.sh

# Builds the native image first, which takes several minutes.
bench-optimization:
	./scripts/benchmark-optimization.sh

# Live FPL — local/manual only. Needs DB_* for ingest and score.
PYTHON ?= python3
season-refresh:
	cd flask-api && $(PYTHON) scripts/ingest_elo_and_fpl.py
	cd flask-api && $(PYTHON) scripts/extract_gw_history.py
	cd flask-api && $(PYTHON) train_model.py
	cd flask-api && $(PYTHON) predict_current.py
