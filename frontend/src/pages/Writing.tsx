import { forwardRef, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { EditorContent, useEditor, Editor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import Placeholder from "@tiptap/extension-placeholder";
import Link from "@tiptap/extension-link";
import { Markdown } from "tiptap-markdown";
import {
  api,
  AuthorshipRun,
  Collaborator,
  CounterArgument,
  DocumentOut,
  DocumentSummary,
  DocumentTask,
  EvaluateIssue,
  EvidenceResult,
  RebutIssue,
  SharePermission,
} from "../api";
import { AuthorshipView } from "../components/AuthorshipView";

const SUMMARIZE_THRESHOLD = 20;
const ORGANIZE_THRESHOLD = 200;
const AUTOSAVE_MS = 800;
const AUTO_EVAL_MS = 5000;
const AUTO_EVAL_MIN_CHARS = 40;
const AUTOCOMPLETE_MIN = 2;
const AUTOCOMPLETE_MAX = 6;

type ModalState =
  | { type: null }
  | { type: "share" }
  | { type: "rebut" }
  | { type: "counter" };

type EvidenceMode = "keyword" | "llm" | "evidence";

/** A single open evidence-search panel. Multiple can coexist so the user can
 * compare results from different search backends side-by-side. */
type EvidencePanel = { id: string; mode: EvidenceMode };

// ============================================================
// Helpers — vocabulary, deadlines, NL task parsing
// ============================================================

const CJK_RE = /[一-鿿]/;

/** Build a frequency map of words for the autocomplete suggestions. Includes
 * English words (≥2 alpha chars) and overlapping CJK n-grams (length 2..4). */
function buildVocab(text: string): Map<string, number> {
  const map = new Map<string, number>();
  if (!text) return map;
  const bump = (w: string) => map.set(w, (map.get(w) ?? 0) + 1);

  for (const m of text.matchAll(/[A-Za-z][A-Za-z\-']{1,}/g)) bump(m[0]);

  // CJK n-grams: walk every position and yield substrings of length 2..4 that
  // are entirely CJK characters. Cheap and good enough for completion.
  for (let i = 0; i < text.length; i++) {
    if (!CJK_RE.test(text[i])) continue;
    for (const len of [2, 3, 4]) {
      if (i + len > text.length) break;
      const sub = text.slice(i, i + len);
      let ok = true;
      for (const ch of sub) if (!CJK_RE.test(ch)) { ok = false; break; }
      if (!ok) break;
      bump(sub);
    }
  }
  return map;
}

/** Find the "word-like" prefix immediately before the caret position. Returns
 * the prefix string and the document offset where it starts. */
function prefixBeforeCaret(editor: Editor): { prefix: string; from: number } {
  const { from } = editor.state.selection;
  const before = editor.state.doc.textBetween(Math.max(0, from - 12), from, "\n", " ");
  // Match either a trailing alphabetic run OR a trailing CJK run.
  const m = /([A-Za-z][A-Za-z\-']{0,})$|([一-鿿]{1,})$/.exec(before);
  if (!m) return { prefix: "", from };
  const prefix = m[1] ?? m[2] ?? "";
  return { prefix, from: from - prefix.length };
}

function suggestionsFor(prefix: string, vocab: Map<string, number>): string[] {
  if (prefix.length < AUTOCOMPLETE_MIN) return [];
  const lower = prefix.toLowerCase();
  const isAlpha = /^[A-Za-z]/.test(prefix);
  const candidates: { word: string; freq: number }[] = [];
  for (const [w, f] of vocab) {
    if (w === prefix) continue;
    if (isAlpha) {
      if (w.toLowerCase().startsWith(lower) && w.length > prefix.length) {
        candidates.push({ word: w, freq: f });
      }
    } else {
      if (w.startsWith(prefix) && w.length > prefix.length) {
        candidates.push({ word: w, freq: f });
      }
    }
  }
  candidates.sort((a, b) => b.freq - a.freq || a.word.length - b.word.length);
  return candidates.slice(0, AUTOCOMPLETE_MAX).map((c) => c.word);
}

/**
 * Parse a natural-language task command of the form
 *   `@user task description -ddl 2026/05/10 16:00`
 * Returns { assignee, description, deadline } or null if unparseable.
 *
 * Deadline rules:
 *   - `yyyy/mm/dd hh:mm` (or ` `-separated), or `yyyy-mm-dd`
 *   - bare `hh:mm` → today if not yet passed, otherwise tomorrow
 *   - missing → null (server stores no deadline)
 */
function parseTaskCommand(input: string): {
  assignee: string | null;
  assigneeIsAll: boolean;
  description: string;
  deadline: Date | null;
} | null {
  const text = input.trim();
  if (!text) return null;

  let assignee: string | null = null;
  let assigneeIsAll = false;
  let rest = text;

  const at = /^@([一-鿿A-Za-z0-9._\-]+)\s+/.exec(rest);
  if (at) {
    if (at[1].toLowerCase() === "all") assigneeIsAll = true;
    else assignee = at[1];
    rest = rest.slice(at[0].length);
  }

  let deadline: Date | null = null;
  const ddl = /\s-ddl\s+(.+?)\s*$/.exec(rest);
  if (ddl) {
    deadline = parseDeadline(ddl[1]);
    rest = rest.slice(0, ddl.index).trim();
  }

  if (!rest) return null;
  return { assignee, assigneeIsAll, description: rest, deadline };
}

function parseDeadline(raw: string): Date | null {
  const s = raw.trim();
  // yyyy/mm/dd hh:mm  or  yyyy-mm-dd hh:mm
  let m = /^(\d{4})[\/\-](\d{1,2})[\/\-](\d{1,2})(?:[\sT](\d{1,2}):(\d{2}))?$/.exec(s);
  if (m) {
    const [, y, mo, d, hh, mm] = m;
    const dt = new Date(Number(y), Number(mo) - 1, Number(d), Number(hh ?? 23), Number(mm ?? 59));
    return isNaN(dt.getTime()) ? null : dt;
  }
  // bare hh:mm  (today or tomorrow)
  m = /^(\d{1,2}):(\d{2})$/.exec(s);
  if (m) {
    const [, hh, mm] = m;
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate(), Number(hh), Number(mm));
    if (today.getTime() <= now.getTime()) today.setDate(today.getDate() + 1);
    return today;
  }
  return null;
}

function fmtDeadline(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "";
  const now = new Date();
  const same = d.toDateString() === now.toDateString();
  const tom = new Date(now); tom.setDate(tom.getDate() + 1);
  const isTom = d.toDateString() === tom.toDateString();
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  if (same) return `今天 ${hh}:${mm}`;
  if (isTom) return `明天 ${hh}:${mm}`;
  return `${d.getFullYear()}/${String(d.getMonth() + 1).padStart(2, "0")}/${String(d.getDate()).padStart(2, "0")} ${hh}:${mm}`;
}

function safeFilename(name: string): string {
  return (name || "document").replace(/[\\\/:*?"<>|]/g, "_").trim() || "document";
}

/** Trigger a browser download of the doc body as a .md file. */
function exportMarkdown(title: string, content: string) {
  const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${safeFilename(title)}.md`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Open a print-styled window with the rendered HTML and call window.print().
 * The user picks "Save as PDF" in the browser's print dialog — which is
 * universal and means we don't need to ship a PDF library. */
function exportPDF(title: string, htmlBody: string) {
  const w = window.open("", "_blank", "width=900,height=1100");
  if (!w) {
    alert("浏览器阻止了弹出窗口，请允许后再试。");
    return;
  }
  const safe = (title || "未命名").replace(/</g, "&lt;");
  const css = `
    body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
           color: #111; max-width: 760px; margin: 2rem auto; padding: 0 1rem; line-height: 1.7; }
    h1 { font-size: 1.8rem; border-bottom: 1px solid #ddd; padding-bottom: 0.4rem; }
    h2 { font-size: 1.4rem; margin-top: 1.5rem; }
    h3 { font-size: 1.15rem; }
    blockquote { border-left: 3px solid #999; margin: 0.6rem 0; padding: 0.4rem 0.8rem;
                 color: #444; background: #f6f6f6; }
    code { background: #eee; padding: 0 0.3rem; border-radius: 3px; font-size: 0.9em; }
    pre { background: #f0f0f0; padding: 0.8rem; border-radius: 4px; overflow-x: auto;
          font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }
    pre code { background: transparent; padding: 0; }
    a { color: #1d4ed8; }
    hr { border: 0; border-top: 1px solid #ccc; margin: 1.2rem 0; }
    @media print { @page { margin: 1.5cm; } a { color: #000; text-decoration: none; } }
  `;
  w.document.open();
  w.document.write(`<!DOCTYPE html><html><head><meta charset="utf-8">
    <title>${safe}</title><style>${css}</style></head>
    <body><h1>${safe}</h1>${htmlBody}</body></html>`);
  w.document.close();
  w.onload = () => {
    try { w.focus(); w.print(); } catch {}
  };
}

// Extract heading rows for the table-of-contents from the live editor doc.
function buildToc(editor: Editor | null): { id: string; level: number; text: string; pos: number }[] {
  if (!editor) return [];
  const out: { id: string; level: number; text: string; pos: number }[] = [];
  let i = 0;
  editor.state.doc.descendants((node, pos) => {
    if (node.type.name === "heading") {
      const text = node.textContent.trim();
      if (text) out.push({ id: `toc-${i++}`, level: node.attrs.level ?? 1, text, pos });
    }
    return true;
  });
  return out;
}

// ============================================================
// Writing main page
// ============================================================
export default function Writing() {
  const { id: idParam } = useParams<{ id?: string }>();
  const [search] = useSearchParams();
  const navigate = useNavigate();
  const shareToken = search.get("share") ?? undefined;
  const docId = idParam ? Number(idParam) : null;

  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [doc, setDoc] = useState<DocumentOut | null>(null);
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [collabs, setCollabs] = useState<Collaborator[]>([]);
  const [tasks, setTasks] = useState<DocumentTask[]>([]);
  const [peers, setPeers] = useState(1);
  const [savingState, setSavingState] = useState<"idle" | "saving" | "saved">("idle");
  const [err, setErr] = useState("");
  const [issues, setIssues] = useState<EvaluateIssue[]>([]);
  const [evaluating, setEvaluating] = useState(false);
  const [modal, setModal] = useState<ModalState>({ type: null });
  const [evidencePanels, setEvidencePanels] = useState<EvidencePanel[]>([]);
  const [evidenceMenuOpen, setEvidenceMenuOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [tocOpen, setTocOpen] = useState(true);
  const [authorship, setAuthorship] = useState<AuthorshipRun[] | null>(null);

  function openEvidence(mode: EvidenceMode) {
    setEvidenceMenuOpen(false);
    setEvidencePanels((arr) =>
      arr.some((p) => p.mode === mode)
        ? arr  // already open — leave it alone so unfinished work isn't lost
        : [...arr, { id: `${mode}-${Date.now()}`, mode }],
    );
  }
  function closeEvidence(id: string) {
    setEvidencePanels((arr) => arr.filter((p) => p.id !== id));
  }

  const [sel, setSel] = useState<{ start: number; end: number; text: string }>({
    start: 0, end: 0, text: "",
  });
  const [autocomplete, setAutocomplete] = useState<{
    prefix: string; options: string[]; selected: number;
    x: number; y: number; from: number;
  } | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const lastSentRef = useRef<{ title: string; content: string } | null>(null);
  const saveTimerRef = useRef<number | null>(null);
  const evalTimerRef = useRef<number | null>(null);
  // Timestamp of the most recent local keystroke. Used to defer remote peer
  // updates so they don't clobber the cursor / unsaved text mid-typing.
  const lastLocalEditAtRef = useRef<number>(0);
  const acRef = useRef<typeof autocomplete>(null);
  acRef.current = autocomplete;
  const tasksContainerRef = useRef<HTMLDivElement | null>(null);
  const importInputRef = useRef<HTMLInputElement | null>(null);

  const vocab = useMemo(() => buildVocab(content), [content]);

  // ---------- editor ----------
  // We deliberately disable input rules + paste rules so the user never has to
  // know markdown syntax: typing `# ` won't auto-convert into a heading. All
  // formatting goes through the toolbar instead. Round-trip storage is still
  // markdown via tiptap-markdown, so existing docs continue to render.
  const editor = useEditor({
    extensions: [
      StarterKit.configure({ codeBlock: { HTMLAttributes: { class: "md-code" } } }),
      Placeholder.configure({ placeholder: "开始写作… 用上方工具栏给文字加粗、加标题、列表等格式（无需手写 # ** 等符号）。" }),
      Link.configure({ openOnClick: true, HTMLAttributes: { target: "_blank", rel: "noreferrer" } }),
      Markdown.configure({ html: false, linkify: true, breaks: false, transformPastedText: false }),
    ],
    enableInputRules: false,
    enablePasteRules: false,
    editorProps: {
      attributes: { class: "tt-editor" },
      handleKeyDown: (_view, ev) => {
        const ac = acRef.current;
        if (ac && ac.options.length > 0) {
          if (ev.key === "Tab") {
            ev.preventDefault();
            acceptAutocomplete(ac.selected);
            return true;
          }
          if (ev.key === "ArrowDown") {
            ev.preventDefault();
            setAutocomplete({ ...ac, selected: (ac.selected + 1) % ac.options.length });
            return true;
          }
          if (ev.key === "ArrowUp") {
            ev.preventDefault();
            setAutocomplete({ ...ac, selected: (ac.selected - 1 + ac.options.length) % ac.options.length });
            return true;
          }
          if (ev.key === "Escape") {
            ev.preventDefault();
            setAutocomplete(null);
            return true;
          }
        }
        return false;
      },
    },
    content: "",
    onUpdate: ({ editor }) => {
      lastLocalEditAtRef.current = Date.now();
      const md = editor.storage.markdown.getMarkdown() as string;
      setContent(md);
      updateAutocomplete(editor);
    },
    onSelectionUpdate: ({ editor }) => {
      const { from, to } = editor.state.selection;
      const text = editor.state.doc.textBetween(from, to, "\n", " ");
      setSel({ start: from, end: to, text });
      updateAutocomplete(editor);
    },
  });

  function updateAutocomplete(editor: Editor) {
    const { prefix, from } = prefixBeforeCaret(editor);
    if (prefix.length < AUTOCOMPLETE_MIN) {
      if (acRef.current) setAutocomplete(null);
      return;
    }
    const options = suggestionsFor(prefix, vocabRef.current);
    if (options.length === 0) {
      if (acRef.current) setAutocomplete(null);
      return;
    }
    const coords = editor.view.coordsAtPos(editor.state.selection.from);
    setAutocomplete({
      prefix, options, selected: 0,
      x: coords.left, y: coords.bottom + 4, from,
    });
  }

  function acceptAutocomplete(idx: number) {
    const ac = acRef.current;
    if (!ac || !editor) return;
    const word = ac.options[idx];
    if (!word) return;
    editor
      .chain()
      .focus()
      .insertContentAt(
        { from: ac.from, to: editor.state.selection.from },
        word,
      )
      .run();
    setAutocomplete(null);
  }

  // Keep a stable ref of the latest vocab so the editor's onUpdate (which closes
  // over the *first* render's vocab) always sees the current frequencies.
  const vocabRef = useRef<Map<string, number>>(vocab);
  useEffect(() => { vocabRef.current = vocab; }, [vocab]);

  // ---------- load sidebar list ----------
  async function loadDocs() {
    try { setDocs(await api.listDocuments()); }
    catch { setDocs([]); }
  }
  useEffect(() => { loadDocs(); }, []);

  // ---------- load specific doc ----------
  useEffect(() => {
    if (!editor) return;
    if (!docId) {
      closeWS();
      setDoc(null); setTitle(""); setContent("");
      setIssues([]); setTasks([]); setCollabs([]);
      setAuthorship(null);
      editor.commands.setContent("", false);
      return;
    }
    let cancelled = false;
    setErr("");
    api.getDocument(docId, shareToken)
      .then((d) => {
        if (cancelled) return;
        setDoc(d);
        lastSentRef.current = { title: d.title, content: d.content };
        setTitle(d.title);
        setContent(d.content);
        setAuthorship(d.authorship ?? null);
        editor.commands.setContent(d.content || "", false);
        setIssues([]);
        loadTasks(d.id);
        loadCollabs(d.id);
        loadDocs(); // sidebar may now include this doc as shared
        openWS(d.id);
      })
      .catch((e) => !cancelled && setErr((e as Error).message));
    return () => { cancelled = true; closeWS(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docId, shareToken, editor]);

  async function loadTasks(id: number) {
    try { setTasks(await api.listTasks(id, shareToken)); }
    catch (e) { console.warn("listTasks", e); }
  }
  async function loadCollabs(id: number) {
    try { setCollabs(await api.listCollaborators(id, shareToken)); }
    catch (e) { console.warn("listCollaborators", e); }
  }

  // ---------- WebSocket ----------
  function openWS(id: number) {
    closeWS();
    // Same-origin WS by default → goes through the Vite proxy and out via
    // whatever host loaded the page (localhost or ngrok). Vite needs `ws: true`
    // on the /documents proxy entry for this to work.
    const envBase = import.meta.env.VITE_API_BASE_URL as string | undefined;
    const base = envBase
      ? envBase.replace(/^http/, "ws")
      : `${window.location.protocol === "https:" ? "wss:" : "ws:"}//${window.location.host}`;
    const params = new URLSearchParams();
    const jwt = localStorage.getItem("jwt");
    if (jwt) params.set("token", jwt);
    if (shareToken) params.set("share", shareToken);
    const ws = new WebSocket(`${base}/documents/${id}/ws?${params}`);
    wsRef.current = ws;
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "init") {
          if (typeof msg.peers === "number") setPeers(msg.peers);
          if (msg.doc && Object.prototype.hasOwnProperty.call(msg.doc, "authorship")) {
            setAuthorship(msg.doc.authorship ?? null);
          }
        } else if (msg.type === "presence") {
          if (typeof msg.peers === "number") setPeers(msg.peers);
        } else if (msg.type === "authorship") {
          // Sender's own echo: just refresh the overlay, never touch content.
          if (Object.prototype.hasOwnProperty.call(msg, "authorship")) {
            setAuthorship(msg.authorship ?? null);
          }
        } else if (msg.type === "update") {
          const nextTitle = typeof msg.title === "string" ? msg.title : (lastSentRef.current?.title ?? "");
          const nextContent = typeof msg.content === "string" ? msg.content : (lastSentRef.current?.content ?? "");
          lastSentRef.current = { title: nextTitle, content: nextContent };
          if (typeof msg.title === "string") setTitle(msg.title);
          if (typeof msg.content === "string" && editor) {
            // The editor renders parsed markdown, so compare against the live
            // editor markdown — not against React state — to decide whether
            // anything actually changed for the viewer. Skipping when equal
            // avoids tearing down + re-rendering the entire ProseMirror doc
            // (and the cursor / selection inside it) on every echo.
            const currentMd = (editor.storage.markdown.getMarkdown() as string) ?? "";
            // Defer remote content while the user is mid-keystroke. Their own
            // autosave will overwrite the server within ~1s anyway (last-write-
            // wins semantics), so dropping this echo only avoids clobbering
            // unsaved local edits and the caret.
            const userTypingNow =
              editor.isFocused
              && (Date.now() - lastLocalEditAtRef.current) < 1500;
            if (currentMd !== msg.content && !userTypingNow) {
              // Preserve the local selection across the swap. We deliberately
              // do NOT call editor.commands.focus("end") any more — that was
              // yanking the caret to the bottom of the document on every peer
              // keystroke and stealing focus from buttons the user was about
              // to click.
              const { from, to } = editor.state.selection;
              editor.commands.setContent(msg.content, false);
              const docSize = editor.state.doc.content.size;
              editor.commands.setTextSelection({
                from: Math.min(from, docSize),
                to: Math.min(to, docSize),
              });
              setContent(msg.content);
            }
          }
          if (Object.prototype.hasOwnProperty.call(msg, "authorship")) {
            setAuthorship(msg.authorship ?? null);
          }
          // Reflect the new server version + updated_at on the doc and sidebar
          // so anyone watching the badge sees co-editor activity in real time.
          if (typeof msg.version === "number") {
            const stamp = new Date().toISOString();
            setDoc((d) => (d ? { ...d, version: msg.version, updated_at: stamp } : d));
            setDocs((arr) => arr.map((x) => (x.id === id ? { ...x, updated_at: stamp,
              title: typeof msg.title === "string" ? msg.title : x.title } : x)));
          }
        }
      } catch {}
    };
    ws.onclose = () => { if (wsRef.current === ws) wsRef.current = null; };
  }
  function closeWS() {
    if (wsRef.current) { try { wsRef.current.close(); } catch {} wsRef.current = null; }
  }
  useEffect(() => () => closeWS(), []);

  // ---------- autosave ----------
  useEffect(() => {
    if (!doc || !doc.can_edit) return;
    const last = lastSentRef.current;
    if (!last) return;
    if (last.title === title && last.content === content) return;
    if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current);
    saveTimerRef.current = window.setTimeout(async () => {
      setSavingState("saving");
      const ws = wsRef.current;
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "edit", title, content }));
        lastSentRef.current = { title, content };
        setSavingState("saved");
      } else {
        try {
          await api.updateDocument(doc.id, { title, content }, shareToken);
          lastSentRef.current = { title, content };
          setSavingState("saved");
        } catch (e) { setErr((e as Error).message); setSavingState("idle"); }
      }
      // Only touch the sidebar list when the title actually changed. The
      // sidebar doesn't render updated_at, so rewriting the array on every
      // keystroke just churned every doc-list <li> for nothing.
      setDocs((d) => {
        const cur = d.find((x) => x.id === doc.id);
        if (!cur || cur.title === title) return d;
        return d.map((x) => (x.id === doc.id ? { ...x, title } : x));
      });
    }, AUTOSAVE_MS);
    return () => { if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [title, content]);

  // ---------- auto-evaluate ----------
  useEffect(() => {
    if (!doc || !doc.can_edit) return;
    if (content.trim().length < AUTO_EVAL_MIN_CHARS) { setIssues([]); return; }
    if (evalTimerRef.current) window.clearTimeout(evalTimerRef.current);
    evalTimerRef.current = window.setTimeout(async () => {
      setEvaluating(true);
      try { setIssues((await api.evaluate(content)).issues); }
      catch (e) { console.warn("evaluate", e); }
      finally { setEvaluating(false); }
    }, AUTO_EVAL_MS);
    return () => { if (evalTimerRef.current) window.clearTimeout(evalTimerRef.current); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [content]);

  // ---------- doc CRUD ----------
  async function createDoc() {
    try {
      const d = await api.createDocument({ title: "未命名", content: "" });
      await loadDocs();
      navigate(`/write/${d.id}`);
    } catch (e) { setErr((e as Error).message); }
  }
  /** Read a user-picked .md file and create a new doc from it. The filename
   * (without extension) becomes the title; the file body becomes the content
   * verbatim, so existing markdown formatting renders the moment it loads. */
  async function importMarkdown(file: File) {
    try {
      const text = await file.text();
      const baseName = file.name.replace(/\.(md|markdown|txt)$/i, "").trim() || "未命名";
      const d = await api.createDocument({ title: baseName, content: text });
      await loadDocs();
      navigate(`/write/${d.id}`);
    } catch (e) { setErr((e as Error).message); }
  }
  async function deleteDoc(id: number) {
    if (!confirm("删除此文档？该操作不可撤销。")) return;
    try {
      await api.deleteDocument(id);
      if (docId === id) navigate("/write");
      await loadDocs();
    } catch (e) { setErr((e as Error).message); }
  }
  function openDoc(id: number) { navigate(`/write/${id}`); }

  /** Append `md` (a markdown snippet) to the end of the doc and re-parse so
   * structural markdown like `## title` and lists render as real nodes. We
   * round-trip through the markdown source because tiptap's `insertContent`
   * inserts strings as literal text, not as parsed markdown. */
  function appendMarkdown(md: string) {
    if (!editor) return;
    const cur = (editor.storage.markdown.getMarkdown() as string) ?? "";
    const sep = cur.length === 0 ? "" : (cur.endsWith("\n\n") ? "" : cur.endsWith("\n") ? "\n" : "\n\n");
    const next = cur + sep + md.trim() + "\n";
    editor.commands.setContent(next, true);
  }

  // ---------- selection AI actions ----------
  async function doSummarize() {
    if (!editor) return;
    if (sel.text.length < SUMMARIZE_THRESHOLD) return;
    try {
      const r = await api.summarize(sel.text);
      // Summary is plain prose — safe to splice in at the selection.
      editor.chain().focus().insertContentAt({ from: sel.start, to: sel.end }, r.summary).run();
    } catch (e) { setErr((e as Error).message); }
  }
  async function doOrganize() {
    if (sel.text.length < ORGANIZE_THRESHOLD) return;
    try {
      const r = await api.organize(sel.text);
      // Organize returns markdown headings/lists. Append rather than splice so
      // the structure renders correctly; the user can delete the original.
      appendMarkdown(`---\n\n${r.organized}\n`);
    } catch (e) { setErr((e as Error).message); }
  }

  function acceptIssue(i: number) {
    const it = issues[i]; if (!it || !editor) return;
    const md = editor.storage.markdown.getMarkdown() as string;
    let next: string | null = null;
    if (md.includes(it.original)) {
      next = md.replace(it.original, it.suggestion);
    } else {
      // Whitespace-flexible fallback: build a regex from `original` where every
      // run of whitespace matches any whitespace, so paraphrased line breaks /
      // doubled spaces still hit. Escape the rest as literal.
      const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const pattern = it.original
        .split(/\s+/).filter(Boolean).map(escape).join("\\s+");
      try {
        const re = new RegExp(pattern);
        if (re.test(md)) next = md.replace(re, it.suggestion);
      } catch {}
    }
    if (next === null) {
      setIssues((arr) => arr.filter((_, j) => j !== i));
      return;
    }
    editor.commands.setContent(next, true);
    setIssues((arr) => arr.filter((_, j) => j !== i));
  }
  function dismissIssue(i: number) {
    setIssues((arr) => arr.filter((_, j) => j !== i));
  }
  async function runEvaluateNow() {
    if (!doc || !doc.can_edit) return;
    if (content.trim().length < 30) {
      setErr("内容太短了，写多一些再评审");
      return;
    }
    setErr(""); setEvaluating(true);
    try { setIssues((await api.evaluate(content)).issues); }
    catch (e) { setErr((e as Error).message); }
    finally { setEvaluating(false); }
  }

  // ---------- tasks ----------
  async function addTask(input: string) {
    if (!doc) return;
    const parsed = parseTaskCommand(input);
    if (!parsed) {
      setErr('无法解析任务命令。示例：@brian 写引言 -ddl 2026/05/10 16:00');
      return;
    }
    const assignee_email = parsed.assignee
      ? (collabs.find((c) => c.handle === parsed.assignee!.toLowerCase())?.email ?? null)
      : null;
    try {
      const created = await api.createTask(doc.id, {
        description: parsed.description,
        assignee_email,
        assignee_label: parsed.assigneeIsAll ? "all" : (parsed.assignee && !assignee_email ? "unknown" : null),
        deadline: parsed.deadline ? parsed.deadline.toISOString() : null,
      }, shareToken);
      setTasks((t) => [...t, created]);
      setErr("");
    } catch (e) { setErr((e as Error).message); }
  }
  async function toggleTask(t: DocumentTask) {
    if (!doc) return;
    try {
      const updated = await api.updateTask(doc.id, t.id, { completed: !t.completed }, shareToken);
      setTasks((arr) => arr.map((x) => (x.id === updated.id ? updated : x)));
    } catch (e) { setErr((e as Error).message); }
  }
  async function removeTask(t: DocumentTask) {
    if (!doc) return;
    try {
      await api.deleteTask(doc.id, t.id, shareToken);
      setTasks((arr) => arr.filter((x) => x.id !== t.id));
    } catch (e) { setErr((e as Error).message); }
  }

  // ---------- TOC ----------
  const toc = useMemo(() => buildToc(editor), [editor, content]);
  const jumpTo = useCallback((pos: number) => {
    if (!editor) return;
    editor.commands.setTextSelection(pos + 1);
    editor.commands.focus();
    // Scroll editor's DOM node so the heading is visible.
    const dom = editor.view.domAtPos(pos + 1).node as HTMLElement | null;
    if (dom && (dom as any).scrollIntoView) (dom as any).scrollIntoView({ behavior: "smooth", block: "center" });
  }, [editor]);

  // ---------- share ----------
  async function setShare(perm: SharePermission) {
    if (!doc) return;
    try { setDoc(await api.enableShare(doc.id, perm)); }
    catch (e) { setErr((e as Error).message); }
  }
  async function disableShare() {
    if (!doc) return;
    try { setDoc(await api.disableShare(doc.id)); }
    catch (e) { setErr((e as Error).message); }
  }
  function shareUrl(): string {
    if (!doc?.share_token) return "";
    return `${window.location.origin}/write/${doc.id}?share=${encodeURIComponent(doc.share_token)}`;
  }

  // ---------- toolbar mark/heading active-state ----------
  const isActive = (m: string, attrs?: any) => editor?.isActive(m, attrs) ?? false;
  function promptLink() {
    if (!editor) return;
    const prev = editor.getAttributes("link").href as string | undefined;
    const url = window.prompt("链接 URL（留空可清除）", prev ?? "https://");
    if (url === null) return;
    if (url === "") {
      editor.chain().focus().extendMarkRange("link").unsetLink().run();
      return;
    }
    editor.chain().focus().extendMarkRange("link").setLink({ href: url }).run();
  }

  // ---------- render ----------
  return (
    <div className="write-root">
      <button
        className="sidebar-fold-toggle"
        title={sidebarOpen ? "收起 我的文档" : "展开 我的文档"}
        onClick={() => setSidebarOpen((o) => !o)}
      >
        {sidebarOpen ? "◀" : "▶"}
      </button>

      {sidebarOpen && (
        <aside className="write-sidebar">
          <div className="row" style={{ justifyContent: "space-between", marginBottom: "0.5rem" }}>
            <strong>我的文档</strong>
            <span className="row" style={{ gap: "0.25rem" }}>
              <button onClick={() => importInputRef.current?.click()}
                      title="从本地导入 .md 文件">⬆</button>
              <button onClick={createDoc} title="新建文档">＋</button>
            </span>
          </div>
          <input
            ref={importInputRef}
            type="file"
            accept=".md,.markdown,text/markdown,.txt"
            style={{ display: "none" }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) importMarkdown(f);
              e.target.value = "";  // allow re-picking the same file
            }}
          />
          {docs.length === 0 && <div className="muted" style={{ fontSize: "0.85rem" }}>尚无文档</div>}
          <ul className="doc-list">
            {docs.map((d) => (
              <li key={d.id}
                  className={d.id === docId ? "active" : ""}
                  onClick={() => openDoc(d.id)}>
                <span className="doc-title">
                  {d.is_demo && <span className="doc-shared-mark" title="入门教程（只读）">📖</span>}
                  {!d.is_owner && <span className="doc-shared-mark" title="共享给你">👥</span>}
                  {d.title || "未命名"}
                </span>
                {d.has_share && d.is_owner && <span className="doc-share-mark" title="已分享">🔗</span>}
                {d.is_owner && !d.is_demo && (
                  <button className="doc-del"
                          onClick={(e) => { e.stopPropagation(); deleteDoc(d.id); }}>×</button>
                )}
              </li>
            ))}
          </ul>
        </aside>
      )}

      <main className="write-main">
        <div className="row" style={{ marginBottom: "0.5rem" }}>
          <h2 style={{ margin: 0, flex: 1 }}>写稿</h2>
          {doc && (
            <>
              <span className="muted" style={{ fontSize: "0.88rem" }}>
                {peers > 1 ? `🟢 ${peers} 人在线` : "🟢 仅你一人"}
                {" · "}
                {savingState === "saving" ? "保存中…" : savingState === "saved" ? "已保存" : "—"}
                {evaluating && " · 评审中…"}
                {!doc.can_edit && " · 只读"}
              </span>
              {doc.is_owner && (
                <button className="secondary" onClick={() => setModal({ type: "share" })}>分享</button>
              )}
            </>
          )}
        </div>
        {err && <div className="error">{err}</div>}

        {!doc ? (
          <div className="card center muted">
            <p>选择左侧文档，或点击「＋」新建一个。</p>
          </div>
        ) : (
          <>
            <input
              className="write-title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="文档标题"
              disabled={!doc.can_edit}
            />

            <TaskPanel
              ref={tasksContainerRef}
              tasks={tasks}
              collaborators={collabs}
              canEdit={doc.can_edit}
              onAdd={addTask}
              onToggle={toggleTask}
              onDelete={removeTask}
            />

            {/* toolbar */}
            <div className="md-toolbar">
              <button title="撤销 (Ctrl+Z)" disabled={!doc.can_edit || !editor?.can().undo()}
                      onClick={() => editor?.chain().focus().undo().run()}>↶</button>
              <button title="重做 (Ctrl+Y)" disabled={!doc.can_edit || !editor?.can().redo()}
                      onClick={() => editor?.chain().focus().redo().run()}>↷</button>
              <span className="md-sep" />
              <button className={isActive("heading", { level: 1 }) ? "active" : ""}
                      disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().toggleHeading({ level: 1 }).run()}>H1</button>
              <button className={isActive("heading", { level: 2 }) ? "active" : ""}
                      disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().toggleHeading({ level: 2 }).run()}>H2</button>
              <button className={isActive("heading", { level: 3 }) ? "active" : ""}
                      disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().toggleHeading({ level: 3 }).run()}>H3</button>
              <button title="正文段落" disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().setParagraph().run()}>¶</button>
              <span className="md-sep" />
              <button className={isActive("bold") ? "active" : ""}
                      title="粗体 (Ctrl+B)"
                      disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().toggleBold().run()}><b>B</b></button>
              <button className={isActive("italic") ? "active" : ""}
                      title="斜体 (Ctrl+I)"
                      disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().toggleItalic().run()}><i>I</i></button>
              <button className={isActive("strike") ? "active" : ""}
                      title="删除线"
                      disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().toggleStrike().run()}><s>S</s></button>
              <button className={isActive("code") ? "active" : ""}
                      title="行内代码"
                      disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().toggleCode().run()}>{"<>"}</button>
              <button title="清除格式" disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().unsetAllMarks().clearNodes().run()}>Tx</button>
              <span className="md-sep" />
              <button className={isActive("blockquote") ? "active" : ""}
                      title="引用" disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().toggleBlockquote().run()}>"</button>
              <button className={isActive("bulletList") ? "active" : ""}
                      title="项目符号" disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().toggleBulletList().run()}>•</button>
              <button className={isActive("orderedList") ? "active" : ""}
                      title="编号列表" disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().toggleOrderedList().run()}>1.</button>
              <button className={isActive("codeBlock") ? "active" : ""}
                      title="代码块" disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().toggleCodeBlock().run()}>{"{ }"}</button>
              <button title="分隔线" disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().setHorizontalRule().run()}>―</button>
              <button title="软换行 (Shift+Enter)" disabled={!doc.can_edit}
                      onClick={() => editor?.chain().focus().setHardBreak().run()}>⏎</button>
              <button title="链接 (Ctrl+K)" disabled={!doc.can_edit}
                      onClick={() => promptLink()}>🔗</button>
              <span className="md-sep" />
              <span className="evidence-menu-wrap">
                <button className="secondary" disabled={!doc.can_edit}
                        onClick={() => setEvidenceMenuOpen((o) => !o)}>/搜证据 ▾</button>
                {evidenceMenuOpen && (
                  <div className="evidence-menu" onMouseLeave={() => setEvidenceMenuOpen(false)}>
                    <div className="evidence-menu-item" onClick={() => openEvidence("keyword")}>
                      <strong>网络关键词</strong>
                      <span className="muted">DuckDuckGo 抓取摘要</span>
                    </div>
                    <div className="evidence-menu-item" onClick={() => openEvidence("llm")}>
                      <strong>语料库 · 自然语言</strong>
                      <span className="muted">在辩论语料中按语义检索逐字片段</span>
                    </div>
                    <div className="evidence-menu-item" onClick={() => openEvidence("evidence")}>
                      <strong>语料库 · 智能证据 ✦</strong>
                      <span className="muted">只返回数据 / 引用 / 案例，不返回纯立场</span>
                    </div>
                    <div className="evidence-menu-hint muted">
                      可同时打开多个面板并行搜索
                    </div>
                  </div>
                )}
              </span>
              <button className="secondary" disabled={!doc.can_edit}
                      onClick={() => setModal({ type: "rebut" })}>/反驳</button>
              <button className="secondary" disabled={!doc.can_edit}
                      onClick={() => setModal({ type: "counter" })}>/反方论点</button>
              <span className="md-sep" />
              <button className="secondary" disabled={!doc.can_edit || evaluating}
                      onClick={runEvaluateNow}
                      title="让 AI 立即审稿">
                {evaluating ? "评审中…" : "立即评审"}
              </button>
              <button className="secondary" onClick={() => setTocOpen((o) => !o)}>
                {tocOpen ? "隐藏目录" : "显示目录"}
              </button>
            </div>

            {authorship !== null && (
              <AuthorshipView content={content} authorship={authorship} />
            )}

            {sel.text.length >= SUMMARIZE_THRESHOLD && doc.can_edit && (
              <div className="selection-bar">
                <span className="muted">已选中 {sel.text.length} 字 →</span>
                <button onClick={doSummarize}>概括</button>
                {sel.text.length >= ORGANIZE_THRESHOLD && (
                  <button onClick={doOrganize}>整理结构</button>
                )}
              </div>
            )}

            <div className="md-pane">
              {tocOpen && (
                <nav className="toc-pane">
                  <div className="toc-header">目录</div>
                  {toc.length === 0 && <div className="muted toc-empty">添加 H1/H2/H3 后将显示</div>}
                  {toc.map((h) => (
                    <div key={h.id}
                         className={`toc-item toc-h${h.level}`}
                         onClick={() => jumpTo(h.pos)}>
                      {h.text}
                    </div>
                  ))}
                </nav>
              )}
              <div className="md-edit-wrap">
                <EditorContent editor={editor} />
                {autocomplete && (
                  <div
                    className="autocomplete-popup"
                    style={{ left: Math.max(0, autocomplete.x), top: autocomplete.y }}
                  >
                    {autocomplete.options.map((opt, i) => (
                      <div key={opt}
                           className={`autocomplete-item ${i === autocomplete.selected ? "active" : ""}`}
                           onMouseDown={(e) => { e.preventDefault(); acceptAutocomplete(i); }}>
                        <span className="ac-suffix">
                          <span className="ac-prefix">{autocomplete.prefix}</span>
                          {opt.slice(autocomplete.prefix.length)}
                        </span>
                      </div>
                    ))}
                    <div className="autocomplete-hint">Tab 接受 · ↑↓ 切换 · Esc 关闭</div>
                  </div>
                )}
              </div>
            </div>

            {issues.length > 0 && (
              <div className="card eval-card">
                <h3 style={{ marginTop: 0 }}>📝 写作建议（{issues.length}）</h3>
                {issues.map((it, i) => (
                  <div key={i} className="eval-issue">
                    <div className="eval-issue-head">
                      {it.category && <span className="eval-tag">{it.category}</span>}
                      <span>{it.issue}</span>
                    </div>
                    <div className="eval-row">
                      <div className="eval-orig">原文：{it.original}</div>
                      <div className="eval-sugg">建议：{it.suggestion}</div>
                    </div>
                    <div className="row" style={{ gap: "0.4rem" }}>
                      <button onClick={() => acceptIssue(i)}>采用</button>
                      <button className="secondary" onClick={() => dismissIssue(i)}>忽略</button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </>
        )}
      </main>

      {modal.type === "share" && doc && (
        <ShareModal doc={doc} shareUrl={shareUrl()} onSet={setShare}
                    onDisable={disableShare} onClose={() => setModal({ type: null })}
                    onExportMarkdown={() => exportMarkdown(title, content)}
                    onExportPDF={() => exportPDF(title, editor?.getHTML() ?? "")} />
      )}
      {evidencePanels.length > 0 && (
        <div className="evidence-tray">
          {evidencePanels.map((p) => (
            <EvidencePanelCard key={p.id}
                               mode={p.mode}
                               insert={appendMarkdown}
                               onClose={() => closeEvidence(p.id)} />
          ))}
        </div>
      )}
      {modal.type === "rebut" && (
        <RebutModal insert={appendMarkdown}
                    onClose={() => setModal({ type: null })} />
      )}
      {modal.type === "counter" && (
        <CounterModal insert={appendMarkdown}
                      onClose={() => setModal({ type: null })} />
      )}
    </div>
  );
}

// ============================================================
// Task panel — list + NL input + @collaborator autocomplete
// ============================================================

const TaskPanel = forwardRef<HTMLDivElement, {
  tasks: DocumentTask[];
  collaborators: Collaborator[];
  canEdit: boolean;
  onAdd: (input: string) => void;
  onToggle: (t: DocumentTask) => void;
  onDelete: (t: DocumentTask) => void;
}>(function TaskPanel({ tasks, collaborators, canEdit, onAdd, onToggle, onDelete }, ref) {
  const [input, setInput] = useState("");
  const [collapsed, setCollapsed] = useState(false);
  const [mention, setMention] = useState<{
    open: boolean; query: string; selected: number; pos: number;
  }>({ open: false, query: "", selected: 0, pos: 0 });

  const inputRef = useRef<HTMLInputElement | null>(null);

  function onChange(e: React.ChangeEvent<HTMLInputElement>) {
    const v = e.target.value;
    setInput(v);
    const caret = e.target.selectionStart ?? v.length;
    // detect @<query> immediately before caret
    const before = v.slice(0, caret);
    const m = /(?:^|\s)@([一-鿿A-Za-z0-9._\-]*)$/.exec(before);
    if (m) {
      setMention({ open: true, query: m[1], selected: 0, pos: caret - m[1].length });
    } else if (mention.open) {
      setMention((mn) => ({ ...mn, open: false }));
    }
  }

  const matches = useMemo(() => {
    if (!mention.open) return [];
    const q = mention.query.toLowerCase();
    const out: { handle: string; label: string }[] = [
      { handle: "all", label: "@all  (所有人)" },
    ];
    for (const c of collaborators) {
      if (c.handle.includes(q) || c.email.toLowerCase().includes(q)) {
        out.push({ handle: c.handle, label: `@${c.handle}  (${c.email})` });
      }
    }
    return out.filter((it) => q === "" || it.handle.includes(q) || it.label.toLowerCase().includes(q));
  }, [mention.open, mention.query, collaborators]);

  function pickMention(handle: string) {
    const v = input;
    const caretBefore = inputRef.current?.selectionStart ?? v.length;
    // The `@` is at mention.pos - 1.
    const at = mention.pos - 1;
    const next = v.slice(0, at + 1) + handle + " " + v.slice(caretBefore);
    setInput(next);
    setMention({ open: false, query: "", selected: 0, pos: 0 });
    requestAnimationFrame(() => {
      const ta = inputRef.current; if (!ta) return;
      ta.focus();
      const c = at + 1 + handle.length + 1;
      ta.selectionStart = ta.selectionEnd = c;
    });
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (mention.open && matches.length > 0) {
      if (e.key === "ArrowDown") { e.preventDefault(); setMention((mn) => ({ ...mn, selected: (mn.selected + 1) % matches.length })); return; }
      if (e.key === "ArrowUp") { e.preventDefault(); setMention((mn) => ({ ...mn, selected: (mn.selected - 1 + matches.length) % matches.length })); return; }
      if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pickMention(matches[mention.selected].handle); return; }
      if (e.key === "Escape") { e.preventDefault(); setMention((mn) => ({ ...mn, open: false })); return; }
    }
    if (e.key === "Enter") {
      e.preventDefault();
      const v = input.trim();
      if (v) { onAdd(v); setInput(""); }
    }
  }

  return (
    <div ref={ref} className="task-panel">
      <div className="task-panel-head" onClick={() => setCollapsed((c) => !c)}>
        <span style={{ flex: 1 }}>📋 任务（{tasks.filter((t) => !t.completed).length}/{tasks.length}）</span>
        <span className="muted">{collapsed ? "展开 ▼" : "收起 ▲"}</span>
      </div>
      {!collapsed && (
        <>
          {tasks.length === 0 && <div className="muted task-empty">尚无任务。在下方输入 @user 任务说明 -ddl 时间 来分配。</div>}
          {tasks.map((t) => (
            <div key={t.id} className={`task-row ${t.completed ? "done" : ""}`}>
              <input type="checkbox" checked={t.completed} onChange={() => onToggle(t)} disabled={!canEdit} />
              <span className="task-assignee">
                {t.assignee_label === "all" ? "@所有人"
                  : t.assignee_email ? `@${t.assignee_email.split("@")[0]}`
                  : t.assignee_label === "unknown" ? "@?"
                  : "未指派"}
              </span>
              <span className="task-desc">{t.description}</span>
              {t.deadline && <span className="task-ddl">⏰ {fmtDeadline(t.deadline)}</span>}
              {canEdit && <button className="task-del" onClick={() => onDelete(t)} title="删除">×</button>}
            </div>
          ))}

          {canEdit && (
            <div className="task-input-wrap">
              <input
                ref={inputRef}
                className="task-input"
                value={input}
                onChange={onChange}
                onKeyDown={onKeyDown}
                placeholder="@brian 写引言 -ddl 16:00   (Enter 提交)"
              />
              {mention.open && matches.length > 0 && (
                <div className="mention-popup">
                  {matches.map((mt, i) => (
                    <div key={mt.handle}
                         className={`mention-item ${i === mention.selected ? "active" : ""}`}
                         onMouseDown={(e) => { e.preventDefault(); pickMention(mt.handle); }}>
                      {mt.label}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
});

// ============================================================
// Modals (unchanged from previous version, minor tweaks)
// ============================================================

function ShareModal({
  doc, shareUrl, onSet, onDisable, onClose, onExportMarkdown, onExportPDF,
}: {
  doc: DocumentOut;
  shareUrl: string;
  onSet: (p: SharePermission) => void;
  onDisable: () => void;
  onClose: () => void;
  onExportMarkdown: () => void;
  onExportPDF: () => void;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <Modal title="分享文档" onClose={onClose}>
      <p className="muted">向他人发送以下链接即可让他们查看或编辑此文档；登录后将自动加入「我的文档」。</p>
      {doc.share_token ? (
        <>
          <div className="row" style={{ gap: "0.4rem" }}>
            <input value={shareUrl} readOnly style={{ flex: 1 }} />
            <button onClick={async () => {
              await navigator.clipboard.writeText(shareUrl);
              setCopied(true); setTimeout(() => setCopied(false), 1500);
            }}>{copied ? "已复制" : "复制"}</button>
          </div>
          <div className="muted" style={{ marginTop: "0.4rem" }}>
            权限：{doc.share_permission === "edit" ? "可编辑" : "只读"}
          </div>
          <div className="row" style={{ marginTop: "0.75rem", gap: "0.4rem" }}>
            <button className="secondary" onClick={() => onSet("view")}>切换为只读</button>
            <button className="secondary" onClick={() => onSet("edit")}>切换为可编辑</button>
            <button className="danger" onClick={onDisable}>停止分享</button>
          </div>
        </>
      ) : (
        <div className="row" style={{ gap: "0.4rem" }}>
          <button onClick={() => onSet("view")}>生成只读链接</button>
          <button onClick={() => onSet("edit")}>生成可编辑链接</button>
        </div>
      )}

      <hr style={{ border: 0, borderTop: "1px solid var(--border)", margin: "1rem 0" }} />
      <div style={{ fontWeight: 500, marginBottom: "0.4rem" }}>📤 导出</div>
      <p className="muted" style={{ fontSize: "0.85rem", marginTop: 0 }}>
        将本文档保存到本地。导出 PDF 时浏览器会弹出打印对话框，请选择「另存为 PDF」。
      </p>
      <div className="row" style={{ gap: "0.4rem" }}>
        <button onClick={onExportMarkdown}>导出 .md</button>
        <button onClick={onExportPDF}>导出 PDF</button>
      </div>
    </Modal>
  );
}

const EVIDENCE_MODE_META: Record<EvidenceMode, {
  title: string; hint: string; placeholder: string;
}> = {
  keyword: {
    title: "网络关键词",
    hint: "输入关键词，将通过 DuckDuckGo 抓取相关网页摘要。",
    placeholder: "如 人工智能 教育",
  },
  llm: {
    title: "语料库 · 自然语言",
    hint: "用自然语言描述你需要的证据；将在语料库中按语义检索可逐字校验的真实片段。",
    placeholder: "如 AI 写作如何影响学生学习能力",
  },
  evidence: {
    title: "语料库 · 智能证据 ✦",
    hint: "只返回硬证据：含数据、年份、机构 / 报告、专家引用或具体案例的逐字片段；过滤掉立场陈述与价值判断。",
    placeholder: "如 短视频对青少年注意力的影响",
  },
};

/** Floating evidence-search panel. Multiple instances can coexist in the
 * `.evidence-tray`, so the user can compare the network search and the two
 * corpus searches side by side. */
function EvidencePanelCard({ mode, insert, onClose }: {
  mode: EvidenceMode;
  insert: (text: string) => void;
  onClose: () => void;
}) {
  const meta = EVIDENCE_MODE_META[mode];
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [results, setResults] = useState<EvidenceResult[]>([]);
  const [err, setErr] = useState("");
  const [collapsed, setCollapsed] = useState(false);

  async function run() {
    if (!query.trim()) return;
    setErr(""); setBusy(true);
    try {
      const r = await api.searchEvidence(mode, query.trim());
      setResults(r.results);
      if (r.results.length === 0) setErr("未找到匹配证据");
    } catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  }
  function insertOne(r: EvidenceResult) {
    const md = r.url
      ? `> ${r.snippet}\n> — [${r.title}](${r.url})\n`
      : r.debate_id
        ? `> ${r.snippet}\n> — 语料库 #${r.debate_id}（${r.title}）\n`
        : `> ${r.snippet}\n> — ${r.title}\n`;
    insert(md);
  }
  return (
    <div className={`evidence-panel ${collapsed ? "collapsed" : ""}`}>
      <div className="evidence-panel-head">
        <span className="evidence-panel-title">{meta.title}</span>
        <button className="evidence-panel-btn" title={collapsed ? "展开" : "收起"}
                onClick={() => setCollapsed((c) => !c)}>{collapsed ? "▴" : "▾"}</button>
        <button className="evidence-panel-btn" title="关闭" onClick={onClose}>×</button>
      </div>
      {!collapsed && (
        <>
          <p className="muted evidence-panel-hint">{meta.hint}</p>
          <div className="row" style={{ gap: "0.4rem" }}>
            <input value={query}
                   onChange={(e) => setQuery(e.target.value)}
                   onKeyDown={(e) => e.key === "Enter" && run()}
                   placeholder={meta.placeholder}
                   style={{ flex: 1 }} />
            <button onClick={run} disabled={busy}>{busy ? "..." : "搜索"}</button>
          </div>
          {err && <div className="error">{err}</div>}
          <div className="evidence-results">
            {results.map((r, i) => (
              <div key={i} className="evidence-card">
                <div style={{ fontWeight: 600 }}>{r.title}</div>
                <div className="muted" style={{ fontSize: "0.85rem", marginBottom: "0.3rem" }}>
                  {r.url ?? (r.debate_id ? `语料库 #${r.debate_id}` : "")}
                </div>
                <div>{r.snippet}</div>
                <button className="secondary" style={{ marginTop: "0.4rem" }}
                        onClick={() => insertOne(r)}>插入到文档</button>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function RebutModal({ insert, onClose }: {
  insert: (text: string) => void;
  onClose: () => void;
}) {
  const [arg, setArg] = useState("");
  const [busy, setBusy] = useState(false);
  const [issues, setIssues] = useState<RebutIssue[]>([]);
  const [err, setErr] = useState("");
  async function run() {
    if (!arg.trim()) return;
    setErr(""); setBusy(true);
    try {
      const r = await api.rebutArgument(arg.trim());
      setIssues(r.issues);
      if (r.issues.length === 0) setErr("AI 未找到明显问题（也可能它太宽容了）");
    } catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  }
  function insertAll() {
    const md = "## AI 反驳建议\n\n" + issues.map((it, i) =>
      `**${i + 1}. ${it.point}**\n\n${it.problem}\n`,
    ).join("\n");
    insert(md);
    onClose();
  }
  return (
    <Modal title="反驳我的论点" onClose={onClose}>
      <p className="muted">粘贴你的论点，AI 会找出其中的逻辑/事实问题。</p>
      <textarea value={arg} onChange={(e) => setArg(e.target.value)}
                placeholder="例：人工智能写作工具会让学生丧失独立思考能力…" />
      <div className="row" style={{ marginTop: "0.5rem", gap: "0.4rem" }}>
        <button onClick={run} disabled={busy}>{busy ? "..." : "找出漏洞"}</button>
        {issues.length > 0 && <button className="secondary" onClick={insertAll}>全部插入文档</button>}
      </div>
      {err && <div className="error">{err}</div>}
      {issues.length > 0 && (
        <div className="evidence-results">
          {issues.map((it, i) => (
            <div key={i} className="evidence-card">
              <div style={{ fontWeight: 600 }}>{i + 1}. {it.point}</div>
              <div style={{ marginTop: "0.3rem" }}>{it.problem}</div>
            </div>
          ))}
        </div>
      )}
    </Modal>
  );
}

function CounterModal({ insert, onClose }: {
  insert: (text: string) => void;
  onClose: () => void;
}) {
  const [motion, setMotion] = useState("");
  const [side, setSide] = useState<"正方" | "反方">("正方");
  const [busy, setBusy] = useState(false);
  const [args, setArgs] = useState<CounterArgument[]>([]);
  const [opp, setOpp] = useState<"正方" | "反方" | null>(null);
  const [err, setErr] = useState("");
  async function run() {
    if (!motion.trim()) return;
    setErr(""); setBusy(true);
    try {
      const r = await api.counterArguments(motion.trim(), side);
      setArgs(r.arguments);
      setOpp(r.opposing_side);
    } catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  }
  function insertAll() {
    const md = `## ${opp} 可能论点（用于对抗准备）\n\n` +
      args.map((a, i) =>
        `**${i + 1}. ${a.title}**\n\n${a.points.map((p) => `- ${p}`).join("\n")}\n`,
      ).join("\n");
    insert(md);
    onClose();
  }
  return (
    <Modal title="生成反方论点" onClose={onClose}>
      <p className="muted">告诉 AI 你的辩题与立场，它将为你的对手生成强论点。</p>
      <label>辩题</label>
      <input value={motion} onChange={(e) => setMotion(e.target.value)}
             placeholder="如 人工智能利大于弊" style={{ width: "100%" }} />
      <label style={{ marginTop: "0.5rem" }}>你的立场</label>
      <select value={side} onChange={(e) => setSide(e.target.value as "正方" | "反方")}>
        <option value="正方">正方</option>
        <option value="反方">反方</option>
      </select>
      <div className="row" style={{ marginTop: "0.5rem", gap: "0.4rem" }}>
        <button onClick={run} disabled={busy}>{busy ? "..." : "生成"}</button>
        {args.length > 0 && <button className="secondary" onClick={insertAll}>全部插入文档</button>}
      </div>
      {err && <div className="error">{err}</div>}
      {args.length > 0 && (
        <div className="evidence-results">
          {args.map((a, i) => (
            <div key={i} className="evidence-card">
              <div style={{ fontWeight: 600 }}>{i + 1}. {a.title}</div>
              <ul style={{ marginTop: "0.3rem" }}>
                {a.points.map((p, j) => <li key={j}>{p}</li>)}
              </ul>
            </div>
          ))}
        </div>
      )}
    </Modal>
  );
}

function Modal({ title, children, onClose }: {
  title: string;
  children: React.ReactNode;
  onClose: () => void;
}) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="row" style={{ marginBottom: "0.5rem" }}>
          <h3 style={{ margin: 0, flex: 1 }}>{title}</h3>
          <button className="secondary" onClick={onClose}>关闭</button>
        </div>
        {children}
      </div>
    </div>
  );
}
