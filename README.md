# Agentic Content Creation Pipeline

A multi-agent system that turns trending topics into published YouTube Shorts, with a human review at every step.

Scout agents find ideas each day. You pick the ones worth making. A worker agent researches each idea and produces the script, voiceover, edit, thumbnail and upload details. You review every draft in a web app and send feedback until it's right, then pick a publish time and it uploads.

> **Status:** early build. The core workflow and the review web app work end to end with a test agent. See [Roadmap](#roadmap) for what's done.

---

## Why

Making a Short with an AI agent used to mean sitting in a terminal: paste an idea, wait while it researches (yt-dlp, YouTube Data API, web search), writes a script and renders a video, give feedback back and forth, then have it make a thumbnail and upload. That's the same loop every time, and it only runs while I'm at the keyboard.

This project turns that loop into a pipeline:

- **Ideas come to me.** A daily discovery job fills an idea queue, each with an angle, a plan and sources.
- **Agents run without me watching.** One worker agent per video, several in parallel.
- **I only review.** Drafts are waiting in a web app whenever I log in, and feedback goes in a text box instead of a terminal.

## How it works

```
 ┌─────────────┐     ┌──────────────┐ execute ┌───────────────────────────────────────────┐
 │ Discovery   │────▶│ Idea queue   │────────▶│ Worker agent (1 per idea)                 │
 │ (scouts,    │     │ + your notes │         │                                           │
 │  daily)     │     └──────────────┘         │  Phase 1: VIDEO                           │
 └─────────────┘                              │   script + video draft ⇄ your feedback    │
                                              │                ── approve ──▶             │
                                              │  Phase 2: UPLOAD DRAFT                  │
                                              │   thumbnail, title, description, tags   │
                                              │                ⇄ your feedback          │
                                              │                ── approve ──▶           │
                                              │  Confirm publish time ──▶ upload        │
                                              └───────────────────────────────────────────┘
```

Each idea is a **LangGraph** graph. Every review step is an `interrupt()`: the graph pauses with its state checkpointed to SQLite, and resumes when you submit feedback or approve. It survives restarts, and nothing is running while it waits on you.

Each agent is a **Claude Code** session run headlessly (`claude -p`). Its first run creates the session, and every later run resumes it (`--resume <session_id>`), so the worker remembers the whole history of its video. Between runs, no agent process exists.

## Tech stack

| Layer | Tech |
|---|---|
| Agents | **Claude Code**, headless with resumable sessions and scoped tool permissions |
| Orchestration | **LangGraph**: one graph per idea, `interrupt()` for human review, SQLite checkpointer |
| Agent tools | **MCP** (Model Context Protocol) server *(planned)* |
| Memory / RAG | **LangChain + sqlite-vec** with a local embedding model *(planned)* |
| Backend | **Python, FastAPI** |
| Frontend | Server-rendered HTML (Jinja2); no JS framework |
| Database | **SQLite** with numbered migrations |
| Media | FFmpeg, yt-dlp, ElevenLabs |
| Integrations | **YouTube Data API**, **OAuth 2.0** |
| Infra | **Docker** *(planned)* |

## Design

### Data model

```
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

**Idea lifecycle.** Every change is checked against a transition table in `studio/repo.py`:

```
new → video_in_progress ⇄ video_review → upload_in_progress ⇄ upload_review → uploading → uploaded
                                  (+ paused, rejected from any active state)
```

### Key decisions

- **Agents aren't long-running processes.** An agent is a saved Claude Code session. A run starts when there's work and exits when it's done, and the session is resumed later with full context. That's cheap and simple, and a crash loses nothing.
- **One agent = one session.** "Refreshing" an agent creates a new agent row (`replaces_agent_id` links to the old one) and retires the old one, which keeps its history.
- **Drafts never change.** Each revision is a new version row with its own folder (`media/idea-<id>/video/v3/`). Your feedback and script edits are recorded on the draft you reviewed, and the agent produces the next version from them.
- **Script feedback is a diff.** You edit the script directly, with inline `[Q: …]` questions if you like. The agent gets a unified diff of your changes plus your written feedback.
- **The pipeline does the upload, not the agent.** Agents never get upload credentials. The upload step runs only after you confirm.
- **Least-privilege agents.** Workers get an allowlist of tools (`--allowedTools`). Anything else is denied automatically instead of hanging on a permission prompt, and the denial is reported.
- **Everything in SQLite.** App data and LangGraph checkpoints, in WAL mode so the web app can read while workers write.

### Web app

| Page | What you do there |
|---|---|
| **Ideas** | Browse and filter ideas, add your own |
| **Idea** | Read the plan and sources, add notes, Execute / Pause / Resume / Reject, see the draft history |
| **Video review** | Watch the draft, read the agent's notes, edit the script, send feedback or approve |
| **Upload review** | Check the thumbnail, title, description and tags; send feedback or approve |
| **Confirm upload** | Final check, pick a publish time, upload |
| **Agents** | See every agent's role, status, context usage, current idea and age; refresh one |

Pressing **Execute** or **Send feedback** starts the agent in a background thread (at most 5 workers at once) and returns immediately. The page refreshes itself until the next draft is ready. If a run fails, the error is shown with a **Retry** button that re-runs the failed step from its checkpoint.

## Roadmap

- [x] SQLite schema, migrations, status transition rules
- [x] Claude Code runner (headless, resumable sessions, scoped tools)
- [x] LangGraph idea workflow with human-in-the-loop reviews
- [x] Web app: ideas, video/upload draft review, confirm upload, agents (with context usage)
- [x] Background agent runs with concurrency limit (up to 5 workers), error display and retry
- [ ] Discovery job: scout agents (1 scheduled daily + 1 for custom ideas) using YouTube, Twitter/X (SocialData), and Reddit (Weir) APIs
- [ ] YouTube upload (scheduled publishing, thumbnail, processing status)
- [ ] MCP server: typed tools for agents (`add_idea`, `submit_draft`, `ask_user`, …)
- [ ] Agent skills & self-updating instructions/memory per workflow
- [ ] Agent chat in the web app, plus questions from agents (`waiting_on_you`)
- [ ] Usage meter and auto-pause near plan limits
- [ ] Web sound notification when a draft is ready
- [ ] RAG over past scripts, feedback and video stats
- [ ] Login (OAuth) and Docker deployment (remote server, with Tailscale/VPN for yt-dlp)

## Project layout

| Path | What |
|---|---|
| `migrations/` | numbered SQL migrations, applied automatically on connect |
| `studio/repo.py` | data access and status transitions |
| `studio/agents.py` | `ClaudeCodeRunner`: starts and resumes Claude Code sessions |
| `studio/prompts.py` | worker prompts |
| `studio/graph.py` | the per-idea LangGraph workflow |
| `studio/pipeline.py` | `execute` / `respond` / `retry` / `pending`, used by the web app and CLI |
| `studio/web/` | FastAPI app, background jobs, HTML templates |
| `studio/cli.py` | terminal driver for the same actions |
| `tests/` | workflow and web tests using a fake agent |

## Running it

Requires Python 3.10+ and [Claude Code](https://claude.com/claude-code) installed and logged in.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q

# web app on http://localhost:8000
.venv/bin/uvicorn studio.web.app:create_app --factory --reload
```

| Env var | Default | Purpose |
|---|---|---|
| `STUDIO_DATA` | `./data` | database, checkpoints and media |
| `STUDIO_SECRETS_DIR` | `./secrets` | gitignored OAuth tokens and cookies (`client_secret.json`, `token.json`, `cookies.txt`) |
| `STUDIO_TOOLS_DIR` | `~/coding/try-clipping` | video-making scripts and guides the worker agents use |
| `STUDIO_MAX_WORKERS` | `5` | max concurrent worker agents |
| `STUDIO_MAX_SCOUTS` | `2` | max concurrent scout agents (automated discovery + custom idea explorer) |
