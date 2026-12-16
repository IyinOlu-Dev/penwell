"""Create, read, update and delete posts; drafts; ownership; validation."""
import uuid

import pytest


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


# ---------- create ----------

def test_create_requires_auth(client):
    r = client.post("/posts", json={"title": "Title", "content": "Long enough content", "published": True})
    assert r.status_code == 401


def test_create_returns_full_post(api):
    user, h = api.user()
    r = api.post(h, title="Hello world", content="word " * 440, published=True)
    assert r.status_code == 201
    p = r.json()
    assert p["title"] == "Hello world"
    assert p["user_id"] == user["id"]
    assert p["author"] == user["username"]
    assert p["likes"] == 0 and p["liked_by_me"] is False
    assert p["read_minutes"] == 2          # 440 words / 220 wpm
    assert p["published"] is True


def test_create_defaults_to_draft(api, client):
    _, h = api.user()
    r = client.post("/posts", json={"title": "Draft one", "content": "Draft body text"}, headers=h)
    assert r.status_code == 201
    assert r.json()["published"] is False


@pytest.mark.parametrize("title,ok", [("ab", False), ("abc", True), ("t" * 100, True), ("t" * 101, False)])
def test_title_length_boundaries(api, title, ok):
    _, h = api.user()
    assert (api.post(h, title=title).status_code == 201) == ok


@pytest.mark.parametrize("n,ok", [(9, False), (10, True), (50_000, True), (50_001, False)])
def test_content_length_boundaries(api, n, ok):
    _, h = api.user()
    assert (api.post(h, content="c" * n).status_code == 201) == ok


def test_client_cannot_set_likes_owner_or_id(api, client):
    user, h = api.user()
    other, _ = api.user()
    forced = str(uuid.uuid4())
    r = api.post(h, likes=999, user_id=other["id"], id=forced, created_at="2000-01-01T00:00:00")
    assert r.status_code == 201
    p = r.json()
    assert p["likes"] == 0
    assert p["user_id"] == user["id"]
    assert p["id"] != forced
    assert not p["created_at"].startswith("2000")


def test_unicode_and_html_content_stored_verbatim(api, client):
    _, h = api.user()
    payload = "<script>alert('x')</script> — ünïcødé 😀 ‮ RTL"
    p = api.post(h, title="Unicode <b>title</b>", content=payload).json()
    got = client.get(f"/posts/{p['id']}").json()
    assert got["content"] == payload
    assert got["title"] == "Unicode <b>title</b>"


# ---------- read ----------

def test_get_published_post_anonymously(api, client):
    _, h = api.user()
    p = api.post(h, published=True).json()
    r = client.get(f"/posts/{p['id']}")
    assert r.status_code == 200 and r.json()["id"] == p["id"]


def test_draft_hidden_from_anonymous_and_other_users(api, client):
    _, h = api.user()
    _, h2 = api.user()
    p = api.post(h, published=False).json()
    assert client.get(f"/posts/{p['id']}").status_code == 404
    assert client.get(f"/posts/{p['id']}", headers=h2).status_code == 404
    assert client.get(f"/posts/{p['id']}", headers=h).status_code == 200


def test_drafts_never_appear_in_public_lists(api, client):
    _, h = api.user()
    api.post(h, title="public one", published=True)
    api.post(h, title="secret draft", published=False)
    for path in ["/", "/posts", "/posts?sort=newest", "/posts?sort=most_liked"]:
        titles = [p["title"] for p in client.get(path, headers=h).json()]
        assert "secret draft" not in titles and "public one" in titles


def test_get_missing_post_404(client):
    assert client.get(f"/posts/{uuid.uuid4()}").status_code == 404


@pytest.mark.parametrize("bad", ["not-a-uuid", "123", "' OR 1=1 --", "%00"])
def test_bad_post_id_is_422_not_500(client, bad):
    assert client.get(f"/posts/{bad}").status_code == 422


def test_home_feed_shape(api, client):
    _, h = api.user()
    api.post(h, content="word " * 100, published=True)
    item = client.get("/").json()[0]
    assert set(item) == {"id", "user_id", "author", "title", "created_at", "likes", "liked_by_me", "snippet", "read_minutes"}
    assert "content" not in item
    assert len(item["snippet"]) <= 163


