"""The warehouse map: GET /map, /map/zones/{id}, /map/orders/{order_id}, /map/route (architecture section 5, T-010).

Admins and operators get in (D-038). An operator sees only orders assigned to them: zone counts include only their
orders, another operator's order answers 404 and another operator's route 403 (D-049). The route lists the zones
of the operator's active orders by zone id; the nearest-neighbor order comes on Friday. Stock health is worked out
in map_queries, with the default limit from settings (D-058, D-059).
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncEngine

from adapters.warehouse.twin import map_queries
from core.security.auth import require_role
from core.security.identity import Identity

router = APIRouter(prefix="/map", tags=["map"])

ADMIN = "admin"
map_reader = require_role(ADMIN, "operator")


def get_engine(request: Request) -> AsyncEngine:
    return request.app.state.engine


def get_map_settings(request: Request) -> map_queries.MapSettings:
    return request.app.state.map_settings


def visible_operator(identity: Identity) -> int | None:
    """None for an admin (every order); the operator's own System 1 id otherwise."""
    if identity.role == ADMIN:
        return None
    try:
        return int(identity.user_id)
    except ValueError:
        # An id WI cannot compare with assigned_operator_id matches no order.
        return -1


class Shape(BaseModel):
    x: int
    y: int
    w: int
    h: int


class ZoneOut(Shape):
    id: int
    name: str
    category: str
    product_count: int
    active_order_count: int
    stock_health: Literal["empty", "unknown", "ok", "low", "out"]
    has_picking: bool


class MapOut(BaseModel):
    zones: list[ZoneOut]


class ProductOut(BaseModel):
    product_id: int
    sku: str | None
    name: str | None
    stock_qty: int | None
    stock_health: Literal["unknown", "ok", "low", "out"]


class BinOut(Shape):
    id: int
    name: str
    capacity: int
    products: list[ProductOut]


class RackOut(Shape):
    id: int
    name: str
    bins: list[BinOut]


class ZoneDetailOut(Shape):
    id: int
    name: str
    category: str
    racks: list[RackOut]


class OrderLineOut(BaseModel):
    product_id: int
    qty: int
    zone_id: int | None


class OrderOut(BaseModel):
    order_id: str
    status: str
    reference: str | None
    source_company: str | None
    assigned_operator_id: int | None
    items: list[OrderLineOut]
    zone_ids: list[int]


class RouteOut(BaseModel):
    operator_id: int
    method: Literal["unordered"]
    zone_ids: list[int]


Reader = Annotated[Identity, Depends(map_reader)]
Engine = Annotated[AsyncEngine, Depends(get_engine)]
MapConfig = Annotated[map_queries.MapSettings, Depends(get_map_settings)]


@router.get("", response_model=MapOut)
async def warehouse_map(identity: Reader, engine: Engine, config: MapConfig) -> MapOut:
    async with engine.connect() as conn:
        found = await map_queries.zone_summaries(conn, visible_operator(identity), config.low_stock_threshold)
    return MapOut(zones=[ZoneOut.model_validate(zone, from_attributes=True) for zone in found])


@router.get("/zones/{zone_id}", response_model=ZoneDetailOut)
async def zone(zone_id: int, _: Reader, engine: Engine, config: MapConfig) -> ZoneDetailOut:
    async with engine.connect() as conn:
        found = await map_queries.zone_detail(conn, zone_id, config.low_stock_threshold)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="zone not found")
    return ZoneDetailOut.model_validate(found, from_attributes=True)


@router.get("/orders/{order_id}", response_model=OrderOut)
async def order(order_id: str, identity: Reader, engine: Engine) -> OrderOut:
    async with engine.connect() as conn:
        found = await map_queries.order_view(conn, order_id, visible_operator(identity))
    if found is None:
        # Unknown and not yours look the same, so an operator cannot learn which orders exist (D-049).
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="order not found")
    return OrderOut.model_validate(found, from_attributes=True)


@router.get("/route", response_model=RouteOut)
async def route(identity: Reader, engine: Engine, operator_id: Annotated[int, Query()]) -> RouteOut:
    own = visible_operator(identity)
    if own is not None and own != operator_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not allowed")
    async with engine.connect() as conn:
        zone_ids = await map_queries.route_zones(conn, operator_id)
    return RouteOut(operator_id=operator_id, method="unordered", zone_ids=zone_ids)
