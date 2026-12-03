"""Projection tables filled from System 1 events. Schema changes go through an Alembic migration (0003)."""

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, Table, Text

from core.db.tables import metadata

# Current status per order. updated_at is the time of the newest event or order read that set the status, so an
# older one arriving later does not overwrite it (D-024, D-048). Events carry only the status (D-025); the order sync
# fills source_company, reference and assigned_operator_id from System 1's order reads (migration 0005, D-046).
orders_projection = Table(
    "orders_projection",
    metadata,
    Column("order_id", Text, primary_key=True),
    Column("status", Text, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("source_company", Text, nullable=True),
    Column("reference", Text, nullable=True),
    Column("assigned_operator_id", BigInteger, nullable=True),
    Index("ix_orders_projection_operator", "assigned_operator_id"),
)

# One row per sync: the newest System 1 updated_at it has fully read; moves only after a run with no errors (D-050).
sync_state = Table(
    "sync_state",
    metadata,
    Column("name", Text, primary_key=True),
    Column("last_updated_at", DateTime(timezone=True), nullable=False),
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
