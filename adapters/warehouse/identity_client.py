"""Asks System 1 who a token belongs to: GET /auth/me (architecture section 4, D-038).

WI keeps only id and role from the answer (D-041); email and names are dropped, WI holds no personal data.
401 or 403 means the token is refused; anything else that is not a usable 200 means System 1 is unavailable,
and the caller refuses access (fail closed, D-039). The token is never logged.

login() passes a user's email and password to POST /auth/login and keeps only the access token (D-060). Neither the
password nor the answer is ever logged or put in an error.
"""

import httpx

from core.security.identity import Identity, IdentityUnavailable, TokenRefused


class LoginRefused(Exception):
    """System 1 does not accept this email and password."""


class LoginLimited(Exception):
    """System 1 refuses more logins for now; retry_after is the wait in seconds, when it says one."""

    def __init__(self, retry_after: int | None):
        super().__init__("too many logins")
        self.retry_after = retry_after


class IdentityClient:
    def __init__(self, base_url: str, timeout_seconds: float, transport: httpx.AsyncBaseTransport | None = None):
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout_seconds, transport=transport)

    async def whoami(self, token: str) -> Identity:
        try:
            response = await self._http.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as exc:
            raise IdentityUnavailable(f"/auth/me failed: {type(exc).__name__}") from None
        if response.status_code in (401, 403):
            raise TokenRefused(f"/auth/me answered {response.status_code}")
        if response.status_code != 200:
            raise IdentityUnavailable(f"/auth/me answered {response.status_code}")
        try:
            body = response.json()
        except ValueError:
            raise IdentityUnavailable("/auth/me answer is not JSON") from None
        if not isinstance(body, dict):
            raise IdentityUnavailable("/auth/me answer is not an object")
        user_id, role = body.get("id"), body.get("role")
        if user_id is None or user_id == "" or not isinstance(role, str) or not role:
            raise IdentityUnavailable("/auth/me answer has no id or role")
        return Identity(user_id=str(user_id), role=role)

    async def login(self, email: str, password: str) -> str:
        """The access token for these credentials; System 1's refresh token is dropped (D-060)."""
        try:
            response = await self._http.post("/auth/login", json={"email": email, "password": password})
        except httpx.HTTPError as exc:
            raise IdentityUnavailable(f"/auth/login failed: {type(exc).__name__}") from None
        # 422: System 1 refuses a badly formed email or a password of the wrong length before checking them.
        if response.status_code in (401, 403, 422):
            raise LoginRefused(f"/auth/login answered {response.status_code}")
        if response.status_code == 429:
            wait = response.headers.get("retry-after", "")
            raise LoginLimited(int(wait) if wait.isascii() and wait.isdigit() else None)
        if response.status_code != 200:
            raise IdentityUnavailable(f"/auth/login answered {response.status_code}")
        try:
            body = response.json()
        except ValueError:
            raise IdentityUnavailable("/auth/login answer is not JSON") from None
        token = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            raise IdentityUnavailable("/auth/login answer has no access token")
        return token

    async def aclose(self) -> None:
        await self._http.aclose()
