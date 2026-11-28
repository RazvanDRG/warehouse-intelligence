"""Write System 1 events into the projection tables (D-023 to D-028).

project(event, writer) is the handler for every wms.* topic. It checks the payload first, so a broken
one writes nothing, then adds the order history row and updates the current rows. An older event never
overwrites a newer current row: the update runs only when its occurred_at is newer (D-024).
Payload fields come from System 1's README and orders_service.write_order_audit_event, and the
architecture document section 4.
"""

from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr, ValidationError
from sqlalchemy.dialects.postgresql import insert

from adapters.warehouse.projections.tables import order_events_log, orders_projection, stock_projection
from core.deadletter import PermanentError
from core.events import Event
from core.idempotency import Writer

AUDIT = "wms.order.audit"
STOCK_RESERVED = "wms.stock.reserved"
STOCK_RELEASED = "wms.stock.released"
PICK_COMPLETED = "wms.pick.completed"

# System 1 writes str(OrderStatus.NEW), which is "OrderStatus.NEW" (D-023).
STATUS_PREFIX = "OrderStatus."


class PayloadError(PermanentError):
    """The envelope is fine but the payload is not what System 1 sends: dead-lettered at once (D-027)."""


class UnknownEventType(PermanentError):
    """An event_type WI has no handler for: dead-lettered, so it can be replayed later (D-028)."""


class _Payload(BaseModel):
    # Fields System 1 may add later are ignored.
    model_config = ConfigDict(extra="ignore")


class AuditPayload(_Payload):
    # System 1 always writes these four keys; the statuses and the role may be null.
    action: StrictStr
    from_status: StrictStr | None
    to_status: StrictStr | None
    actor_role: StrictStr | None


class StockLine(_Payload):
    product_id: StrictInt
    sku: StrictStr
    name: StrictStr
    stock_qty: StrictInt


class StockPayload(_Payload):
    products: list[StockLine]


class PickItem(_Payload):
    product_id: StrictInt
    qty: StrictInt


class PickPayload(_Payload):
    items: list[PickItem]


PayloadModel = TypeVar("PayloadModel", bound=_Payload)


def normalize_status(value: str | None) -> str | None:
    """'OrderStatus.NEW' -> 'NEW'; a plain name, or anything else, is kept as sent (D-023)."""
    if value is not None and value.startswith(STATUS_PREFIX) and len(value) > len(STATUS_PREFIX):
        return value[len(STATUS_PREFIX) :]
    return value


def _parse(model: type[PayloadModel], event: Event) -> PayloadModel:
    try:
        return model.model_validate(event.payload)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'payload'}: {e['msg']}" for e in exc.errors())
        raise PayloadError(f"{event.type} event {event.event_id}: invalid payload: {problems}") from None


def _history(event: Event, action: str, **statuses: Any):
    return insert(order_events_log).values(
        event_id=event.event_id,
        order_id=event.entity,
        action=action,
        from_status=statuses.get("from_status"),
        to_status=statuses.get("to_status"),
        actor_role=statuses.get("actor_role"),
        request_id=event.metadata.get("request_id"),
        occurred_at=event.occurred_at,
    )


async def _audit(event: Event, writer: Writer) -> None:
    payload = _parse(AuditPayload, event)
    to_status = normalize_status(payload.to_status)
    await writer.execute(
        _history(
            event,
            payload.action,
            from_status=normalize_status(payload.from_status),
            to_status=to_status,
            actor_role=payload.actor_role,
        )
    )
    if to_status is None:
        return
    statement = insert(orders_projection).values(order_id=event.entity, status=to_status, updated_at=event.occurred_at)
    await writer.execute(
        statement.on_conflict_do_update(
            index_elements=[orders_projection.c.order_id],
            set_={"status": statement.excluded.status, "updated_at": statement.excluded.updated_at},
            where=orders_projection.c.updated_at < statement.excluded.updated_at,
        )
    )


async def _stock(event: Event, writer: Writer) -> None:
    payload = _parse(StockPayload, event)
    await writer.execute(_history(event, event.type))
    # One row per product: Postgres refuses to update the same row twice in one statement.
    lines = {line.product_id: line for line in payload.products}
    if not lines:
        return
    statement = insert(stock_projection).values(
        [
            {
                "product_id": line.product_id,
                "sku": line.sku,
                "name": line.name,
                "stock_qty": line.stock_qty,
                "updated_at": event.occurred_at,
            }
            for line in lines.values()
        ]
    )
    await writer.execute(
        statement.on_conflict_do_update(
            index_elements=[stock_projection.c.product_id],
            set_={
                "sku": statement.excluded.sku,
                "name": statement.excluded.name,
                "stock_qty": statement.excluded.stock_qty,
                "updated_at": statement.excluded.updated_at,
            },
            where=stock_projection.c.updated_at < statement.excluded.updated_at,
        )
    )


async def _pick(event: Event, writer: Writer) -> None:
    # Stock drops at reservation, and PICKED arrives through wms.order.audit: only history here (D-026).
    _parse(PickPayload, event)
    await writer.execute(_history(event, event.type))


HANDLERS: dict[str, Callable[[Event, Writer], Awaitable[None]]] = {
    AUDIT: _audit,
    STOCK_RESERVED: _stock,
    STOCK_RELEASED: _stock,
    PICK_COMPLETED: _pick,
}


async def project(event: Event, writer: Writer) -> None:
    handler = HANDLERS.get(event.type)
    if handler is None:
        raise UnknownEventType(f"no projection for event type {event.type!r} (event {event.event_id})")
    await handler(event, writer)
