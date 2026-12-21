"""Use mocked HTTP, retrieval and provider calls only."""
import json
import time
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import jwt
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent

SECRET = "test-jwt-secret-not-for-production-use"


class AgentTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(agent.router)
        self.client = TestClient(app)
        self.job = str(uuid4())
        self.calls = []
        self.pending = False
        self.responses = []
        self.settings = agent.settings.model_copy(update={
            "JWT_SECRET": SECRET, "AGENT_PROVIDER_ENABLED": False, "BACKEND_URL": "http://backend",
            "LLM_API_PROVIDER": "deepseek", "LLM_API_KEY": "test-token", "LLM_API_MODEL": "test",
        })
        def install(mock):
            self.addCleanup(mock.stop)
            return mock.start()
        install(patch.object(agent, "settings", self.settings))
        install(patch.object(agent.asyncio, "sleep", AsyncMock()))
        install(patch.object(agent, "retrieve", return_value=[
            {"metadata": {"title": "Tips", "url": "https://example.org/tips"}, "text": "Test article"}]))
        real_client = httpx.AsyncClient
        install(patch.object(agent.httpx, "AsyncClient", side_effect=lambda **kw:
                             real_client(transport=httpx.MockTransport(self.fake_http), **kw)))

    def fake_http(self, request):
        self.calls.append(request)
        if request.url.host == "backend":
            if request.url.path.endswith("players"):
                return httpx.Response(200, json=[{"name": "A", "position": "GK", "team": "ARS"}])
            if request.method == "POST":
                return httpx.Response(202, json={"jobId": self.job})
            return httpx.Response(200, json={"status": "queued" if self.pending else "succeeded",
                                            "result": {"optimalTeam": [{"name": "A"}]}})
        if request.url.host == "api.deepseek.com":
            return httpx.Response(200, json={"choices": [{"message": self.responses.pop(0)}]})
        return httpx.Response(200, json={"elements": []})

    def post(self, query, **extra):
        token = jwt.encode({"userId": 7, "sub": "test@example.org", "exp": int(time.time()) + 600},
                           SECRET, algorithm="HS256")
        return self.client.post("/api/v1/agent/chat", json={"query": query, **extra},
                                headers={"Authorization": "Bearer " + token})

    def test_auth(self):
        for token in ["", "Bearer invalid", "Bearer " + jwt.encode(
                {"userId": 7, "sub": "test@example.org", "exp": 1}, SECRET, algorithm="HS256")]:
            result = self.client.post("/api/v1/agent/chat", json={"query": "hello"},
                                      headers={"Authorization": token})
            self.assertEqual(result.status_code, 401)
        self.assertEqual(self.post("my team", userId=99).status_code, 422)
        self.assertEqual(self.post("a"*601).status_code, 422)
        self.assertEqual(self.calls, [])

    def test_routing(self):
        cases = {
            "Best captain?": ["retrieve_articles"],
            "Captain for my team": ["get_user_squad", "retrieve_articles"],
            "Which transfers for my squad?": ["get_user_squad", "retrieve_articles"],
            "Show my team": ["get_user_squad"],
            "Injury concerns": ["get_player_news"],
            "Latest news on my players": ["get_user_squad", "get_player_news"],
            "Is Salah fit to play?": ["get_player_news"],
            "Best differentials": ["retrieve_articles"],
            "Don't optimize my team": ["get_user_squad"],
            "Should I optimize my squad?": ["get_user_squad"],
        }
        for question, expected in cases.items():
            body = self.post(question).json()
            self.assertEqual([step["tool"] for step in body["trace"]], expected)
            self.assertTrue(all(step["status"] == "succeeded" for step in body["trace"]))
            if "retrieve_articles" in expected:
                self.assertEqual(body["sources"][0]["title"], "Tips")
        for request in self.calls:
            self.assertEqual(request.method, "GET")
            if request.url.host == "backend":
                self.assertEqual(request.url.params["userId"], "7")
            else:
                self.assertEqual(request.url.host, "fantasy.premierleague.com")
                self.assertNotIn("authorization", request.headers)

    def test_job(self):
        self.assertEqual(self.post("Optimize my squad").json()["answer"], "Starting XI: A")
        self.assertEqual(self.calls[0].url.params["userId"], "7")
        self.assertEqual(self.calls[0].method, "POST")
        self.assertTrue(self.calls[1].url.path.endswith(self.job))
        self.pending = True
        result = self.post("job " + self.job).json()
        self.assertEqual(len(result["trace"]), agent.MAX_CALLS)
        self.assertIn(self.job, result["answer"])
        self.assertEqual(sum(call.method == "POST" for call in self.calls), 1)

    def test_read_tools_only(self):
        self.settings.AGENT_PROVIDER_ENABLED = True

        def call(name):
            return {"tool_calls": [{"id": "test", "type": "function",
                                     "function": {"name": name, "arguments": "{}"}}]}

        self.responses = [call("get_player_news"), {"content": "Summary"}, call("enqueue_optimize")]
        self.assertEqual(self.post("Strategy").json()["answer"], "Summary")
        self.assertIn("couldn't", self.post("Strategy").json()["answer"])
        self.assertFalse(any(request.url.host == "backend" for request in self.calls))
        for request in self.calls:
            if request.method == "POST":
                self.assertEqual(request.headers["Authorization"], "Bearer test-token")
                self.assertEqual(json.loads(request.content)["max_tokens"], 400)
                self.assertNotIn(b"test@example.org", request.content)

    def test_async_results_are_private_and_do_not_store_credentials(self):
        def headers(owner):
            token = jwt.encode({"userId": owner, "sub": "test@example.org", "exp": int(time.time()) + 600},
                               SECRET, algorithm="HS256")
            return {"Authorization": "Bearer " + token, "Prefer": "respond-async"}

        store = AsyncMock()
        store.__aenter__.return_value = store
        with patch.object(agent, "turn_store", return_value=store):
            auth = headers(7)
            response = self.client.post("/api/v1/agent/chat", json={"query": "my team"}, headers=auth)
            self.assertEqual(response.status_code, 202)
            job_id = response.json()["jobId"]
            key, raw = store.set.await_args.args
            self.assertEqual(key, f"agent:7:{job_id}")
            self.assertNotIn(auth["Authorization"][7:], str(store.set.await_args_list))
            self.assertEqual(store.set.await_args.kwargs["ex"], 600)
            store.get.side_effect = {key: raw}.get
            url = f"/api/v1/agent/jobs/{job_id}"
            self.assertEqual(self.client.get(url, headers=headers(8)).status_code, 404)
            result = self.client.get(url, headers=auth)
            self.assertEqual(result.headers["cache-control"], "no-store")
            self.assertEqual(result.json()["result"]["trace"][0]["tool"], "get_user_squad")
