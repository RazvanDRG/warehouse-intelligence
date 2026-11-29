import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from adapters.warehouse.lag import LAG_METRIC
from core.health import Check, LagProbe, ingest_status, run_checks
from core.metrics import CONTENT_TYPE, render_metrics

router = APIRouter(prefix="/ops", tags=["ops"])
# GET /metrics sits at the root, where Prometheus looks by default.
metrics_router = APIRouter(tags=["ops"])


def get_readiness_checks(request: Request) -> dict[str, Check]:
    return request.app.state.readiness_checks


def get_ingest_probe(request: Request) -> LagProbe | None:
    return request.app.state.ingest_probe


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(
    request: Request,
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
async def metrics(request: Request, probe: Annotated[LagProbe | None, Depends(get_ingest_probe)]) -> Response:
    settings = request.app.state.settings
    ingest = await ingest_status(probe, settings.ingest_lag_threshold, settings.readiness_timeout_seconds)
    return Response(render_metrics(ingest, LAG_METRIC), media_type=CONTENT_TYPE)
