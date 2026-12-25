import type { CSSProperties } from "react";

import { useGetZoneQuery, type Product, type Zone } from "../../api/wiApi";
import { byWorstFirst, count, HEALTH } from "./health";

/** A tooltip cannot be scrolled, so it lists the worst products and says how many are left out. */
export const SHOWN = 8;
/** Seconds before a zone's products are read again on the next hover. */
const FRESH_FOR = 15;

interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Beside the zone, on the side with more room, and never past the top or bottom of the map. */
function position(zone: Zone, map: Box): CSSProperties {
  const percent = (part: number, whole: number) => `${(part / whole) * 100}%`;
  const onLeft = zone.x + zone.w / 2 < map.x + map.w / 2;
  const onTop = zone.y + zone.h / 2 < map.y + map.h / 2;
  return {
    ...(onLeft
      ? { left: percent(zone.x + zone.w - map.x, map.w) }
      : { right: percent(map.x + map.w - zone.x, map.w) }),
    ...(onTop ? { top: percent(zone.y - map.y, map.h) } : { bottom: percent(map.y + map.h - zone.y - zone.h, map.h) }),
  };
}

function ProductRow({ product }: { product: Product }) {
  const { label } = HEALTH[product.stock_health];
  return (
    <li>
      <span className="swatch" style={{ background: HEALTH[product.stock_health].fill }} />
      <span className="product">{product.name ?? product.sku ?? `Product ${product.product_id}`}</span>
      <span className="qty">{product.stock_qty === null ? label : `${product.stock_qty} in stock, ${label}`}</span>
    </li>
  );
}

function Products({ zoneId }: { zoneId: number }) {
  // currentData, not data: data would still show the previous zone while this one loads.
  const { currentData, isError } = useGetZoneQuery(zoneId, { refetchOnMountOrArgChange: FRESH_FOR });
  if (isError) {
    return <p>The products could not be loaded.</p>;
  }
  if (!currentData) {
    return <p>Loading products...</p>;
  }
  const products = currentData.racks.flatMap((rack) => rack.bins.flatMap((bin) => bin.products)).sort(byWorstFirst);
  if (products.length === 0) {
    return <p>No products in this zone.</p>;
  }
  return (
    <>
      <ul>
        {products.slice(0, SHOWN).map((product) => (
          <ProductRow key={product.product_id} product={product} />
        ))}
      </ul>
      {products.length > SHOWN && <p>and {products.length - SHOWN} more</p>}
    </>
  );
}

export function ZoneTooltip({ id, zone, map }: { id: string; zone: Zone; map: Box }) {
  return (
    <div id={id} role="tooltip" className="tooltip" style={position(zone, map)}>
      <strong>{zone.name}</strong>
      <p>
        {HEALTH[zone.stock_health].label}, {count(zone.active_order_count, "active order")}
        {zone.has_picking && ", picking now"}
      </p>
      <Products zoneId={zone.id} />
    </div>
  );
}
