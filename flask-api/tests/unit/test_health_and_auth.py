from unittest.mock import patch

import pytest


@pytest.fixture
def client():
    with patch("app_with_db.get_db_connection", return_value=None):
        with patch("app_with_db.get_redis_client", return_value=None):
            from app_with_db import app

            app.config["TESTING"] = True
            with app.test_client() as test_client:
                yield test_client


def test_health_returns_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "ok"
    assert "response_time_ms" in body


def test_secret_key_comes_from_env(client):
    from app_with_db import app

    assert app.config["SECRET_KEY"] == "test-jwt-secret-not-for-production-use"


def test_internal_token_rejected(client):
    response = client.post(
        "/api/optimize",
        json={"budget": 100, "players": []},
        headers={"X-Internal-Token": "wrong-token"},
    )
    assert response.status_code == 401
    assert "Token" in response.get_json().get("message", "")


def test_java_predictions_work_without_local_model(client, sample_players):
    import os
    players = [
        {**p, "predictedPoints": 2.5, "totalPoints": 98, "predictedPointsVersion": "v2"}
        for p in sample_players
    ]
    for p in players:
        del p["predicted_points"], p["total_points"]
    with patch("app_with_db.ml_model", None):
        response = client.post(
            "/api/optimize", json={"players": players, "user_id": 3},
            headers={"X-Internal-Token": os.environ["INTERNAL_API_TOKEN"]},
        )
    assert response.status_code == 200
    result = response.get_json()
    assert len(result["optimal_team"]) == 11
    assert result["total_points"] == 27
    assert result["captain"]["predicted_points"] == 2.5
    assert result["captain"]["total_points"] == 98


def test_optimization_cache_is_scoped_to_owner_pool_team_and_version():
    from app_with_db import optimization_cache_key

    players = [{"id": 3, "predictedPoints": 5}, {"id": 4, "predictedPoints": 0}]
    data = {"user_id": 2, "players": players, "current_team": players[:1], "gw": 8}
    key = optimization_cache_key(data, None)
    assert key and key == optimization_cache_key({**data, "players": players[::-1]}, 2)
    assert optimization_cache_key(data, 1) != key
    assert optimization_cache_key({"players": players}, None) is None
    for change in [
        {"user_id": 1}, {"players": [players[0], {"id": 5}]},
        {"current_team": players[1:]}, {"predicted_points_version": ["v2"]},
        {"gw": 9}, {"budget": 50}, {"players": [players[0], {"id": 4, "predictedPoints": 1}]},
    ]:
        assert optimization_cache_key({**data, **change}, None) != key


def test_cors_exact_origin(client):
    for origin in ("https://example.com", "http://localhost:3000.example.com"):
        response = client.get("/health", headers={"Origin": origin})
        assert "Access-Control-Allow-Origin" not in response.headers
    allowed = "http://localhost:3000"
    response = client.get("/health", headers={"Origin": allowed})
    assert response.headers["Access-Control-Allow-Origin"] == allowed


def test_missing_internal_token_has_no_default(client, monkeypatch):
    monkeypatch.delenv("INTERNAL_API_TOKEN", raising=False)
    response = client.post("/api/optimize", json={}, headers={"X-Internal-Token": "dev-internal-token"})
    assert response.status_code == 401
