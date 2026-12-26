import { useState } from "react";

import type { Zone } from "../../api/wiApi";
import { count, HEALTH, OPERATOR_COLOR, PICKING_COLOR, SEARCH_COLOR } from "./health";
import { ZoneTooltip } from "./ZoneTooltip";

const PADDING = 20;
const OUTLINE = 10;
/** The chosen operator's frame, inside the outline so both stay visible. */
const FRAME = 6;
const FRAME_INSET = 16;
const TOOLTIP_ID = "zone-tooltip";

function bounds(zones: Zone[]) {
  const x = Math.min(...zones.map((zone) => zone.x)) - PADDING;
  const y = Math.min(...zones.map((zone) => zone.y)) - PADDING;
  const right = Math.max(...zones.map((zone) => zone.x + zone.w)) + PADDING;
  const bottom = Math.max(...zones.map((zone) => zone.y + zone.h)) + PADDING;
  return { x, y, w: right - x, h: bottom - y };
}

/** What the search and the operator filter say about one zone. */
interface Marks {
  match: boolean;
  /** The chosen operator, when this is one of their zones. */
  operatorId: number | null;
}

function describe(zone: Zone, { match, operatorId }: Marks): string {
  const parts = [
    HEALTH[zone.stock_health].label,
    count(zone.product_count, "product"),
    count(zone.active_order_count, "active order"),
  ];
  if (zone.has_picking) {
    parts.push("orders being picked");
  }
  if (match) {
    parts.push("holds a search match");
  }
  if (operatorId !== null) {
    parts.push(`zone of operator ${operatorId}`);
  }
  return `${zone.name}: ${parts.join(", ")}`;
}

function ZoneShape({ zone, marks: { match, operatorId } }: { zone: Zone; marks: Marks }) {
  const inset = OUTLINE / 2;
  const notes = [match && "Search match", operatorId !== null && `Operator ${operatorId}`].filter((note) => note !== false);
  return (
    <>
      <rect
        x={zone.x + inset}
        y={zone.y + inset}
        width={zone.w - OUTLINE}
        height={zone.h - OUTLINE}
        rx={12}
        fill={match ? SEARCH_COLOR : HEALTH[zone.stock_health].fill}
        stroke={zone.has_picking ? PICKING_COLOR : "#8b939c"}
        strokeWidth={zone.has_picking ? OUTLINE : 2}
      />
      {operatorId !== null && (
        <rect
          x={zone.x + FRAME_INSET}
          y={zone.y + FRAME_INSET}
          width={zone.w - 2 * FRAME_INSET}
          height={zone.h - 2 * FRAME_INSET}
          rx={8}
          fill="none"
          stroke={OPERATOR_COLOR}
          strokeWidth={FRAME}
        />
      )}
      <text x={zone.x + 28} y={zone.y + 54} className="zone-name">
        {zone.name}
      </text>
      <text x={zone.x + 28} y={zone.y + 92} className="zone-fact">
        {HEALTH[zone.stock_health].label}
      </text>
      <text x={zone.x + 28} y={zone.y + 124} className="zone-fact">
        {count(zone.active_order_count, "active order")}
      </text>
      {notes.map((note, line) => (
        <text key={note} x={zone.x + 28} y={zone.y + 164 + 32 * line} className="zone-fact zone-note">
          {note}
        </text>
      ))}
    </>
  );
}

interface Props {
  zones: Zone[];
  /** Zones holding a product the search found. */
  matchIds: number[];
  /** The chosen operator and the zones they pick from. */
  operator: { id: number; zoneIds: number[] } | null;
}

export function WarehouseMap({ zones, matchIds, operator }: Props) {
  const marksOf = (zone: Zone): Marks => ({
    match: matchIds.includes(zone.id),
    operatorId: operator?.zoneIds.includes(zone.id) ? operator.id : null,
  });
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
            aria-label={describe(zone, marksOf(zone))}
            aria-describedby={zone.id === activeId ? TOOLTIP_ID : undefined}
            onMouseEnter={() => setActiveId(zone.id)}
            onMouseLeave={close}
            onFocus={() => setActiveId(zone.id)}
            onBlur={close}
            onKeyDown={(event) => event.key === "Escape" && close()}
          >
            <ZoneShape zone={zone} marks={marksOf(zone)} />
          </g>
        ))}
      </svg>
      {active && <ZoneTooltip id={TOOLTIP_ID} zone={active} map={box} />}
    </div>
  );
}
