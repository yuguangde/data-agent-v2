# Data Agent (plan-and-execute)

A **plan‑and‑execute** data agent built with LangGraph, LangChain, FastAPI and
modular **skills**. It breaks a natural-language request into ordered steps,
executes each step with tools (read-only SQL over SQLite + sandboxed pandas over
CSV), and replans until the question is answered.

## Architecture

```
START → triage → plan → execute ──(tool_calls)→ executor_tools → execute
                                   └──(no tool_calls)→ record_step → replan
replan ──(continue)→ execute
replan ──(finish)──→ finalize → END
```

- **Planner** produces a `Plan` (1–12 `Step`s) via structured output.
- **Executor** runs each step with an inner ReAct loop, binding only the tools the
  step is allowed to see (progressive disclosure).
- **Replanner** decides `continue` (optionally appending steps) or `finish`.
- **Skills** are Markdown folders (`SKILL.md` with YAML frontmatter + optional
  bundled tool modules/resources), discovered at startup and activated on demand.

## Setup

```bash
uv venv --python 3.12 .venv
uv pip install -e ".[dev]"
cp .env.example .env        # then set OPENAI_API_KEY
python scripts/seed_db.py
python scripts/seed_csvs.py
uvicorn data_agent.api.app:app --port 8000
```

Requires Python ≥ 3.11 (the project uses `uv` + Python 3.12).

## Web UI (Ant Design)

A ChatGPT-style chat frontend lives in `frontend/` (Vite + React + TypeScript +
Ant Design). It streams the plan / steps / tool calls / tokens as the agent works.
The top-level navigation has two main tabs: **聊天** (chat) and **技能** (upload &
manage skills — file goes to MinIO, metadata to PostgreSQL).

**Development** (two terminals):

```bash
make run          # 1) FastAPI backend on :8000
make web-dev      # 2) Vite dev server on :5173 (proxies /agent + /skills)
```

Then open <http://localhost:5173>.

**Production / single-origin** (no separate frontend server):

```bash
make web-build    # builds frontend/dist
make run          # FastAPI serves the SPA from frontend/dist at http://localhost:8000
```

```bash
make web-install  # install frontend deps (first time)
```

The UI keeps conversations in `localStorage` (thread ids map 1:1 to the backend
checkpointer), so you can reopen a thread with `GET /agent/threads/{id}`.

## API

| Method | Path | Purpose |
|--------|------|---------|
| GET  | `/health` | liveness probe |
| POST | `/agent/run` | non-streaming run |
| POST | `/agent/stream` | SSE stream of the run |
| GET  | `/agent/threads/{id}` | inspect plan / progress / next |
| GET  | `/skills` | skill catalog (name + description) |
| GET  | `/skills/{name}` | full manifest + body |
| POST | `/skills/activate` | preview activation (context + tools) |
| POST | `/skills/upload` | upload a skill (`.zip` folder or `.md`) → MinIO + PostgreSQL |
| GET  | `/skills/managed` | list stored skills (filter with `?enabled=`) |
| GET  | `/skills/managed/{id}` | one stored skill's metadata |
| PATCH | `/skills/managed/{id}` | enable/disable (`{"enabled": false}`) |
| DELETE | `/skills/managed/{id}` | remove metadata row + stored file |
| GET  | `/skills/managed/{id}/download` | download the original file from MinIO |

### Examples

```bash
# Catalog
curl -s localhost:8000/skills

# Non-streaming run
curl -s -X POST localhost:8000/agent/run \
  -H 'Content-Type: application/json' \
  -d '{"query":"Which product category has the highest total revenue?","thread_id":"t1"}'

# Streaming run
curl -N -X POST localhost:8000/agent/stream \
  -H 'Content-Type: application/json' \
  -d '{"query":"Load sales.csv and show monthly totals","thread_id":"t2"}'

# Inspect a thread
curl -s localhost:8000/agent/threads/t1
```

### SSE events

`run_started` → `skill_loaded` → `plan` → `step_started` → `token`* →
`tool_call` → `tool_result` → `step_done` → `final` → `end` (or `error`).

## Skills

Each `skills/<name>/SKILL.md` has YAML frontmatter:

