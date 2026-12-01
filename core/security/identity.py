"""Who is calling: the identity an external identity provider returns for a token (D-038, D-041)."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Identity:
    user_id: str
    role: str


class TokenRefused(Exception):
    """The identity provider says the token is not valid (expired, revoked, unknown)."""


class IdentityUnavailable(Exception):
    """The identity provider could not be asked or gave an answer we cannot use. Access is refused (fail closed)."""


class IdentitySource(Protocol):
    async def whoami(self, token: str) -> Identity:
        """Return the identity for the token, raise TokenRefused or IdentityUnavailable."""
        ...
