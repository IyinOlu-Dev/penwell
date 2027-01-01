"""Exercise CORS on the real ASGI app without a running database or server."""

import importlib
import os
import sys
import unittest
from unittest.mock import patch


def app_with_origins(origins):
    # Use only test configuration, including when a developer has a local .env.
    with patch.dict(
        os.environ,
        {
            "DATABASE_URL": "sqlite+pysqlite:///:memory:",
            "SECRET_KEY": "test-only-not-a-production-secret",
            "PYTHON_DOTENV_DISABLED": "1",
        },
    ):
        if origins is None:
            os.environ.pop("CORS_ORIGINS", None)
        else:
            os.environ["CORS_ORIGINS"] = origins
        if "backend.main" in sys.modules:
            module = importlib.reload(sys.modules["backend.main"])
        else:
            module = importlib.import_module("backend.main")
        return module.app, module.origins


async def health_request(app, origin, *, preflight=False):
    headers = [(b"origin", origin.encode("ascii"))]
    if preflight:
        headers.append((b"access-control-request-method", b"GET"))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "OPTIONS" if preflight else "GET",
        "scheme": "http",
        "path": "/health",
        "raw_path": b"/health",
        "root_path": "",
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 12345),
        "server": ("test", 80),
    }
    messages = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)
    start = next(message for message in messages if message["type"] == "http.response.start")
    return start["status"], dict(start["headers"])


class CorsTests(unittest.IsolatedAsyncioTestCase):
    async def test_spaced_origin_list_allows_every_named_origin(self):
        app, origins = app_with_origins(
            " http://localhost:5500, http://localhost:3000 , ,\t"
        )
        for origin in ("http://localhost:5500", "http://localhost:3000"):
            for preflight in (False, True):
                with self.subTest(origin=origin, preflight=preflight):
                    status, headers = await health_request(app, origin, preflight=preflight)
                    self.assertEqual(status, 200)
                    self.assertEqual(headers.get(b"access-control-allow-origin"), origin.encode())
        self.assertEqual(origins, ["http://localhost:5500", "http://localhost:3000"])

        status, headers = await health_request(app, "https://unlisted.example")
        self.assertEqual(status, 200)
        self.assertNotIn(b"access-control-allow-origin", headers)
        status, headers = await health_request(app, "https://unlisted.example", preflight=True)
        self.assertEqual(status, 400)
        self.assertNotIn(b"access-control-allow-origin", headers)

    async def test_empty_entries_do_not_add_an_allowed_origin(self):
        app, origins = app_with_origins(" , ,\t")
        self.assertEqual(origins, [])
        status, headers = await health_request(app, "http://localhost:3000")
        self.assertEqual(status, 200)
        self.assertNotIn(b"access-control-allow-origin", headers)

    async def test_unset_origin_list_keeps_production_default(self):
        app, origins = app_with_origins(None)
        production = "https://penwell.olucodes.com"
        self.assertEqual(origins, [production])
        status, headers = await health_request(app, production, preflight=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get(b"access-control-allow-origin"), production.encode())
        status, headers = await health_request(app, "http://localhost:3000")
        self.assertEqual(status, 200)
        self.assertNotIn(b"access-control-allow-origin", headers)
