"""FastAPI guards: require_role checks the bearer token with the identity source (D-038, D-039).

No token or a refused token is 401, a wrong role 403, an identity source that cannot answer 503: an outage never
lets anyone in. Error details stay in the server, never in the response.
"""

import hmac
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from core.security.identity import Identity, IdentitySource, IdentityUnavailable, TokenRefused
from core.security.token_cache import TokenCache

UNAUTHORIZED = HTTPException(
    status.HTTP_401_UNAUTHORIZED, detail="not authenticated", headers={"WWW-Authenticate": "Bearer"}
)


def get_identity_source(request: Request) -> IdentitySource:
    return request.app.state.identity_source


def get_token_cache(request: Request) -> TokenCache:
    return request.app.state.token_cache


def bearer_token(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        return None
    return token


async def current_identity(
    request: Request,
    source: Annotated[IdentitySource, Depends(get_identity_source)],
    cache: Annotated[TokenCache, Depends(get_token_cache)],
) -> Identity:
    token = bearer_token(request)
    if token is None:
        raise UNAUTHORIZED
    identity = cache.get(token)
    if identity is not None:
        return identity
    try:
        identity = await source.whoami(token)
    except TokenRefused:
        raise UNAUTHORIZED from None
    except IdentityUnavailable:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="identity check unavailable") from None
    cache.put(token, identity)
    return identity


def require_role(*roles: str) -> Callable[..., Awaitable[Identity]]:
    allowed = frozenset(roles)

    async def dependency(identity: Annotated[Identity, Depends(current_identity)]) -> Identity:
        if identity.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not allowed")
        return identity

    return dependency


def is_scrape_token(request: Request, expected: str) -> bool:
    """True when the bearer token equals the configured scrape token. An empty setting never matches (D-045)."""
    token = bearer_token(request)
    if not expected or token is None:
        return False
    return hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))
