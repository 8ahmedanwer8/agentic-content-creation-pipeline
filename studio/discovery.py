"""Discovery jobs: scout agents that populate the idea queue.

Two scout slots:
  - 'daily': automated discovery over recent GTA 6 content (YouTube + web; X/Reddit plug in here)
  - 'custom': researches a specific topic prompt entered by the owner
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from studio import prompts, repo
from studio.agents import AgentError, AgentRunner
from studio.config import LOCAL_TOOLS_DIR, MEDIA_ROOT


def _run_scout(conn, runner: AgentRunner, *, label: str, origin: str,
               prompt_fn, media_root: Path = MEDIA_ROOT) -> list[int]:
    agent = repo.get_active_scout(conn, label)
    if agent is None:
        agent_id = repo.create_agent(conn, "scout", label=label)
        agent = repo.get_agent(conn, agent_id)
    else:
        agent_id = agent["id"]

    cwd = media_root / "scouts" / label
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = cwd / f"run-{stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)
    output_file = run_dir / "ideas.json"

    existing = repo.list_ideas(conn)
    existing_titles = [i["title"] for i in existing]
    seen = {t.strip().lower() for t in existing_titles}

    prompt = prompt_fn(output_file, existing_titles)
    repo.update_agent(conn, agent_id, status="working")
    try:
        result = runner.run(prompt, cwd=cwd, session_id=agent["session_id"])
    except Exception:
        repo.update_agent(conn, agent_id, status="idle")
        raise

    repo.update_agent(
        conn, agent_id, status="idle", session_id=result.session_id,
        context_tokens=result.context_tokens if result.context_tokens else None,
        context_window=result.context_window if result.context_window else None,
    )
    if result.is_error:
        raise AgentError(f"scout {label} (#{agent_id}) failed: {result.text[:500]}")
    if not output_file.exists():
        raise AgentError(f"scout {label} (#{agent_id}) didn't write {output_file.name}")

    raw = json.loads(output_file.read_text())
    if not isinstance(raw, list):
        raise AgentError(f"scout {label} (#{agent_id}): ideas.json must be a JSON list")

    created_ids: list[int] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or "").strip()
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        sources = item.get("sources") or []
        if isinstance(sources, str):
            sources = [sources]
        idea_id = repo.create_idea(
            conn,
            title=title,
            origin=origin,
            summary=(item.get("summary") or "").strip(),
            angle=(item.get("angle") or "").strip(),
            plan=(item.get("plan") or "").strip(),
            sources=[str(s).strip() for s in sources if str(s).strip()],
            scout_agent_id=agent_id,
        )
        created_ids.append(idea_id)
    return created_ids


def run_discovery(conn, runner: AgentRunner, *, media_root: Path = MEDIA_ROOT,
                  tools_dir: Path = LOCAL_TOOLS_DIR, hours: int = 24) -> list[int]:
    """Run the daily discovery scout and insert non-duplicate ideas into the queue."""
    return _run_scout(
        conn, runner, label="daily", origin="scout", media_root=media_root,
        prompt_fn=lambda out, titles: prompts.daily_discovery(out, titles, tools_dir, hours=hours),
    )


def explore_idea(conn, runner: AgentRunner, topic: str, *, media_root: Path = MEDIA_ROOT,
                 tools_dir: Path = LOCAL_TOOLS_DIR) -> list[int]:
    """Run the custom idea scout on a user-provided topic prompt."""
    topic = topic.strip()
    if not topic:
        raise ValueError("topic is required")
    return _run_scout(
        conn, runner, label="custom", origin="me", media_root=media_root,
        prompt_fn=lambda out, titles: prompts.explore_custom_idea(topic, out, titles, tools_dir),
    )
