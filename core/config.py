from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # An explicit DATABASE_URL wins; otherwise the URL is built from the parts, which encodes any password safely.
    database_url: str = ""
    postgres_user: str = "wi"
    postgres_password: str = ""
    postgres_host: str = "localhost"
    postgres_port: int = 5433
    postgres_db: str = "wi"
    redis_url: str = "redis://localhost:6379/0"
    readiness_timeout_seconds: float = 2.0
    # Above this many unread events in total, /ops/ready reports ingest as "lagging" (still ready, D-035).
    ingest_lag_threshold: int = 1000
    # Stock from 1 to this counts as low for a product with no limit of its own (D-058).
    low_stock_threshold: int = Field(default=10, ge=0)
    # The identity provider that checks user tokens at GET /auth/me (D-038); fail closed after the timeout.
    identity_url: str = "http://localhost:8000"
    identity_timeout_seconds: float = 2.0
    # Prometheus sends this as a Bearer token to GET /metrics (D-045); empty means only admins get in.
    metrics_token: str = ""

    def sqlalchemy_url(self) -> str:
        if self.database_url:
            return self.database_url
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password or None,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)
