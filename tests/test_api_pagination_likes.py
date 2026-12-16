"""Pagination and likes, checked as mathematical invariants.

Pagination: for any page size L and N published posts, walking the pages must
partition the set (every post exactly once, ceil(N/L) pages, X-Has-More true on
all pages but the last) and keep a strict total order.

Likes: the stored counter must always equal the number of rows in the likes table,
and toggling k times leaves the post liked iff k is odd.
"""
import math
import uuid

import pytest
from hypothesis import given, settings, strategies as st, HealthCheck
from sqlalchemy import text

from backend.database import engine
from backend.utils import hash_password

FAST_HASH = hash_password("correct-horse-1")


def seed_posts(n_published, n_drafts=0, likes=None):
    """Insert posts straight into the DB (fast). likes: list of like counts per published post."""
    with engine.begin() as conn:
        uid = uuid.uuid4()
        conn.execute(text("INSERT INTO user_table (id, username, email, password) VALUES (:i,:u,:e,:p)"),
                     {"i": uid, "u": f"seed_{uid.hex[:8]}", "e": f"{uid.hex[:8]}@seed.dev", "p": FAST_HASH})
        ids = []
        for i in range(n_published + n_drafts):
            pid = uuid.uuid4()
            ids.append(pid)
            conn.execute(text(
                "INSERT INTO post_table (id, title, content, published, likes, user_id, created_at) "
                "VALUES (:i, :t, :c, :p, :l, :u, now() - make_interval(secs => :s))"),
                {"i": pid, "t": f"post {i}", "c": "content " * 20, "p": i < n_published,
                 "l": (likes[i] if likes and i < n_published else 0), "u": uid, "s": i % 7})
    return ids


def walk(client, path, limit):
    seen, pages, flags = [], 0, []
    offset = 0
    while True:
        r = client.get(path, params={"limit": limit, "offset": offset})
        assert r.status_code == 200
        batch = r.json()
        pages += 1
        flags.append(r.headers["X-Has-More"])
        seen.extend(batch)
        if r.headers["X-Has-More"] != "true":
            break
        offset += len(batch)   # step by what the server returned (it caps pages at 50)
        assert pages < 10_000
    return seen, pages, flags


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(n=st.integers(0, 120), drafts=st.integers(0, 15), limit=st.integers(1, 60),
       path=st.sampled_from(["/", "/posts?sort=newest", "/posts?sort=most_liked"]))
def test_pages_partition_the_published_set(client, n, drafts, limit, path):
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE likes, post_table, user_table CASCADE"))
    likes = [(i * 7919) % 13 for i in range(n)]   # deterministic ties in like counts
    seed_posts(n, drafts, likes)
    eff = min(limit, 50)
    seen, pages, flags = walk(client, path, limit)
    ids = [p["id"] for p in seen]
    assert len(ids) == n                       # nothing lost
    assert len(set(ids)) == n                  # nothing repeated
    assert pages == max(1, math.ceil(n / eff))  # exactly ceil(N/L) requests, never an empty extra page
    assert flags[-1] == "false" and all(f == "true" for f in flags[:-1])


def test_newest_order_is_non_increasing(client):
    seed_posts(40)
    items = client.get("/", params={"limit": 50}).json()
    ts = [p["created_at"] for p in items]
    assert ts == sorted(ts, reverse=True)


def test_most_liked_order_is_non_increasing(client):
    seed_posts(40, likes=[(i * 31) % 17 for i in range(40)])
    items = client.get("/posts", params={"limit": 50, "sort": "most_liked"}).json()
    likes = [p["likes"] for p in items]
    assert likes == sorted(likes, reverse=True)


def test_default_sort_of_posts_is_most_liked(client):
    seed_posts(20, likes=list(range(20)))
    likes = [p["likes"] for p in client.get("/posts").json()]
    assert likes == sorted(likes, reverse=True)


@pytest.mark.parametrize("limit,expected", [(1, 1), (10, 10), (50, 50), (51, 50), (10_000, 50)])
def test_limit_is_capped_at_50(client, limit, expected):
    seed_posts(60)
    assert len(client.get("/", params={"limit": limit}).json()) == expected


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": -1}, {"offset": -1}, {"limit": "ten"}, {"sort": "random"}])
def test_bad_paging_params_are_422(client, params):
    path = "/posts" if "sort" in params else "/"
    assert client.get(path, params=params).status_code == 422


