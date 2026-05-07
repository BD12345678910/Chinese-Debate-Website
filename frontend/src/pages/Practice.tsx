import { useEffect, useRef, useState } from "react";
import {
  api,
  Argument,
  Practice as PracticeT,
  Rebuttal,
  RebuttalFeedback,
} from "../api";
import { EvaluationView } from "../components/EvaluationView";

type Mode = "free" | "rebuttal";
const REBUTTAL_LIMIT_SECONDS = 120;

export default function Practice() {
  const [mode, setMode] = useState<Mode>("free");

  return (
    <div className="main">
      <h2>练习与评价</h2>
      <div className="tabs">
        <button className={mode === "free" ? "active" : ""} onClick={() => setMode("free")}>自由练习</button>
        <button className={mode === "rebuttal" ? "active" : ""} onClick={() => setMode("rebuttal")}>反驳练习（2 分钟）</button>
      </div>
      {mode === "free" ? <FreePractice /> : <RebuttalPractice />}
    </div>
  );
}

// ============================================================
// Free practice (unchanged from before)
// ============================================================
function FreePractice() {
  const [motion, setMotion] = useState("");
  const [side, setSide] = useState("正方");
  const [recording, setRecording] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [last, setLast] = useState<PracticeT | null>(null);
  const [history, setHistory] = useState<PracticeT[]>([]);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const streamRef = useRef<MediaStream | null>(null);
  const uploadInputRef = useRef<HTMLInputElement | null>(null);

  async function loadHistory() {
    try { setHistory(await api.listPractice()); } catch { /* ignore */ }
  }
  useEffect(() => { loadHistory(); }, []);

  async function start() {
    setErr("");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      chunksRef.current = [];
      const rec = new MediaRecorder(stream, { mimeType: "audio/webm" });
      rec.ondataavailable = (e) => e.data.size > 0 && chunksRef.current.push(e.data);
      rec.onstop = onStop;
      rec.start();
      recorderRef.current = rec;
      setRecording(true);
    } catch (e) {
      setErr("无法访问麦克风：" + (e as Error).message);
    }
  }

  async function stop() {
    recorderRef.current?.stop();
    streamRef.current?.getTracks().forEach((t) => t.stop());
    setRecording(false);
  }

  async function onStop() {
    const blob = new Blob(chunksRef.current, { type: "audio/webm" });
    await submitBlob(blob);
  }

  async function submitBlob(blob: Blob) {
    if (blob.size === 0) {
      setErr("没有可提交的音频。");
      return;
    }
    setBusy(true); setErr("");
    try {
      const r = await api.practice(blob, motion, side);
      setLast(r);
      loadHistory();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function uploadFile(f: File) {
    // The backend re-derives the suffix from the upload's filename, and
    // faster-whisper handles common formats (mp3/wav/m4a/webm/ogg) via PyAV.
    await submitBlob(f);
  }

  return (
    <>
      <div className="card">
        <label>辩题（可选）</label>
        <input value={motion} onChange={(e) => setMotion(e.target.value)} style={{ width: "100%" }} />
        <div className="row" style={{ marginTop: "0.5rem" }}>
          <select value={side} onChange={(e) => setSide(e.target.value)}>
            <option value="正方">正方</option>
            <option value="反方">反方</option>
          </select>
          {!recording ? (
            <button onClick={start} disabled={busy}>🎙 开始录音</button>
          ) : (
            <button className="danger" onClick={stop}>⏹ 停止</button>
          )}
          <button
            className="secondary"
            disabled={busy || recording}
            onClick={() => uploadInputRef.current?.click()}
            title="上传一段已录好的音频文件（mp3 / wav / m4a / webm / ogg）"
          >
            ⬆ 上传音频
          </button>
          <input
            ref={uploadInputRef}
            type="file"
            accept="audio/*,.mp3,.wav,.m4a,.webm,.ogg"
            style={{ display: "none" }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) uploadFile(f);
              e.target.value = "";  // allow re-picking the same file
            }}
          />
          {recording && <span className="recording">● 录音中…</span>}
          {busy && <span className="muted">转写并评价中…</span>}
        </div>
        {err && <div className="error">{err}</div>}
      </div>

      {last && <PracticeResult p={last} />}

      <div className="card">
        <h3>历史</h3>
        {history.length === 0 && <div className="muted">还没有练习记录。</div>}
        {history.map((p) => <PracticeResult key={p.id} p={p} compact />)}
      </div>
    </>
  );
}

