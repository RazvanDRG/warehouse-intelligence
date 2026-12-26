// T-013 AC-5, AC-6: the exact product search colors the zones that hold a match (D-065, D-066).
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { FoundProduct } from "../../api/wiApi";
import { fakeApi, foundProduct, json, renderApp, zone } from "../../test/fakeApi";
import { HEALTH, SEARCH_COLOR } from "./health";
import { LISTED } from "./MapSearch";

const base = { "GET /api/map": () => json({ zones: [zone(), zone({ id: 2, name: "Fresh", x: 420, stock_health: "low" })] }) };
const answer = (products: FoundProduct[], zone_ids: number[], total = products.length) =>
  json({ products, total, zone_ids });
const box = () => screen.findByRole("searchbox", { name: "Find a product" });
const fill = (name: string) =>
  screen
    .getByRole("img", { name: new RegExp(`^${name}:`) })
    .querySelector("rect")!
    .getAttribute("fill");
const results = () => within(screen.getByRole("list", { name: "Products found" })).getAllByRole("listitem");

describe("the product search", () => {
  it("colors the zones with a match, leaves the others as they were, and lists the products", async () => {
    fakeApi({ ...base, "GET /api/map/search?q=rice": () => answer([foundProduct()], [1]) });
    renderApp();
    await userEvent.type(await box(), "rice");
    await waitFor(() => expect(fill("Ambient")).toBe(SEARCH_COLOR));
    expect(fill("Fresh")).toBe(HEALTH.low.fill);
    expect(screen.getByRole("img", { name: /^Ambient:.*holds a search match/ })).toBeVisible();
    expect(screen.getByRole("status")).toHaveTextContent("1 product found");
    expect(results().map((row) => row.textContent)).toEqual([
      "Rice 1kg (RICE-1KG)Ambient, bin A-1-1. 40 in stock, Healthy stock",
    ]);
  });

  it("asks once after a pause, not for every letter", async () => {
    const search = vi.fn(() => answer([], []));
    fakeApi({ ...base, "GET /api/map/search": search });
    renderApp();
    await userEvent.type(await box(), "rice");
    expect(await screen.findByText("No product found.")).toBeVisible();
    expect(search).toHaveBeenCalledTimes(1);
  });

  it("puts the stock colors back when the text is cleared, and asks nothing for spaces", async () => {
    const search = vi.fn(() => answer([foundProduct()], [1]));
    fakeApi({ ...base, "GET /api/map/search": search });
    renderApp();
    await userEvent.type(await box(), "rice");
    await waitFor(() => expect(fill("Ambient")).toBe(SEARCH_COLOR));
    await userEvent.clear(await box());
    expect(fill("Ambient")).toBe(HEALTH.ok.fill);
    await userEvent.type(await box(), "   ");
    await act(() => new Promise((done) => setTimeout(done, 400)));
    expect(search).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });

  it("never lets an old answer replace a newer one", async () => {
    let finishOld = (_: Response) => {};
    const old = vi.fn(() => new Promise<Response>((done) => (finishOld = done)));
    fakeApi({
      ...base,
      "GET /api/map/search?q=mi": old,
      "GET /api/map/search?q=milk": () => answer([foundProduct({ name: "Milk 1L" })], [2]),
    });
    renderApp();
    await userEvent.type(await box(), "mi");
    await waitFor(() => expect(old).toHaveBeenCalled());
    await userEvent.type(await box(), "lk");
    await waitFor(() => expect(fill("Fresh")).toBe(SEARCH_COLOR));
    await act(async () => finishOld(answer([foundProduct({ name: "Mint" })], [1])));
    expect(fill("Fresh")).toBe(SEARCH_COLOR);
    expect(fill("Ambient")).toBe(HEALTH.ok.fill);
    expect(screen.queryByText(/Mint/)).toBeNull();
  });

  it("says when a product has no place, and how many products it leaves out", async () => {
    const nowhere = { zone_id: null, zone_name: null, rack_name: null, bin_name: null };
    const many = Array.from({ length: 50 }, (_, i) => foundProduct({ product_id: i, name: `Item ${i}`, ...nowhere }));
    fakeApi({ ...base, "GET /api/map/search?q=item": () => answer(many, [], 60) });
    renderApp();
    await userEvent.type(await box(), "item");
    expect(await screen.findByText("60 products found")).toBeVisible();
    expect(results()).toHaveLength(LISTED);
    expect(results()[0]).toHaveTextContent("No place on the map yet");
    expect(screen.getByText(`and ${60 - LISTED} more`)).toBeVisible();
  });

  it("shows a product name as plain text, and sends special characters safely", async () => {
    const name = '<img src="x" onerror="alert(1)">';
    fakeApi({ ...base, "GET /api/map/search?q=100%25%26a%3Db": () => answer([foundProduct({ name })], [1]) });
    renderApp();
    await userEvent.type(await box(), "100%&a=b");
    expect(await screen.findByText(new RegExp("<img src="))).toBeVisible();
    expect(document.querySelector("img")).toBeNull();
  });

  it("says when the search fails, and keeps the map", async () => {
    fakeApi({ ...base, "GET /api/map/search": () => json({}, 500) });
    renderApp();
    await userEvent.type(await box(), "rice");
    expect(await screen.findByText("The search did not work. Try again.")).toBeVisible();
    expect(fill("Ambient")).toBe(HEALTH.ok.fill);
  });
});
