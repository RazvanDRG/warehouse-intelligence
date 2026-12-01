import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from adapters.warehouse.lag import LAG_METRIC
from core.health import Check, LagProbe, ingest_status, run_checks
from core.metrics import CONTENT_TYPE, render_metrics
from core.security.auth import current_identity, get_identity_source, get_token_cache, is_scrape_token, require_role
from core.security.identity import Identity, IdentitySource
from core.security.token_cache import TokenCache

router = APIRouter(prefix="/ops", tags=["ops"])
# GET /metrics sits at the root, where Prometheus looks by default.
metrics_router = APIRouter(tags=["ops"])


def get_readiness_checks(request: Request) -> dict[str, Check]:
    return request.app.state.readiness_checks


def get_ingest_probe(request: Request) -> LagProbe | None:
    return request.app.state.ingest_probe


async def admin_or_scrape_token(
    request: Request,
    source: Annotated[IdentitySource, Depends(get_identity_source)],
    cache: Annotated[TokenCache, Depends(get_token_cache)],
) -> None:
    # Prometheus has no System 1 user: it gets in with METRICS_TOKEN; everyone else must be an admin (D-045).
    if is_scrape_token(request, request.app.state.settings.metrics_token):
        return
    await require_admin(await current_identity(request, source, cache))


require_admin = require_role("admin")


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(
    request: Request,
    _: Annotated[Identity, Depends(require_admin)],
    checks: Annotated[dict[str, Check], Depends(get_readiness_checks)],
    probe: Annotated[LagProbe | None, Depends(get_ingest_probe)],
) -> JSONResponse:
    settings = request.app.state.settings
    results, ingest = await asyncio.gather(
        run_checks(checks, settings.readiness_timeout_seconds),
        ingest_status(probe, settings.ingest_lag_threshold, settings.readiness_timeout_seconds),
    )
    # Ingest is reported only: Postgres and Redis decide readiness (D-035).
    is_ready = all(status == "ok" for status in results.values())
    return JSONResponse(
        status_code=200 if is_ready else 503,
        content={"status": "ready" if is_ready else "not_ready", "checks": results, "ingest": ingest.summary()},
    )


@metrics_router.get("/metrics")
async def metrics(
    request: Request,
    _: Annotated[None, Depends(admin_or_scrape_token)],
    probe: Annotated[LagProbe | None, Depends(get_ingest_probe)],
) -> Response:
    settings = request.app.state.settings
    ingest = await ingest_status(probe, settings.ingest_lag_threshold, settings.readiness_timeout_seconds)
    return Response(render_metrics(ingest, LAG_METRIC), media_type=CONTENT_TYPE)
