import { render } from "@testing-library/react";
import { Provider } from "react-redux";
import { vi } from "vitest";

import { App } from "../App";
import type { FoundProduct, Product, Zone } from "../api/wiApi";
import { saveToken } from "../features/auth/tokenStorage";
import { createStore } from "../store";

export interface Call {
  method: string;
  path: string;
  authorization: string | null;
  body: string;
}

type Answer = Response | Promise<Response>;

/**
 * Replaces fetch: each "METHOD /path?query", or else "METHOD /path", gives its answer; anything else fails like a
 * server that is down.
 */
export function fakeApi(routes: Record<string, () => Answer>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init);
    const { pathname: path, search } = new URL(request.url);
    const body = await request.text();
    calls.push({ method: request.method, path, authorization: request.headers.get("authorization"), body });
    const answer = routes[`${request.method} ${path}${search}`] ?? routes[`${request.method} ${path}`];
    if (!answer) {
      throw new TypeError("Failed to fetch");
    }
    return answer();
  });
  return calls;
}

export function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });
}

export function renderApp(token: string | null = "made-up-token") {
  if (token) {
    saveToken(token);
  }
  const store = createStore();
  render(
    <Provider store={store}>
      <App />
    </Provider>,
  );
  return store;
}

export function zone(values: Partial<Zone> = {}): Zone {
  return {
    id: 1,
    name: "Ambient",
    x: 20,
    y: 20,
    w: 380,
    h: 380,
    product_count: 2,
    active_order_count: 1,
    stock_health: "ok",
    has_picking: false,
    ...values,
  };
}

export function product(values: Partial<Product> = {}): Product {
  return { product_id: 10, sku: "RICE-1KG", name: "Rice 1kg", stock_qty: 40, stock_health: "ok", ...values };
}

export function foundProduct(values: Partial<FoundProduct> = {}): FoundProduct {
  return {
    product_id: 10,
    sku: "RICE-1KG",
    name: "Rice 1kg",
    stock_qty: 40,
    stock_health: "ok",
    zone_id: 1,
    zone_name: "Ambient",
    rack_name: "A-1",
    bin_name: "A-1-1",
    ...values,
  };
}

export function detail(id: number, products: Product[]) {
  return { id, racks: [{ bins: [{ products }] }] };
}
