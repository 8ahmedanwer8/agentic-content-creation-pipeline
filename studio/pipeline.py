"""Entry points the API/CLI use to drive an idea's graph."""

from __future__ import annotations

import sqlite3
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from studio import repo
from studio.config import CHECKPOINT_DB_PATH
from studio.graph import build_graph, thread_config


def open_checkpointer(path=CHECKPOINT_DB_PATH) -> SqliteSaver:
    path.parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(path, check_same_thread=False))


class Pipeline:
    def __init__(self, conn, runner, upload_fn, checkpointer, **graph_kwargs):
        self.conn = conn
        self.graph = build_graph(conn, runner, upload_fn, checkpointer, **graph_kwargs)

    def execute(self, idea_id: int) -> dict[str, Any] | None:
        """Start work on a 'new' idea. Blocks until the first review point; returns it."""
        idea = repo.get_idea(self.conn, idea_id)
        if idea is None or idea["status"] != "new":
            raise repo.InvalidTransition(f"idea {idea_id} is not new")
        self.graph.invoke({"idea_id": idea_id}, thread_config(idea_id))
        return self.pending(idea_id)

    def respond(self, idea_id: int, decision: dict[str, Any]) -> dict[str, Any] | None:
        """Answer the idea's current review point. Blocks until the next one (or the end)."""
        if self.pending(idea_id) is None:
            raise repo.InvalidTransition(f"idea {idea_id} isn't waiting on a review")
        self.graph.invoke(Command(resume=decision), thread_config(idea_id))
        return self.pending(idea_id)

    def retry(self, idea_id: int) -> dict[str, Any] | None:
        """Re-run the step that failed last time (e.g. the agent errored), from its checkpoint."""
        self.graph.invoke(None, thread_config(idea_id))
        return self.pending(idea_id)

    def pending(self, idea_id: int) -> dict[str, Any] | None:
        """What the idea is waiting on you for, if anything."""
        snapshot = self.graph.get_state(thread_config(idea_id))
        for intr in snapshot.interrupts:
            return intr.value
        return None