// ============================================================
// Rebuttal practice — random 立论 → 2 min timer → evaluate
// ============================================================
type Stage = "idle" | "ready" | "recording" | "uploading" | "done";

function RebuttalPractice() {
  const [stage, setStage] = useState<Stage>("idle");
  const [arg, setArg] = useState<Argument | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(REBUTTAL_LIMIT_SECONDS);
  const [err, setErr] = useState("");
  const [last, setLast] = useState<Rebuttal | null>(null);
  const [history, setHistory] = useState<Rebuttal[]>([]);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const streamRef = useRef<MediaStream | null>(null);
  const tickRef = useRef<number | null>(null);
  const startTimeRef = useRef<number>(0);
  const uploadInputRef = useRef<HTMLInputElement | null>(null);

  async function loadHistory() {
    try { setHistory(await api.listRebuttals()); } catch { /* ignore */ }
  }
  useEffect(() => { loadHistory(); }, []);
  useEffect(() => () => {
    clearTick();
    try { recorderRef.current?.stop(); } catch { /* already stopped */ }
    streamRef.current?.getTracks().forEach((t) => t.stop());
  }, []);

  function clearTick() {
    if (tickRef.current !== null) {
      window.clearInterval(tickRef.current);
      tickRef.current = null;
    }
  }

  async function fetchRandom() {
    setErr("");
    setLast(null);
    setConfirmed(false);
    setSecondsLeft(REBUTTAL_LIMIT_SECONDS);
    try {
      const a = await api.randomArgument();
      setArg(a);
      setStage("ready");
    } catch (e) {
      setErr((e as Error).message);
      setStage("idle");
    }
  }

  async function startSpeaking() {
    if (!arg) return;
    setErr("");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      chunksRef.current = [];
      const rec = new MediaRecorder(stream, { mimeType: "audio/webm" });
      rec.ondataavailable = (e) => e.data.size > 0 && chunksRef.current.push(e.data);
      rec.onstop = onStop;
      rec.start();
      recorderRef.current = rec;
      startTimeRef.current = Date.now();
      setStage("recording");
      setSecondsLeft(REBUTTAL_LIMIT_SECONDS);

      tickRef.current = window.setInterval(() => {
        const elapsed = Math.floor((Date.now() - startTimeRef.current) / 1000);
        const left = Math.max(0, REBUTTAL_LIMIT_SECONDS - elapsed);
        setSecondsLeft(left);
        if (left <= 0) stopRecording();
      }, 250);
    } catch (e) {
      setErr("无法访问麦克风：" + (e as Error).message);
    }
  }

  function stopRecording() {
    clearTick();
    try {
      recorderRef.current?.stop();
      streamRef.current?.getTracks().forEach((t) => t.stop());
    } catch { /* already stopped */ }
  }

  async function onStop() {
    if (!arg) return;
    const elapsed = Math.floor((Date.now() - startTimeRef.current) / 1000);
    const duration = Math.min(elapsed, REBUTTAL_LIMIT_SECONDS);
    const blob = new Blob(chunksRef.current, { type: "audio/webm" });
    if (blob.size === 0) {
      setErr("没有录到音频。");
      setStage("ready");
      return;
    }
    await submitBlob(blob, duration);
  }

  async function submitBlob(blob: Blob, duration: number) {
    if (!arg) return;
    setStage("uploading");
    try {
      const r = await api.submitRebuttal(blob, arg.id, duration);
      setLast(r);
      setStage("done");
      loadHistory();
    } catch (e) {
      setErr((e as Error).message);
      setStage("ready");
    }
  }

  async function uploadFile(f: File) {
    if (!arg) return;
    // Best-effort: read the audio file's actual duration from its header so
    // the saved row reflects reality rather than 0. Fall back to 0 if the
    // browser can't decode it (e.g. odd codec).
    let duration = 0;
    try {
      duration = Math.round(await readAudioDuration(f));
    } catch { /* keep 0 */ }
    await submitBlob(f, Math.min(duration, REBUTTAL_LIMIT_SECONDS));
  }

  function reset() {
    clearTick();
    setStage("idle");
    setArg(null);
    setLast(null);
    setConfirmed(false);
    setErr("");
    setSecondsLeft(REBUTTAL_LIMIT_SECONDS);
  }

  return (
    <>
      <div className="card">
        <h3>反驳练习</h3>
        <div className="muted" style={{ marginBottom: "0.75rem" }}>
          系统将随机展示一段 <strong>一辩立论</strong>。你有 <strong>2 分钟</strong>时间作出反驳发言，
          录音将自动停止并交由 AI 评价你反驳的针对性、论证强度与结构。
        </div>

        {stage === "idle" && (
          <button onClick={fetchRandom}>🎲 抽取一段立论</button>
        )}

        {arg && stage !== "idle" && (
          <div>
            <div className="muted" style={{ marginBottom: "0.25rem" }}>
              辩题：{arg.topic} ｜ 立场：{arg.side}（你需作为 {arg.side === "正方" ? "反方" : "正方"} 反驳）
              {arg.competition && ` ｜ ${arg.competition}`}
            </div>
            <div className="card" style={{ background: "var(--panel-2)", maxHeight: 320, overflowY: "auto" }}>
              <pre style={{ whiteSpace: "pre-wrap", margin: 0 }}>{arg.text}</pre>
            </div>
          </div>
        )}

        {stage === "ready" && (
          <div style={{ marginTop: "0.75rem" }}>
            <label className="row" style={{ gap: "0.5rem" }}>
              <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
              <span>我已阅读并理解上述立论的论点</span>
            </label>
            <div className="row" style={{ marginTop: "0.5rem" }}>
              <button onClick={startSpeaking} disabled={!confirmed}>▶ 开始反驳（2:00）</button>
              <button
                className="secondary"
                disabled={!confirmed}
                onClick={() => uploadInputRef.current?.click()}
                title="上传一段已录好的反驳音频文件"
              >
                ⬆ 上传音频
              </button>
              <input
                ref={uploadInputRef}
                type="file"
                accept="audio/*,.mp3,.wav,.m4a,.webm,.ogg"
                style={{ display: "none" }}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) uploadFile(f);
                  e.target.value = "";
                }}
              />
              <button className="secondary" onClick={fetchRandom}>🎲 换一段</button>
              <button className="secondary" onClick={reset}>取消</button>
            </div>
          </div>
        )}

        {stage === "recording" && (
          <div style={{ marginTop: "0.75rem" }}>
            <div className="row" style={{ gap: "1rem", alignItems: "center" }}>
              <Timer secondsLeft={secondsLeft} />
              <span className="recording">● 录音中…</span>
              <button className="danger" onClick={stopRecording}>⏹ 提前结束</button>
            </div>
          </div>
        )}

        {stage === "uploading" && (
          <div className="muted" style={{ marginTop: "0.75rem" }}>转写并评价中…</div>
        )}

        {err && <div className="error">{err}</div>}
      </div>

      {last && stage === "done" && (
        <RebuttalResult r={last} onAgain={fetchRandom} onReset={reset} />
      )}

      <div className="card">
        <h3>反驳练习历史</h3>
        {history.length === 0 && <div className="muted">尚无反驳记录。</div>}
        {history.map((r) => <RebuttalResult key={r.id} r={r} compact />)}
      </div>
    </>
  );
}

