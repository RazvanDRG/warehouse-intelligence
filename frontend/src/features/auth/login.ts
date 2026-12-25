import { API_URL } from "../../api/wiApi";

export type LoginResult = { token: string } | { error: string };

const UNAVAILABLE = "Sign-in is not available right now. Try again in a moment.";

function message(response: Response): string {
  switch (response.status) {
    case 401:
    case 422:
      return "Wrong email or password.";
    case 403:
      return "This account has no access to the warehouse map.";
    case 429: {
      const wait = Number(response.headers.get("Retry-After"));
      return wait > 0 ? `Too many sign-ins. Try again in ${wait} seconds.` : "Too many sign-ins. Try again later.";
    }
    default:
      return UNAVAILABLE;
  }
}

/** Plain fetch, not RTK Query: the password would otherwise end up in Redux actions and its dev tools. */
export async function login(email: string, password: string): Promise<LoginResult> {
  try {
    const response = await fetch(`${API_URL}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    if (!response.ok) {
      return { error: message(response) };
    }
    const { access_token: token } = (await response.json()) as { access_token?: unknown };
    return typeof token === "string" && token ? { token } : { error: UNAVAILABLE };
  } catch {
    return { error: UNAVAILABLE };
  }
}
