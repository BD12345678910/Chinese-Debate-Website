import { useEffect, useState } from "react";
import { api } from "../api";

/**
 * Floating bottom-left widget for reporting bugs. Mounted globally in App.tsx
 * so it's reachable from every page. Submission works for both signed-in and
 * anonymous users; the backend stamps the user when present.
 */
export function BugReportBox() {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<"" | "ok" | "err">("");
  const [err, setErr] = useState("");

  useEffect(() => {
    if (status === "ok") {
      const id = window.setTimeout(() => { setStatus(""); setOpen(false); setText(""); }, 1800);
      return () => window.clearTimeout(id);
    }
  }, [status]);

  async function submit() {
    const msg = text.trim();
    if (!msg) return;
    setBusy(true); setErr("");
    try {
      await api.submitBugReport({
        message: msg,
        email: email.trim() || undefined,
        page: window.location.pathname + window.location.search,
      });
      setStatus("ok");
    } catch (e) {
      setErr((e as Error).message);
      setStatus("err");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={`bug-box ${open ? "open" : "collapsed"}`}>
      <div className="bug-head" onClick={() => setOpen((o) => !o)}>
        <span style={{ flex: 1 }}>🐞 反馈 / 报 bug</span>
        <span className="muted">{open ? "▾" : "▴"}</span>
      </div>
      {open && (
        <div className="bug-body">
          {status === "ok" ? (
            <div className="ok" style={{ padding: "0.5rem 0" }}>已提交，感谢你的反馈！</div>
          ) : (
            <>
              <textarea
                className="bug-text"
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder="描述你遇到的问题或想到的改进。例：分享链接打开报错…"
              />
              <input
                className="bug-email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="邮箱（可选，方便回复）"
              />
              {err && <div className="error" style={{ fontSize: "0.82rem" }}>{err}</div>}
              <div className="row" style={{ gap: "0.4rem", marginTop: "0.4rem" }}>
                <button onClick={submit} disabled={busy || !text.trim()}>
                  {busy ? "提交中…" : "提交"}
                </button>
                <button className="secondary" onClick={() => { setText(""); setErr(""); }}>清空</button>
              </div>
              <div className="muted" style={{ fontSize: "0.78rem", marginTop: "0.3rem" }}>
                我们会自动附带当前页面 URL 与浏览器信息，无需手动填写。
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
