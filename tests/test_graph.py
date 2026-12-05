"""End-to-end test of the idea graph with a fake agent in place of Claude Code."""

import json
import sqlite3
from pathlib import Path

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from studio import db, repo
from studio.agents import RunResult
from studio.pipeline import Pipeline


class FakeRunner:
    """Pretends to be the worker: writes the files each prompt asks for."""

    def __init__(self):
        self.calls = []

    def run(self, prompt, *, cwd, session_id=None):
        self.calls.append({"prompt": prompt, "session_id": session_id})
        folder = Path(next(line.split("folder: ")[1] for line in prompt.splitlines() if "folder: " in line))
        if "upload draft" in prompt:
            (folder / "thumbnail.png").write_bytes(b"png")
            (folder / "upload.json").write_text(json.dumps(
                {"title": "Title", "description": "Desc", "tags": ["gta6"], "hashtags": ["#gta6"]}))
        else:
            (folder / "script.md").write_text(f"script for {folder.name}\nline two\n")
            (folder / "video.mp4").write_bytes(b"mp4")
        (folder / "notes.md").write_text(f"notes for {folder.name}")
        return RunResult(session_id="sess-1", text="done", context_tokens=50_000, context_window=1_000_000)


@pytest.fixture
def setup(tmp_path):
    conn = db.connect(tmp_path / "studio.db")
    saver = SqliteSaver(sqlite3.connect(tmp_path / "cp.db", check_same_thread=False))
    runner = FakeRunner()
    uploads = []

    def fake_upload(conn, upload_row):
        uploads.append(upload_row)
        return "yt123"

    pipe = Pipeline(conn, runner, fake_upload, saver, media_root=tmp_path / "media")
    return conn, pipe, runner, uploads, tmp_path


def test_full_flow(setup):
    conn, pipe, runner, uploads, tmp = setup
    idea_id = repo.create_idea(conn, title="Highest point in Leonida", sources=["https://x"])

    pending = pipe.execute(idea_id)
    assert pending["type"] == "video_review"
    assert repo.get_idea(conn, idea_id)["status"] == "video_review"
    agent = repo.get_agent(conn, repo.get_idea(conn, idea_id)["worker_agent_id"])
    assert agent["status"] == "waiting_on_you" and agent["session_id"] == "sess-1"
    assert agent["context_tokens"] == 50_000 and agent["context_window"] == 1_000_000

    # Send v1 back with a script edit; v2 should get the diff and resume the same session.
    v1 = repo.get_draft(conn, "video_drafts", pending["draft_id"])
    edited = tmp / "edited.md"
    edited.write_text("script for v1\nbetter line two [Q: is this true?]\n")
    pending = pipe.respond(idea_id, {"action": "feedback", "feedback": "faster hook",
                                     "script_path": str(edited)})
    assert pending["type"] == "video_review"
    assert repo.get_draft(conn, "video_drafts", v1["id"])["status"] == "sent_back"
    assert runner.calls[1]["session_id"] == "sess-1"
    assert "faster hook" in runner.calls[1]["prompt"]
    assert "+better line two" in runner.calls[1]["prompt"]
    v2 = repo.get_draft(conn, "video_drafts", pending["draft_id"])
    assert v2["version"] == 2 and v2["agent_notes"] == "notes for v2"

    pending = pipe.respond(idea_id, {"action": "approve"})
    assert pending["type"] == "upload_review"
    pending = pipe.respond(idea_id, {"action": "feedback", "feedback": "shorter title"})
    assert pending["type"] == "upload_review"
    u2 = repo.get_draft(conn, "upload_drafts", pending["draft_id"])
    assert u2["version"] == 2 and u2["video_draft_id"] == v2["id"] and u2["tags"] == ["gta6"]

    pending = pipe.respond(idea_id, {"action": "approve"})
    assert pending["type"] == "confirm_upload"
    assert pipe.respond(idea_id, {"publish_at": "2026-12-10T17:00:00Z"}) is None

    assert repo.get_idea(conn, idea_id)["status"] == "uploaded"
    up = repo.get_upload_for_idea(conn, idea_id)
    assert up["status"] == "scheduled" and up["youtube_video_id"] == "yt123"
    assert up["video_draft_id"] == v2["id"] and up["upload_draft_id"] == u2["id"]
    assert len(uploads) == 1


def test_survives_restart(setup):
    """A new Pipeline on the same checkpoint DB picks up where the old one paused."""
    conn, pipe, runner, uploads, tmp = setup
    idea_id = repo.create_idea(conn, title="Idea")
    pipe.execute(idea_id)

    saver2 = SqliteSaver(sqlite3.connect(tmp / "cp.db", check_same_thread=False))
    pipe2 = Pipeline(conn, runner, lambda c, u: None, saver2, media_root=tmp / "media")
    assert pipe2.pending(idea_id)["type"] == "video_review"
    assert pipe2.respond(idea_id, {"action": "approve"})["type"] == "upload_review"


def test_invalid_transitions(setup):
    conn, pipe, *_ = setup
    idea_id = repo.create_idea(conn, title="Idea")
    with pytest.raises(repo.InvalidTransition):
        repo.set_idea_status(conn, idea_id, "uploaded")
    with pytest.raises(repo.InvalidTransition):
        pipe.respond(idea_id, {"action": "approve"})  # nothing pending yet

    repo.set_idea_status(conn, idea_id, "paused")
    assert repo.resume_idea(conn, idea_id) == "new"


def test_refresh_agent_moves_idea(setup):
    conn, pipe, *_ = setup
    idea_id = repo.create_idea(conn, title="Idea")
    pipe.execute(idea_id)
    old = repo.get_idea(conn, idea_id)["worker_agent_id"]
    new = repo.refresh_agent(conn, old)
    assert repo.get_agent(conn, old)["status"] == "retired"
    assert repo.get_agent(conn, new)["replaces_agent_id"] == old
    assert repo.get_idea(conn, idea_id)["worker_agent_id"] == new
