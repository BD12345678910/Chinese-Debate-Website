import { useEffect, useMemo, useState } from "react";
import { api, TranscriptAnnotation, AnnotationCategory } from "../api";

const CATEGORY_LABELS: Record<AnnotationCategory, string> = {
  redundant: "重复",
  contradiction: "矛盾",
  vague: "模糊",
  fallacy: "谬误",
  irrelevant: "偏题",
  mitigation: "削弱替代反驳",
};

/** A single rendered slice of the transcript: either plain text or a span
 * tied to one annotation. Built up by walking annotation matches in order. */
type Slice =
  | { kind: "text"; text: string }
  | { kind: "annot"; text: string; index: number; annot: TranscriptAnnotation };

/** Locate the first verbatim occurrence of each annotation's quote and
 * partition the transcript into a flat list of slices we can render in one
 * pass. Annotations whose quote can't be found are skipped (the server has
 * already validated them, so this is just defence in depth) and ones whose
 * range overlaps an earlier match are also skipped so we never produce
 * tangled markup. */
function buildSlices(transcript: string, annots: TranscriptAnnotation[]): {
  slices: Slice[];
  matched: { annot: TranscriptAnnotation; index: number }[];
} {
  const ranges: { start: number; end: number; index: number; annot: TranscriptAnnotation }[] = [];
  for (let i = 0; i < annots.length; i++) {
    const a = annots[i];
    const idx = transcript.indexOf(a.quote);
    if (idx < 0) continue;
    const start = idx;
    const end = idx + a.quote.length;
    if (ranges.some((r) => !(end <= r.start || start >= r.end))) continue;
    ranges.push({ start, end, index: i, annot: a });
  }
  ranges.sort((a, b) => a.start - b.start);

  const slices: Slice[] = [];
  let cursor = 0;
  for (const r of ranges) {
    if (r.start > cursor) {
      slices.push({ kind: "text", text: transcript.slice(cursor, r.start) });
    }
    slices.push({
      kind: "annot",
      text: transcript.slice(r.start, r.end),
      index: r.index,
      annot: r.annot,
    });
    cursor = r.end;
  }
  if (cursor < transcript.length) {
    slices.push({ kind: "text", text: transcript.slice(cursor) });
  }
  return {
    slices,
    matched: ranges.map((r) => ({ annot: r.annot, index: r.index })),
  };
}

/** Lazy `<audio>` player. Loads the recording on demand (so the history list
 * doesn't hammer the server with 50 GETs) and revokes its blob URL on unmount
 * to avoid leaks. Surfaces a clear error inline if the file is missing. */
function AudioPlayback({ url }: { url: string }) {
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    return () => {
      if (blobUrl) URL.revokeObjectURL(blobUrl);
    };
  }, [blobUrl]);

  async function load() {
    if (blobUrl || busy) return;
    setBusy(true); setErr(null);
    try {
      setBlobUrl(await api.fetchAudioBlobUrl(url));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (err) return <div className="error" style={{ marginTop: "0.4rem" }}>{err}</div>;
  if (!blobUrl) {
    return (
      <button className="secondary audio-load-btn" onClick={load} disabled={busy}>
        {busy ? "加载中…" : "🔊 播放原始录音"}
      </button>
    );
  }
  return <audio className="audio-playback" controls src={blobUrl} preload="auto" />;
}

/**
 * Highlights every annotated span inside `transcript` and renders a
 * side-by-side panel of feedback cards. Hovering a card glows its span;
 * hovering a span glows its card. Each pair shares the same numeric badge.
 *
 * The transcript box is always rendered (even when empty) so the user can
 * verify what whisper actually heard — silent rendering was hiding bugs.
 *
 * Layout collapses to single-column on narrow screens via CSS.
 */
export function EvaluationView({
  transcript,
  annotations,
  audioUrl,
}: {
  transcript: string | null | undefined;
  annotations: TranscriptAnnotation[];
  audioUrl?: string | null;
}) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const safeTranscript = transcript ?? "";
  const { slices, matched } = useMemo(
    () => buildSlices(safeTranscript, annotations ?? []),
    [safeTranscript, annotations],
  );

  // Only annotations that actually matched get a badge so users don't see
  // ① ② ③ ⑤ with a missing ④.
  const badgeOf = new Map<number, number>();
  matched.forEach((m, displayIdx) => badgeOf.set(m.index, displayIdx + 1));

  const empty = safeTranscript.trim().length === 0;

  return (
    <div className="eval-view">
      <div className="eval-transcript">
        <div className="eval-transcript-head">
          <span style={{ flex: 1 }}>📜 Whisper 转写（带逐字注释）</span>
          {audioUrl && <AudioPlayback url={audioUrl} />}
        </div>
        <div className="eval-transcript-body">
          {empty ? (
            <span className="muted">
              Whisper 未识别到任何文字。
              {audioUrl && " 请点击右上方按钮试听原始录音确认。"}
            </span>
          ) : (
            slices.map((s, i) => {
              if (s.kind === "text") return <span key={i}>{s.text}</span>;
              const badge = badgeOf.get(s.index)!;
              const cls =
                `annot-mark annot-${s.annot.kind}` +
                (hoverIdx === s.index ? " is-active" : "");
              return (
                <mark
                  key={i}
                  className={cls}
                  onMouseEnter={() => setHoverIdx(s.index)}
                  onMouseLeave={() => setHoverIdx((v) => (v === s.index ? null : v))}
                  title={s.annot.reason}
                >
                  {s.text}
                  <sup className="annot-badge">{badge}</sup>
                </mark>
              );
            })
          )}
        </div>
      </div>

      <div className="eval-callouts">
        <div className="eval-callouts-head">💬 注释（{matched.length}）</div>
        {matched.length === 0 && (
          <div className="muted" style={{ fontSize: "0.88rem" }}>
            {empty
              ? "未生成注释（无转写文本）。"
              : "本次发言未生成具体注释——可能 AI 未找到足够具体的亮点 / 问题。"}
          </div>
        )}
        {matched.map((m, displayIdx) => {
          const a = m.annot;
          const cls =
            `eval-callout eval-callout-${a.kind}` +
            (hoverIdx === m.index ? " is-active" : "");
          return (
            <div
              key={displayIdx}
              className={cls}
              onMouseEnter={() => setHoverIdx(m.index)}
              onMouseLeave={() => setHoverIdx((v) => (v === m.index ? null : v))}
            >
              <div className="eval-callout-head">
                <span className="eval-callout-num">{displayIdx + 1}</span>
                <span className="eval-callout-tag">
                  {a.kind === "good" ? "✓ 亮点" : "✗ 问题"}
                </span>
                {a.kind === "bad" && a.category && (
                  <span className="eval-callout-cat" title={a.category}>
                    {CATEGORY_LABELS[a.category]}
                  </span>
                )}
              </div>
              <blockquote className="eval-callout-quote">「{a.quote}」</blockquote>
              <div className="eval-callout-reason">{a.reason}</div>
              {a.kind === "bad" && a.suggestion && (
                <div className="eval-callout-suggestion">
                  <strong>建议：</strong>
                  {a.suggestion}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
