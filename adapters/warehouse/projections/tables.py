"""Projection tables filled from System 1 events. Schema changes go through an Alembic migration (0003)."""

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, Table, Text

from core.db.tables import metadata

# Current status per order. updated_at is the occurred_at of the event that set it, so an older
# event arriving later does not overwrite it (D-024). Columns no event carries are left out (D-025).
orders_projection = Table(
    "orders_projection",
    metadata,
    Column("order_id", Text, primary_key=True),
    Column("status", Text, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

# One row per event on an order: the audit action, or the event type for stock and pick events (D-026).
order_events_log = Table(
    "order_events_log",
    metadata,
    Column("event_id", Text, primary_key=True),
    Column("order_id", Text, nullable=False),
    Column("action", Text, nullable=False),
    Column("from_status", Text, nullable=True),
    Column("to_status", Text, nullable=True),
    Column("actor_role", Text, nullable=True),
    Column("request_id", Text, nullable=True),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Index("ix_order_events_log_order_time", "order_id", "occurred_at"),
)

# Current stock per product, as System 1 reports it after each reservation or release (D-024).
stock_projection = Table(
    "stock_projection",
    metadata,
    Column("product_id", BigInteger, primary_key=True, autoincrement=False),
    Column("sku", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("stock_qty", Integer, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
