// T-012 AC-5, AC-6, AC-7: the drawn map, its tooltip and its messages (D-059).
import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { ZoneHealth } from "../../api/wiApi";
import { detail, fakeApi, json, product, renderApp, zone } from "../../test/fakeApi";
import { HEALTH, PICKING_COLOR } from "./health";
import { SHOWN } from "./ZoneTooltip";

const showing = (...zones: ReturnType<typeof zone>[]) => ({ "GET /api/map": () => json({ zones }) });
const findZone = (name: string) => screen.findByRole("img", { name: new RegExp(`^${name}:`) });

describe("the map", () => {
  it("draws each zone at its stored position inside the visible area", async () => {
    fakeApi(showing(zone(), zone({ id: 2, name: "Dispatch", x: 420, y: 420, w: 380, h: 300 })));
    renderApp();
    const rect = (await findZone("Dispatch")).querySelector("rect")!;
    // 5 units inside the zone on each side, so the outline stays in it.
    expect(["x", "y", "width", "height"].map((name) => rect.getAttribute(name))).toEqual(["425", "425", "370", "290"]);
    expect(screen.getByRole("group", { name: "Warehouse zones" })).toHaveAttribute("viewBox", "0 0 820 740");
  });

  it.each<[ZoneHealth, string]>([
    ["ok", "Healthy stock"],
    ["low", "Low stock"],
    ["out", "Out of stock"],
    ["empty", "Empty"],
    ["unknown", "No stock data"],
  ])("a zone that is %s has its color and says %s", async (stock_health, label) => {
    fakeApi(showing(zone({ stock_health })));
    renderApp();
    const shape = await findZone("Ambient");
    expect(shape.querySelector("rect")).toHaveAttribute("fill", HEALTH[stock_health].fill);
    expect(within(shape).getByText(label)).toBeVisible();
  });

  it("uses a different color for healthy, low, out and gray", () => {
    const { ok, low, out, empty, unknown } = HEALTH;
    expect(new Set([ok.fill, low.fill, out.fill, empty.fill]).size).toBe(4);
    expect(unknown.fill).toBe(empty.fill);
  });

  it("outlines only a zone with orders in picking, and keeps its stock color", async () => {
    fakeApi(
      showing(zone({ stock_health: "low", has_picking: true }), zone({ id: 2, name: "Fresh", x: 420, has_picking: false })),
    );
    renderApp();
    const picking = (await findZone("Ambient")).querySelector("rect");
    expect(picking).toHaveAttribute("stroke", PICKING_COLOR);
    expect(picking).toHaveAttribute("fill", HEALTH.low.fill);
    expect((await findZone("Fresh")).querySelector("rect")).not.toHaveAttribute("stroke", PICKING_COLOR);
  });

  it("has a legend for every color", async () => {
    fakeApi(showing(zone()));
    renderApp();
    const items = within(await screen.findByRole("list", { name: "Legend" })).getAllByRole("listitem");
    expect(items.map((item) => item.textContent)).toEqual([
      "Healthy stock",
      "Low stock",
      "Out of stock",
      "Empty or no stock data",
      "Orders being picked",
      "Search match",
      "Chosen operator's zones",
    ]);
  });
});