def test_invalid_token_on_public_route_is_treated_as_anonymous(api, client):
    _, h = api.user()
    api.post(h, published=True)
    r = client.get("/", headers={"Authorization": "Bearer garbage.token.here"})
    assert r.status_code == 200 and len(r.json()) == 1


# ---------- update ----------

def test_patch_partial_update(api, client):
    _, h = api.user()
    p = api.post(h, title="Original title", content="Original content", published=False).json()
    r = client.patch(f"/posts/{p['id']}", json={"title": "New title"}, headers=h)
    assert r.status_code == 202
    assert r.json()["title"] == "New title"
    assert r.json()["content"] == "Original content"
    assert r.json()["published"] is False


def test_patch_publish_toggle(api, client):
    _, h = api.user()
    p = api.post(h, published=False).json()
    assert client.patch(f"/posts/{p['id']}", json={"published": True}, headers=h).json()["published"] is True
    assert client.get(f"/posts/{p['id']}").status_code == 200


def test_patch_empty_body_is_noop(api, client):
    _, h = api.user()
    p = api.post(h).json()
    r = client.patch(f"/posts/{p['id']}", json={}, headers=h)
    assert r.status_code == 202 and r.json()["title"] == p["title"]


def test_patch_validation_applies(api, client):
    _, h = api.user()
    p = api.post(h).json()
    assert client.patch(f"/posts/{p['id']}", json={"title": "x"}, headers=h).status_code == 422
    assert client.patch(f"/posts/{p['id']}", json={"content": "short"}, headers=h).status_code == 422


@pytest.mark.parametrize("field", ["title", "content", "published"])
def test_patch_null_values_rejected_not_500(api, client, field):
    _, h = api.user()
    p = api.post(h).json()
    r = client.patch(f"/posts/{p['id']}", json={field: None}, headers=h)
    assert r.status_code < 500, r.text


def test_patch_cannot_change_owner_or_likes(api, client):
    user, h = api.user()
    other, _ = api.user()
    p = api.post(h).json()
    r = client.patch(f"/posts/{p['id']}", json={"user_id": other["id"], "likes": 500}, headers=h)
    assert r.status_code == 202
    assert r.json()["user_id"] == user["id"] and r.json()["likes"] == 0


def test_patch_someone_elses_post_403(api, client):
    _, h = api.user()
    _, h2 = api.user()
    p = api.post(h).json()
    assert client.patch(f"/posts/{p['id']}", json={"title": "Hijacked"}, headers=h2).status_code == 403
    assert client.get(f"/posts/{p['id']}").json()["title"] == p["title"]


def test_patch_missing_post_404(api, client):
    _, h = api.user()
    assert client.patch(f"/posts/{uuid.uuid4()}", json={"title": "Nope nope"}, headers=h).status_code == 404


def test_patch_requires_auth(api, client):
    _, h = api.user()
    p = api.post(h).json()
    assert client.patch(f"/posts/{p['id']}", json={"title": "anon edit"}).status_code == 401


# ---------- delete ----------

def test_delete_own_post(api, client):
    _, h = api.user()
    p = api.post(h).json()
    r = client.delete(f"/posts/{p['id']}", headers=h)
    assert r.status_code == 204 and r.content == b""
    assert client.get(f"/posts/{p['id']}").status_code == 404


def test_delete_someone_elses_post_403(api, client):
    _, h = api.user()
    _, h2 = api.user()
    p = api.post(h).json()
    assert client.delete(f"/posts/{p['id']}", headers=h2).status_code == 403
    assert client.get(f"/posts/{p['id']}").status_code == 200


def test_delete_twice_404(api, client):
    _, h = api.user()
    p = api.post(h).json()
    client.delete(f"/posts/{p['id']}", headers=h)
    assert client.delete(f"/posts/{p['id']}", headers=h).status_code == 404


def test_delete_post_with_likes_cascades(api, client, db):
    from backend.model import LikedModel
    _, h = api.user()
    _, h2 = api.user()
    p = api.post(h).json()
    client.post(f"/post/{p['id']}/like", headers=h2)
    assert client.delete(f"/posts/{p['id']}", headers=h).status_code == 204
    assert db.query(LikedModel).count() == 0


def test_delete_requires_auth(api, client):
    _, h = api.user()
    p = api.post(h).json()
    assert client.delete(f"/posts/{p['id']}").status_code == 401