def test_offset_past_end_returns_empty_page(client):
    seed_posts(5)
    r = client.get("/", params={"offset": 1000})
    assert r.status_code == 200 and r.json() == [] and r.headers["X-Has-More"] == "false"


@pytest.mark.parametrize("offset", [2**31, 2**63 - 1, 2**63, 10**20])
def test_huge_offset_is_not_a_server_error(client, offset):
    seed_posts(3)
    assert client.get("/", params={"offset": offset}).status_code < 500


def test_has_more_header_is_exposed_to_browsers(client):
    r = client.get("/", headers={"Origin": "http://localhost:5500"})
    assert "x-has-more" in r.headers.get("access-control-expose-headers", "").lower()


# ---------- likes ----------

def like(client, pid, h):
    return client.post(f"/post/{pid}/like", headers=h)


def like_rows(pid):
    with engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM likes WHERE post_id = :p"), {"p": pid}).scalar()


def test_like_then_unlike(api, client):
    _, h = api.user()
    _, h2 = api.user()
    p = api.post(h).json()
    assert like(client, p["id"], h2).json()["detail"] == "Post liked successfully"
    got = client.get(f"/posts/{p['id']}", headers=h2).json()
    assert got["likes"] == 1 and got["liked_by_me"] is True
    assert like(client, p["id"], h2).json()["detail"] == "Post Successfully un-liked"
    got = client.get(f"/posts/{p['id']}", headers=h2).json()
    assert got["likes"] == 0 and got["liked_by_me"] is False


@pytest.mark.parametrize("k", [1, 2, 3, 4, 7, 10])
def test_toggle_parity(api, client, k):
    _, h = api.user()
    p = api.post(h).json()
    for _ in range(k):
        like(client, p["id"], h)
    got = client.get(f"/posts/{p['id']}", headers=h).json()
    assert got["likes"] == k % 2 and got["liked_by_me"] == bool(k % 2)


def test_counter_equals_like_rows_after_random_sequence(api, client):
    import random
    rng = random.Random(1234)
    users = [api.user()[1] for _ in range(6)]
    p = api.post(users[0]).json()
    for _ in range(60):
        like(client, p["id"], rng.choice(users))
        assert client.get(f"/posts/{p['id']}").json()["likes"] == like_rows(p["id"])


def test_liked_by_me_is_per_user(api, client):
    _, h = api.user()
    _, h2 = api.user()
    p = api.post(h).json()
    like(client, p["id"], h2)
    assert client.get(f"/posts/{p['id']}", headers=h2).json()["liked_by_me"] is True
    assert client.get(f"/posts/{p['id']}", headers=h).json()["liked_by_me"] is False
    assert client.get(f"/posts/{p['id']}").json()["liked_by_me"] is False
    feed = {x["id"]: x for x in client.get("/", headers=h2).json()}
    assert feed[p["id"]]["liked_by_me"] is True


def test_like_requires_auth(api, client):
    _, h = api.user()
    p = api.post(h).json()
    assert client.post(f"/post/{p['id']}/like").status_code == 401


def test_like_missing_post_404(api, client):
    _, h = api.user()
    assert like(client, uuid.uuid4(), h).status_code == 404


def test_cannot_like_someone_elses_draft(api, client):
    _, h = api.user()
    _, h2 = api.user()
    p = api.post(h, published=False).json()
    assert like(client, p["id"], h2).status_code == 404
    assert like_rows(p["id"]) == 0


def test_owner_can_like_own_draft(api, client):
    _, h = api.user()
    p = api.post(h, published=False).json()
    assert like(client, p["id"], h).status_code == 200


def test_likes_survive_unpublish_and_republish(api, client):
    _, h = api.user()
    _, h2 = api.user()
    p = api.post(h).json()
    like(client, p["id"], h2)
    client.patch(f"/posts/{p['id']}", json={"published": False}, headers=h)
    client.patch(f"/posts/{p['id']}", json={"published": True}, headers=h)
    assert client.get(f"/posts/{p['id']}").json()["likes"] == 1 == like_rows(p["id"])