describe("the tooltip", () => {
  const products = [
    product(),
    product({ product_id: 11, name: "Pasta", stock_qty: 0, stock_health: "out" }),
    product({ product_id: 12, name: null, sku: null, stock_qty: null, stock_health: "unknown" }),
  ];

  it("shows products, stock and active orders on hover, worst first, and closes when the mouse leaves", async () => {
    fakeApi({
      ...showing(zone({ active_order_count: 3, stock_health: "out", has_picking: true })),
      "GET /api/map/zones/1": () => json(detail(1, products)),
    });
    renderApp();
    const shape = await findZone("Ambient");
    await userEvent.hover(shape);
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("Out of stock, 3 active orders, picking now");
    const rows = await within(tooltip).findAllByRole("listitem");
    expect(rows.map((row) => row.textContent)).toEqual([
      "Pasta0 in stock, Out of stock",
      "Rice 1kg40 in stock, Healthy stock",
      "Product 12No stock data",
    ]);
    await userEvent.unhover(shape);
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("opens with the keyboard and closes with Escape", async () => {
    fakeApi({ ...showing(zone()), "GET /api/map/zones/1": () => json(detail(1, products)) });
    renderApp();
    const shape = await findZone("Ambient");
    await userEvent.tab(); // Sign out
    await userEvent.tab(); // the product search; the operator filter is off, its list did not load
    await userEvent.tab();
    expect(shape).toHaveFocus();
    expect(shape).toHaveAttribute("aria-describedby", screen.getByRole("tooltip").id);
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("shows a product name as plain text, never as HTML", async () => {
    const name = '<img src="x" onerror="alert(1)">';
    fakeApi({ ...showing(zone()), "GET /api/map/zones/1": () => json(detail(1, [product({ name })])) });
    renderApp();
    await userEvent.hover(await findZone("Ambient"));
    expect(await screen.findByText(name)).toBeVisible();
    expect(document.querySelector("img")).toBeNull();
  });

  it("never shows the previous zone's products while the next zone loads", async () => {
    fakeApi({
      ...showing(zone(), zone({ id: 2, name: "Fresh", x: 420 })),
      "GET /api/map/zones/1": () => json(detail(1, [product()])),
      "GET /api/map/zones/2": () => new Promise<Response>(() => {}),
    });
    renderApp();
    const first = await findZone("Ambient");
    fireEvent.mouseEnter(first);
    await screen.findByText("Rice 1kg");
    // One update for both, as when the mouse moves straight across.
    fireEvent.mouseEnter(await findZone("Fresh"));
    expect(screen.getByRole("tooltip")).toHaveTextContent("Loading products...");
    expect(screen.queryByText("Rice 1kg")).toBeNull();
  });

  it("says how many products it leaves out", async () => {
    const many = Array.from({ length: SHOWN + 3 }, (_, i) => product({ product_id: i, name: `Item ${i}` }));
    fakeApi({ ...showing(zone()), "GET /api/map/zones/1": () => json(detail(1, many)) });
    renderApp();
    await userEvent.hover(await findZone("Ambient"));
    expect(await screen.findByText("and 3 more")).toBeVisible();
    expect(within(screen.getByRole("tooltip")).getAllByRole("listitem")).toHaveLength(SHOWN);
  });

  it("says when a zone has no products, and when they cannot be loaded", async () => {
    fakeApi({
      ...showing(zone({ stock_health: "empty" }), zone({ id: 2, name: "Fresh", x: 420 })),
      "GET /api/map/zones/1": () => json({ id: 1, racks: [] }),
    });
    renderApp();
    await userEvent.hover(await findZone("Ambient"));
    expect(await screen.findByText("No products in this zone.")).toBeVisible();
    await userEvent.hover(await findZone("Fresh"));
    expect(await screen.findByText("The products could not be loaded.")).toBeVisible();
  });
});

describe("the messages", () => {
  it("says the map is loading", () => {
    fakeApi({ "GET /api/map": () => new Promise<Response>(() => {}) });
    renderApp();
    expect(screen.getByRole("status")).toHaveTextContent("Loading the map...");
  });

  it("says when there are no zones yet", async () => {
    fakeApi(showing());
    renderApp();
    expect(await screen.findByText(/The map has no zones yet/)).toBeVisible();
  });

  it("goes back to sign-in and says it expired on a 401", async () => {
    fakeApi({ "GET /api/map": () => json({ detail: "not authenticated" }, 401) });
    renderApp();
    expect(await screen.findByText("Your sign-in expired. Sign in again.")).toBeVisible();
    expect(sessionStorage).toHaveLength(0);
  });

  it.each([
    [403, "This account has no access to the warehouse map."],
    [503, "Your sign-in could not be checked because the warehouse system did not answer."],
    [500, "The map could not be loaded."],
  ])("shows its own message on a %i", async (status, message) => {
    fakeApi({ "GET /api/map": () => json({ detail: "server text" }, status) });
    renderApp();
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
  });

  it("loads the map after Try again", async () => {
    fakeApi({});
    renderApp();
    const again = await screen.findByRole("button", { name: "Try again" });
    fakeApi(showing(zone()));
    await userEvent.click(again);
    expect(await findZone("Ambient")).toBeVisible();
  });
});
