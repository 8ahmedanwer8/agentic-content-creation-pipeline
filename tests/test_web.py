"""Click through the web app with the fake agent: add → execute → review → upload."""

import pytest
from fastapi.testclient import TestClient

from studio import db, repo
from studio.web.app import create_app
from tests.test_graph import FakeRunner


@pytest.fixture
def client(tmp_path):
    uploads = []
    app = create_app(db_path=tmp_path / "s.db", checkpoint_path=tmp_path / "cp.db",
                     media_root=tmp_path / "media", runner=FakeRunner(),
                     upload_fn=lambda conn, row: uploads.append(row) or "yt999")
    c = TestClient(app)
    c.jobs = app.state.jobs
    c.conn = db.connect(tmp_path / "s.db")
    c.uploads = uploads
    return c


def post(client, url, **data):
    r = client.post(url, data=data, follow_redirects=False)
    assert r.status_code == 303, r.text
    client.jobs.wait_all()
    return r


def test_click_through(client):
    post(client, "/ideas", title="Highest point", sources="https://a\nhttps://b")
    idea = repo.list_ideas(client.conn)[0]
    assert idea["sources"] == ["https://a", "https://b"]
    assert "Highest point" in client.get("/ideas").text

    post(client, f"/ideas/{idea['id']}/execute")
    page = client.get(f"/ideas/{idea['id']}").text
    assert "review the video draft" in page

    review = client.get(f"/ideas/{idea['id']}/review").text
    assert "Video draft v1" in review and "script for v1" in review
    assert client.get("/media/idea-1/video/v1/video.mp4").content == b"mp4"

    # Edit the script + feedback -> v2
    post(client, f"/ideas/{idea['id']}/review", action="feedback", feedback="punchier",
         script="script for v1\nnew line [Q: ok?]\n")
    assert "Video draft v2" in client.get(f"/ideas/{idea['id']}/review").text
    v1 = repo.list_drafts(client.conn, "video_drafts", idea["id"])[0]
    assert v1["status"] == "sent_back" and v1["my_script_path"].endswith("my_script.md")

    post(client, f"/ideas/{idea['id']}/review", action="approve")
    assert "Upload draft v1" in client.get(f"/ideas/{idea['id']}/review").text
    post(client, f"/ideas/{idea['id']}/review", action="approve")
    assert "Confirm upload" in client.get(f"/ideas/{idea['id']}/review").text
    post(client, f"/ideas/{idea['id']}/review", action="upload", publish_at="2026-12-10T12:00")

    assert repo.get_idea(client.conn, idea["id"])["status"] == "uploaded"
    assert client.uploads[0]["publish_at"].endswith("Z")
    assert "youtu.be/yt999" in client.get(f"/ideas/{idea['id']}").text
    agents_html = client.get("/agents").text
    assert "Highest point" in agents_html and "50k / 1000k (5%)" in agents_html


def test_guards(client):
    post(client, "/ideas", title="x")
    assert client.post("/ideas/1/review", data={"action": "approve"}).status_code == 409
    assert client.get("/media/../s.db").status_code == 404
    post(client, "/ideas/1/execute")
    assert client.post("/ideas/1/execute").status_code == 409
    # feedback with nothing in it is refused
    assert client.post("/ideas/1/review", data={"action": "feedback", "feedback": " "}).status_code == 400
    post(client, "/ideas/1/pause")
    assert client.post("/ideas/1/review", data={"action": "approve"}).status_code == 409
    post(client, "/ideas/1/resume")
    assert repo.get_idea(client.conn, 1)["status"] == "video_review"


def test_failed_run_shows_error_and_retries(client, monkeypatch):
    post(client, "/ideas", title="x")
    runner = FakeRunner()
    calls = {"n": 0}
    orig = FakeRunner.run

    def flaky(self, prompt, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("claude crashed")
        return orig(self, prompt, **kw)

    monkeypatch.setattr(FakeRunner, "run", flaky)
    post(client, "/ideas/1/execute")
    assert "claude crashed" in client.get("/ideas/1").text
    post(client, "/ideas/1/retry")
    assert "review the video draft" in client.get("/ideas/1").text
