// Empty default = same-origin requests. The Vite dev server proxies the
// backend paths to FastAPI (see vite.config.ts), so this works whether the
// page is opened on localhost or via an ngrok tunnel. Override via
// VITE_API_BASE_URL only when running against a directly-reachable backend.
const BASE = import.meta.env.VITE_API_BASE_URL ?? "";

export type DebateListItem = {
  id: number;
  topic: string;
  side?: string | null;
  team_a?: string | null;
  team_b?: string | null;
  competition?: string | null;
  round?: string | null;
  date?: string | null;
  score?: number | null;
};

export type DebateSection = {
  id: number;
  side?: "正方" | "反方" | null;
  section: string;
  speaker?: string | null;
  text: string;
  position: number;
};

export type Definition = {
  id: number;
  side: "正方" | "反方";
  term: string;
  definition: string;
};

export type DebateSpeaker = {
  raw_label: string;          // "说话人2"
  role?: string | null;       // "正方一辩"
  side?: "正方" | "反方" | null;
  speaker_name?: string | null;
};

export type Debate = DebateListItem & {
  transcript: string;
  keywords: string[];
  sections: DebateSection[];
  definitions: Definition[];
  speakers: DebateSpeaker[];
  created_at?: string | null;
};

export type Citation = {
  debate_id: number;
  excerpt: string;
  topic?: string | null;
  competition?: string | null;
};

export type OutlineArgument = {
  title: string;
  points: string[];
  citations: Citation[];
};

export type ScriptResponse = {
  mode: "outline" | "evidence" | "a2s" | "brainstorm";
  arguments?: OutlineArgument[];
  script?: string;
  ideas?: string[];
  evidence?: Citation[];
  needs_clarification: boolean;
  questions?: string[];
  session_id?: number;
};

export type Competition = {
  id: number;
  name: string;
  motion?: string | null;
  side?: string | null;
  starts_at: string;
  ends_at?: string | null;
  location?: string | null;
  notes?: string | null;
  prep_blocks: PrepBlock[];
};

export type PrepBlock = {
  id: number;
  competition_id: number;
  starts_at: string;
  ends_at: string;
  label?: string | null;
};

export type CalendarEvent = {
  id: string;
  title: string;
  start: string;
  end?: string | null;
  color?: string | null;
  extendedProps: Record<string, unknown>;
};

export type FeedbackDimension = { score: number; max_score?: number; reason: string };

export type AnnotationKind = "good" | "bad";

/** Allowed problem categories for kind === "bad". `irrelevant` and `mitigation`
 * only show up in rebuttal-practice feedback (they don't make sense without
 * an opposing argument to refute). */
export type AnnotationCategory =
  | "redundant"
  | "contradiction"
  | "vague"
  | "fallacy"
  | "irrelevant"
  | "mitigation";

export type TranscriptAnnotation = {
  quote: string;
  kind: AnnotationKind;
  reason: string;
  /** Only set when kind === "bad". A concrete rewrite suggestion. */
  suggestion?: string | null;
  /** Required when kind === "bad"; null for "good" annotations. */
  category?: AnnotationCategory | null;
};

export type PracticeFeedback = {
  clarity: FeedbackDimension;
  argument_strength: FeedbackDimension;
  structure: FeedbackDimension;
  annotations?: TranscriptAnnotation[];
};

export type Practice = {
  id: number;
  motion?: string | null;
  side?: string | null;
  transcript?: string | null;
  feedback?: PracticeFeedback | null;
  created_at?: string | null;
  /** Server-relative URL for the original recording, e.g. "/practice/12/audio".
   * Use `api.fetchAudioBlobUrl` to turn it into a usable <audio src>. */
  audio_url?: string | null;
};

export type Argument = {
  id: number;
  debate_id: number;
  side: "正方" | "反方";
  text: string;
  topic?: string | null;
  competition?: string | null;
};

export type RebuttalFeedback = {
  relevance: FeedbackDimension;
  argument_strength: FeedbackDimension;
  structure: FeedbackDimension;
  summary?: string | null;
  annotations?: TranscriptAnnotation[];
};

export type Rebuttal = {
  id: number;
  argument: Argument;
  transcript?: string | null;
  feedback?: RebuttalFeedback | null;
  duration_seconds?: number | null;
  created_at?: string | null;
  audio_url?: string | null;
};

// ---------- Writing / documents ----------
export type SharePermission = "view" | "edit";

export type DocumentSummary = {
  id: number;
  title: string;
  updated_at: string;
  is_owner: boolean;
  has_share: boolean;
  is_demo?: boolean;
};

/** One run of consecutive characters attributed to a single author.
 * `a` is the author's email; `n` is the run length in characters.
 * Sum of `n` over the list equals `content.length`. */
export type AuthorshipRun = { a: string; n: number };

