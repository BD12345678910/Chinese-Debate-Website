import { FormEvent, useState } from "react";
import { api } from "../api";

export default function Records() {
  const [topic, setTopic] = useState("");
  const [side, setSide] = useState("正方");
  const [teamA, setTeamA] = useState("");
  const [teamB, setTeamB] = useState("");
  const [competition, setCompetition] = useState("");
  const [round, setRound] = useState("");
  const [date, setDate] = useState("");
  const [transcript, setTranscript] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [ok, setOk] = useState("");

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setErr(""); setOk(""); setBusy(true);
    try {
      const today = new Date().toISOString().slice(0, 10);
      if (date && date > today) throw new Error("日期不能为未来");
      if (!topic.trim()) throw new Error("题目不能为空");
      const r = await api.createDebate({
        topic, side, team_a: teamA || null, team_b: teamB || null,
        competition: competition || null, round: round || null,
        date: date || null, transcript,
      });
      setOk(`已添加 #${r.id}`);
      setTopic(""); setTranscript(""); setTeamA(""); setTeamB("");
      setCompetition(""); setRound(""); setDate("");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="main">
      <h2>录入辩论记录</h2>
      <form onSubmit={onSubmit} className="card">
        <label>题目 *</label>
        <input value={topic} onChange={(e) => setTopic(e.target.value)} required style={{ width: "100%" }} />

        <div className="row" style={{ marginTop: "0.5rem" }}>
          <div style={{ flex: 1 }}>
            <label>正方</label>
            <input value={teamA} onChange={(e) => setTeamA(e.target.value)} style={{ width: "100%" }} />
          </div>
          <div style={{ flex: 1 }}>
            <label>反方</label>
            <input value={teamB} onChange={(e) => setTeamB(e.target.value)} style={{ width: "100%" }} />
          </div>
        </div>

        <div className="row">
          <div style={{ flex: 1 }}>
            <label>立场</label>
            <select value={side} onChange={(e) => setSide(e.target.value)} style={{ width: "100%" }}>
              <option value="正方">正方</option>
              <option value="反方">反方</option>
              <option value="BOTH">双方</option>
            </select>
          </div>
          <div style={{ flex: 1 }}>
            <label>赛事</label>
            <input value={competition} onChange={(e) => setCompetition(e.target.value)} style={{ width: "100%" }} />
          </div>
          <div style={{ flex: 1 }}>
            <label>轮次</label>
            <input value={round} onChange={(e) => setRound(e.target.value)} style={{ width: "100%" }} />
          </div>
          <div style={{ flex: 1 }}>
            <label>日期</label>
            <input type="date" value={date} onChange={(e) => setDate(e.target.value)} style={{ width: "100%" }} />
          </div>
        </div>

        <label>稿件 / 文本 *</label>
        <textarea value={transcript} onChange={(e) => setTranscript(e.target.value)} required />

        {err && <div className="error">{err}</div>}
        {ok && <div className="ok">{ok}</div>}
        <button type="submit" disabled={busy} style={{ marginTop: "0.75rem" }}>
          {busy ? "..." : "保存"}
        </button>
      </form>
    </div>
  );
}
