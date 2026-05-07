import { useMemo } from "react";
import { DebateSpeaker, Definition } from "../api";
import { AnnotatedText } from "./AnnotatedText";

type Utterance = {
  rawLabel: string;        // "说话人2" or "" if none parsed
  timestamp?: string;       // "00:36"
  text: string;
};

const LABEL_RE = /(说话人\d+)\s*((?:\d{1,2}:)?\d{1,2}:\d{2})?/g;

/**
 * Split text on 说话人N tags and return an Utterance per speaker turn.
 * If no labels are found, return a single utterance with the whole text.
 * Trailing/leading whitespace per utterance is trimmed; empty ones dropped.
 */
function parseUtterances(text: string): Utterance[] {
  const matches: { idx: number; len: number; label: string; ts?: string }[] = [];
  let m: RegExpExecArray | null;
  // Reset regex lastIndex per call (RE is module-level).
  LABEL_RE.lastIndex = 0;
  while ((m = LABEL_RE.exec(text)) !== null) {
    matches.push({ idx: m.index, len: m[0].length, label: m[1], ts: m[2] });
  }
  if (matches.length === 0) {
    const t = text.trim();
    return t ? [{ rawLabel: "", text: t }] : [];
  }
  const out: Utterance[] = [];
  // Capture any leading text before the first label as an unattributed utterance.
  const lead = text.slice(0, matches[0].idx).trim();
  if (lead) out.push({ rawLabel: "", text: lead });
  for (let i = 0; i < matches.length; i++) {
    const start = matches[i].idx + matches[i].len;
    const end = i + 1 < matches.length ? matches[i + 1].idx : text.length;
    const t = text.slice(start, end).trim();
    if (t) out.push({ rawLabel: matches[i].label, timestamp: matches[i].ts, text: t });
  }
  return out;
}

function speakerSideClass(side?: string | null): string {
  if (side === "正方") return "utterance-zheng";
  if (side === "反方") return "utterance-fan";
  return "utterance-neutral";
}

/**
 * Render section text as a sequence of utterance bubbles. Each bubble shows:
 *   - the role (e.g. "正方一辩"), or 说话人N if not yet mapped
 *   - timestamp if parsed
 *   - the speech text, with defined-term tooltips applied
 *
 * Single-speaker sections (where every utterance has the same label, or there
 * are no labels at all) collapse to a flat paragraph for readability.
 */
export function Utterances({
  text,
  speakers,
  definitions,
}: {
  text: string;
  speakers: DebateSpeaker[];
  definitions: Definition[];
}) {
  const utterances = useMemo(() => parseUtterances(text), [text]);
  const speakerMap = useMemo(
    () => new Map(speakers.map((s) => [s.raw_label, s])),
    [speakers],
  );

  if (utterances.length === 0) return null;

  // Detect single-speaker mode: <2 distinct labels (treat empty label as none).
  const distinctLabels = new Set(utterances.map((u) => u.rawLabel).filter(Boolean));
  const isMonologue = distinctLabels.size <= 1;

  if (isMonologue) {
    const fullText = utterances.map((u) => u.text).join("\n");
    return (
      <div style={{ fontSize: "0.95rem", lineHeight: 1.7 }}>
        <AnnotatedText text={fullText} definitions={definitions} />
      </div>
    );
  }

  return (
    <div className="utterances">
      {utterances.map((u, i) => {
        const sp = u.rawLabel ? speakerMap.get(u.rawLabel) : undefined;
        const role = sp?.role || u.rawLabel || "未知";
        const name = sp?.speaker_name;
        const side = sp?.side;
        return (
          <div key={i} className={`utterance ${speakerSideClass(side)}`}>
            <div className="utterance-meta">
              <span className="utterance-role">{role}</span>
              {name && <span className="utterance-name">· {name}</span>}
              {u.rawLabel && sp && <span className="utterance-raw">· {u.rawLabel}</span>}
              {u.timestamp && <span className="utterance-ts">· {u.timestamp}</span>}
            </div>
            <div className="utterance-text">
              <AnnotatedText text={u.text} definitions={definitions} />
            </div>
          </div>
        );
      })}
    </div>
  );
}
