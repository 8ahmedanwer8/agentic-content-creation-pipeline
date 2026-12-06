"""The web app: plain server-rendered HTML pages over the pipeline.

Run:  .venv/bin/uvicorn studio.web.app:create_app --factory --reload
Pages refresh themselves every few seconds while an agent is working.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from studio import config, db, discovery, repo
from studio.agents import SCOUT_TOOLS, ClaudeCodeRunner
from studio.pipeline import Pipeline, open_checkpointer
from studio.web.jobs import Busy, Jobs

TEMPLATES = Jinja2Templates(directory=Path(__file__).parent / "templates")
logging.basicConfig(level=logging.INFO)


def not_wired_upload(conn, upload_row):
    logging.getLogger("studio").info("YouTube upload not wired yet; upload %s left queued", upload_row["id"])
    return None


def create_app(*, db_path=None, checkpoint_path=None, media_root=None, runner=None,
               scout_runner=None, upload_fn=None, max_workers: int | None = None,
               max_scouts: int | None = None) -> FastAPI:
    db_path = db_path or config.DB_PATH
    media_root = Path(media_root or config.MEDIA_ROOT)
    runner = runner or ClaudeCodeRunner(add_dirs=[config.TOOLS_DIR])
    scout_runner = scout_runner or ClaudeCodeRunner(allowed_tools=SCOUT_TOOLS, add_dirs=[config.LOCAL_TOOLS_DIR])
    upload_fn = upload_fn or not_wired_upload
    saver = open_checkpointer(Path(checkpoint_path or config.CHECKPOINT_DB_PATH))
    jobs = Jobs(max_workers=max_workers if max_workers is not None else config.MAX_WORKERS)
    scout_jobs = Jobs(max_workers=max_scouts if max_scouts is not None else config.MAX_SCOUTS)

    app = FastAPI(title="Content pipeline")
    app.state.jobs = jobs
    app.state.scout_jobs = scout_jobs

    def get_conn():
        conn = db.connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    def pipeline(conn) -> Pipeline:
        return Pipeline(conn, runner, upload_fn, saver, media_root=media_root)

    def run_in_background(idea_id: int, action) -> None:
        """Run action(pipeline) in a worker thread with its own DB connection."""
        def job():
            conn = db.connect(db_path)
            try:
                action(pipeline(conn))
            finally:
                conn.close()
        try:
            jobs.submit(idea_id, job)
        except Busy:
            raise HTTPException(409, "An agent is already working on this idea")

    def run_scout_in_background(slot: str, action) -> None:
        def job():
            conn = db.connect(db_path)
            try:
                action(conn)
            finally:
                conn.close()
        try:
            scout_jobs.submit(slot, job)
        except Busy:
            raise HTTPException(409, f"The {slot} scout is already running")

    def media_url(path: str | None) -> str | None:
        if not path:
            return None
        return "/media/" + str(Path(path).resolve().relative_to(media_root.resolve()))

    def render(request: Request, name: str, **ctx):
        return TEMPLATES.TemplateResponse(request, name, {"media_url": media_url, **ctx})

    def back(idea_id: int) -> RedirectResponse:
        return RedirectResponse(f"/ideas/{idea_id}", status_code=303)

    def require_idea(conn, idea_id: int) -> dict:
        idea = repo.get_idea(conn, idea_id)
        if idea is None:
            raise HTTPException(404, "No such idea")
        return idea

    # ---- ideas ---------------------------------------------------------------

    @app.get("/")
    def home():
        return RedirectResponse("/ideas", status_code=303)

    @app.get("/ideas", response_class=HTMLResponse)
    def ideas_page(request: Request, status: str | None = None, conn=Depends(get_conn)):
        ideas = repo.list_ideas(conn, status or None)
        return render(request, "ideas.html", ideas=ideas, status=status or "",
                      statuses=list(repo.IDEA_TRANSITIONS),
                      running={i["id"] for i in ideas if jobs.is_running(i["id"])},
                      daily_running=scout_jobs.is_running("daily"),
                      custom_running=scout_jobs.is_running("custom"),
                      daily_error=scout_jobs.error("daily"),
                      custom_error=scout_jobs.error("custom"))

    @app.post("/discovery/run")
    def trigger_discovery(hours: int = Form(24)):
        run_scout_in_background("daily", lambda conn: discovery.run_discovery(
            conn, scout_runner, media_root=media_root, hours=hours))
        return RedirectResponse("/ideas", status_code=303)

    @app.post("/discovery/explore")
    def trigger_explore(topic: str = Form(...)):
        topic = topic.strip()
        if not topic:
            raise HTTPException(400, "Enter a topic to explore")
        run_scout_in_background("custom", lambda conn: discovery.explore_idea(
            conn, scout_runner, topic, media_root=media_root))
        return RedirectResponse("/ideas", status_code=303)

    @app.post("/ideas")
    def create_idea(title: str = Form(...), summary: str = Form(""), angle: str = Form(""),
                    sources: str = Form(""), my_notes: str = Form(""), conn=Depends(get_conn)):
        idea_id = repo.create_idea(conn, title=title.strip(), summary=summary, angle=angle,
                                   sources=[s.strip() for s in sources.splitlines() if s.strip()],
                                   my_notes=my_notes)
        return back(idea_id)

    @app.get("/ideas/{idea_id}", response_class=HTMLResponse)
    def idea_page(request: Request, idea_id: int, conn=Depends(get_conn)):
        idea = require_idea(conn, idea_id)
        working = jobs.is_running(idea_id)
        return render(request, "idea.html", idea=idea, working=working,
                      error=jobs.error(idea_id),
                      pending=None if working else pipeline(conn).pending(idea_id),
                      video_drafts=repo.list_drafts(conn, "video_drafts", idea_id),
                      upload_drafts=repo.list_drafts(conn, "upload_drafts", idea_id),
                      upload=repo.get_upload_for_idea(conn, idea_id),
                      agent=repo.get_agent(conn, idea["worker_agent_id"]) if idea["worker_agent_id"] else None)

    @app.post("/ideas/{idea_id}/notes")
    def save_notes(idea_id: int, my_notes: str = Form(""), conn=Depends(get_conn)):
        require_idea(conn, idea_id)
        repo.update_idea(conn, idea_id, my_notes=my_notes)
        return back(idea_id)

    @app.post("/ideas/{idea_id}/execute")
    def execute(idea_id: int, conn=Depends(get_conn)):
        if require_idea(conn, idea_id)["status"] != "new":
            raise HTTPException(409, "Only new ideas can be executed")
        run_in_background(idea_id, lambda p: p.execute(idea_id))
        return back(idea_id)

    @app.post("/ideas/{idea_id}/retry")
    def retry(idea_id: int, conn=Depends(get_conn)):
        require_idea(conn, idea_id)
        run_in_background(idea_id, lambda p: p.retry(idea_id))
        return back(idea_id)

    @app.post("/ideas/{idea_id}/pause")
    def pause(idea_id: int, conn=Depends(get_conn)):
        return change_status(idea_id, "pause", conn)

    @app.post("/ideas/{idea_id}/resume")
    def resume(idea_id: int, conn=Depends(get_conn)):
        return change_status(idea_id, "resume", conn)

    @app.post("/ideas/{idea_id}/reject")
    def reject(idea_id: int, conn=Depends(get_conn)):
        return change_status(idea_id, "reject", conn)

    def change_status(idea_id: int, action: str, conn):
        require_idea(conn, idea_id)
        if jobs.is_running(idea_id):
            raise HTTPException(409, "Wait for the agent to finish first")
        try:
            if action == "resume":
                repo.resume_idea(conn, idea_id)
            else:
                repo.set_idea_status(conn, idea_id, "paused" if action == "pause" else "rejected")
        except repo.InvalidTransition as e:
            raise HTTPException(409, str(e))
        return back(idea_id)

    # ---- reviews -------------------------------------------------------------

    @app.get("/ideas/{idea_id}/review", response_class=HTMLResponse)
    def review_page(request: Request, idea_id: int, conn=Depends(get_conn)):
        idea = require_idea(conn, idea_id)
        pending = None if jobs.is_running(idea_id) else pipeline(conn).pending(idea_id)
        if pending is None or idea["status"] == "paused":
            return back(idea_id)
        if pending["type"] == "video_review":
            draft = repo.get_draft(conn, "video_drafts", pending["draft_id"])
            return render(request, "review_video.html", idea=idea, draft=draft,
                          script=Path(draft["script_path"]).read_text())
        if pending["type"] == "upload_review":
            draft = repo.get_draft(conn, "upload_drafts", pending["draft_id"])
            return render(request, "review_upload.html", idea=idea, draft=draft)
        video = repo.get_draft(conn, "video_drafts", pending["video_draft_id"])
        upload_draft = repo.get_draft(conn, "upload_drafts", pending["upload_draft_id"])
        return render(request, "confirm_upload.html", idea=idea, video=video, upload_draft=upload_draft)

    @app.post("/ideas/{idea_id}/review")
    def submit_review(idea_id: int, action: str = Form(...), feedback: str = Form(""),
                      script: str | None = Form(None), publish_at: str = Form(""),
                      conn=Depends(get_conn)):
        idea = require_idea(conn, idea_id)
        pending = None if jobs.is_running(idea_id) else pipeline(conn).pending(idea_id)
        if pending is None or idea["status"] == "paused":
            raise HTTPException(409, "This idea isn't waiting on a review")

        if action == "upload":
            decision = {"publish_at": _to_utc_iso(publish_at)}
        elif action == "approve":
            decision = {"action": "approve"}
        elif action == "feedback":
            decision = {"action": "feedback", "feedback": feedback.strip()}
            if pending["type"] == "video_review" and script is not None:
                draft = repo.get_draft(conn, "video_drafts", pending["draft_id"])
                edited = script.replace("\r\n", "\n")
                if edited.strip() != Path(draft["script_path"]).read_text().strip():
                    path = Path(draft["folder"]) / "my_script.md"
                    path.write_text(edited)
                    decision["script_path"] = str(path)
            if not decision["feedback"] and "script_path" not in decision:
                raise HTTPException(400, "Write some feedback or edit the script first")
        else:
            raise HTTPException(400, "Unknown action")
        run_in_background(idea_id, lambda p: p.respond(idea_id, decision))
        return back(idea_id)

    # ---- agents --------------------------------------------------------------

    @app.get("/agents", response_class=HTMLResponse)
    def agents_page(request: Request, conn=Depends(get_conn)):
        by_agent = {i["worker_agent_id"]: i for i in repo.list_ideas(conn) if i["worker_agent_id"]}
        return render(request, "agents.html", agents=repo.list_agents(conn), by_agent=by_agent)

    @app.post("/agents/{agent_id}/refresh")
    def refresh_agent(agent_id: int, conn=Depends(get_conn)):
        agent = repo.get_agent(conn, agent_id)
        if agent is None:
            raise HTTPException(404)
        if agent["status"] == "working":
            raise HTTPException(409, "Agent is working; refresh it when it's done")
        repo.refresh_agent(conn, agent_id)
        return RedirectResponse("/agents", status_code=303)

    # ---- media ---------------------------------------------------------------

    @app.get("/media/{path:path}")
    def media(path: str):
        full = (media_root / path).resolve()
        if not full.is_relative_to(media_root.resolve()) or not full.is_file():
            raise HTTPException(404)
        return FileResponse(full)

    return app


def _to_utc_iso(local_value: str) -> str | None:
    """'2026-12-10T12:00' from a datetime-local input (server's local time) -> UTC ISO, or None."""
    if not local_value:
        return None
    local = datetime.fromisoformat(local_value).astimezone()
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
