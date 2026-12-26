import { skipToken } from "@reduxjs/toolkit/query/react";
import { useEffect, useState } from "react";

import { useSearchProductsQuery, type FoundProduct, type SearchResult } from "../../api/wiApi";
import { count, FRESH_FOR, HEALTH } from "./health";

/** Products listed under the box; the map still colors the zones of every match. */
export const LISTED = 8;
/** The longest text the API accepts. */
const MAX_LENGTH = 100;
/** Milliseconds without typing before the server is asked. */
const PAUSE = 250;

function useSettled(value: string): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), PAUSE);
    return () => clearTimeout(timer);
  }, [value]);
  return settled;
}

/** The answer for exactly this text; nothing while the person types or the answer is on its way. */
export function useProductSearch(typed: string): { result: SearchResult | undefined; failed: boolean } {
  const text = typed.trim();
  const settled = useSettled(text);
  const ask = text !== "" && text === settled;
  const { currentData, isError } = useSearchProductsQuery(ask ? text : skipToken, {
    refetchOnMountOrArgChange: FRESH_FOR,
  });
  return { result: ask ? currentData : undefined, failed: ask && isError };
}

function place(product: FoundProduct): string {
  return product.zone_name === null ? "No place on the map yet" : `${product.zone_name}, bin ${product.bin_name}`;
}

function summary(result: SearchResult | undefined, failed: boolean): string {
  if (failed) {
    return "The search did not work. Try again.";
  }
  if (!result) {
    return "";
  }
  return result.total === 0 ? "No product found." : `${count(result.total, "product")} found`;
}

interface Props {
  typed: string;
  onChange: (typed: string) => void;
  result: SearchResult | undefined;
  failed: boolean;
}

export function MapSearch({ typed, onChange, result, failed }: Props) {
  return (
    <div className="control">
      <label>
        Find a product
        <input
          type="search"
          autoComplete="off"
          placeholder="SKU or name"
          maxLength={MAX_LENGTH}
          value={typed}
          onChange={(event) => onChange(event.target.value)}
        />
      </label>
      {/* Always present, so a screen reader reads each new result. */}
      <p role="status" className="hint">
        {summary(result, failed)}
      </p>
      {!failed && result && result.total > 0 && (
        <>
          <ul className="found" aria-label="Products found">
            {result.products.slice(0, LISTED).map((product) => (
              <li key={product.product_id}>
                <span className="product">
                  {product.name} ({product.sku})
                </span>
                <span className="qty">
                  {place(product)}. {product.stock_qty} in stock, {HEALTH[product.stock_health].label}
                </span>
              </li>
            ))}
          </ul>
          {result.total > LISTED && <p className="hint">and {result.total - LISTED} more</p>}
        </>
      )}
    </div>
  );
}
