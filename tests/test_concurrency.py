"""Race conditions, checked against a real server with 2 worker processes.

Requests are released together from a threading.Barrier so they overlap as much
as possible. Each test is repeated over several rounds; the counts in the
failure message show how often the invariant broke.
"""
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from sqlalchemy import text

from backend.database import engine
from backend.oauth import create_access_token
from backend.utils import hash_password

PW_HASH = hash_password("correct-horse-1")


def make_users(n):
    ids = [uuid.uuid4() for _ in range(n)]
    with engine.begin() as conn:
        for i in ids:
            conn.execute(text("INSERT INTO user_table (id, username, email, password) VALUES (:i,:u,:e,:p)"),
                         {"i": i, "u": f"c_{i.hex[:12]}", "e": f"{i.hex[:12]}@c.dev", "p": PW_HASH})
    return [(i, {"Authorization": f"Bearer {create_access_token({'sub': str(i)})}"}) for i in ids]


def make_post(owner_id):
    pid = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO post_table (id, title, content, published, user_id) "
                          "VALUES (:i, 'race post', 'race post content', true, :u)"), {"i": pid, "u": owner_id})
    return pid


def counter_and_rows(pid):
    with engine.connect() as conn:
        likes = conn.execute(text("SELECT likes FROM post_table WHERE id=:p"), {"p": pid}).scalar()
        rows = conn.execute(text("SELECT count(*) FROM likes WHERE post_id=:p"), {"p": pid}).scalar()
    return likes, rows


def burst(n, fn):
    barrier = threading.Barrier(n)

    def run(i):
        with httpx.Client(timeout=30) as c:
            barrier.wait()
            return fn(c, i)

    with ThreadPoolExecutor(max_workers=n) as ex:
        return list(ex.map(run, range(n)))


@pytest.mark.timeout(300)
def test_concurrent_likes_from_different_users_are_all_counted(live_server):
    """N users like one post at the same time: counter must end at N."""
    n, rounds = 30, 5
    users = make_users(n)
    lost = []
    for _ in range(rounds):
        pid = make_post(users[0][0])
        codes = burst(n, lambda c, i: c.post(f"{live_server}/post/{pid}/like", headers=users[i][1]).status_code)
        likes, rows = counter_and_rows(pid)
        lost.append((n - likes, rows, codes.count(200)))
    print("\n(lost updates, like rows, 200 responses) per round:", lost)
    assert all(l == 0 and r == n for l, r, _ in lost), f"lost like updates per round: {[l for l, _, _ in lost]} of {n}"


@pytest.mark.timeout(300)
def test_concurrent_double_click_like_never_500s_and_stays_consistent(live_server):
    """One user fires 8 like requests at once (a double/triple click)."""
    rounds, n = 10, 8
    (uid, h), = make_users(1)
    bad = []
    for _ in range(rounds):
        pid = make_post(uid)
        codes = burst(n, lambda c, i: c.post(f"{live_server}/post/{pid}/like", headers=h).status_code)
        likes, rows = counter_and_rows(pid)
        if any(code >= 500 for code in codes) or likes != rows or rows not in (0, 1):
            bad.append({"codes": sorted(codes), "likes": likes, "rows": rows})
    assert not bad, f"{len(bad)}/{rounds} rounds broke: {bad[:3]}"


@pytest.mark.timeout(300)
def test_concurrent_registration_same_username_one_winner(live_server):
    rounds, n = 5, 10
    bad = []
    for r in range(rounds):
        name = f"race_{uuid.uuid4().hex[:8]}"
        codes = burst(n, lambda c, i: c.post(f"{live_server}/new_user", json={
            "username": name, "email": f"{name}_{i}@example.com", "password": "correct-horse-1"}).status_code)
        if codes.count(201) != 1 or any(code >= 500 for code in codes):
            bad.append(sorted(codes))
    assert not bad, f"rounds with wrong outcome: {bad}"


@pytest.mark.timeout(300)
def test_concurrent_edits_last_write_wins_without_errors(live_server):
    (uid, h), = make_users(1)
    pid = make_post(uid)
    titles = [f"title number {i}" for i in range(12)]
    codes = burst(12, lambda c, i: c.patch(f"{live_server}/posts/{pid}", json={"title": titles[i]}, headers=h).status_code)
    assert all(code == 202 for code in codes), codes
    final = httpx.get(f"{live_server}/posts/{pid}").json()["title"]
    assert final in titles


@pytest.mark.timeout(180)
def test_one_worker_stays_responsive_with_20_requests_in_flight():
    """The endpoints are `async def` but use the database synchronously. With more requests
    in flight than the connection pool holds (5 + 10 overflow = 15), the event loop can block
    waiting for a connection. Here 20 clients hit the feed for 5 s; every request should finish
    in under 5 s and /health should answer within 1 s right after."""
    import os
    import subprocess
    import sys
    import time
    from conftest import ROOT, _free_port

    port = _free_port()
    log = open(os.environ.get("PENWELL_SERVER_LOG", "/tmp/penwell-live-server.log"), "a")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1",
                             "--port", str(port), "--workers", "1", "--log-level", "warning"],
                            cwd=ROOT, env=dict(os.environ), stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if httpx.get(base + "/health", timeout=0.5).status_code == 200:
                    break
            except Exception:
                time.sleep(0.1)
        (uid, _), = make_users(1)
        for _ in range(30):
            make_post(uid)
        stop = time.time() + 5
        slowest, codes = [], []

        def client_loop(c, i):
            worst = 0.0
            while time.time() < stop:
                t = time.perf_counter()
                try:
                    codes.append(c.get(f"{base}/?limit=10", timeout=60).status_code)
                except httpx.HTTPError:
                    codes.append(0)
                worst = max(worst, time.perf_counter() - t)
            return worst

        slowest = burst(20, client_loop)
        t = time.perf_counter()
        try:
            health_ok = httpx.get(base + "/health", timeout=1).status_code == 200
        except httpx.HTTPError:
            health_ok = False
        health_s = time.perf_counter() - t
        errors = sum(1 for code in codes if code != 200)
        print(f"\nrequests={len(codes)} errors={errors} slowest={max(slowest):.1f}s health_ok={health_ok}")
        assert max(slowest) < 5 and errors == 0 and health_ok, (
            f"slowest request {max(slowest):.1f}s, {errors} errors, /health answered in 1 s: {health_ok}")
    finally:
        proc.kill()
        proc.wait()
        log.close()
