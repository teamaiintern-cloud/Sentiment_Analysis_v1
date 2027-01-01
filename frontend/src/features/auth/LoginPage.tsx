import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { api, setToken, supabaseAuth } from "../../lib/api/client";
import { AuthLayout } from "../../layouts/AuthLayout";

export function LoginPage({ onLoggedIn, notice }: { onLoggedIn: () => void; notice?: string }) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState(notice || "");
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setMessage("");
    try {
      if (mode === "signup") {
        const data = await supabaseAuth("/auth/v1/signup", { email, password });
        if (data.access_token) {
          setToken(data.access_token);
          await api("/v1/session");
          onLoggedIn();
          navigate("/overview");
          return;
        }
        setMessage("Account created. Confirm the email if required, then log in.");
        setMode("login");
        return;
      }
      const data = await supabaseAuth("/auth/v1/token?grant_type=password", { email, password });
      if (!data.access_token) throw new Error("Login did not return a session.");
      setToken(data.access_token);
      await api("/v1/session");
      onLoggedIn();
      navigate("/overview");
    } catch (err) {
      setToken(null);
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthLayout>
      <form className="auth-card" onSubmit={submit}>
        <div className="brand">Insight Workspace</div>
        <h1>Sign in</h1>
        <p className="muted">Use your existing workspace account. Analysis pages stay redacted.</p>
        <div className="field">
          <label htmlFor="email">Email</label>
          <input id="email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
        </div>
        <div className="field">
          <label htmlFor="password">Password</label>
          <input id="password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        </div>
        <button className="btn" type="submit" disabled={busy}>
          {mode === "login" ? "Log in" : "Create account"}
        </button>{" "}
        <button className="btn-secondary" type="button" onClick={() => setMode(mode === "login" ? "signup" : "login")}>
          {mode === "login" ? "Need an account?" : "Have an account?"}
        </button>
        {error ? <p className="error-text">{error}</p> : null}
        {message ? <p className="ok-text">{message}</p> : null}
      </form>
    </AuthLayout>
  );
}