/** Read the duration of an audio file by letting the browser decode just the
 * header. Resolves to a number of seconds, or rejects on decode error. */
function readAudioDuration(file: File): Promise<number> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const a = new Audio();
    a.preload = "metadata";
    a.src = url;
    a.onloadedmetadata = () => {
      const d = a.duration;
      URL.revokeObjectURL(url);
      if (!isFinite(d) || isNaN(d)) reject(new Error("non-finite duration"));
      else resolve(d);
    };
    a.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("audio decode failed"));
    };
  });
}

function Timer({ secondsLeft }: { secondsLeft: number }) {
  const m = Math.floor(secondsLeft / 60);
  const s = secondsLeft % 60;
  const danger = secondsLeft <= 30;
  return (
    <span style={{
      fontFamily: "monospace", fontSize: "1.6rem", fontWeight: 600,
      color: danger ? "var(--danger)" : "var(--accent-2)",
    }}>
      {m}:{s.toString().padStart(2, "0")}
    </span>
  );
}

// ============================================================
// Result components
// ============================================================
const PRACTICE_MAX_SCORE = 5;

function PracticeResult({ p, compact }: { p: PracticeT; compact?: boolean }) {
  return (
    <div className="card" style={compact ? { background: "var(--panel-2)" } : undefined}>
      <div className="muted" style={{ fontSize: "0.85rem" }}>
        #{p.id} · {p.created_at} · {p.motion ?? "未指定辩题"} · {p.side ?? ""}
      </div>
      {p.feedback && (
        <div className="row score-row">
          <Score label="清晰" v={p.feedback.clarity.score}
                 max={p.feedback.clarity.max_score ?? PRACTICE_MAX_SCORE}
                 reason={p.feedback.clarity.reason} />
          <Score label="论证" v={p.feedback.argument_strength.score}
                 max={p.feedback.argument_strength.max_score ?? PRACTICE_MAX_SCORE}
                 reason={p.feedback.argument_strength.reason} />
          <Score label="结构" v={p.feedback.structure.score}
                 max={p.feedback.structure.max_score ?? PRACTICE_MAX_SCORE}
                 reason={p.feedback.structure.reason} />
        </div>
      )}
      <EvaluationView
        transcript={p.transcript ?? ""}
        annotations={p.feedback?.annotations ?? []}
        audioUrl={p.audio_url ?? null}
      />
    </div>
  );
}

