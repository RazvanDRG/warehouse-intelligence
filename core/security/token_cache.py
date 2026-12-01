"""Short in-process cache of identities, so not every request asks the identity provider (D-039).

Keys are SHA-256 hashes of the token, never the token. Entries live 60 s; at most 1000 are kept, the oldest
stored is evicted first. Only identities are stored: refusals and errors are never cached, so the caller simply
does not call put for them.
"""

import hashlib
import time
from collections.abc import Callable

from core.security.identity import Identity


def token_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class TokenCache:
    def __init__(
        self,
        ttl_seconds: float = 60.0,
        max_entries: int = 1000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self.clock = clock
        # A dict keeps insertion sequence, so the first key is always the oldest stored.
        self._entries: dict[str, tuple[float, Identity]] = {}

    def get(self, token: str) -> Identity | None:
        key = token_key(token)
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires_at, identity = entry
        if self.clock() >= expires_at:
            del self._entries[key]
            return None
        return identity

    def put(self, token: str, identity: Identity) -> None:
        key = token_key(token)
        # Storing again restarts the TTL and makes the entry the newest.
        self._entries.pop(key, None)
        self._entries[key] = (self.clock() + self.ttl_seconds, identity)
        while len(self._entries) > self.max_entries:
            del self._entries[next(iter(self._entries))]

    def keys(self) -> list[str]:
        return list(self._entries)

    def __len__(self) -> int:
        return len(self._entries)
