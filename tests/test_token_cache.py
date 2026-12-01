"""T-009 AC-1: TokenCache keeps /auth/me answers 60 s, keyed by a hash of the token, at most 1000 entries."""

import hashlib

from core.security.identity import Identity
from core.security.token_cache import TokenCache


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


ADMIN = Identity(user_id="1", role="admin")


def test_returns_a_stored_identity_within_the_ttl():
    clock = Clock()
    cache = TokenCache(clock=clock)
    cache.put("token-a", ADMIN)
    clock.now += 59.9
    assert cache.get("token-a") == ADMIN


def test_expires_after_60_seconds():
    clock = Clock()
    cache = TokenCache(clock=clock)
    cache.put("token-a", ADMIN)
    clock.now += 60
    assert cache.get("token-a") is None
    assert len(cache) == 0


def test_unknown_token_is_a_miss():
    assert TokenCache().get("never-seen") is None


def test_keys_are_hashes_never_the_raw_token():
    cache = TokenCache()
    cache.put("raw-secret-token", ADMIN)
    assert "raw-secret-token" not in cache.keys()
    assert hashlib.sha256(b"raw-secret-token").hexdigest() in cache.keys()


def test_holds_at_most_1000_entries_and_evicts_the_oldest():
    cache = TokenCache()
    for i in range(1001):
        cache.put(f"token-{i}", Identity(user_id=str(i), role="operator"))
    assert len(cache) == 1000
    assert cache.get("token-0") is None
    assert cache.get("token-1") == Identity(user_id="1", role="operator")
    assert cache.get("token-1000") == Identity(user_id="1000", role="operator")


def test_storing_the_same_token_again_does_not_grow_the_cache():
    cache = TokenCache(max_entries=2)
    cache.put("token-a", ADMIN)
    cache.put("token-a", ADMIN)
    cache.put("token-b", ADMIN)
    assert len(cache) == 2
    assert cache.get("token-a") == ADMIN
