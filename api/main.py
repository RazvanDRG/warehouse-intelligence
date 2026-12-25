from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import create_async_engine

from adapters.warehouse.identity_client import IdentityClient
from adapters.warehouse.kafka_config import KafkaSettings
from adapters.warehouse.lag import kafka_lag_probe
from adapters.warehouse.twin.map_queries import MapSettings
from api.routers import auth, ops
from api.routers import map as map_routes
from core.config import Settings
from core.health import postgres_check, redis_check
from core.security.token_cache import TokenCache


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Both clients connect lazily, so startup never fails because a dependency is down; /ops/ready reports it.
    engine = create_async_engine(app.state.settings.sqlalchemy_url(), pool_pre_ping=True)
    redis = Redis.from_url(app.state.settings.redis_url)
    app.state.engine = engine
    app.state.readiness_checks = {"postgres": postgres_check(engine), "redis": redis_check(redis)}
    # Kafka is reached only when /ops/ready or /metrics asks; no group set means ingest is not configured.
    app.state.ingest_probe = kafka_lag_probe(KafkaSettings())
    settings = app.state.settings
    identity = IdentityClient(settings.identity_url, settings.identity_timeout_seconds)
    app.state.identity_source = identity
    yield
    await identity.aclose()
    await redis.aclose()
    await engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="Warehouse Intelligence", lifespan=lifespan)
    app.state.settings = settings or Settings()
    app.state.map_settings = MapSettings()
    # One cache per API process (D-039).
    app.state.token_cache = TokenCache()
    app.include_router(ops.router)
    app.include_router(ops.metrics_router)
    app.include_router(auth.router)
    app.include_router(map_routes.router)
    return app


app = create_app()
