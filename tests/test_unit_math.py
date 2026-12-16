"""Unit and property-based tests for the pure helpers.

Hypothesis generates thousands of inputs and checks that mathematical properties
(bounds, monotonicity, idempotence, prefix relations) always hold.
"""
import math
import time
from datetime import datetime, timezone

import pytest
from hypothesis import given, settings, strategies as st, HealthCheck, example

from backend.schema import reading_minutes, make_snippet, WORDS_PER_MINUTE, SNIPPET_LENGTH
from backend.utils import hash_password, verify_password
from backend.oauth import create_access_token, SECRET_KEY
from jose import jwt

words = st.text(alphabet=st.characters(blacklist_categories=("Cs", "Zs", "Cc", "Zl", "Zp")), min_size=1, max_size=12)
texts = st.lists(words, min_size=0, max_size=3000).map(" ".join)
ws = st.sampled_from([" ", "  ", "\n", "\t", " \n "])


# ---------- reading_minutes ----------

@given(st.integers(min_value=0, max_value=200_000))
def test_reading_minutes_is_at_least_one(n):
    assert reading_minutes("w " * n) >= 1


@given(st.integers(min_value=0, max_value=200_000), st.integers(min_value=0, max_value=5_000))
def test_reading_minutes_is_monotone_in_word_count(n, extra):
    assert reading_minutes("w " * n) <= reading_minutes("w " * (n + extra))


@given(st.integers(min_value=110, max_value=500_000))
def test_reading_minutes_rounding_error_at_most_half_a_minute(n):
    # |m - n/220| <= 0.5 whenever the max(1, ...) floor is not active
    m = reading_minutes("w " * n)
    assert abs(m - n / WORDS_PER_MINUTE) <= 0.5 + 1e-12


@given(st.integers(min_value=1, max_value=1000))
def test_reading_minutes_exact_multiples(k):
    assert reading_minutes(" ".join(["w"] * (WORDS_PER_MINUTE * k))) == k


@given(texts, ws)
def test_reading_minutes_ignores_whitespace_style(t, sep):
    assert reading_minutes(t) == reading_minutes(sep.join(t.split(" ")))


# ---------- make_snippet ----------

@given(texts)
@settings(max_examples=500)
def test_snippet_length_bound(t):
    assert len(make_snippet(t)) <= SNIPPET_LENGTH + 3


@given(texts)
@settings(max_examples=500)
def test_short_text_returned_whole_and_normalised(t):
    norm = " ".join(t.split())
    if len(norm) <= SNIPPET_LENGTH:
        assert make_snippet(t) == norm


@given(texts)
@settings(max_examples=500)
def test_long_text_snippet_is_prefix_plus_ellipsis(t):
    norm = " ".join(t.split())
    if len(norm) > SNIPPET_LENGTH:
        s = make_snippet(t)
        assert s.endswith("...")
        assert norm.startswith(s[:-3])


@given(texts)
@settings(max_examples=1000)
def test_snippet_never_cuts_a_word_when_a_space_is_available(t):
    norm = " ".join(t.split())
    if len(norm) > SNIPPET_LENGTH and " " in norm[:SNIPPET_LENGTH]:
        body = make_snippet(t)[:-3]
        # the character right after the kept text must be a word boundary
        assert norm[len(body)] == " "


@given(texts)
@settings(max_examples=2000)
@example("a" * 159 + " " + "b" * 50)       # word ends exactly at the cut
@example(("x" * 9 + " ") * 16 + "tail words here")
def test_snippet_keeps_every_whole_word_that_fits(t):
    """Maximality: no complete word that fits inside 160 chars is dropped."""
    norm = " ".join(t.split())
    if len(norm) > SNIPPET_LENGTH and " " in norm[:SNIPPET_LENGTH]:
        body = make_snippet(t)[:-3]
        # the longest whole-word prefix of norm with length <= 160
        best = max(i for i in range(SNIPPET_LENGTH + 1) if i == len(norm) or norm[i] == " ")
        assert len(body) == best


@given(texts)
def test_snippet_is_idempotent_on_short_text(t):
    s = make_snippet(t)
    if not s.endswith("..."):
        assert make_snippet(s) == s


def test_snippet_single_long_word_is_cut_to_limit():
    s = make_snippet("x" * 500)
    assert s == "x" * SNIPPET_LENGTH + "..."


# ---------- password hashing ----------

@pytest.mark.parametrize("pw", ["correct-horse-1", "pässwörd-ünïcode", "😀" * 10, "a" * 100, " leading and trailing "])
def test_hash_roundtrip(pw):
    h = hash_password(pw)
    assert h.startswith("$argon2id$")
    assert verify_password(pw, h)
    assert not verify_password(pw + "x", h)


def test_hash_is_salted():
    assert hash_password("same-password") != hash_password("same-password")


def test_verify_against_garbage_hash_returns_false():
    assert verify_password("anything", "not-a-hash") is False


# ---------- JWT ----------

def test_token_contains_subject_and_future_expiry():
    tok = create_access_token({"sub": "abc"})
    payload = jwt.decode(tok, SECRET_KEY, algorithms=["HS256"])
    assert payload["sub"] == "abc"
    now = datetime.now(timezone.utc).timestamp()
    assert now < payload["exp"] <= now + 60 * 60


def test_token_header_algorithm_is_hs256():
    tok = create_access_token({"sub": "abc"})
    assert jwt.get_unverified_header(tok)["alg"] == "HS256"


def test_create_token_does_not_mutate_input():
    data = {"sub": "abc"}
    create_access_token(data)
    assert data == {"sub": "abc"}
