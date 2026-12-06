"""Data access for ideas, agents, drafts and uploads.

Every status change goes through a transition table, so an idea can't jump
from 'new' to 'uploaded' because of a bug in the graph or the API.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"

IDEA_TRANSITIONS: dict[str, set[str]] = {
    "new": {"video_in_progress"},
    "video_in_progress": {"video_review"},
    "video_review": {"video_in_progress", "upload_in_progress"},
    "upload_in_progress": {"upload_review"},
    "upload_review": {"upload_in_progress", "video_in_progress", "uploading"},
    "uploading": {"uploaded", "upload_review"},
    "uploaded": set(),
    "rejected": set(),
    "paused": set(),  # leaving 'paused' is only allowed back to paused_from (see resume_idea)
}
# Pause/reject are allowed from any non-final state.
for _state, _targets in IDEA_TRANSITIONS.items():
    if _state not in {"uploaded", "rejected", "paused"}:
        _targets.update({"paused", "rejected"})


class InvalidTransition(ValueError):
    pass


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    for key in ("sources", "tags", "hashtags"):
        if key in out and isinstance(out[key], str):
            out[key] = json.loads(out[key])
    return out


# ---- ideas -------------------------------------------------------------------

def create_idea(conn, *, title: str, origin: str = "me", summary: str = "", angle: str = "",
                plan: str = "", sources: list[str] | None = None, my_notes: str = "",
                scout_agent_id: int | None = None) -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO ideas (title, origin, summary, angle, plan, sources, my_notes, scout_agent_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (title, origin, summary, angle, plan, json.dumps(sources or []), my_notes, scout_agent_id),
        )
    return cur.lastrowid


def get_idea(conn, idea_id: int) -> dict[str, Any] | None:
    return _row(conn.execute("SELECT * FROM ideas WHERE id = ?", (idea_id,)).fetchone())


def list_ideas(conn, status: str | None = None) -> list[dict[str, Any]]:
    if status:
        rows = conn.execute("SELECT * FROM ideas WHERE status = ? ORDER BY id DESC", (status,))
    else:
        rows = conn.execute("SELECT * FROM ideas ORDER BY id DESC")
    return [_row(r) for r in rows]


def update_idea(conn, idea_id: int, **fields: Any) -> None:
    allowed = {"title", "summary", "angle", "plan", "sources", "my_notes", "worker_agent_id"}
    bad = set(fields) - allowed
    if bad:
        raise ValueError(f"cannot update {sorted(bad)} directly")
    if "sources" in fields:
        fields["sources"] = json.dumps(fields["sources"])
    sets = ", ".join(f"{k} = ?" for k in fields)
    with conn:
        conn.execute(f"UPDATE ideas SET {sets}, updated_at = {NOW} WHERE id = ?",
                     (*fields.values(), idea_id))


def set_idea_status(conn, idea_id: int, new: str) -> None:
    idea = get_idea(conn, idea_id)
    if idea is None:
        raise KeyError(idea_id)
    old = idea["status"]
    if old == new:
        return  # idempotent: graph nodes may re-run after a resume
    if new not in IDEA_TRANSITIONS.get(old, set()):
        raise InvalidTransition(f"idea {idea_id}: {old} -> {new} not allowed")
    paused_from = old if new == "paused" else None
    with conn:
        conn.execute(f"UPDATE ideas SET status = ?, paused_from = ?, updated_at = {NOW} WHERE id = ?",
                     (new, paused_from, idea_id))


def resume_idea(conn, idea_id: int) -> str:
    idea = get_idea(conn, idea_id)
    if idea is None or idea["status"] != "paused":
        raise InvalidTransition(f"idea {idea_id} is not paused")
    with conn:
        conn.execute(f"UPDATE ideas SET status = paused_from, paused_from = NULL, updated_at = {NOW}"
                     " WHERE id = ?", (idea_id,))
    return idea["paused_from"]


# ---- agents ------------------------------------------------------------------

def create_agent(conn, role: str, replaces_agent_id: int | None = None, label: str = "") -> int:
    with conn:
        cur = conn.execute("INSERT INTO agents (role, label, replaces_agent_id) VALUES (?, ?, ?)",
                           (role, label, replaces_agent_id))
    return cur.lastrowid


def get_active_scout(conn, label: str) -> dict[str, Any] | None:
    return _row(conn.execute(
        "SELECT * FROM agents WHERE role = 'scout' AND label = ? AND status != 'retired'"
        " ORDER BY id DESC LIMIT 1",
        (label,),
    ).fetchone())


def get_agent(conn, agent_id: int) -> dict[str, Any] | None:
    return _row(conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone())


def list_agents(conn, role: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
    q, args = "SELECT * FROM agents WHERE 1=1", []
    if role:
        q, args = q + " AND role = ?", args + [role]
    if status:
        q, args = q + " AND status = ?", args + [status]
    return [_row(r) for r in conn.execute(q + " ORDER BY id DESC", args)]


def update_agent(conn, agent_id: int, *, status: str | None = None, session_id: str | None = None,
                 context_tokens: int | None = None, context_window: int | None = None) -> None:
    sets, args = [f"last_active_at = {NOW}"], []
    if status:
        sets.append("status = ?"); args.append(status)
    if session_id:
        sets.append("session_id = ?"); args.append(session_id)
    if context_tokens is not None:
        sets.append("context_tokens = ?"); args.append(context_tokens)
    if context_window is not None:
        sets.append("context_window = ?"); args.append(context_window)
    with conn:
        conn.execute(f"UPDATE agents SET {', '.join(sets)} WHERE id = ?", (*args, agent_id))


def refresh_agent(conn, agent_id: int) -> int:
    """Retire an agent and create its replacement. Ideas pointing at it move to the new one."""
    old = get_agent(conn, agent_id)
    if old is None:
        raise KeyError(agent_id)
    new_id = create_agent(conn, old["role"], replaces_agent_id=agent_id, label=old.get("label", ""))
    with conn:
        conn.execute("UPDATE agents SET status = 'retired' WHERE id = ?", (agent_id,))
        conn.execute(f"UPDATE ideas SET worker_agent_id = ?, updated_at = {NOW} WHERE worker_agent_id = ?",
                     (new_id, agent_id))
    return new_id


# ---- drafts ------------------------------------------------------------------

def _next_version(conn, table: str, idea_id: int) -> int:
    row = conn.execute(f"SELECT COALESCE(MAX(version), 0) FROM {table} WHERE idea_id = ?",
                       (idea_id,)).fetchone()
    return row[0] + 1


def next_video_version(conn, idea_id: int) -> int:
    return _next_version(conn, "video_drafts", idea_id)


def next_upload_version(conn, idea_id: int) -> int:
    return _next_version(conn, "upload_drafts", idea_id)


def add_video_draft(conn, *, idea_id: int, version: int, folder: str, script_path: str,
                    video_path: str, agent_notes: str = "") -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO video_drafts (idea_id, version, folder, script_path, video_path, agent_notes)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (idea_id, version, folder, script_path, video_path, agent_notes),
        )
    return cur.lastrowid


def add_upload_draft(conn, *, idea_id: int, video_draft_id: int, version: int, folder: str,
                     thumbnail_path: str, title: str, description: str = "",
                     tags: list[str] | None = None, hashtags: list[str] | None = None,
                     agent_notes: str = "") -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO upload_drafts (idea_id, video_draft_id, version, folder, thumbnail_path,"
            " title, description, tags, hashtags, agent_notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (idea_id, video_draft_id, version, folder, thumbnail_path, title, description,
             json.dumps(tags or []), json.dumps(hashtags or []), agent_notes),
        )
    return cur.lastrowid


def get_draft(conn, table: str, draft_id: int) -> dict[str, Any] | None:
    assert table in {"video_drafts", "upload_drafts"}
    return _row(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (draft_id,)).fetchone())


def list_drafts(conn, table: str, idea_id: int) -> list[dict[str, Any]]:
    assert table in {"video_drafts", "upload_drafts"}
    rows = conn.execute(f"SELECT * FROM {table} WHERE idea_id = ? ORDER BY version", (idea_id,))
    return [_row(r) for r in rows]


def review_draft(conn, table: str, draft_id: int, *, status: str, feedback: str = "",
                 my_script_path: str | None = None) -> None:
    assert table in {"video_drafts", "upload_drafts"}
    assert status in {"sent_back", "approved"}
    sets, args = ["status = ?", "my_feedback = ?"], [status, feedback]
    if table == "video_drafts" and my_script_path:
        sets.append("my_script_path = ?"); args.append(my_script_path)
    with conn:
        conn.execute(f"UPDATE {table} SET {', '.join(sets)}, updated_at = {NOW} WHERE id = ?",
                     (*args, draft_id))


# ---- uploads -----------------------------------------------------------------

def add_upload(conn, *, idea_id: int, video_draft_id: int, upload_draft_id: int,
               publish_at: str | None) -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO uploads (idea_id, video_draft_id, upload_draft_id, publish_at)"
            " VALUES (?, ?, ?, ?)",
            (idea_id, video_draft_id, upload_draft_id, publish_at),
        )
    return cur.lastrowid


def get_upload_for_idea(conn, idea_id: int) -> dict[str, Any] | None:
    return _row(conn.execute("SELECT * FROM uploads WHERE idea_id = ? ORDER BY id DESC LIMIT 1",
                             (idea_id,)).fetchone())


def set_upload_status(conn, upload_id: int, status: str, youtube_video_id: str | None = None) -> None:
    with conn:
        conn.execute(f"UPDATE uploads SET status = ?, youtube_video_id = COALESCE(?, youtube_video_id),"
                     f" updated_at = {NOW} WHERE id = ?", (status, youtube_video_id, upload_id))
