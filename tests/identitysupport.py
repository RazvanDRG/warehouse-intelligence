"""A fake identity source for API tests: known tokens map to identities, so no System 1 is needed."""

from fastapi import FastAPI

from core.security.auth import get_identity_source
from core.security.identity import Identity, IdentityUnavailable, TokenRefused

ADMIN_TOKEN = "admin-token"
OPERATOR_TOKEN = "operator-token"
ADMIN = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
OPERATOR = {"Authorization": f"Bearer {OPERATOR_TOKEN}"}


class FakeIdentitySource:
    def __init__(self, down: bool = False) -> None:
        self.down = down
        self.calls: list[str] = []
        self.known = {
            ADMIN_TOKEN: Identity(user_id="1", role="admin"),
            OPERATOR_TOKEN: Identity(user_id="2", role="operator"),
        }

    async def whoami(self, token: str) -> Identity:
        self.calls.append(token)
        if self.down:
            raise IdentityUnavailable("System 1 did not answer")
        if token not in self.known:
            raise TokenRefused("unknown token")
        return self.known[token]


def use_fake_identity(app: FastAPI, source: FakeIdentitySource | None = None) -> FakeIdentitySource:
    source = source or FakeIdentitySource()
    app.dependency_overrides[get_identity_source] = lambda: source
    return source
