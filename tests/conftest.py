"""Shared setup for the Penwell test suite.

The tests run against a real, throwaway PostgreSQL database. Set TEST_DATABASE_URL to
point somewhere else; the default is a local database called penwell_pytest.
Every table is emptied before each test, so tests never see each other's data.
"""
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TEST_DB_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://penwell:penwell@localhost:5432/penwell_pytest",
)

# Must be set before backend is imported: backend/oauth.py and backend/database.py read them at import.
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ.setdefault("SECRET_KEY", "pytest-secret-key-not-for-production-0123456789")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:5500,https://penwell.olucodes.com")
# The README documents these two settings. The contract tests check they are honoured.
os.environ.setdefault("ALGORITHM", "HS256")
os.environ.setdefault("ACCESS_TOKEN_EXPIRE_MINUTES", "15")


def _ensure_database():
    """Create the test database if it does not exist yet."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    url = make_url(TEST_DB_URL)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"),
                              {"n": url.database}).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()


_ensure_database()

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from backend.database import Base, engine, SessionLocal  # noqa: E402
from backend.main import app  # noqa: E402
from backend import model  # noqa: E402,F401


def pytest_collection_modifyitems(items):
    # No single test may hang the run: 120 s unless the test asks for more.
    for item in items:
        if item.get_closest_marker("timeout") is None:
            item.add_marker(pytest.mark.timeout(120))


@pytest.fixture(scope="session", autouse=True)
def schema():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_tables():
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '30s'"))
        conn.execute(text("TRUNCATE likes, post_table, user_table RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def client():
    # Server errors come back as HTTP 500 responses, the way a browser would see them.
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


# ---------- helpers ----------

def unique_name(prefix="user"):
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class Api:
    """Small wrapper so tests read like the user flows they check."""

    def __init__(self, client):
        self.c = client

    def register(self, username=None, email=None, password="correct-horse-1"):
        username = unique_name() if username is None else username
        email = f"{username}@example.com" if email is None else email
        r = self.c.post("/new_user", json={"username": username, "email": email, "password": password})
        return r

    def login(self, identifier, password="correct-horse-1"):
        return self.c.post("/login", json={"identifier": identifier, "password": password})

    def user(self, password="correct-horse-1"):
        """Register and sign in a new user. Returns (user_json, auth_headers)."""
        r = self.register(password=password)
        assert r.status_code == 201, r.text
        user = r.json()
        tok = self.login(user["username"], password).json()["access_token"]
        return user, {"Authorization": f"Bearer {tok}"}

    def post(self, headers, title="A test title", content="Some test content here.", published=True, **extra):
        body = {"title": title, "content": content, "published": published, **extra}
        return self.c.post("/posts", json=body, headers=headers)


@pytest.fixture
def api(client):
    return Api(client)


# ---------- a real multi-process server, for concurrency tests ----------

def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="session")
def live_server():
    """Penwell under uvicorn with 2 worker processes, like a small production box."""
    port = _free_port()
    env = dict(os.environ)
    # Server errors (tracebacks) go to a log file so they can be read after the run.
    log = open(os.environ.get("PENWELL_SERVER_LOG", "/tmp/penwell-live-server.log"), "w")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--workers", "2", "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    import httpx
    for _ in range(100):
        try:
            if httpx.get(base + "/health", timeout=0.5).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    else:
        proc.kill()
        raise RuntimeError("live server did not start")
    yield base
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
    log.close()
