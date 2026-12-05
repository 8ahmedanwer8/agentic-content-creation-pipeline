"""The per-idea workflow, as a LangGraph graph.

    make_video_draft -> video_review --feedback--> make_video_draft
                                     --approve---> make_upload_draft -> upload_review
    upload_review --feedback--> make_upload_draft
                  --approve---> confirm_upload -> upload -> END

Review steps call interrupt(): the graph pauses (state saved in the SQLite
checkpointer) until the web app resumes it with the user's decision. Each idea
is its own thread, id "idea-<id>", so it survives restarts.

Note: on resume, a node with an interrupt re-runs from the top, so everything
before interrupt() in those nodes must be safe to repeat.
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Callable, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from studio import prompts, repo
from studio.agents import AgentError, AgentRunner
from studio.config import MEDIA_ROOT

# upload_fn(conn, upload_row) -> youtube_video_id or None (None = left queued)
UploadFn = Callable[..., "str | None"]


class IdeaState(TypedDict, total=False):
    idea_id: int
    video_draft_id: int
    upload_draft_id: int
    feedback: str | None
    script_diff: str | None
    last_action: Literal["approve", "feedback"]
    publish_at: str | None
    upload_id: int


def thread_config(idea_id: int) -> dict:
    return {"configurable": {"thread_id": f"idea-{idea_id}"}}


def _script_diff(original: str, edited: str | None) -> str | None:
    if not edited or not Path(edited).exists():
        return None
    a = Path(original).read_text().splitlines(keepends=True)
    b = Path(edited).read_text().splitlines(keepends=True)
    diff = "".join(difflib.unified_diff(a, b, "agent_script.md", "reviewer_script.md"))
    return diff or None


def _read(path: Path, default: str = "") -> str:
    return path.read_text() if path.exists() else default


def build_graph(conn, runner: AgentRunner, upload_fn: UploadFn, checkpointer, media_root: Path = MEDIA_ROOT):

    def run_worker(idea: dict, prompt: str) -> str:
        """Run the idea's worker agent (creating it on first use). Returns the agent's reply."""
        agent_id = idea["worker_agent_id"]
        if agent_id is None:
            agent_id = repo.create_agent(conn, "worker")
            repo.update_idea(conn, idea["id"], worker_agent_id=agent_id)
        agent = repo.get_agent(conn, agent_id)
        repo.update_agent(conn, agent_id, status="working")
        try:
            result = runner.run(prompt, cwd=media_root / f"idea-{idea['id']}",
                                session_id=agent["session_id"])
        except Exception:
            repo.update_agent(conn, agent_id, status="idle")
            raise
        repo.update_agent(
            conn, agent_id, status="waiting_on_you", session_id=result.session_id,
            context_tokens=result.context_tokens if result.context_tokens else None,
            context_window=result.context_window if result.context_window else None,
        )
        if result.is_error:
            raise AgentError(f"agent {agent_id} run failed: {result.text[:500]}")
        return result.text

    def make_video_draft(state: IdeaState) -> IdeaState:
        idea_id = state["idea_id"]
        repo.set_idea_status(conn, idea_id, "video_in_progress")
        idea = repo.get_idea(conn, idea_id)
        version = repo.next_video_version(conn, idea_id)
        folder = media_root / f"idea-{idea_id}" / "video" / f"v{version}"
        folder.mkdir(parents=True, exist_ok=True)
        if version == 1:
            prompt = prompts.first_video_draft(idea, folder)
        else:
            prompt = prompts.revised_video_draft(version, folder, state.get("feedback") or "",
                                                 state.get("script_diff"))
        reply = run_worker(idea, prompt)

        script, video = folder / "script.md", folder / "video.mp4"
        missing = [p.name for p in (script, video) if not p.exists()]
        if missing:
            raise AgentError(f"idea {idea_id} v{version}: agent didn't produce {missing}")
        draft_id = repo.add_video_draft(conn, idea_id=idea_id, version=version, folder=str(folder),
                                        script_path=str(script), video_path=str(video),
                                        agent_notes=_read(folder / "notes.md", reply))
        repo.set_idea_status(conn, idea_id, "video_review")
        return {"video_draft_id": draft_id, "feedback": None, "script_diff": None}

    def video_review(state: IdeaState) -> IdeaState:
        draft_id = state["video_draft_id"]
        decision = interrupt({"type": "video_review", "idea_id": state["idea_id"], "draft_id": draft_id})
        if decision["action"] == "approve":
            repo.review_draft(conn, "video_drafts", draft_id, status="approved")
            return {"last_action": "approve"}
        draft = repo.get_draft(conn, "video_drafts", draft_id)
        edited = decision.get("script_path")
        repo.review_draft(conn, "video_drafts", draft_id, status="sent_back",
                          feedback=decision.get("feedback", ""), my_script_path=edited)
        return {"last_action": "feedback", "feedback": decision.get("feedback", ""),
                "script_diff": _script_diff(draft["script_path"], edited)}

    def make_upload_draft(state: IdeaState) -> IdeaState:
        idea_id = state["idea_id"]
        repo.set_idea_status(conn, idea_id, "upload_in_progress")
        idea = repo.get_idea(conn, idea_id)
        video = repo.get_draft(conn, "video_drafts", state["video_draft_id"])
        version = repo.next_upload_version(conn, idea_id)
        folder = media_root / f"idea-{idea_id}" / "upload" / f"v{version}"
        folder.mkdir(parents=True, exist_ok=True)
        reply = run_worker(idea, prompts.upload_draft(version, folder, video["folder"],
                                                      state.get("feedback")))

        thumb, meta_file = folder / "thumbnail.png", folder / "upload.json"
        missing = [p.name for p in (thumb, meta_file) if not p.exists()]
        if missing:
            raise AgentError(f"idea {idea_id} upload draft v{version}: agent didn't produce {missing}")
        meta = json.loads(meta_file.read_text())
        draft_id = repo.add_upload_draft(
            conn, idea_id=idea_id, video_draft_id=video["id"], version=version, folder=str(folder),
            thumbnail_path=str(thumb), title=meta["title"],
            description=meta.get("description", ""), tags=meta.get("tags", []),
            hashtags=meta.get("hashtags", []), agent_notes=_read(folder / "notes.md", reply))
        repo.set_idea_status(conn, idea_id, "upload_review")
        return {"upload_draft_id": draft_id, "feedback": None}

    def upload_review(state: IdeaState) -> IdeaState:
        draft_id = state["upload_draft_id"]
        decision = interrupt({"type": "upload_review", "idea_id": state["idea_id"], "draft_id": draft_id})
        if decision["action"] == "approve":
            repo.review_draft(conn, "upload_drafts", draft_id, status="approved")
            return {"last_action": "approve"}
        repo.review_draft(conn, "upload_drafts", draft_id, status="sent_back",
                          feedback=decision.get("feedback", ""))
        return {"last_action": "feedback", "feedback": decision.get("feedback", "")}

    def confirm_upload(state: IdeaState) -> IdeaState:
        decision = interrupt({"type": "confirm_upload", "idea_id": state["idea_id"],
                              "video_draft_id": state["video_draft_id"],
                              "upload_draft_id": state["upload_draft_id"]})
        return {"publish_at": decision.get("publish_at")}

    def upload(state: IdeaState) -> IdeaState:
        idea_id = state["idea_id"]
        repo.set_idea_status(conn, idea_id, "uploading")
        existing = repo.get_upload_for_idea(conn, idea_id)
        upload_id = existing["id"] if existing else repo.add_upload(
            conn, idea_id=idea_id, video_draft_id=state["video_draft_id"],
            upload_draft_id=state["upload_draft_id"], publish_at=state.get("publish_at"))
        video_id = upload_fn(conn, repo.get_upload_for_idea(conn, idea_id))
        if video_id:
            status = "scheduled" if state.get("publish_at") else "live"
            repo.set_upload_status(conn, upload_id, status, youtube_video_id=video_id)
            repo.set_idea_status(conn, idea_id, "uploaded")
        return {"upload_id": upload_id}

    def after_review(next_on_approve: str, next_on_feedback: str):
        return lambda state: next_on_approve if state["last_action"] == "approve" else next_on_feedback

    g = StateGraph(IdeaState)
    g.add_node("make_video_draft", make_video_draft)
    g.add_node("video_review", video_review)
    g.add_node("make_upload_draft", make_upload_draft)
    g.add_node("upload_review", upload_review)
    g.add_node("confirm_upload", confirm_upload)
    g.add_node("upload", upload)

    g.add_edge(START, "make_video_draft")
    g.add_edge("make_video_draft", "video_review")
    g.add_conditional_edges("video_review", after_review("make_upload_draft", "make_video_draft"),
                            ["make_upload_draft", "make_video_draft"])
    g.add_edge("make_upload_draft", "upload_review")
    g.add_conditional_edges("upload_review", after_review("confirm_upload", "make_upload_draft"),
                            ["confirm_upload", "make_upload_draft"])
    g.add_edge("confirm_upload", "upload")
    g.add_edge("upload", END)
    return g.compile(checkpointer=checkpointer)
