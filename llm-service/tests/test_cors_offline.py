"""Check browser access without loading models or making network requests."""
import unittest
from unittest.mock import patch, Mock

from fastapi.testclient import TestClient


class CorsTests(unittest.TestCase):
    def test_browser_origins(self):
        with patch.dict("sys.modules", {"app.core.rag": Mock()}):
            from app.main import app

        client = TestClient(app)
        for origin, expected in (("http://localhost:3000", 200), ("https://example.com", 400)):
            response = client.options("/api/v1/agent/chat", headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type,prefer",
            })
            self.assertEqual(response.status_code, expected)
            self.assertEqual(response.headers.get("access-control-allow-origin"),
                             origin if expected == 200 else None)
