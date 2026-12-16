"""Authentication, token handling, CORS and side channels.

The timing test is statistical: it measures login latency for a real account
(wrong password) and for an account that does not exist, then runs a
Mann-Whitney U test. A tiny p-value means an attacker can tell which usernames
exist just by timing /login.
"""
import base64
import json
import statistics
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from jose import jwt
from scipy import stats
from sqlalchemy import text

from backend.database import engine
from backend.oauth import SECRET_KEY


def b64(obj):
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


def bearer(tok):
    return {"Authorization": f"Bearer {tok}"}


# ---------- forged and broken tokens ----------

def test_alg_none_token_rejected(api, client):
    user, _ = api.user()
    tok = f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64({'sub': user['id'], 'exp': 9999999999})}."
    assert client.get("/user/me", headers=bearer(tok)).status_code == 401


def test_token_signed_with_wrong_key_rejected(api, client):
    user, _ = api.user()
    tok = jwt.encode({"sub": user["id"], "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                     "not-the-real-secret", algorithm="HS256")
    assert client.get("/user/me", headers=bearer(tok)).status_code == 401


def test_expired_token_rejected(api, client):
    user, _ = api.user()
    tok = jwt.encode({"sub": user["id"], "exp": datetime.now(timezone.utc) - timedelta(seconds=1)},
                     SECRET_KEY, algorithm="HS256")
    assert client.get("/user/me", headers=bearer(tok)).status_code == 401


def test_token_without_sub_rejected(client):
    tok = jwt.encode({"exp": datetime.now(timezone.utc) + timedelta(minutes=5)}, SECRET_KEY, algorithm="HS256")
    assert client.get("/user/me", headers=bearer(tok)).status_code == 401


@pytest.mark.parametrize("sub", ["not-a-uuid", "", "123", "'; DROP TABLE user_table;--"])
def test_token_with_malformed_sub_is_401_not_500(client, sub):
    tok = jwt.encode({"sub": sub, "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                     SECRET_KEY, algorithm="HS256")
    assert client.get("/user/me", headers=bearer(tok)).status_code == 401


def test_tampered_payload_rejected(api, client):
    a, ha = api.user()
    b, _ = api.user()
    head, _, sig = ha["Authorization"].split()[1].split(".")
    forged = f"{head}.{b64({'sub': b['id'], 'exp': 9999999999})}.{sig}"
    assert client.get("/user/me", headers=bearer(forged)).status_code == 401


def test_token_of_deleted_user_rejected(api, client):
    user, h = api.user()
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM user_table WHERE id = :i"), {"i": user["id"]})
    assert client.get("/user/me", headers=h).status_code == 401


@pytest.mark.parametrize("header", ["Bearer", "Bearer ", "Basic dXNlcjpwYXNz", "bearer x.y.z", "Token abc"])
def test_malformed_authorization_header(client, header):
    assert client.get("/user/me", headers={"Authorization": header}).status_code == 401


def test_huge_password_on_login_is_rejected_quickly(api, client):
    api.register(username="bigpw", email="bigpw@example.com")
    t = time.perf_counter()
    r = api.login("bigpw", "x" * 1_000_000)
    assert r.status_code == 401
    assert time.perf_counter() - t < 2.0


# ---------- CORS ----------

def test_cors_allows_configured_origin(client):
    r = client.get("/", headers={"Origin": "https://penwell.olucodes.com"})
    assert r.headers.get("access-control-allow-origin") == "https://penwell.olucodes.com"


def test_cors_blocks_other_origins(client):
    r = client.get("/", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_cors_preflight_from_other_origin_refused(client):
    r = client.options("/posts", headers={"Origin": "https://evil.example",
                                          "Access-Control-Request-Method": "POST"})
    assert r.status_code == 400


def test_cors_does_not_allow_credentials_wildcard(client):
    r = client.get("/", headers={"Origin": "https://penwell.olucodes.com"})
    assert r.headers.get("access-control-allow-origin") != "*"


# ---------- side channels and abuse ----------

def test_login_timing_does_not_reveal_which_usernames_exist(api, client):
    """Mann-Whitney U on 60 interleaved timings per group; fails if p < 0.01."""
    api.register(username="timing_real", email="timing@example.com")
    real, fake = [], []
    for i in range(60):
        for name, bucket in (("timing_real", real), (f"ghost_{i}", fake)):
            t = time.perf_counter()
            r = api.login(name, "definitely-wrong")
            bucket.append((time.perf_counter() - t) * 1000)
            assert r.status_code == 401
    u, p = stats.mannwhitneyu(real, fake, alternative="two-sided")
    ratio = statistics.median(real) / statistics.median(fake)
    print(f"\nmedian real={statistics.median(real):.2f}ms fake={statistics.median(fake):.2f}ms "
          f"ratio={ratio:.1f}x U={u:.0f} p={p:.2e}")
    assert p >= 0.01, f"existing accounts are {ratio:.1f}x slower to reject (p={p:.1e})"


def test_repeated_failed_logins_are_rate_limited(api, client):
    """The frontend has a message for HTTP 429; this checks the API ever sends one.
    In production Caddy may add this, so a failure here is about the app alone."""
    api.register(username="bruteforce", email="bf@example.com")
    codes = [api.login("bruteforce", f"guess-{i}").status_code for i in range(30)]
    assert 429 in codes, f"30 wrong passwords in a row, codes seen: {sorted(set(codes))}"
