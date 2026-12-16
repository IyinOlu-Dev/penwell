"""Registration, login and the /user endpoints."""
import uuid

import pytest


# ---------- registration ----------

def test_register_returns_201_and_hides_password(api):
    r = api.register(username="alice_1", email="alice@example.com")
    assert r.status_code == 201
    body = r.json()
    assert set(body) == {"id", "username", "email", "created_at"}
    assert "password" not in r.text
    uuid.UUID(body["id"])


def test_password_is_stored_hashed(api, db):
    from backend.model import UserModel
    api.register(username="hashme", password="plain-text-pw")
    row = db.query(UserModel).filter_by(username="hashme").one()
    assert row.password != "plain-text-pw"
    assert row.password.startswith("$argon2id$")


@pytest.mark.parametrize("username,ok", [
    ("ab", False), ("abc", True), ("a" * 30, True), ("a" * 31, False),
    ("with space", False), ("dash-and_underscore", True), ("emoji😀", False),
    ("<script>", False), ("robert'); DROP TABLE user_table;--", False),
])
def test_username_rules(api, username, ok):
    r = api.register(username=username, email=f"{uuid.uuid4().hex[:8]}@example.com")
    assert (r.status_code == 201) == ok, r.text
    if not ok:
        assert r.status_code == 422


@pytest.mark.parametrize("pw,ok", [("1234567", False), ("12345678", True), ("x" * 100, True), ("x" * 101, False)])
def test_password_length_rules(api, pw, ok):
    r = api.register(password=pw)
    assert (r.status_code == 201) == ok


@pytest.mark.parametrize("email", ["not-an-email", "a@", "@b.com", "a b@c.com", ""])
def test_invalid_email_rejected(api, email):
    assert api.register(email=email).status_code == 422


def test_duplicate_username_rejected_with_400(api):
    assert api.register(username="dupe_user", email="one@example.com").status_code == 201
    r = api.register(username="dupe_user", email="two@example.com")
    assert r.status_code == 400
    assert r.json()["detail"] == "Username or email already exists"


def test_duplicate_email_rejected_with_400(api):
    assert api.register(username="first_u", email="same@example.com").status_code == 201
    assert api.register(username="second_u", email="same@example.com").status_code == 400


def test_missing_fields_rejected(client):
    assert client.post("/new_user", json={"username": "abc"}).status_code == 422
    assert client.post("/new_user", content=b"not json", headers={"Content-Type": "application/json"}).status_code == 422


def test_extra_fields_cannot_set_id(api, client):
    forced = str(uuid.uuid4())
    r = client.post("/new_user", json={"username": "sneaky", "email": "s@example.com",
                                       "password": "correct-horse-1", "id": forced})
    assert r.status_code == 201
    assert r.json()["id"] != forced


# ---------- login ----------

def test_login_with_username(api):
    api.register(username="loginuser", email="lu@example.com")
    r = api.login("loginuser")
    assert r.status_code == 200
    assert r.json()["token_type"] == "bearer"
    assert r.json()["access_token"].count(".") == 2


def test_login_with_email(api):
    api.register(username="mailuser", email="mail@example.com")
    assert api.login("mail@example.com").status_code == 200


def test_login_wrong_password_401(api):
    api.register(username="wrongpw", email="w@example.com")
    r = api.login("wrongpw", "not-the-password")
    assert r.status_code == 401
    assert r.json()["detail"] == "Invalid credentials"


def test_login_unknown_user_gives_same_error_as_wrong_password(api):
    api.register(username="known_one", email="k@example.com")
    a = api.login("known_one", "wrong-password")
    b = api.login("nobody_here", "wrong-password")
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


@pytest.mark.parametrize("ident", ["' OR '1'='1", "admin'--", "\" OR 1=1 --", "%", "_", "*"])
def test_login_sql_injection_strings_do_not_log_in(api, ident):
    api.register(username="victim", email="victim@example.com")
    assert api.login(ident, "' OR '1'='1").status_code == 401


def test_login_missing_fields(client):
    assert client.post("/login", json={"identifier": "x"}).status_code == 422


# ---------- /user/me and /user/posts ----------

def test_me_requires_auth(client):
    r = client.get("/user/me")
    assert r.status_code == 401
    assert r.headers.get("www-authenticate") == "Bearer"


def test_me_returns_the_signed_in_user(api, client):
    user, h = api.user()
    r = client.get("/user/me", headers=h)
    assert r.status_code == 200
    assert r.json()["id"] == user["id"]


def test_user_posts_lists_drafts_and_published_newest_first(api, client):
    user, h = api.user()
    titles = ["first post", "second post", "third post"]
    for i, t in enumerate(titles):
        api.post(h, title=t, published=bool(i % 2))
    r = client.get(f"/user/posts/{user['id']}", headers=h)
    assert r.status_code == 200
    got = [p["title"] for p in r.json()["posts"]]
    assert got == list(reversed(titles))


def test_user_posts_of_someone_else_is_403(api, client):
    a, ha = api.user()
    b, hb = api.user()
    assert client.get(f"/user/posts/{a['id']}", headers=hb).status_code == 403


def test_user_posts_unknown_user_404(api, client):
    _, h = api.user()
    assert client.get(f"/user/posts/{uuid.uuid4()}", headers=h).status_code == 404


def test_user_posts_requires_auth(api, client):
    a, _ = api.user()
    assert client.get(f"/user/posts/{a['id']}").status_code == 401
