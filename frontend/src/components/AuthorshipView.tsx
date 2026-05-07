import { useMemo } from "react";
import { AuthorshipRun } from "../api";

/** Stable hue per author so colors stay consistent across renders and across
 * collaborators. djb2-style hash of the email. */
function hueOf(email: string): number {
  let h = 5381;
  for (let i = 0; i < email.length; i++) h = ((h << 5) + h + email.charCodeAt(i)) >>> 0;
  return h % 360;
}

/** A flat (text, author) slice, derived from the authorship runs aligned
 * against `content`. */
type Slice = { text: string; author: string };

function buildSlices(content: string, authorship: AuthorshipRun[]): Slice[] {
  const out: Slice[] = [];
  let cursor = 0;
  for (const r of authorship) {
    const text = content.slice(cursor, cursor + r.n);
    if (text) out.push({ text, author: r.a });
    cursor += r.n;
  }
  if (cursor < content.length) {
    out.push({ text: content.slice(cursor), author: "?" });
  }
  return out;
}

/** Slice the per-author data into one entry per line of `content`, splitting
 * runs at every `\n`. Each line keeps its own list of (text, author) slices
 * plus its dominant author (whoever contributed the most characters). */
type Line = {
  slices: Slice[];
  dominant: string;
  authors: Map<string, number>;
};

function buildLines(slices: Slice[]): Line[] {
  const lines: Line[] = [];
  let current: Line = { slices: [], dominant: "", authors: new Map() };

  function bumpAuthor(line: Line, author: string, n: number) {
    line.authors.set(author, (line.authors.get(author) ?? 0) + n);
  }

  function endLine() {
    if (current.slices.length === 0 && current.authors.size === 0) {
      lines.push({ slices: [{ text: "", author: "" }], dominant: "", authors: new Map() });
    } else {
      let best = "";
      let bestCount = -1;
      for (const [a, c] of current.authors) {
        if (c > bestCount) { best = a; bestCount = c; }
      }
      current.dominant = best;
      lines.push(current);
    }
    current = { slices: [], dominant: "", authors: new Map() };
  }

  for (const s of slices) {
    let i = 0;
    while (i < s.text.length) {
      const nl = s.text.indexOf("\n", i);
      if (nl === -1) {
        const piece = s.text.slice(i);
        if (piece) {
          current.slices.push({ text: piece, author: s.author });
          bumpAuthor(current, s.author, piece.length);
        }
        break;
      }
      const piece = s.text.slice(i, nl);
      if (piece) {
        current.slices.push({ text: piece, author: s.author });
        bumpAuthor(current, s.author, piece.length);
      }
      endLine();
      i = nl + 1;
    }
  }
  // Trailing line (no terminating \n).
  endLine();
  return lines;
}

/**
 * Always-visible read-only mirror of the doc with per-character authorship.
 *
 * Layout per line:
 *   - Left: the markdown source text. Each character gets a partial-transparent
 *     underline in its author's color.
 *   - Right: a fixed gutter colored by the line's *dominant* author, so even
 *     at a glance you can read the doc as a vertical stripe of who-wrote-what.
 *
 * Below: a legend listing every author + their swatch.
 *
 * Renders nothing when authorship is null (imported / untracked doc).
 */
export function AuthorshipView({
  content,
  authorship,
}: {
  content: string;
  authorship: AuthorshipRun[] | null | undefined;
}) {
  const { lines, authors } = useMemo(() => {
    if (!authorship) return { lines: [] as Line[], authors: [] as string[] };
    const slices = buildSlices(content, authorship);
    const ls = buildLines(slices);
    const seen = new Set<string>();
    for (const l of ls) for (const a of l.authors.keys()) if (a) seen.add(a);
    return { lines: ls, authors: Array.from(seen) };
  }, [content, authorship]);

  if (!authorship) return null;

  if (content.length === 0) {
    return (
      <div className="author-overlay-wrap">
        <div className="author-overlay-head">✍ 逐字作者</div>
        <div className="muted" style={{ fontSize: "0.88rem" }}>
          文档为空，开始打字后即可看到逐词作者标记。
        </div>
      </div>
    );
  }

  return (
    <div className="author-overlay-wrap">
      <div className="author-overlay-head">
        ✍ 逐字作者
        <span className="muted" style={{ marginLeft: "0.5rem", fontWeight: 400 }}>
          每行右侧色条 = 该行主要作者；下划线 = 各字符的作者
        </span>
      </div>

      <div className="author-overlay">
        {lines.map((line, i) => {
          const domHue = line.dominant ? hueOf(line.dominant) : 220;
          const gutterColor = line.dominant
            ? `hsl(${domHue} 70% 55%)`
            : "transparent";
          return (
            <div className="author-line" key={i}>
              <div className="author-line-text">
                {line.slices.length === 0 ? (
                  <span>&nbsp;</span>
                ) : (
                  line.slices.map((s, j) => {
                    if (!s.author) return <span key={j}>{s.text}</span>;
                    const hue = hueOf(s.author);
                    return (
                      <span
                        key={j}
                        className="author-run"
                        style={{
                          textDecoration: "underline",
                          textDecorationColor: `hsl(${hue} 80% 60% / 0.55)`,
                          textDecorationThickness: "2px",
                          textUnderlineOffset: "2px",
                        }}
                        title={s.author}
                      >
                        {s.text}
                      </span>
                    );
                  })
                )}
              </div>
              <div
                className="author-line-gutter"
                style={{ background: gutterColor }}
                title={line.dominant || "无内容"}
              />
            </div>
          );
        })}
      </div>

      {authors.length > 0 && (
        <div className="author-legend">
          <span className="muted">作者：</span>
          {authors.map((a) => {
            const hue = hueOf(a);
            return (
              <span key={a} title={a}>
                <span
                  className="author-legend-swatch"
                  style={{ background: `hsl(${hue} 70% 55%)` }}
                />
                {a}
              </span>
            );
          })}
        </div>
      )}
    </div>
  );
}
