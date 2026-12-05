# Agentic Content Creation Pipeline

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-Orchestration-1C3C3C)
![Claude Code](https://img.shields.io/badge/Claude_Code-Headless_Agents-D97757)
![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-Planned-6E40C9)
![FFmpeg](https://img.shields.io/badge/FFmpeg-Media-007808?logo=ffmpeg&logoColor=white)
![YouTube](https://img.shields.io/badge/YouTube-Data_API-FF0000?logo=youtube&logoColor=white)
![X](https://img.shields.io/badge/X_/_Twitter-SocialData-000000?logo=x&logoColor=white)
![Reddit](https://img.shields.io/badge/Reddit-Weir_API-FF4500?logo=reddit&logoColor=white)

A multi-agent system that turns trending topics into published YouTube Shorts, with human review at every step.

Scout agents scan YouTube, X/Twitter, and Reddit for ideas each day (plus a dedicated scout for custom topics you enter). You pick the ideas worth making. A worker agent researches each idea and produces the script, voiceover, edited video, thumbnail, and upload metadata. You review every draft in a web app and send feedback until it's right, then pick a publish time and the pipeline uploads it.

> **Status:** early build. The core workflow and review web app work end-to-end with a deterministic test agent. See [Roadmap](#roadmap) for what's built and what's next.

---

## Why

Making a Short with an AI agent used to mean sitting in a terminal: paste an idea, wait while it researches (`yt-dlp`, YouTube Data API, web search), writes a script and renders a video, go back and forth on feedback, then have it make a thumbnail and upload. That's the same loop every time, and it only runs while I'm at the keyboard.

This project turns that loop into a pipeline:

- **Ideas come to me.** Scout agents scan YouTube, X/Twitter, and Reddit to fill an idea queue with angles, plans, and sources.
- **Agents run in parallel without me watching.** Up to 5 worker agents (1 per video) and 2 scout agents running concurrently.
- **I only review.** Drafts wait in a web app until I log in, and feedback goes in a form instead of a terminal.

---

## System Architecture

```mermaid
flowchart TB
    subgraph Sources["Discovery Sources"]
        YT["YouTube Data API"]
        TW["X / Twitter (SocialData)"]
        RD["Reddit (Weir API)"]
        WEB["Web Search"]
    end

    subgraph Control["Control Plane"]
        UI["FastAPI + Jinja2 Web App\n(Ideas, Reviews, Agents)"]
        CLI["CLI Driver"]
        CRON["Daily Schedule (planned)"]
    end

    subgraph Orchestration["Orchestration & Concurrency"]
        SCOUTS["Scout Pool (max 2)\nAuto Discovery + Custom Ideas"]
        WORKERS["Worker Pool (max 5)\n1 Worker per Idea"]
        LG["LangGraph StateGraph\ninterrupt() + SqliteSaver Checkpoints"]
    end

    subgraph Runtime["Headless Agent Runtime"]
        CC["Claude Code CLI (claude -p --resume)\nScoped --allowedTools + Context Tracking"]
        MCP["MCP Server (planned)\nTyped Tools + RAG"]
    end

    subgraph Storage["Media, Tools & Storage"]
        TOOLS["Media Scripts\nFFmpeg, yt-dlp, ElevenLabs TTS"]
        DB["SQLite WAL\nstudio.db + checkpoints.db"]
        MEDIA["Local Media Store\nmedia/idea-id/"]
        UPLOAD["YouTube Uploader\nOAuth 2.0 (Pipeline Only)"]
    end

    Sources --> SCOUTS
    CRON --> SCOUTS
    UI --> SCOUTS
    UI --> WORKERS
    CLI --> WORKERS
    WORKERS --> LG
    LG --> CC
    SCOUTS --> CC
    CC --> TOOLS
    CC -.-> MCP
    LG <--> DB
    UI <--> DB
    TOOLS --> MEDIA
    LG --> UPLOAD
```

### Per-Idea LangGraph Workflow

Each idea runs as its own LangGraph thread (`idea-<id>`). Review steps call `interrupt()`, pausing the graph with its state checkpointed to SQLite until you submit feedback or approve.

```mermaid
flowchart LR
    S(["Start"]) --> MV["make_video_draft"]
    MV --> VR{"video_review\n(interrupt)"}
    VR -- "feedback + script diff" --> MV
    VR -- "approve" --> MU["make_upload_draft"]
    MU --> UR{"upload_review\n(interrupt)"}
    UR -- "feedback" --> MU
    UR -- "approve" --> CU{"confirm_upload\n(interrupt)"}
    CU -- "publish_at" --> UP["upload"]
    UP --> E(["End"])
```

---

## Key Features & Design

- **Durable human-in-the-loop orchestration:** Each idea is a LangGraph workflow backed by a SQLite checkpointer (`checkpoints.db`). Nothing runs while waiting for your review, it survives server restarts, and failed runs retry from the exact failed step.
- **Headless resumable agents with context tracking:** Each agent is a saved Claude Code session (`claude -p --resume <session_id>`), not a long-running background process. It remembers the full history of its video across revisions, and its context window usage is tracked and shown in the UI.
- **Bounded parallelism:** Separate concurrency limits for workers (up to 5 videos in parallel) and scouts (2: one for automated discovery, one for custom ideas) over WAL-mode SQLite so the web UI stays responsive while agents run.
- **Versioned drafts & diff-based script feedback:** Every video draft (`v1`, `v2`, …) and upload draft is saved in its own folder without overwriting previous versions. You can edit the script directly in the browser (including inline `[Q: …]` questions), and the agent receives a unified diff of your edits.
- **Least-privilege & credential isolation:** Workers only get an explicit `--allowedTools` allowlist (anything else is denied automatically instead of hanging). Agents never receive YouTube upload credentials—the pipeline performs the upload itself only after you confirm.
- **Enforced status transitions:** Idea lifecycle changes are validated in `studio/repo.py` (`IDEA_TRANSITIONS`) so bugs or bad requests can't skip steps (e.g., jumping from `new` straight to `uploaded`).
- **Refreshable agents without losing history:** "Refreshing" an agent creates a new agent row (`replaces_agent_id`) and retires the old one instead of deleting it.

---

## Tech Stack

| Layer | Tech |
|---|---|
| Agents | **Claude Code** (headless `claude -p`, resumable sessions, scoped tool allowlists) |
| Orchestration | **LangGraph** (per-idea `StateGraph`, `interrupt()` reviews, SQLite checkpointer) |
| Agent Tools | **MCP** (Model Context Protocol) server *(planned)* |
| Memory / RAG | **LangChain + sqlite-vec** with a local embedding model *(planned)* |
| Backend | **Python, FastAPI** |
| Frontend | Server-rendered HTML (**Jinja2**), auto-refresh while agents work |
| Database | **SQLite** (WAL mode) with numbered SQL migrations |
| Media | **FFmpeg**, **yt-dlp**, **ElevenLabs** |
| Data Sources & Upload | **YouTube Data API**, **OAuth 2.0**, **SocialData** (X/Twitter), **Weir** (Reddit) |
| Deployment | **Docker** + Tailscale/VPN *(planned, for remote server)* |

---

## Data Model

```text
ideas           id, title, summary, angle, plan, sources[], origin (scout|me), my_notes,
                scout_agent_id, worker_agent_id, status, paused_from, created_at, updated_at
agents          id, role (scout|worker), session_id, replaces_agent_id,
                status (idle|working|waiting_on_you|retired), context_tokens, context_window,
                created_at, last_active_at
video_drafts    id, idea_id, version, folder, script_path, video_path,
                agent_notes, my_feedback, my_script_path, status, created_at, updated_at
upload_drafts   id, idea_id, video_draft_id, version, folder, thumbnail_path,
                title, description, tags[], hashtags[], agent_notes, my_feedback, status, ...
uploads         id, idea_id, video_draft_id, upload_draft_id, publish_at,
                youtube_video_id, status (queued|uploading|processing|scheduled|live|failed), ...
```

**Idea lifecycle:**

```text
new → video_in_progress ⇄ video_review → upload_in_progress ⇄ upload_review → uploading → uploaded
                                  (+ paused, rejected from any active state)
```

---

## Web App

| Page | What you do there |
|---|---|
| **Ideas** | Browse and filter ideas, add your own |
| **Idea** | Read the plan and sources, add notes, Execute / Pause / Resume / Reject, see draft history & worker context usage |
| **Video review** | Watch the draft, read agent notes, edit the script directly, send feedback or approve |
| **Upload review** | Check thumbnail, title, description, and tags; send feedback or approve |
| **Confirm upload** | Final check, pick a publish time, trigger upload |
| **Agents** | See every agent's role, status, context usage, current idea, and age; refresh one |

Pressing **Execute** or **Send feedback** starts the agent in a background thread (at most 5 workers at once) and returns immediately. The page refreshes itself until the next draft is ready. If a run fails, the error is shown with a **Retry** button that resumes from its checkpoint.

---

## Roadmap

- [x] SQLite schema, migrations, enforced status transitions
- [x] Claude Code runner (headless, resumable sessions, scoped tools, context tracking)
- [x] LangGraph idea workflow with human-in-the-loop reviews and checkpoint recovery
- [x] Web app: ideas, video/upload draft review, confirm upload, agents dashboard
- [x] Background agent runs with concurrency limit (up to 5 workers), error display, and retry
- [ ] Discovery job: scout agents (1 scheduled daily + 1 for custom ideas) using YouTube, X/Twitter (SocialData), and Reddit (Weir) APIs
- [ ] YouTube upload (scheduled publishing, <2MB thumbnail, processing status)
- [ ] MCP server: typed tools for agents (`add_idea`, `submit_draft`, `ask_user`, …)
- [ ] Agent skills & self-updating instructions/memory per workflow
- [ ] Agent chat in the web app, plus questions from agents (`waiting_on_you`)
- [ ] Usage meter and auto-pause near plan limits
- [ ] Web sound notification when a draft is ready
- [ ] RAG over past scripts, feedback, and video stats (`LangChain + sqlite-vec`)
- [ ] Login (Google OAuth) and Docker deployment (remote server, with Tailscale/VPN for `yt-dlp`)

---

## Project Layout

| Path | What |
|---|---|
| `migrations/` | numbered SQL migrations, applied automatically on connect |
| `studio/config.py` | paths and concurrency settings (overridable via env vars) |
| `studio/repo.py` | data access and status transition rules |
| `studio/agents.py` | `ClaudeCodeRunner`: starts and resumes Claude Code sessions, tracks context usage |
| `studio/prompts.py` | worker prompts |
| `studio/graph.py` | per-idea LangGraph workflow |
| `studio/pipeline.py` | `execute` / `respond` / `retry` / `pending`, shared by web app and CLI |
| `studio/web/` | FastAPI app, background job pool, Jinja2 HTML templates |
| `studio/cli.py` | terminal driver for the same actions |
| `tests/` | workflow and web tests using a deterministic fake agent |

---

## Running It

Requires Python 3.10+ and [Claude Code](https://claude.com/claude-code) installed and logged in.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q

# web app on http://localhost:8000
.venv/bin/uvicorn studio.web.app:create_app --factory --reload
```

Copy `.env.example` to `.env` for API keys, and place OAuth/cookie files (`client_secret.json`, `token.json`, `cookies.txt`) in `./secrets/` (both are gitignored).

| Env var | Default | Purpose |
|---|---|---|
| `STUDIO_DATA` | `./data` | database, checkpoints, and media |
| `STUDIO_SECRETS_DIR` | `./secrets` | gitignored OAuth tokens and cookies |
| `STUDIO_TOOLS_DIR` | `~/coding/try-clipping` | video-making scripts and guides used by worker agents |
| `STUDIO_MAX_WORKERS` | `5` | max concurrent worker agents |
| `STUDIO_MAX_SCOUTS` | `2` | max concurrent scout agents (automated discovery + custom idea explorer) |