export type DocumentOut = {
  id: number;
  title: string;
  content: string;
  is_owner: boolean;
  can_edit: boolean;
  is_demo?: boolean;
  share_token?: string | null;
  share_permission?: SharePermission | null;
  version: number;
  updated_at: string;
  /** null when authorship is not tracked (imported docs / pre-feature rows). */
  authorship?: AuthorshipRun[] | null;
};

export type EvaluateIssue = {
  original: string;
  issue: string;
  suggestion: string;
  category?: string | null;
};

export type EvidenceResult = {
  title: string;
  snippet: string;
  url?: string | null;
  debate_id?: number | null;
};

export type RebutIssue = { point: string; problem: string };

export type CounterArgument = { title: string; points: string[] };

export type Collaborator = {
  user_id: number;
  email: string;
  handle: string;
  is_owner: boolean;
};

export type DocumentTask = {
  id: number;
  document_id: number;
  document_title?: string | null;
  creator_id: number;
  creator_email?: string | null;
  assignee_email?: string | null;
  assignee_label?: string | null; // 'all' for everyone
  description: string;
  deadline?: string | null; // ISO datetime
  completed: boolean;
  created_at?: string | null;
};

function token(): string | null {
  return localStorage.getItem("jwt");
}

async function request<T>(
  path: string,
  init: RequestInit & { body?: unknown; raw?: boolean } = {},
): Promise<T> {
  const headers: Record<string, string> = { ...(init.headers as Record<string, string>) };
  const t = token();
  if (t) headers.Authorization = `Bearer ${t}`;

  let body: BodyInit | undefined;
  if (init.body !== undefined) {
    if (init.raw) {
      body = init.body as BodyInit;
    } else {
      body = JSON.stringify(init.body);
      headers["Content-Type"] = "application/json";
    }
  }

  const r = await fetch(`${BASE}${path}`, { ...init, headers, body });
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try {
      const data = await r.json();
      msg = data.detail ?? msg;
    } catch {}
    throw new Error(msg);
  }
  if (r.status === 204) return undefined as T;
  return (await r.json()) as T;
}

