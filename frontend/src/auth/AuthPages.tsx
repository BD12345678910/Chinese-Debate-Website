import { FormEvent, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "./AuthContext";

export function Login() {
  const { login } = useAuth();
  const nav = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setErr("");
    setBusy(true);
    try {
      await login(email, password);
      nav("/");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="main" style={{ maxWidth: 380 }}>
      <div className="card">
        <h2>登录</h2>
        <form onSubmit={onSubmit}>
          <label>邮箱</label>
          <input value={email} onChange={(e) => setEmail(e.target.value)} required type="email" style={{ width: "100%" }} />
          <label>密码</label>
          <input value={password} onChange={(e) => setPassword(e.target.value)} required type="password" style={{ width: "100%" }} />
          {err && <div className="error">{err}</div>}
          <button type="submit" disabled={busy} style={{ marginTop: "1rem", width: "100%" }}>
            {busy ? "..." : "登录"}
          </button>
        </form>
        <p className="muted center" style={{ marginTop: "1rem" }}>
          还没有账号？ <a href="/signup">注册</a>
        </p>
      </div>
    </div>
  );
}

export function Signup() {
  const { signup } = useAuth();
  const nav = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setErr("");
    setBusy(true);
    try {
      await signup(email, password);
      nav("/");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="main" style={{ maxWidth: 380 }}>
      <div className="card">
        <h2>注册</h2>
        <form onSubmit={onSubmit}>
          <label>邮箱</label>
          <input value={email} onChange={(e) => setEmail(e.target.value)} required type="email" style={{ width: "100%" }} />
          <label>密码（≥6 位）</label>
          <input value={password} onChange={(e) => setPassword(e.target.value)} required type="password" minLength={6} style={{ width: "100%" }} />
          {err && <div className="error">{err}</div>}
          <button type="submit" disabled={busy} style={{ marginTop: "1rem", width: "100%" }}>
            {busy ? "..." : "注册"}
          </button>
        </form>
        <p className="muted center" style={{ marginTop: "1rem" }}>
          已有账号？ <a href="/login">登录</a>
        </p>
      </div>
    </div>
  );
}
