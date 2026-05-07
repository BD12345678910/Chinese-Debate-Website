import { useMemo } from "react";
import { Definition } from "../api";

function escapeRegex(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * Render `text`, wrapping every occurrence of a defined term in a
 * <span> with a hover tooltip showing the verbatim definition(s).
 *
 * If a term is defined by both sides, both definitions appear in the tooltip.
 * Longer terms win against shorter overlapping ones (e.g. "幸福观" beats "幸福").
 */
export function AnnotatedText({
  text,
  definitions,
}: {
  text: string;
  definitions: Definition[];
}) {
  const { regex, byTerm } = useMemo(() => {
    if (definitions.length === 0) return { regex: null, byTerm: new Map() };
    const byTerm = new Map<string, Definition[]>();
    for (const d of definitions) {
      const list = byTerm.get(d.term) ?? [];
      list.push(d);
      byTerm.set(d.term, list);
    }
    const sorted = [...byTerm.keys()].sort((a, b) => b.length - a.length);
    const re = new RegExp(`(${sorted.map(escapeRegex).join("|")})`, "g");
    return { regex: re, byTerm };
  }, [definitions]);

  if (!regex) {
    return <span style={{ whiteSpace: "pre-wrap" }}>{text}</span>;
  }

  const parts = text.split(regex);
  return (
    <span style={{ whiteSpace: "pre-wrap" }}>
      {parts.map((part, i) => {
        const defs = byTerm.get(part);
        if (!defs) return <span key={i}>{part}</span>;
        return (
          <span key={i} className="defined-term" tabIndex={0}>
            {part}
            <span className="defined-tooltip" role="tooltip">
              {defs.map((d, j) => (
                <span key={j} className="defined-tooltip-row">
                  <strong>{d.side} 定义：</strong>
                  {d.definition}
                </span>
              ))}
            </span>
          </span>
        );
      })}
    </span>
  );
}
