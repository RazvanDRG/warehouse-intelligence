// T-013 AC-4, AC-6: choosing an operator highlights their zones (D-064, D-066).
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { fakeApi, foundProduct, json, renderApp, zone } from "../../test/fakeApi";
import { HEALTH, OPERATOR_COLOR, PICKING_COLOR, SEARCH_COLOR } from "./health";

const zones = [
  zone({ stock_health: "low", has_picking: true }),
  zone({ id: 2, name: "Fresh", x: 420 }),
  zone({ id: 3, name: "Dispatch", x: 820 }),
];
const route = (operator_id: number, ...zone_ids: number[]) => ({ operator_id, method: "unordered", zone_ids });
const base = {
  "GET /api/map": () => json({ zones }),
  "GET /api/map/operators": () =>
    json({
      operators: [
        { operator_id: 2, active_order_count: 2 },
        { operator_id: 3, active_order_count: 1 },
      ],
    }),
  "GET /api/map/route?operator_id=2": () => json(route(2, 1, 2)),
  "GET /api/map/route?operator_id=3": () => json(route(3, 3)),
};

const filter = () => screen.findByRole("combobox", { name: "Operator" });
const ready = async () => {
  await waitFor(async () => expect(await filter()).toBeEnabled());
  return filter();
};
const findZone = (name: string) => screen.findByRole("img", { name: new RegExp(`^${name}:`) });
const framed = () =>
  screen
    .getAllByRole("img")
    .filter((shape) => shape.querySelector(`rect[stroke="${OPERATOR_COLOR}"]`))
    .map((shape) => shape.getAttribute("aria-label")!.split(":")[0]);

describe("the operator filter", () => {
  it("lists the operators the server gives, with their active orders", async () => {
    fakeApi(base);
    renderApp();
    const options = within(await ready()).getAllByRole("option");
    expect(options.map((option) => option.textContent)).toEqual([
      "No operator chosen",
      "Operator 2 (2 active orders)",
      "Operator 3 (1 active order)",
    ]);
    expect(framed()).toEqual([]);
  });

  it("frames exactly the chosen operator's zones, and none after the choice is cleared", async () => {
    fakeApi(base);
    renderApp();
    const select = await ready();
    await userEvent.selectOptions(select, "2");
    await waitFor(() => expect(framed()).toEqual(["Ambient", "Fresh"]));
    await userEvent.selectOptions(select, "3");
    await waitFor(() => expect(framed()).toEqual(["Dispatch"]));
    await userEvent.selectOptions(select, "");
    expect(framed()).toEqual([]);
  });

  it("never shows the previous operator's zones while the next ones load", async () => {
    fakeApi({ ...base, "GET /api/map/route?operator_id=3": () => new Promise<Response>(() => {}) });
    renderApp();
    const select = await ready();
    await userEvent.selectOptions(select, "2");
    await waitFor(() => expect(framed()).toHaveLength(2));
    await userEvent.selectOptions(select, "3");
    expect(framed()).toEqual([]);
  });

  it("keeps the stock color and the picking outline, and says it in words", async () => {
    fakeApi(base);
    renderApp();
    await userEvent.selectOptions(await ready(), "2");
    await waitFor(() => expect(framed()).toHaveLength(2));
    const ambient = await findZone("Ambient");
    expect(ambient.querySelector("rect")).toHaveAttribute("fill", HEALTH.low.fill);
    expect(ambient.querySelector("rect")).toHaveAttribute("stroke", PICKING_COLOR);
    expect(ambient).toHaveAccessibleName(/zone of operator 2/);
    expect(within(ambient).getByText("Operator 2")).toBeVisible();
  });

  it("shows together with a search match on the same zone", async () => {
    fakeApi({
      ...base,
      "GET /api/map/search?q=rice": () => json({ products: [foundProduct()], total: 1, zone_ids: [1] }),
    });
    renderApp();
    await userEvent.selectOptions(await ready(), "2");
    await userEvent.type(screen.getByRole("searchbox", { name: "Find a product" }), "rice");
    const ambient = await findZone("Ambient");
    await waitFor(() => expect(ambient.querySelector("rect")).toHaveAttribute("fill", SEARCH_COLOR));
    expect(ambient.querySelector("rect")).toHaveAttribute("stroke", PICKING_COLOR);
    expect(framed()).toEqual(["Ambient", "Fresh"]);
    for (const words of ["Low stock", "Search match", "Operator 2"]) {
      expect(within(ambient).getByText(words)).toBeVisible();
    }
  });

  it("says when the operators cannot be loaded, and keeps the map", async () => {
    fakeApi({ ...base, "GET /api/map/operators": () => json({}, 500) });
    renderApp();
    expect(await screen.findByText("The operators could not be loaded.")).toBeVisible();
    expect(await findZone("Ambient")).toBeVisible();
  });

  it("says when the chosen operator's zones cannot be loaded", async () => {
    fakeApi({ ...base, "GET /api/map/route?operator_id=2": () => json({}, 500) });
    renderApp();
    await userEvent.selectOptions(await ready(), "2");
    expect(await screen.findByText("This operator's zones could not be loaded.")).toBeVisible();
  });

  it("says when the chosen operator's orders have no place on the map", async () => {
    fakeApi({ ...base, "GET /api/map/route?operator_id=2": () => json(route(2)) });
    renderApp();
    await userEvent.selectOptions(await ready(), "2");
    expect(await screen.findByText("The products of these orders have no place on the map yet.")).toBeVisible();
  });

  it("is off when there are no operators with active orders", async () => {
    fakeApi({ ...base, "GET /api/map/operators": () => json({ operators: [] }) });
    renderApp();
    expect(await screen.findByText("No active orders are assigned to an operator.")).toBeVisible();
    expect(await filter()).toBeDisabled();
  });
});
