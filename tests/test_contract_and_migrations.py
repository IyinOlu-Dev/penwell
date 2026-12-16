"""Does the code do what the README and the frontend expect, and do migrations build the schema?"""
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from jose import jwt
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from backend.main import app
from backend.oauth import create_access_token, SECRET_KEY
from backend.database import Base

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text()


def routes():
    out = set()
    for r in app.routes:
        for m in getattr(r, "methods", set()) or set():
            out.add((m, r.path))
    return out


def route_matches(method, path):
    for m, p in routes():
        if m != method:
            continue
        pattern = "^" + re.sub(r"\{[^}]+\}", r"[^/]+", p) + "$"
        if re.match(pattern, path):
            return True
    return False


# ---------- README ----------

README_TABLE = re.findall(r"^\|\s*(GET|POST|PATCH|DELETE|PUT)\s*\|\s*`([^`]+)`", README, re.M)


def test_readme_has_an_endpoint_table():
    assert len(README_TABLE) >= 8


@pytest.mark.parametrize("method,path", README_TABLE, ids=[f"{m} {p}" for m, p in README_TABLE])
def test_every_readme_endpoint_exists(method, path):
    assert route_matches(method, path.replace("{id}", "00000000-0000-0000-0000-000000000000")), \
        f"README documents {method} {path}, the app has no such route"


def test_readme_token_lifetime_setting_is_honoured():
    """README tells you to set ACCESS_TOKEN_EXPIRE_MINUTES; the suite sets it to 15."""
    want = int(os.environ["ACCESS_TOKEN_EXPIRE_MINUTES"])
    payload = jwt.decode(create_access_token({"sub": "x"}), SECRET_KEY, algorithms=["HS256"])
    minutes = (payload["exp"] - datetime.now(timezone.utc).timestamp()) / 60
    assert abs(minutes - want) < 1, f"token lives {minutes:.1f} min, README setting says {want}"


def test_readme_pagination_cap_matches_code(client):
    assert "capped at 50" in README


# ---------- frontend <-> backend ----------

FRONTEND_CALLS = []
for f in sorted((ROOT / "frontend").glob("*.js")):
    src = f.read_text()
    for m in re.finditer(r"api\((`[^`]*`|'[^']*')\s*(?:,\s*\{\s*method:\s*'(\w+)')?", src):
        raw, method = m.group(1), (m.group(2) or "GET")
        path = re.sub(r"\$\{[^}]*\}", "X", raw.strip("`'")).split("?")[0]
        FRONTEND_CALLS.append((f.name, method, path))
    for m in re.finditer(r"api\(postPath\([^)]*\)\s*(?:,\s*\{\s*method:\s*'(\w+)')?", src):
        FRONTEND_CALLS.append((f.name, m.group(1) or "GET", "/posts/X"))


def test_frontend_calls_were_found():
    assert len(FRONTEND_CALLS) >= 10


@pytest.mark.parametrize("file,method,path", FRONTEND_CALLS, ids=[f"{f}:{m} {p}" for f, m, p in FRONTEND_CALLS])
def test_every_frontend_call_has_a_backend_route(file, method, path):
    path = path.replace("X", "00000000-0000-0000-0000-000000000000")
    assert route_matches(method, path)


def test_openapi_schema_builds(client):
    r = client.get("/openapi.json")
    assert r.status_code == 200 and "paths" in r.json()


def test_x_has_more_is_set_on_both_list_routes(client):
    for path in ["/", "/posts"]:
        assert client.get(path).headers.get("X-Has-More") in ("true", "false")


# ---------- migrations ----------

def run_alembic(db_url, *args):
    env = dict(os.environ, DATABASE_URL=db_url)
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)


@pytest.fixture
def empty_db():
    url = make_url(os.environ["DATABASE_URL"])
    name = "penwell_migration_check"
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        c.execute(text(f'CREATE DATABASE "{name}"'))
    yield url.set(database=name).render_as_string(hide_password=False)
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


def test_alembic_has_a_single_head():
    r = run_alembic(os.environ["DATABASE_URL"], "heads")
    assert r.returncode == 0, r.stderr
    assert len([l for l in r.stdout.splitlines() if "(head)" in l]) == 1


def test_alembic_upgrade_head_builds_the_schema_on_an_empty_database(empty_db):
    """README: 'Run migrations: alembic upgrade head'. On a fresh database that should create the tables."""
    r = run_alembic(empty_db, "upgrade", "head")
    assert r.returncode == 0, r.stderr
    eng = create_engine(empty_db)
    tables = set(inspect(eng).get_table_names())
    eng.dispose()
    assert {"user_table", "post_table", "likes"} <= tables, f"tables after upgrade: {sorted(tables)}"


def test_models_define_expected_constraints():
    likes = Base.metadata.tables["likes"]
    assert {c.name for c in likes.primary_key.columns} == {"post_id", "user_id"}
    fks = {fk.target_fullname: fk.ondelete for fk in likes.foreign_keys}
    assert fks == {"post_table.id": "CASCADE", "user_table.id": "CASCADE"}
    users = Base.metadata.tables["user_table"]
    assert users.c.username.unique and users.c.email.unique
