import FullCalendar from "@fullcalendar/react";
import dayGridPlugin from "@fullcalendar/daygrid";
import interactionPlugin from "@fullcalendar/interaction";
import { FormEvent, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api, CalendarEvent, Competition } from "../api";

type Detail = {
  type: string;
  title: string;
  start: string;
  end?: string | null;
  props: Record<string, unknown>;
};

function isoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

/** Bucket an event count into one of four busy levels (1..4). 0 = empty. */
function busyLevel(count: number): number {
  if (count <= 0) return 0;
  if (count === 1) return 1;
  if (count === 2) return 2;
  if (count <= 4) return 3;
  return 4;
}

export default function Schedule() {
  const [events, setEvents] = useState<CalendarEvent[]>([]);
  const [comps, setComps] = useState<Competition[]>([]);
  const [name, setName] = useState("");
  const [motion, setMotion] = useState("");
  const [side, setSide] = useState<"正方" | "反方" | "">("");
  const [startsAt, setStartsAt] = useState("");
  const [endsAt, setEndsAt] = useState("");
  const [location, setLocation] = useState("");
  const [notes, setNotes] = useState("");
  const [err, setErr] = useState("");
  const [detail, setDetail] = useState<Detail | null>(null);
  const [dayList, setDayList] = useState<{ date: string; events: CalendarEvent[] } | null>(null);

  const navigate = useNavigate();

  async function load() {
    try {
      const [ev, c] = await Promise.all([api.schedule(), api.listCompetitions()]);
      setEvents(ev);
      setComps(c);
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  useEffect(() => { load(); }, []);

  // Bucket every event by ISO date so the heatmap can read counts in O(1).
  const byDay = useMemo(() => {
    const m = new Map<string, CalendarEvent[]>();
    for (const e of events) {
      if (!e.start) continue;
      const d = new Date(e.start);
      if (isNaN(d.getTime())) continue;
      const k = isoDate(d);
      if (!m.has(k)) m.set(k, []);
      m.get(k)!.push(e);
    }
    return m;
  }, [events]);

  async function add(e: FormEvent) {
    e.preventDefault();
    setErr("");
    try {
      await api.createCompetition({
        name, motion: motion || null, side: side || null,
        starts_at: new Date(startsAt).toISOString(),
        ends_at: endsAt ? new Date(endsAt).toISOString() : null,
        location: location || null, notes: notes || null,
      });
      setName(""); setMotion(""); setSide(""); setStartsAt(""); setEndsAt(""); setLocation(""); setNotes("");
      load();
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  async function del(id: number) {
    if (!confirm("删除此赛事及其备赛时段？")) return;
    try {
      await api.deleteCompetition(id);
      load();
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  function openEventDetail(e: CalendarEvent) {
    const ext = (e.extendedProps ?? {}) as Record<string, unknown>;
    setDayList(null);
    setDetail({
      type: String(ext.type ?? "event"),
      title: e.title,
      start: e.start,
      end: e.end ?? null,
      props: ext,
    });
  }

  return (
    <div className="main">
      <h2>日历</h2>

      <div className="card">
        <div className="cal-legend muted">
          颜色越红代表当日安排越多 · 点击日期查看具体安排
          <span className="cal-legend-swatches">
            <span className="busy-swatch busy-1" /> 1
            <span className="busy-swatch busy-2" /> 2
            <span className="busy-swatch busy-3" /> 3-4
            <span className="busy-swatch busy-4" /> 5+
          </span>
        </div>
        <FullCalendar
          plugins={[dayGridPlugin, interactionPlugin]}
          initialView="dayGridMonth"
          height="auto"
          fixedWeekCount={false}
          headerToolbar={{ left: "prev,next today", center: "title", right: "" }}
          // No event tiles — busyness is encoded purely as cell colour. Click
          // a cell to pop up that day's actual list.
          events={[]}
          dayCellClassNames={(arg) => {
            const k = isoDate(arg.date);
            const lvl = busyLevel(byDay.get(k)?.length ?? 0);
            return lvl > 0 ? [`busy-${lvl}`] : [];
          }}
          dayCellContent={(arg) => {
            const k = isoDate(arg.date);
            const count = byDay.get(k)?.length ?? 0;
            return (
              <div className="cal-cell">
                <span className="cal-day-num">{arg.dayNumberText}</span>
                {arg.isToday && <span className="cal-today">TODAY</span>}
                {count > 0 && <span className="cal-count">{count}</span>}
              </div>
            );
          }}
          dateClick={(info) => {
            const evs = byDay.get(info.dateStr) ?? [];
            setDayList({ date: info.dateStr, events: evs });
          }}
        />
      </div>

      <div className="card">
        <h3>添加赛事</h3>
        <form onSubmit={add}>
          <label>赛事名称 *</label>
          <input value={name} onChange={(e) => setName(e.target.value)} required style={{ width: "100%" }} />

          <div className="row" style={{ marginTop: "0.5rem" }}>
            <div style={{ flex: 1 }}>
              <label>开始时间 *</label>
              <input type="datetime-local" value={startsAt} onChange={(e) => setStartsAt(e.target.value)} required style={{ width: "100%" }} />
            </div>
            <div style={{ flex: 1 }}>
              <label>结束时间</label>
              <input type="datetime-local" value={endsAt} onChange={(e) => setEndsAt(e.target.value)} style={{ width: "100%" }} />
            </div>
          </div>

          <div className="row">
            <div style={{ flex: 2 }}>
              <label>辩题</label>
              <input value={motion} onChange={(e) => setMotion(e.target.value)} style={{ width: "100%" }} />
            </div>
            <div style={{ flex: 1 }}>
              <label>立场</label>
              <select value={side} onChange={(e) => setSide(e.target.value as "" | "正方" | "反方")} style={{ width: "100%" }}>
                <option value="">未定</option>
                <option value="正方">正方</option>
                <option value="反方">反方</option>
              </select>
            </div>
            <div style={{ flex: 1 }}>
              <label>地点</label>
              <input value={location} onChange={(e) => setLocation(e.target.value)} style={{ width: "100%" }} />
            </div>
          </div>

          <label>备注</label>
          <textarea value={notes} onChange={(e) => setNotes(e.target.value)} style={{ minHeight: "4rem" }} />

          {err && <div className="error">{err}</div>}
          <button type="submit" style={{ marginTop: "0.5rem" }}>添加</button>
        </form>
      </div>

      <div className="card">
        <h3>赛事列表</h3>
        {comps.length === 0 && <div className="muted">尚无赛事。</div>}
        {comps.map((c) => (
          <div key={c.id} className="card" style={{ background: "var(--panel-2)" }}>
            <div className="row">
              <div style={{ flex: 1 }}>
                <strong>{c.name}</strong>
                <div className="muted">
                  {new Date(c.starts_at).toLocaleString("zh-CN")} {c.location && `· ${c.location}`}
                </div>
                {c.motion && <div>{c.motion} <span className="muted">({c.side ?? "未定"})</span></div>}
                <div className="muted" style={{ fontSize: "0.85rem", marginTop: "0.4rem" }}>
                  备赛时段：{c.prep_blocks.length} 段（T-7d / T-3d / T-1d，自动生成）
                </div>
              </div>
              <button className="danger" onClick={() => del(c.id)}>删除</button>
            </div>
          </div>
        ))}
      </div>

      {dayList && (
        <DayListModal
          date={dayList.date}
          events={dayList.events}
          onClose={() => setDayList(null)}
          onPick={openEventDetail}
        />
      )}

      {detail && (
        <EventDetail
          detail={detail}
          onClose={() => setDetail(null)}
          onJump={(docId) => { setDetail(null); navigate(`/write/${docId}`); }}
        />
      )}
    </div>
  );
}

function DayListModal({
  date, events, onClose, onPick,
}: {
  date: string;
  events: CalendarEvent[];
  onClose: () => void;
  onPick: (e: CalendarEvent) => void;
}) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);

  const sorted = [...events].sort((a, b) => (a.start || "").localeCompare(b.start || ""));
  const prettyDate = new Date(date + "T00:00").toLocaleDateString("zh-CN", {
    year: "numeric", month: "long", day: "numeric", weekday: "short",
  });

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="row" style={{ marginBottom: "0.5rem" }}>
          <h3 style={{ margin: 0, flex: 1 }}>{prettyDate}</h3>
          <button className="secondary" onClick={onClose}>关闭</button>
        </div>
        {sorted.length === 0 && <div className="muted">这天没有任何安排。</div>}
        <div className="day-list">
          {sorted.map((e) => {
            const ext = (e.extendedProps ?? {}) as Record<string, unknown>;
            const tp = String(ext.type ?? "");
            const time = e.start
              ? new Date(e.start).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })
              : "";
            return (
              <div key={e.id} className={`day-list-item type-${tp}`} onClick={() => onPick(e)}>
                <span className="day-list-time">{time}</span>
                <span className="day-list-title">{e.title}</span>
                <span className="day-list-arrow">›</span>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

function EventDetail({
  detail, onClose, onJump,
}: {
  detail: Detail;
  onClose: () => void;
  onJump: (docId: number) => void;
}) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);

  const fmt = (iso: string | null | undefined) =>
    iso ? new Date(iso).toLocaleString("zh-CN") : "—";

  const p = detail.props;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="row" style={{ marginBottom: "0.5rem" }}>
          <h3 style={{ margin: 0, flex: 1 }}>{detail.title}</h3>
          <button className="secondary" onClick={onClose}>关闭</button>
        </div>
        <div className="muted" style={{ marginBottom: "0.5rem" }}>
          {fmt(detail.start)}{detail.end ? ` — ${fmt(detail.end)}` : ""}
        </div>

        {detail.type === "competition" && (
          <>
            {p.motion ? <div><strong>辩题：</strong>{String(p.motion)}</div> : null}
            {p.side ? <div><strong>立场：</strong>{String(p.side)}</div> : null}
            {p.location ? <div><strong>地点：</strong>{String(p.location)}</div> : null}
            {p.notes ? (
              <div style={{ marginTop: "0.5rem" }}>
                <strong>备注：</strong>
                <div style={{ whiteSpace: "pre-wrap", marginTop: "0.3rem" }}>{String(p.notes)}</div>
              </div>
            ) : null}
          </>
        )}

        {detail.type === "prep" && (
          <>
            <div><strong>类型：</strong>备赛时段</div>
            <div><strong>所属赛事：</strong>{String(p.competition_name ?? "")}</div>
            {p.label ? <div><strong>说明：</strong>{String(p.label)}</div> : null}
          </>
        )}

        {detail.type === "task" && (
          <>
            <div><strong>所属文档：</strong>{String(p.document_title ?? "—")}</div>
            <div><strong>指派给：</strong>
              {p.assignee_label === "all" ? "所有人"
                : p.assignee_email ? String(p.assignee_email)
                : "未指派"}
            </div>
            <div><strong>状态：</strong>{p.completed ? "已完成 ✅" : "进行中 ⏳"}</div>
            <div style={{ marginTop: "0.5rem" }}>
              <strong>描述：</strong>
              <div style={{ whiteSpace: "pre-wrap", marginTop: "0.3rem" }}>{String(p.description ?? "")}</div>
            </div>
            {typeof p.document_id === "number" && (
              <button style={{ marginTop: "0.75rem" }}
                      onClick={() => onJump(p.document_id as number)}>
                跳转到该文档
              </button>
            )}
          </>
        )}
      </div>
    </div>
  );
}
