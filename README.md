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
| `studio/cli.py` | terminal driver until the web app exists |

## Run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q

.venv/bin/python -m studio.cli add "My idea" --summary "..." --source https://...
.venv/bin/python -m studio.cli execute 1
```

`STUDIO_TOOLS_DIR` points at the folder with the video-making scripts and guides (default `~/coding/try-clipping`).
