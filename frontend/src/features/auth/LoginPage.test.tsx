// T-012 AC-4: signing in, and a clear message for each way it can fail (D-060).
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";

import { fakeApi, json, renderApp, zone } from "../../test/fakeApi";

const EMAIL = "ana@example.com";
const PASSWORD = "made-up-password-1";

async function signIn() {
  await userEvent.type(screen.getByLabelText("Email"), EMAIL);
  await userEvent.type(screen.getByLabelText("Password"), PASSWORD);
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

it("signs in, shows the map and keeps only the token, for this tab", async () => {
  const calls = fakeApi({
    "POST /api/auth/login": () => json({ access_token: "tok-1" }),
    "GET /api/map": () => json({ zones: [zone()] }),
  });
  const store = renderApp(null);
  await signIn();
  expect(await screen.findByRole("img", { name: /^Ambient/ })).toBeVisible();
  expect(JSON.parse(calls[0].body)).toEqual({ email: EMAIL, password: PASSWORD });
  expect(calls[1]).toMatchObject({ path: "/api/map", authorization: "Bearer tok-1" });
  expect(Object.values({ ...sessionStorage })).toEqual(["tok-1"]);
  expect(localStorage).toHaveLength(0);
  expect(JSON.stringify(store.getState())).not.toContain(PASSWORD);
});

it.each([
  [401, {}, "Wrong email or password."],
  [422, {}, "Wrong email or password."],
  [403, {}, "This account has no access to the warehouse map."],
  [429, { "Retry-After": "42" }, "Too many sign-ins. Try again in 42 seconds."],
  [429, {}, "Too many sign-ins. Try again later."],
  [503, {}, "Sign-in is not available right now. Try again in a moment."],
])("a %i answer %j shows its own message", async (status, headers, message) => {
  fakeApi({ "POST /api/auth/login": () => json({ detail: "server text" }, status, headers) });
  renderApp(null);
  await signIn();
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(screen.getByLabelText("Password")).toHaveValue("");
  expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
  expect(sessionStorage).toHaveLength(0);
});

it("says sign-in is not available when the API is down or answers without a token", async () => {
  fakeApi({});
  renderApp(null);
  await signIn();
  expect(await screen.findByRole("alert")).toHaveTextContent("Sign-in is not available");
  fakeApi({ "POST /api/auth/login": () => json({}) });
  await userEvent.type(screen.getByLabelText("Password"), PASSWORD);
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Sign-in is not available");
});

it("signing out forgets the token and the map already loaded", async () => {
  fakeApi({ "GET /api/map": () => json({ zones: [zone()] }) });
  const store = renderApp();
  await screen.findByRole("img", { name: /^Ambient/ });
  await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
  expect(screen.getByRole("heading", { name: "Sign in" })).toBeVisible();
  expect(screen.queryByText(/expired/)).toBeNull();
  expect(sessionStorage).toHaveLength(0);
  await waitFor(() => expect(JSON.stringify(store.getState().wiApi.queries)).not.toContain("Ambient"));
});