export const api = {
  // auth
  signup: (email: string, password: string) =>
    request<{ access_token: string; user_id: number; email: string }>("/auth/signup", {
      method: "POST",
      body: { email, password },
    }),
  login: (email: string, password: string) =>
    request<{ access_token: string; user_id: number; email: string }>("/auth/login", {
      method: "POST",
      body: { email, password },
    }),

  // debates
  listDebates: (params: {
    q?: string;
    competition?: string;
    side?: string;
    limit?: number;
    offset?: number;
    semantic?: boolean;
    extracted?: boolean;
  }) => {
    const u = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => v !== undefined && v !== "" && u.set(k, String(v)));
    return request<DebateListItem[]>(`/debates?${u}`);
  },
  getDebate: (id: number) => request<Debate>(`/debates/${id}`),
  listCompetitionsCorpus: () => request<string[]>(`/debates/competitions`),
  createDebate: (payload: Partial<Debate>) =>
    request<Debate>("/debates", { method: "POST", body: payload }),
  updateDebate: (id: number, payload: Partial<Debate>) =>
    request<Debate>(`/debates/${id}`, { method: "PUT", body: payload }),
  deleteDebate: (id: number) => request<void>(`/debates/${id}`, { method: "DELETE" }),

  // scripts
  generateScript: (payload: {
    mode: "outline" | "evidence" | "a2s" | "brainstorm";
    motion: string;
    side?: string;
    bullets?: string[];
    session_id?: number;
    answers?: Record<string, string>;
  }) => request<ScriptResponse>("/scripts", { method: "POST", body: payload }),

  // schedule
  listCompetitions: () => request<Competition[]>("/competitions"),
  createCompetition: (payload: Omit<Competition, "id" | "prep_blocks">) =>
    request<Competition>("/competitions", { method: "POST", body: payload }),
  deleteCompetition: (id: number) =>
    request<void>(`/competitions/${id}`, { method: "DELETE" }),
  schedule: () => request<CalendarEvent[]>("/schedule"),

  // practice
  practice: (audio: Blob, motion: string, side: string) => {
    const fd = new FormData();
    fd.append("audio", audio, "speech.webm");
    fd.append("motion", motion);
    fd.append("side", side);
    return request<Practice>("/practice", { method: "POST", body: fd, raw: true });
  },
  listPractice: () => request<Practice[]>("/practice"),

  randomArgument: () => request<Argument>("/practice/random-argument"),
  submitRebuttal: (audio: Blob, section_id: number, duration_seconds: number) => {
    const fd = new FormData();
    fd.append("audio", audio, "rebuttal.webm");
    fd.append("section_id", String(section_id));
    fd.append("duration_seconds", String(duration_seconds));
    return request<Rebuttal>("/practice/rebuttal", { method: "POST", body: fd, raw: true });
  },
  listRebuttals: () => request<Rebuttal[]>("/practice/rebuttals"),

  // documents
  listDocuments: () => request<DocumentSummary[]>("/documents"),
  createDocument: (payload: { title?: string; content?: string }) =>
    request<DocumentOut>("/documents", { method: "POST", body: payload }),
  getDocument: (id: number, share?: string) =>
    request<DocumentOut>(`/documents/${id}${share ? `?share=${encodeURIComponent(share)}` : ""}`),
  updateDocument: (
    id: number,
    payload: { title?: string; content?: string },
    share?: string,
  ) =>
    request<DocumentOut>(
      `/documents/${id}${share ? `?share=${encodeURIComponent(share)}` : ""}`,
      { method: "PUT", body: payload },
    ),
  deleteDocument: (id: number) =>
    request<void>(`/documents/${id}`, { method: "DELETE" }),
  enableShare: (id: number, permission: SharePermission) =>
    request<DocumentOut>(`/documents/${id}/share`, {
      method: "POST",
      body: { permission },
    }),
  disableShare: (id: number) =>
    request<DocumentOut>(`/documents/${id}/share`, { method: "DELETE" }),
  getViaShare: (token: string) =>
    request<DocumentOut>(`/documents/by-share/${encodeURIComponent(token)}`),

  // writing AI
  summarize: (text: string) =>
    request<{ summary: string }>("/writing/summarize", { method: "POST", body: { text } }),
  organize: (text: string) =>
    request<{ organized: string }>("/writing/organize", { method: "POST", body: { text } }),
  evaluate: (content: string) =>
    request<{ issues: EvaluateIssue[] }>("/writing/evaluate", {
      method: "POST",
      body: { content },
    }),
  searchEvidence: (mode: "keyword" | "llm" | "evidence", query: string) =>
    request<{ mode: "keyword" | "llm" | "evidence"; results: EvidenceResult[] }>(
      "/writing/search-evidence",
      { method: "POST", body: { mode, query } },
    ),
  rebutArgument: (argument: string) =>
    request<{ issues: RebutIssue[] }>("/writing/rebut", {
      method: "POST",
      body: { argument },
    }),
  counterArguments: (motion: string, side: "正方" | "反方") =>
    request<{ opposing_side: "正方" | "反方"; arguments: CounterArgument[] }>(
      "/writing/counter-arguments",
      { method: "POST", body: { motion, side } },
    ),

  // collaborators / tasks
  listCollaborators: (docId: number, share?: string) =>
    request<Collaborator[]>(
      `/documents/${docId}/collaborators${share ? `?share=${encodeURIComponent(share)}` : ""}`,
    ),
  listTasks: (docId: number, share?: string) =>
    request<DocumentTask[]>(
      `/documents/${docId}/tasks${share ? `?share=${encodeURIComponent(share)}` : ""}`,
    ),
  createTask: (
    docId: number,
    payload: {
      description: string;
      assignee_email?: string | null;
      assignee_label?: string | null;
      deadline?: string | null;
    },
    share?: string,
  ) =>
    request<DocumentTask>(
      `/documents/${docId}/tasks${share ? `?share=${encodeURIComponent(share)}` : ""}`,
      { method: "POST", body: payload },
    ),
  updateTask: (
    docId: number,
    taskId: number,
    payload: Partial<{
      completed: boolean;
      description: string;
      deadline: string | null;
      assignee_email: string | null;
      assignee_label: string | null;
    }>,
    share?: string,
  ) =>
    request<DocumentTask>(
      `/documents/${docId}/tasks/${taskId}${share ? `?share=${encodeURIComponent(share)}` : ""}`,
      { method: "PATCH", body: payload },
    ),
  deleteTask: (docId: number, taskId: number, share?: string) =>
    request<void>(
      `/documents/${docId}/tasks/${taskId}${share ? `?share=${encodeURIComponent(share)}` : ""}`,
      { method: "DELETE" },
    ),

  // bug reports
  submitBugReport: (payload: { message: string; page?: string; email?: string }) =>
    request<{ id: number; ok: boolean }>("/bug-reports", { method: "POST", body: payload }),

  /** Pull a protected audio resource and return an `<audio>`-friendly Blob URL.
   * The browser's <audio> element can't send Authorization headers itself, so
   * we fetch with our JWT, then hand it a same-origin blob: URL.
   * Caller is responsible for `URL.revokeObjectURL` when finished. */
  async fetchAudioBlobUrl(path: string): Promise<string> {
    const t = token();
    const r = await fetch(`${BASE}${path}`, {
      headers: t ? { Authorization: `Bearer ${t}` } : undefined,
    });
    if (!r.ok) throw new Error(`音频加载失败：${r.status} ${r.statusText}`);
    const blob = await r.blob();
    return URL.createObjectURL(blob);
  },
};
