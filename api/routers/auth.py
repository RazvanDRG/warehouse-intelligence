"""POST /auth/login: signs a user in with their System 1 account and returns only the access token (D-060).

WI stores nothing: the email and password go to System 1's login, and its refresh token is dropped. Only roles that
can use WI get a token. The password and the token are never logged, and never repeated in an error.
"""

from typing import Annotated, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, ValidationError

from adapters.warehouse.identity_client import LoginLimited, LoginRefused
from core.security.identity import Identity, IdentityUnavailable, TokenRefused

router = APIRouter(prefix="/auth", tags=["auth"])

ROLES = ("admin", "operator")


class LoginSource(Protocol):
    async def login(self, email: str, password: str) -> str: ...

    async def whoami(self, token: str) -> Identity: ...


def get_login_source(request: Request) -> LoginSource:
    return request.app.state.identity_source


class LoginIn(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


class LoginOut(BaseModel):
    access_token: str


async def credentials(request: Request) -> LoginIn:
    """Parsed here because FastAPI's own 422 answer repeats the body, password included."""
    try:
        return LoginIn.model_validate_json(await request.body())
    except ValidationError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="email and password are required") from None


@router.post(
    "/login",
    response_model=LoginOut,
    openapi_extra={
        "requestBody": {"required": True, "content": {"application/json": {"schema": LoginIn.model_json_schema()}}}
    },
)
async def login(
    response: Response,
    body: Annotated[LoginIn, Depends(credentials)],
    source: Annotated[LoginSource, Depends(get_login_source)],
) -> LoginOut:
    try:
        token = await source.login(body.email, body.password)
        identity = await source.whoami(token)
    except LoginRefused:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="wrong email or password") from None
    except LoginLimited as exc:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, detail="too many sign-ins, try again later", headers=headers
        ) from None
    except (IdentityUnavailable, TokenRefused):
        # A token refused right after login means System 1 is not working, not that the user typed something wrong.
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="sign-in unavailable") from None
    if identity.role not in ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not allowed")
    response.headers["Cache-Control"] = "no-store"
    return LoginOut(access_token=token)
