# Agentic Content Creation Pipeline

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-Orchestration-1C3C3C)
![Claude Code](https://img.shields.io/badge/Claude_Code-Agent_Harness-D97757)
![MCP](https://img.shields.io/badge/MCP-Tool_Server-6E40C9)
![SQLite](https://img.shields.io/badge/SQLite-WAL_+_sqlite--vec-003B57?logo=sqlite&logoColor=white)
![FFmpeg](https://img.shields.io/badge/FFmpeg-Media-007808?logo=ffmpeg&logoColor=white)
![YouTube](https://img.shields.io/badge/YouTube-Data_API-FF0000?logo=youtube&logoColor=white)
![X](https://img.shields.io/badge/X_/_Twitter-SocialData-000000?logo=x&logoColor=white)
![Reddit](https://img.shields.io/badge/Reddit-Weir_API-FF4500?logo=reddit&logoColor=white)

A multi-agent system that turns trending topics into published YouTube Shorts, with human-in-the-loop approvals at every stage.

Scout agents scan YouTube, X/Twitter, and Reddit for ideas each day, alongside a dedicated scout for custom topics you enter. You pick the ideas worth making. A worker agent researches each idea and produces the script, voiceover, edited video, thumbnail, and upload package. You review drafts in a web app, approve or send feedback, unblock any special permission requests, and pick a publish time for the pipeline to upload.

---

## Why

Making a Short with an AI agent used to mean sitting in a terminal: paste an idea, wait while it researches (`yt-dlp`, YouTube Data API, web search), writes a script and renders a video, go back and forth on feedback, then have it make a thumbnail and upload. That's the same loop every time, and it only runs while I'm at the keyboard.

This project turns that loop into an automated, approval-gated pipeline:

- **Ideas come to me.** Scout agents scan YouTube, X/Twitter, and Reddit to fill an idea queue with angles, plans, and sources.
- **Parallel agent execution.** Up to 5 worker agents (1 per video) and 2 scout agents work in parallel without babysitting.
- **Human-in-the-loop control.** Drafts, permission requests, and upload schedules wait for review in the web app, with mobile and browser alerts when action is needed.

---

## System Architecture

```mermaid
flowchart TB
    subgraph Sources["Discovery Sources"]
        YT["▶ YouTube API"]
        TW["𝕏 X / Twitter"]
        RD["● Reddit"]
        WEB["🌐 Web Search"]
    end

    subgraph App["Web App & Notifications"]
        UI["FastAPI + Web UI"]
        CRON["Daily Schedule"]
        NOTIF["🔔 Web & Mobile Alerts"]
    end

    subgraph Scouts["Scout Agents (2)"]
        S1["🔍 Daily Scout"]
        S2["🔍 Custom Scout"]
    end

    subgraph Workers["Worker Agent Harness (up to 5)"]
        LG["LangGraph Workflow"]
        W1["🤖 Worker 1"]
        W2["🤖 Worker 2"]
        W5["🤖 Worker ...5"]
    end

    subgraph Tools["MCP, RAG & Media Tools"]
        MCP["MCP Tool Server"]
        RAG[("RAG Vector Store\nsqlite-vec + Past Videos")]
        MEDIA_T["FFmpeg · yt-dlp · ElevenLabs"]
        UP["▶ YouTube Uploader (OAuth)"]
    end

    subgraph Storage["Storage"]
        DB[("SQLite DB\nideas · drafts · agents · uploads")]
        CP[("Checkpoints DB\nLangGraph state")]
        FS[("Media Store\nvideos · scripts · thumbs")]
    end

    Sources --> Scouts
    CRON --> S1
    UI --> S1
    UI --> S2
    Scouts --> DB

    UI --> LG
    LG --> W1
    LG --> W2
    LG --> W5

    W1 & W2 & W5 --> MCP
    MCP <--> RAG
    W1 & W2 & W5 --> MEDIA_T
    MEDIA_T --> FS

    LG <--> CP
    LG <--> DB
    UI <--> DB
    LG --> UP
    LG --> NOTIF
    Scouts --> NOTIF
```

### End-to-End Workflow

Scout agents populate the idea queue. When you click **Execute** on an idea, LangGraph runs a per-idea workflow that pauses at each review checkpoint (`interrupt()`) until you respond in the web app.

```mermaid
flowchart LR
    D["🔍 Scout Agents\n(Daily + Custom)"] --> Q[("Idea Queue")]
    Q -- "Execute" --> VD["Create Video Draft\n(script + edit)"]
    VD --> VR{"Human Review\n(pause)"}
    VR -- "feedback + diff" --> VD
    VR -- "approve" --> UD["Create Upload Draft\n(thumb + title + tags)"]
    UD --> UR{"Human Review\n(pause)"}
    UR -- "feedback" --> UD
    UR -- "approve" --> CF{"Confirm Schedule\n(pause)"}
    CF -- "publish time" --> YT["Upload to YouTube"]
```

---

## Key Features & Design

- **End-to-end human-in-the-loop pipeline & failure recovery:** From selecting an idea, iterating on video drafts and upload drafts, to confirming the YouTube publish time, every stage is approval-gated with LangGraph checkpoints (`checkpoints.db`). If an agent crashes, hits an API error, or times out, completed work and workflow state are preserved, you get notified, and the failed step retries cleanly from its checkpoint.
- **Parallel agent harness:** Runs up to 5 worker agents (1 per video) and 2 scout agents (daily discovery + custom idea research) in parallel via a headless Claude Code harness (`claude -p --resume`), each in an isolated workspace.
- **Stateful context, skills, memory & RAG:** Each worker keeps its full multi-turn session history across revisions so it builds deep context on its video, with live context-window usage tracking and one-click agent refresh when context fills up. Agents use workflow skills, self-updating memory, and RAG (`LangChain + sqlite-vec`) to search past scripts, feedback, and video performance.
- **Permission approvals & credential isolation:** Agents run with scoped tool allowlists. When an agent needs a special permission to unblock itself, it pauses and surfaces an approve/reject request in the web UI. Agents never touch YouTube upload credentials—the pipeline performs uploads itself only after explicit confirmation.
- **Web & mobile notifications:** Instant alerts (browser sound + Android/mobile notifications) when new ideas land in the queue, video or upload drafts are ready for review, an agent requests permission approval, or a step fails.
- **Enforced status transitions:** Idea lifecycle changes are validated in `studio/repo.py` (`IDEA_TRANSITIONS`) so bugs or bad requests can't skip stages (e.g., jumping from `new` straight to `uploaded`).

---

## Tech Stack

| Layer | Tech |
|---|---|
| Agent Harness | **Claude Code** (headless `claude -p`, resumable sessions, scoped tool allowlists, context tracking) |
| Orchestration | **LangGraph** (per-idea `StateGraph`, `interrupt()` checkpoints, SQLite checkpointer) |
| Agent Tools | **MCP** (Model Context Protocol) server |
| Memory & RAG | **LangChain + sqlite-vec** (local embeddings over past scripts, feedback, and stats) + workflow skills |
| Backend | **Python, FastAPI** |
| Frontend | Server-rendered HTML (**Jinja2**), auto-refresh while agents work |
| Database | **SQLite** (WAL mode) with numbered SQL migrations |
| Media | **FFmpeg**, **yt-dlp**, **ElevenLabs** |
| Data Sources & Upload | **YouTube Data API**, **OAuth 2.0**, **SocialData** (X/Twitter), **Weir** (Reddit) |
| Deployment | **Docker** + Tailscale/VPN |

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
| **Ideas** | Browse and filter ideas, trigger discovery, explore custom ideas, or add your own |
| **Idea** | Read the plan and sources, add notes, Execute / Pause / Resume / Reject, see draft history & worker context usage |
| **Video review** | Watch the draft, read agent notes, edit the script directly, send feedback or approve |
| **Upload review** | Check thumbnail, title, description, and tags; send feedback or approve |
| **Confirm upload** | Final check, pick a publish time, trigger upload |
| **Agents** | See every agent's role, status, context usage, pending approvals, current idea, and age; refresh one |

---

## Project Layout

| Path | What |
|---|---|
| `migrations/` | numbered SQL migrations, applied automatically on connect |
| `studio/config.py` | paths and agent pool settings (overridable via env vars) |
| `studio/repo.py` | data access and status transition rules |
| `studio/agents.py` | `ClaudeCodeRunner`: headless agent harness with session resume and context tracking |
| `studio/prompts.py` | worker and scout prompts |
| `studio/graph.py` | per-idea LangGraph workflow |
| `studio/pipeline.py` | `execute` / `respond` / `retry` / `pending`, shared by web and CLI |
| `studio/web/` | FastAPI app, background agent pool, Jinja2 HTML templates |
| `studio/cli.py` | terminal driver for pipeline actions and scheduled jobs |
| `tests/` | end-to-end workflow and web tests using a deterministic fake agent |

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
| `STUDIO_TOOLS_DIR` | `~/coding/try-clipping` | video-making scripts and guides used by agents |
| `STUDIO_MAX_WORKERS` | `5` | max parallel worker agents |
| `STUDIO_MAX_SCOUTS` | `2` | max parallel scout agents (daily discovery + custom idea explorer) |
