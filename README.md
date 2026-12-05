# shorts-studio

A multi-agent pipeline that turns ideas into published YouTube Shorts, with a human review at every step.

```
idea (new) ─execute─▶ worker makes video draft ⇄ review/feedback ─approve─▶
                      worker makes upload details ⇄ review/feedback ─approve─▶
                      confirm publish time ─▶ upload
```

- **Agents:** Claude Code, run headless (`claude -p`), one resumable session per agent
- **Orchestration:** LangGraph, one graph thread per idea; reviews are `interrupt()`s, state is checkpointed to SQLite
- **Data:** SQLite (`migrations/`), status changes checked by a transition table (`studio/repo.py`)

## Layout

| Path | What |
|---|---|
| `migrations/` | numbered SQL migrations, applied on connect |
| `studio/repo.py` | data access + status transitions |
| `studio/agents.py` | `ClaudeCodeRunner`: runs/resumes Claude Code sessions |
| `studio/graph.py` | the per-idea LangGraph workflow |
| `studio/pipeline.py` | execute / respond / pending: what the API and CLI call |
| `studio/web/` | FastAPI app + plain HTML templates; agent runs happen in background threads |
| `studio/cli.py` | terminal driver |

## Run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q

# web app on http://localhost:8000
.venv/bin/uvicorn studio.web.app:create_app --factory --reload
```

Pressing **Execute** or **Send feedback** starts the agent in the background (max 2 at once);
the idea page refreshes itself until the next draft is ready.

`STUDIO_TOOLS_DIR` points at the folder with the video-making scripts and guides (default `~/coding/try-clipping`).