```yaml
---
name: sql-analysis
description: Analyze relational tables with read-only SQL.
allowed-tools: [list_tables, describe_table, run_sql]   # optional guard
entrypoints: [tools.py]                                 # optional bundled tools
resources: [reference/sql_tips.md]                       # optional injected docs
---
# Instruction body (injected into the executor when activated)
```

Shipped skills: `sql-analysis` (bundled doc), `pandas-profiling` (bundled
`tools.py`), `data-quality` (instructions only).

### Platform skill store (upload)

Users can upload skills through the platform. The metadata is persisted in the
shared **PostgreSQL** instance and the original file in the shared **MinIO**
instance (both reused from the existing stack). PostgreSQL is provided by
`docker compose up -d` (with pgvector preinstalled).

- **Bootstrap** (at startup, best-effort): creates database `data-agent` and table
  `data_agent_skill` in PostgreSQL, and bucket `data-agent` in MinIO.
- **Upload format**: a `.zip` containing one `SKILL.md` (at the root or inside a
  single folder) or a standalone `.md` manifest. `name`/`description` are taken
  from the caller or the manifest frontmatter; `name` must match `^[a-z0-9-]+$`.
- **Storage layout**: object key `skills/<name>/<id>/<file_name>`; the row's
  `skill_path` holds this key. Uploaded Python `entrypoints` are **not** imported
  by the store (only the manifest is read), so uploads don't execute code.
- Uploaded skills are managed as a library. Promoting a stored skill into the live
  agent's runtime catalog (extract → `SkillRegistry.reload`) is future work.

```bash
# upload a skill folder
curl -X POST localhost:8000/skills/upload -F "file=@sales-forecast.zip"
# list / toggle / download / delete
curl localhost:8000/skills/managed
curl -X PATCH localhost:8000/skills/managed/<id> -H 'Content-Type: application/json' -d '{"enabled":false}'
curl -O -J localhost:8000/skills/managed/<id>/download
curl -X DELETE localhost:8000/skills/managed/<id>
```

## Guardrails

- **Read-only SQL**: `mode=ro` + `PRAGMA query_only`, statement allowlist,
  mutating-keyword denylist, single-statement enforcement, row-limit clamping.
- **Sandbox**: AST filter (no imports / dunders / dangerous builtins) + isolated
  subprocess with CPU/memory `setrlimit` + wall-clock timeout. **Best-effort,
  not a hard security boundary** — containerize for untrusted tenants.
- **Loop protection**: per-step tool-call cap + replan `max_iterations` + LangGraph
  `recursion_limit`.

## Configuration

Environment variables (see `.env.example`): `OPENAI_API_KEY`, `OPENAI_BASE_URL`,
`OPENAI_MODEL`, `LLM_STRUCTURED_METHOD`, `SQLITE_PATH`, `SKILLS_DIR`,
`UPLOADS_DIR`, `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`,
`POSTGRES_PASSWORD`, `POSTGRES_DATABASE`, `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY`,
`MINIO_SECRET_KEY`, `MINIO_SECURE`, `MINIO_BUCKET`, `MAX_ITERATIONS`,
`MAX_TOOL_CALLS_PER_STEP`, `CHECKPOINT_BACKEND` (`postgres` by default;
`memory` keeps threads in-process), `CORS_ORIGINS` (comma-separated),
`FRONTEND_DIST`.

**Local services.** `docker compose up -d` starts Redis and PostgreSQL (with the
pgvector extension) on their default ports; the app then creates the `data-agent`
database and its tables on startup.

**LLM backend.** By default the agent targets **DeepSeek** via its
OpenAI-compatible API: set `OPENAI_BASE_URL=https://api.deepseek.com`,
`OPENAI_MODEL=deepseek-chat` (or `deepseek-reasoner`), and `OPENAI_API_KEY` to
your DeepSeek key. Because DeepSeek does not support the `json_schema`
`response_format`, `LLM_STRUCTURED_METHOD` defaults to `function_calling`.
Leave `OPENAI_BASE_URL` empty to fall back to OpenAI's default endpoint.

## Tests

```bash
make test      # unit tests + graph routing with fake LLMs (no network)
make lint
```

## Known limitations

- A single shared `FrameStore` is used for all threads (per-thread isolation is
  future work).
- The pandas sandbox is pragmatic, not a hard boundary.
