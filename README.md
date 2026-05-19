# 辩论备赛 / Chinese Debate Prep

A web app for Chinese-language competitive debate preparation: search a corpus of past debates, generate scripts and counter-arguments with an LLM, schedule competitions, practice speeches with live transcription and structured AI feedback, and collaboratively edit case files in real time.

Built around the [`Chinese_Debate_Documents`](https://github.com/BD12345678910/Chinese_Debate_Documents) corpus (2000+ transcribed `.docx` files).

## Features

- **Browse / search**: full-text + semantic search over the debate corpus. Per-debate detail view shows structured sections (一辩立论 / 二辩驳论 / 质询 / 自由辩论 / 结辩 …) extracted from the transcript, plus a definitions panel with hover-tooltips on every term defined by either side.
- **Script generation**: four modes — `outline`, `evidence`, `argument-to-script` (`a2s`), `brainstorm` — backed by DeepSeek + RAG. Evidence mode verifies every excerpt against the source transcript before showing it, so quotations always exist in the corpus.
- **日历 (Calendar)**: month-view **heatmap** — each cell is shaded by how many things are due that day (competitions, prep blocks, document tasks). Today's cell carries a `TODAY` badge; clicking any day opens a list of its events, and clicking an event opens its detail / jump-to-document. Competitions still auto-generate prep blocks at T-7d / T-3d / T-1d.
- **Practice**:
  - *Free practice* — record (or upload) a speech in the browser; faster-whisper transcribes it locally; DeepSeek scores clarity / argument / structure (1-5) and emits per-character annotations limited to a small set of categories: redundancy, contradiction, vague phrasing, and logical fallacies. Wording / typo / pronunciation feedback is suppressed since the transcript comes from STT.
  - *Rebuttal practice* — server hands the user a random 一辩立论 from the corpus; user has 2 minutes to rebut it; rebuttal is graded on relevance / argument / structure with annotations also covering 偏题 (irrelevant) and 削弱替代反驳 (mitigation-instead-of-rebuttal).
- **写稿 (Writing)**: real-time collaborative document editor (TipTap + WebSocket, last-write-wins) with **per-character authorship coloring** — every character is underlined in its author's color, and each line's right gutter shows the dominant author. Plus:
  - Multi-document sidebar (foldable) showing both owned and shared-with-me docs; opening a share link auto-registers the visitor as a collaborator.
  - Share links with view / edit permission; view-only collaborators can still see live edits.
  - Auto-generated table of contents from headings, with click-to-jump.
  - VS-Code-style word-frequency autocomplete (Chinese 2-4-gram + Latin tokens) that learns from the current document.
  - In-document task panel with `@`-mention autocomplete and natural-language parsing (`@alice 整理立论 -ddl 2026-05-30`). Tasks with deadlines also surface on the calendar.
  - AI slash-commands: `/搜证据`, `/反驳`, `/反方论点`, plus toolbar buttons for summarize, organize, and 写作建议 (paragraph-level evaluation that highlights problem spans and offers one-click rewrites).
  - Export to `.md` (raw markdown) or PDF (print-to-PDF via a stripped preview tab).
  - Every new account gets a read-only demo document that walks through the features.
- **Bug reports**: a collapsible widget in the bottom-left corner of every page lets any user (signed-in or not) file a bug — captures the current path, optional email, and the message; stored server-side for triage.
- **About** — credits and contributor list (`/about`).

## Stack

| Layer | Choice |
|---|---|
| Backend | FastAPI (Python 3.11+) |
| Frontend | React 18 + Vite + TypeScript + TipTap |
| DB | SQLite + `sqlite-vec` extension |
| LLM | DeepSeek (`deepseek-chat`) |
| STT | **Local** faster-whisper (`large-v3`, CUDA / float16) with Silero VAD |
| Embeddings | BGE-M3 via `sentence-transformers` (1024-dim, CUDA) |
| Auth | Email + bcrypt + JWT |
| Calendar | FullCalendar React |
| Hosting | Railway (backend, persistent volume) + Vercel (frontend) |

## Local development

### Prerequisites
- Python 3.11+
- Node.js 20+
- ~5 GB free disk for the BGE-M3 model + corpus

### Backend
```bash
cd backend
python -m venv .venv && . .venv/Scripts/activate    # Windows: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
cp .env.example .env                                  # then fill in keys
git clone https://github.com/BD12345678910/Chinese_Debate_Documents data/Chinese_Debate_Documents
python -m ingest.ingest                               # ~30-60 min for the corpus (BGE-M3 on GPU; longer on CPU)
python -m ingest.extract_sections --limit 20          # validate on 20 first; spot-check the DB
python -m ingest.extract_sections --concurrency 5     # full corpus (resumes; skips already-processed debates)
uvicorn app.main:app --reload
```

Backend runs on `http://localhost:8000`. Open `http://localhost:8000/docs` for the auto-generated OpenAPI UI.

### Frontend
```bash
cd frontend
cp .env.example .env
npm install
npm run dev
```

Frontend on `http://localhost:5173`.

The Vite dev server proxies `/auth`, `/debates`, `/documents`, `/practice`, `/writing`, etc. to the backend, so the browser only ever talks to the same origin it loaded the page from. Same-origin avoids CORS, mixed-content, and "localhost-on-the-wrong-machine" issues when serving over LAN or a tunnel.

### Tests
```bash
cd backend
pytest
```

### Optional: share the dev server via ngrok
Tunnel port `5173` with ngrok, then put the assigned host in `frontend/.env`:

```
NGROK_HOST=your-host.ngrok-free.dev
```

`vite.config.ts` picks it up to populate `server.allowedHosts` and the HMR `wss` endpoint. Leave it blank for plain localhost development.

## Required environment variables

### Backend (`backend/.env`)
| Var | Required | Notes |
|---|---|---|
| `DEEPSEEK_API_KEY` | yes | https://platform.deepseek.com/ |
| `JWT_SECRET` | yes | Random string, ≥32 chars |
| `CORS_ORIGINS` | prod | JSON array of allowed origins, e.g. `["https://your-app.vercel.app"]` |
| `WHISPER_MODEL` | optional | `tiny` / `base` / `small` / `medium` / `large-v3`. Default: `large-v3`. |
| `WHISPER_DEVICE` | optional | `cuda` (default) or `cpu`. |
| `WHISPER_COMPUTE_TYPE` | optional | `float16` (GPU, default), `int8` (CPU), `float32`. |
| `DATA_DIR` / `DB_PATH` / `AUDIO_DIR` | optional | Override on Railway to point at the persistent volume. |

### Frontend (`frontend/.env`)
| Var | Required |
|---|---|
| `VITE_API_BASE_URL` | optional — leave empty for same-origin requests (recommended). Set only when the backend lives on a different origin reachable from the browser. |
| `NGROK_HOST` | optional — only when exposing the dev server via ngrok. |

## Deployment

### Backend on Railway
1. New project → Deploy from GitHub → select `backend/` as root.
2. Add a persistent volume mounted at `/data`.
3. Set env vars (above). On Railway, leave `DATA_DIR=/data` etc. — already set in the Dockerfile.
   **Railway has no GPU**, so override `WHISPER_DEVICE=cpu`, `WHISPER_COMPUTE_TYPE=int8`, and consider `WHISPER_MODEL=medium` to keep RAM under 2 GB and avoid >30 s transcription times. For best Mandarin accuracy in production, use a GPU host (Fly.io GPU, Modal, RunPod) instead of Railway.
4. After first deploy, run a one-shot ingestion job:
   ```
   railway run --service <name> 'git clone https://github.com/BD12345678910/Chinese_Debate_Documents /data/Chinese_Debate_Documents && python -m ingest.ingest /data/Chinese_Debate_Documents'
   ```
5. Note the public URL.

### Frontend on Vercel
1. Import the GitHub repo → set root directory to `frontend/`.
2. Set env var `VITE_API_BASE_URL` to your Railway URL.
3. Update `CORS_ORIGINS` on the backend to include the Vercel URL.

## Architecture

```
backend/
  app/
    main.py                 FastAPI app; CORS; router mounts
    config.py               Settings via pydantic-settings (env vars)
    db.py                   SQLite + sqlite-vec; idempotent schema bootstrap
    auth.py                 bcrypt + JWT; current_user dependency
    deepseek.py             DeepSeek chat wrapper. JSON mode falls back to a
                            stack-tracking repair pass that closes brackets on
                            responses truncated at max_tokens, so every
                            chat_json caller (outline / evidence / evaluate /
                            counter-arguments / ...) survives partial output.
    whisper.py              Local faster-whisper STT wrapper (VAD + no-VAD retry)
    embeddings.py           BGE-M3 lazy singleton
    authorship.py           Per-character authorship diff (LCP/LCS bracketing)
    demo_doc.py             Idempotent seeder for the per-account tutorial doc
    models.py               Pydantic request/response models
    routers/
      debates.py            Debate corpus search + CRUD
      scripts.py            Outline / evidence / a2s / brainstorm
      schedule.py           Competitions + calendar
      practice.py           Record + transcribe + structured evaluation
      documents.py          Real-time collaborative writing + tasks (WebSocket)
      writing.py            Writing AI tools (summarize / organize / evaluate / ...)
      bug_reports.py        In-app bug reports
  ingest/
    parse_filename.py       Heuristic filename parser (best-effort fallback)
    parse_docx.py           python-docx body extraction
    ingest.py               Idempotent corpus loader (file_hash dedup)
    extract_sections.py     DeepSeek extraction: asks LLM only for short
                            verbatim markers, then slices the transcript in
                            Python (~1.5 KB output instead of 30 KB → no
                            8K-token truncation, ~20× faster, much higher
                            success rate). Idempotent + resumable.
  tests/                    pytest

frontend/
  src/
    main.tsx                React entry
    App.tsx                 Router + nav
    api.ts                  Typed fetch client
    auth/                   AuthContext, Login, Signup
    components/
      AuthorshipView.tsx    Per-character authorship visualization
      EvaluationView.tsx    Highlighted transcript + categorized callouts
      AnnotatedText.tsx     Generic annotated-text rendering
      BugReportBox.tsx      In-app bug reporter
      Utterances.tsx        Section/speaker breakdown
    pages/
      Browse.tsx            Search + filter + detail
      Records.tsx           CRUD form
      Practice.tsx          MediaRecorder + audio upload + results + history
      Schedule.tsx          FullCalendar heatmap + day-list modal + form
      Writing.tsx           TipTap collaborative editor (slash commands,
                            @-mention task panel, autocomplete, TOC, export)
      About.tsx             About / contributors
```

## Anti-hallucination check (evidence mode)

DeepSeek is asked to emit `{ "evidence": [{"debate_id":N, "excerpt":"..."}] }`. The backend then verifies every excerpt is a literal substring of the cited transcript (`excerpt in transcripts[did]`). Unverified claims are dropped from the response — only quotations that actually exist in the corpus reach the user. See `backend/app/routers/scripts.py::_evidence`.

## Practice feedback categories

Free practice and rebuttal practice both produce structured per-character annotations. To keep feedback useful — and to avoid penalizing the speaker for STT mistakes — the LLM is constrained to a fixed set of categories:

| Category | Free | Rebuttal | Description |
|---|---|---|---|
| `redundant` | ✓ | ✓ | The same point or explanation is repeated without new information. |
| `contradiction` | ✓ | ✓ | Two statements contradict each other (or a single statement is internally inconsistent). |
| `vague` | ✓ | ✓ | The argument itself is empty or unfalsifiable (not a wording problem). |
| `fallacy` | ✓ | ✓ | A nameable logical fallacy (strawman, slippery slope, ad hominem, ...). |
| `irrelevant` |   | ✓ | Rebuttal does not address the core point of the original 立论. |
| `mitigation` |   | ✓ | "I concede X, but ..." — a hedge instead of an actual rebuttal. |

Wording / typos / pronunciation / grammar feedback is explicitly disallowed in the prompt and stripped server-side, since the transcript comes from Whisper and small errors are not the speaker's fault.

## Resume / retry workflow for `extract_sections`

`extract_sections.py` is **idempotent and resumable**:

- Without `--redo`: skips any debate that already has at least one row in `debate_sections`. So if a run crashes or you Ctrl-C, just re-run the same command — it'll only process what's missing.
- `--redo`: re-extract every debate, even if already done.
- `--reset`: nuke all sections + definitions + rebuttal_sessions and restore `topic / team_a / team_b` from filename. Use after a bad batch.

Sanity check after a run:

```powershell
sqlite3 data/app.db "SELECT COUNT(DISTINCT debate_id) AS extracted FROM debate_sections;"
sqlite3 data/app.db "SELECT section, COUNT(*) FROM debate_sections GROUP BY section ORDER BY 2 DESC;"
```

Cost: ~$1-2 in DeepSeek tokens for the full corpus (markers-only output is small).

## Notes

- The corpus filenames are highly varied; the parser in `ingest/parse_filename.py` is a heuristic that gracefully degrades to NULL fields when the format does not match. The transcript and embedding are still produced regardless, so search/RAG keep working.
- BGE-M3 first run downloads ~2 GB to `HF_HOME`. On Railway this is persisted to the volume so subsequent boots are fast.
- `script_sessions` enables multi-turn `argument2Script` (a2s) chats — backend asks clarifying questions, frontend re-POSTs with answers.
- Real-time co-editing uses last-write-wins semantics on a per-document version counter; per-character authorship is tracked via run-length encoded runs and updated with an LCP/LCS diff on every edit.
- `chat_json` in `deepseek.py` accepts truncated JSON: if `json.loads` fails it walks the raw text tracking brackets / strings, splices at the last safe top-level comma, and closes any still-open brackets — so a response cut off at `max_tokens` still parses into a usable (slightly shorter) result instead of 502-ing. Endpoints prone to long output (e.g. `/writing/counter-arguments`) also retry once at a larger budget if the first attempt can't be repaired.
