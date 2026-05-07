import { useEffect, useMemo, useRef, useState } from "react";
import { api, Debate, DebateListItem, DebateSection } from "../api";
import { AnnotatedText } from "../components/AnnotatedText";
import { Utterances } from "../components/Utterances";

export default function Browse() {
  const PAGE_SIZE = 50;

  const [items, setItems] = useState<DebateListItem[]>([]);
  const [q, setQ] = useState("");
  const [side, setSide] = useState("");
  const [competition, setCompetition] = useState("");
  const [semantic, setSemantic] = useState(false);
  const [extracted, setExtracted] = useState(true);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const [selected, setSelected] = useState<Debate | null>(null);
  const [reachedEnd, setReachedEnd] = useState(false);

  async function load(append: boolean = false) {
    setLoading(true);
    setErr("");
    try {
      const offset = append ? items.length : 0;
      const r = await api.listDebates({
        q: q || undefined,
        side: side || undefined,
        competition: competition || undefined,
        semantic,
        extracted,
        limit: PAGE_SIZE,
        offset,
      });
      setItems(append ? [...items, ...r] : r);
      setReachedEnd(r.length < PAGE_SIZE);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { load(false); }, [extracted]);

  async function open(id: number) {
    setErr("");
    try {
      const r = await api.getDebate(id);
      setSelected(r);
    } catch (e) {
      const msg = `查看 #${id} 失败：${(e as Error).message}`;
      setErr(msg);
      console.error(msg, e);
    }
  }

  return (
    <div className="main">
      <h2>语料库</h2>
      <div className="card">
        <div className="row">
          <input
            placeholder="关键词搜索"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && load(false)}
            style={{ flex: 1, minWidth: 200 }}
          />
          <select value={side} onChange={(e) => setSide(e.target.value)}>
            <option value="">所有立场</option>
            <option value="正方">正方</option>
            <option value="反方">反方</option>
          </select>
          <input
            placeholder="赛事名"
            value={competition}
            onChange={(e) => setCompetition(e.target.value)}
            style={{ width: 160 }}
          />
          <label className="row" style={{ gap: "0.4rem" }}>
            <input type="checkbox" checked={extracted} onChange={(e) => setExtracted(e.target.checked)} />
            <span className="muted">仅显示已提取分段</span>
          </label>
          <label className="row" style={{ gap: "0.4rem" }}>
            <input type="checkbox" checked={semantic} onChange={(e) => setSemantic(e.target.checked)} />
            <span className="muted">语义重排</span>
          </label>
          <button onClick={() => load(false)} disabled={loading}>{loading ? "..." : "搜索"}</button>
        </div>
        {err && <div className="error">{err}</div>}
      </div>

      <div className="card">
        <div className="muted" style={{ marginBottom: "0.5rem" }}>
          已加载 {items.length} 条{reachedEnd ? "（已到末尾）" : ""}
        </div>
        {err && <div className="error" style={{ marginBottom: "0.5rem" }}>{err}</div>}
        <table>
          <thead>
            <tr><th>题目</th><th>正方</th><th>反方</th><th>轮次</th><th>赛事</th><th></th></tr>
          </thead>
          <tbody>
            {items.map((d) => (
              <tr key={d.id}>
                <td>{d.topic}</td>
                <td>{d.team_a}</td>
                <td>{d.team_b}</td>
                <td>{d.round}</td>
                <td>{d.competition}</td>
                <td><button className="secondary" onClick={() => open(d.id)}>查看</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        {!reachedEnd && items.length > 0 && (
          <div className="center" style={{ marginTop: "1rem" }}>
            <button onClick={() => load(true)} disabled={loading}>
              {loading ? "加载中…" : "加载更多"}
            </button>
          </div>
        )}
      </div>

      {selected && (
        <DebateDetail
          key={selected.id}
          debate={selected}
          onClose={() => setSelected(null)}
        />
      )}
    </div>
  );
}

// ============================================================
// Debate detail — section tabs + definitions panel + tooltips
// ============================================================
function DebateDetail({ debate, onClose }: { debate: Debate; onClose: () => void }) {
  const sections = debate.sections ?? [];
  const definitions = debate.definitions ?? [];
  const speakers = debate.speakers ?? [];

  const [activeSectionId, setActiveSectionId] = useState<number | "all" | "raw">(
    sections.length > 0 ? sections[0].id : "raw",
  );

  const rootRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    rootRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  // Pretty side colour for the tab.
  const sideClass = (s: DebateSection) =>
    s.side === "正方" ? "side-zheng" : s.side === "反方" ? "side-fan" : "";

  const activeSection = sections.find((s) => s.id === activeSectionId);

  const affirmDefs = useMemo(() => definitions.filter((d) => d.side === "正方"), [definitions]);
  const negativeDefs = useMemo(() => definitions.filter((d) => d.side === "反方"), [definitions]);

  return (
    <div className="card" ref={rootRef} style={{ scrollMarginTop: "1rem" }}>
      <div className="row">
        <h3 style={{ margin: 0, flex: 1 }}>{debate.topic}</h3>
        <button className="secondary" onClick={onClose}>关闭</button>
      </div>
      <div className="muted">
        正方 <strong style={{ color: "#fca5a5" }}>{debate.team_a ?? "—"}</strong>
        {"  vs  "}
        反方 <strong style={{ color: "#93c5fd" }}>{debate.team_b ?? "—"}</strong>
        {debate.round && ` · ${debate.round}`}
        {debate.competition && ` · ${debate.competition}`}
      </div>

      {debate.keywords?.length > 0 && (
        <div className="row" style={{ marginTop: "0.5rem" }}>
          {debate.keywords.map((k) => (
            <span key={k} style={{ background: "var(--panel-2)", padding: "0.2rem 0.5rem", borderRadius: 4, fontSize: "0.85rem" }}>
              {k}
            </span>
          ))}
        </div>
      )}

      {definitions.length > 0 && (
        <div className="card" style={{ background: "var(--panel-2)", marginTop: "0.75rem" }}>
          <h4 style={{ margin: "0 0 0.5rem", color: "var(--muted)", fontSize: "0.9rem" }}>
            术语定义（鼠标悬停在文中术语上可查看）
          </h4>
          <div className="definitions-grid">
            <div className="col">
              <h4 style={{ color: "#fca5a5" }}>正方</h4>
              {affirmDefs.length === 0 && <div className="muted" style={{ fontSize: "0.85rem" }}>未给出</div>}
              {affirmDefs.map((d) => (
                <div key={d.id} className="definition-item">
                  <strong>{d.term}</strong>{d.definition}
                </div>
              ))}
            </div>
            <div className="col">
              <h4 style={{ color: "#93c5fd" }}>反方</h4>
              {negativeDefs.length === 0 && <div className="muted" style={{ fontSize: "0.85rem" }}>未给出</div>}
              {negativeDefs.map((d) => (
                <div key={d.id} className="definition-item">
                  <strong>{d.term}</strong>{d.definition}
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {sections.length === 0 && (
        <div className="muted" style={{ marginTop: "0.75rem", padding: "0.5rem 0.75rem", background: "var(--panel-2)", borderRadius: 4, fontSize: "0.85rem" }}>
          ⚠ 此辩论尚未提取结构化分段（仅显示原文）。后端运行
          <code style={{ margin: "0 0.3rem" }}>python -m ingest.extract_sections</code>
          后将出现各环节的标签页和定义提示。
        </div>
      )}

      <div className="section-tabs" style={{ marginTop: "0.75rem" }}>
        {sections.map((s) => (
          <button
            key={s.id}
            className={`${sideClass(s)} ${s.id === activeSectionId ? "active" : ""}`}
            onClick={() => setActiveSectionId(s.id)}
            title={s.speaker ? `${s.speaker}` : undefined}
          >
            {s.side ? `${s.side} ` : ""}{s.section}
          </button>
        ))}
        <button
          className={activeSectionId === "raw" ? "active" : ""}
          onClick={() => setActiveSectionId("raw")}
        >
          原文
        </button>
      </div>

      {activeSectionId === "raw" ? (
        <pre style={{ whiteSpace: "pre-wrap", fontSize: "0.92rem", maxHeight: 600, overflowY: "auto" }}>
          {debate.transcript}
        </pre>
      ) : activeSection ? (
        <div>
          <div className="muted" style={{ fontSize: "0.85rem", marginBottom: "0.4rem" }}>
            {activeSection.side ?? "—"}
            {activeSection.speaker && ` · ${activeSection.speaker}`}
          </div>
          <Utterances
            text={activeSection.text}
            speakers={speakers}
            definitions={definitions}
          />
        </div>
      ) : null}
    </div>
  );
}
