import type { ProductHealth, ZoneHealth } from "../../api/wiApi";

/** Architecture section 5 colors. The label is always shown too, so color is never the only sign. */
export const HEALTH: Record<ZoneHealth, { label: string; fill: string }> = {
  out: { label: "Out of stock", fill: "#f4a7a3" },
  low: { label: "Low stock", fill: "#f7dc82" },
  ok: { label: "Healthy stock", fill: "#a9dcb0" },
  unknown: { label: "No stock data", fill: "#d5d9de" },
  empty: { label: "Empty", fill: "#d5d9de" },
};

export const PICKING_COLOR = "#1d5fd1";
/** Fill of a zone with a search match, and inner frame of the chosen operator's zones (D-066). */
export const SEARCH_COLOR = "#cbb2f0";
export const OPERATOR_COLOR = "#c4560a";

/** Seconds before an answer is asked for again on its next use. */
export const FRESH_FOR = 15;

const WORST_FIRST: ProductHealth[] = ["out", "low", "ok", "unknown"];

export function byWorstFirst(a: { stock_health: ProductHealth }, b: { stock_health: ProductHealth }): number {
  return WORST_FIRST.indexOf(a.stock_health) - WORST_FIRST.indexOf(b.stock_health);
}

export function count(n: number, noun: string): string {
  return `${n} ${noun}${n === 1 ? "" : "s"}`;
}
