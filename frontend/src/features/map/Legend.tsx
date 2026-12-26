import { HEALTH, OPERATOR_COLOR, PICKING_COLOR, SEARCH_COLOR } from "./health";

const ITEMS = [
  { label: HEALTH.ok.label, fill: HEALTH.ok.fill },
  { label: HEALTH.low.label, fill: HEALTH.low.fill },
  { label: HEALTH.out.label, fill: HEALTH.out.fill },
  { label: "Empty or no stock data", fill: HEALTH.empty.fill },
];

export function Legend() {
  return (
    <ul className="legend" aria-label="Legend">
      {ITEMS.map(({ label, fill }) => (
        <li key={label}>
          <span className="swatch" style={{ background: fill }} />
          {label}
        </li>
      ))}
      <li>
        <span className="swatch" style={{ border: `3px solid ${PICKING_COLOR}` }} />
        Orders being picked
      </li>
      <li>
        <span className="swatch" style={{ background: SEARCH_COLOR }} />
        Search match
      </li>
      <li>
        <span className="swatch" style={{ border: `3px solid ${OPERATOR_COLOR}` }} />
        Chosen operator's zones
      </li>
    </ul>
  );
}
