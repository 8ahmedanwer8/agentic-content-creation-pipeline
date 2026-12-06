"""Tests for daily discovery and custom idea explorer scout jobs."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from studio import db, discovery, repo
from studio.agents import RunResult
from studio.web.app import create_app
from tests.test_graph import FakeRunner


class FakeScoutRunner:
    def __init__(self, payload: list[dict] | None = None):
        self.calls = []
        self.payload = payload

    def run(self, prompt, *, cwd, session_id=None):
        self.calls.append({"prompt": prompt, "cwd": cwd, "session_id": session_id})
        out_path = Path(next(
            line.split("to: ")[1].strip()
            for line in prompt.splitlines()
            if "Write your" in line and "to: " in line
        ))
        items = self.payload if self.payload is not None else [
            {
                "title": "New Vice City Airport Leak",
                "summary": "Dataminers spotted a new runway layout.",
                "angle": "Compare with GTA Vice City 2002 map.",
                "plan": "Hook with map overlay, 3 quick highlights.",
                "sources": ["https://youtube.com/watch?v=abc"],
            },
            {
                "title": "Hidden Gator Physics Detail",
                "summary": "Trailer 2 frame-by-frame breakdown.",
                "angle": "Why Rockstar spent months on water physics.",
                "plan": "Zoom in on clip, explain tech.",
                "sources": ["https://reddit.com/r/GTA6/123"],
            },
        ]
        out_path.write_text(json.dumps(items))
        return RunResult(session_id=f"scout-{cwd.name}", text="found ideas",
                         context_tokens=20_000, context_window=1_000_000)


def test_daily_discovery_dedups_and_resumes(tmp_path):
    conn = db.connect(tmp_path / "studio.db")
    scout = FakeScoutRunner()

    ids1 = discovery.run_discovery(conn, scout, media_root=tmp_path / "media")
    assert len(ids1) == 2
    ideas = repo.list_ideas(conn)
    assert {i["origin"] for i in ideas} == {"scout"}
    agent = repo.get_active_scout(conn, "daily")
    assert agent["session_id"] == "scout-daily"
    assert agent["status"] == "idle"
    assert agent["context_tokens"] == 20_000

    # Second run resumes the same session and skips duplicate titles.
    ids2 = discovery.run_discovery(conn, scout, media_root=tmp_path / "media")
    assert ids2 == []
    assert scout.calls[1]["session_id"] == "scout-daily"
    assert "New Vice City Airport Leak" in scout.calls[1]["prompt"]


def test_custom_explorer_separate_scout_and_refresh(tmp_path):
    conn = db.connect(tmp_path / "studio.db")
    scout = FakeScoutRunner(payload=[
        {"title": "Leonida Keys Secret Island", "summary": "Fan theory", "sources": ["https://x.com/1"]},
    ])

    ids = discovery.explore_idea(conn, scout, "Check Leonida Keys secret island theory",
                                 media_root=tmp_path / "media")
    assert len(ids) == 1
    idea = repo.get_idea(conn, ids[0])
    assert idea["origin"] == "me" and idea["scout_agent_id"] is not None

    old_scout = repo.get_active_scout(conn, "custom")
    assert old_scout["id"] == idea["scout_agent_id"]
    new_id = repo.refresh_agent(conn, old_scout["id"])
    refreshed = repo.get_active_scout(conn, "custom")
    assert refreshed["id"] == new_id and refreshed["label"] == "custom"


def test_web_discovery_and_explore(tmp_path):
    scout = FakeScoutRunner()
    app = create_app(db_path=tmp_path / "s.db", checkpoint_path=tmp_path / "cp.db",
                     media_root=tmp_path / "media", runner=FakeRunner(), scout_runner=scout)
    client = TestClient(app)

    r = client.post("/discovery/run", follow_redirects=False)
    assert r.status_code == 303
    app.state.scout_jobs.wait_all()

    ideas_html = client.get("/ideas").text
    assert "New Vice City Airport Leak" in ideas_html
    assert "Hidden Gator Physics Detail" in ideas_html

    scout.payload = [{"title": "Custom Map Theory", "summary": "Explored from prompt", "sources": []}]
    r2 = client.post("/discovery/explore", data={"topic": "Explore map theory"}, follow_redirects=False)
    assert r2.status_code == 303
    app.state.scout_jobs.wait_all()

    assert "Custom Map Theory" in client.get("/ideas").text
    agents_html = client.get("/agents").text
    assert "(daily)" in agents_html and "(custom)" in agents_html
