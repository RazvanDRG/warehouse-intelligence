import { useState } from "react";

import type { Zone } from "../../api/wiApi";
import { count, HEALTH, PICKING_COLOR } from "./health";
import { ZoneTooltip } from "./ZoneTooltip";

const PADDING = 20;
const OUTLINE = 10;
const TOOLTIP_ID = "zone-tooltip";

function bounds(zones: Zone[]) {
  const x = Math.min(...zones.map((zone) => zone.x)) - PADDING;
  const y = Math.min(...zones.map((zone) => zone.y)) - PADDING;
  const right = Math.max(...zones.map((zone) => zone.x + zone.w)) + PADDING;
  const bottom = Math.max(...zones.map((zone) => zone.y + zone.h)) + PADDING;
  return { x, y, w: right - x, h: bottom - y };
}

function describe(zone: Zone): string {
  const parts = [
    HEALTH[zone.stock_health].label,
    count(zone.product_count, "product"),
    count(zone.active_order_count, "active order"),
  ];
  if (zone.has_picking) {
    parts.push("orders being picked");
  }
  return `${zone.name}: ${parts.join(", ")}`;
}

function ZoneShape({ zone }: { zone: Zone }) {
  const inset = OUTLINE / 2;
  return (
    <>
      <rect
        x={zone.x + inset}
        y={zone.y + inset}
        width={zone.w - OUTLINE}
        height={zone.h - OUTLINE}
        rx={12}
        fill={HEALTH[zone.stock_health].fill}
        stroke={zone.has_picking ? PICKING_COLOR : "#8b939c"}
        strokeWidth={zone.has_picking ? OUTLINE : 2}
      />
      <text x={zone.x + 28} y={zone.y + 54} className="zone-name">
        {zone.name}
      </text>
      <text x={zone.x + 28} y={zone.y + 92} className="zone-fact">
        {HEALTH[zone.stock_health].label}
      </text>
      <text x={zone.x + 28} y={zone.y + 124} className="zone-fact">
        {count(zone.active_order_count, "active order")}
      </text>
    </>
  );
}

export function WarehouseMap({ zones }: { zones: Zone[] }) {
  const [activeId, setActiveId] = useState<number | null>(null);
  const active = zones.find((zone) => zone.id === activeId);
  const box = bounds(zones);
  const close = () => setActiveId(null);

  return (
    <div className="map">
      <svg viewBox={`${box.x} ${box.y} ${box.w} ${box.h}`} role="group" aria-label="Warehouse zones">
        {zones.map((zone) => (
          <g
            key={zone.id}
            className="zone"
            role="img"
            tabIndex={0}
            aria-label={describe(zone)}
            aria-describedby={zone.id === activeId ? TOOLTIP_ID : undefined}
            onMouseEnter={() => setActiveId(zone.id)}
            onMouseLeave={close}
            onFocus={() => setActiveId(zone.id)}
            onBlur={close}
            onKeyDown={(event) => event.key === "Escape" && close()}
          >
            <ZoneShape zone={zone} />
          </g>
        ))}
      </svg>
      {active && <ZoneTooltip id={TOOLTIP_ID} zone={active} map={box} />}
    </div>
  );
}
