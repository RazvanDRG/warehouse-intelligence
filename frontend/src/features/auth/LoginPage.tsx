import { useState, type FormEvent } from "react";

import { useAppDispatch, useAppSelector } from "../../store";
import { signedIn } from "./authSlice";
import { login } from "./login";

export function LoginPage() {
  const dispatch = useAppDispatch();
  const expired = useAppSelector((state) => state.auth.expired);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    setError(null);
    const result = await login(email.trim(), password);
    if ("token" in result) {
      dispatch(signedIn(result.token));
      return;
    }
    setPassword("");
    setError(result.error);
    setSending(false);
  }

  return (
    <form className="card login" onSubmit={submit}>
      <h2>Sign in</h2>
      <p>Use your Warehouse Operations account.</p>
      {expired && !error && <p role="status">Your sign-in expired. Sign in again.</p>}
      <label>
        Email
        <input
          type="email"
          autoComplete="username"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
      </label>
      <label>
        Password
        <input
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
        />
      </label>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      <button type="submit" disabled={sending}>
        {sending ? "Signing in..." : "Sign in"}
      </button>
    </form>
  );
}