function RebuttalResult({
  r, compact, onAgain, onReset,
}: {
  r: Rebuttal;
  compact?: boolean;
  onAgain?: () => void;
  onReset?: () => void;
}) {
  const fb = r.feedback as RebuttalFeedback | null | undefined;
  return (
    <div className="card" style={compact ? { background: "var(--panel-2)" } : undefined}>
      <div className="muted" style={{ fontSize: "0.85rem" }}>
        #{r.id} · {r.created_at} · 反驳 {r.argument.side} · {r.argument.topic}
        {r.duration_seconds != null && ` · ${r.duration_seconds}s`}
      </div>
      {fb && (
        <>
          <div className="row score-row">
            <Score label="针对性" v={fb.relevance.score}
                   max={fb.relevance.max_score ?? PRACTICE_MAX_SCORE}
                   reason={fb.relevance.reason} />
            <Score label="论证" v={fb.argument_strength.score}
                   max={fb.argument_strength.max_score ?? PRACTICE_MAX_SCORE}
                   reason={fb.argument_strength.reason} />
            <Score label="结构" v={fb.structure.score}
                   max={fb.structure.max_score ?? PRACTICE_MAX_SCORE}
                   reason={fb.structure.reason} />
          </div>
          {fb.summary && <div className="muted" style={{ marginTop: "0.5rem" }}>{fb.summary}</div>}
        </>
      )}
      <EvaluationView
        transcript={r.transcript ?? ""}
        annotations={fb?.annotations ?? []}
        audioUrl={r.audio_url ?? null}
      />
      <details style={{ marginTop: "0.5rem" }}>
        <summary className="muted">原立论</summary>
        <pre style={{ whiteSpace: "pre-wrap" }}>{r.argument.text}</pre>
      </details>
      {(onAgain || onReset) && (
        <div className="row" style={{ marginTop: "0.75rem" }}>
          {onAgain && <button onClick={onAgain}>再来一段</button>}
          {onReset && <button className="secondary" onClick={onReset}>结束</button>}
        </div>
      )}
    </div>
  );
}

/** Numeric score with explicit denominator and a circular fill ring. */
function Score({ label, v, max, reason }: {
  label: string; v: number; max: number; reason: string;
}) {
  const pct = Math.max(0, Math.min(100, (v / max) * 100));
  // Color ramp: red → amber → green as the ratio climbs.
  const color =
    pct >= 80 ? "var(--ok, #10b981)" :
    pct >= 60 ? "#f59e0b" :
    "var(--danger, #ef4444)";
  return (
    <div className="score-cell">
      <div className="score-ring" style={{
        background: `conic-gradient(${color} ${pct}%, var(--panel-2) 0)`,
      }}>
        <div className="score-ring-inner">
          <span className="score-num">{v}</span>
          <span className="score-max">/{max}</span>
        </div>
      </div>
      <div className="score-meta">
        <strong>{label}</strong>
        <div className="muted score-reason">{reason}</div>
      </div>
    </div>
  );
}
