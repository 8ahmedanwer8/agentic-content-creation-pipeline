"""Runs Claude Code agents headlessly.

An agent is one Claude Code session. The first run creates the session; later
runs pass --resume <session_id> so the agent keeps its whole conversation.
Nothing stays running between runs.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

# Tools a worker may use without asking. Anything else is denied automatically
# (--permission-prompts none) and shows up in RunResult.permission_denials.
WORKER_TOOLS = [
    "Read", "Write", "Edit", "Glob", "Grep", "WebSearch", "WebFetch",
    "Bash(python *)", "Bash(python3 *)", "Bash(ffmpeg *)", "Bash(ffprobe *)",
    "Bash(yt-dlp *)", "Bash(ls *)", "Bash(mkdir *)", "Bash(cp *)", "Bash(mv *)",
]

SCOUT_TOOLS = [
    "Read", "Write", "Glob", "Grep", "WebSearch", "WebFetch",
    "Bash(python *)", "Bash(python3 *)", "Bash(ls *)",
]


class AgentError(RuntimeError):
    pass


@dataclass
class RunResult:
    session_id: str
    text: str
    is_error: bool = False
    usage: dict[str, Any] = field(default_factory=dict)
    context_tokens: int = 0
    context_window: int = 0
    cost_usd: float = 0.0
    permission_denials: list[Any] = field(default_factory=list)


class AgentRunner(Protocol):
    def run(self, prompt: str, *, cwd: Path, session_id: str | None = None) -> RunResult: ...


class ClaudeCodeRunner:
    def __init__(self, *, allowed_tools: list[str] = WORKER_TOOLS, add_dirs: list[Path] = (),
                 model: str | None = None, timeout_s: int = 3 * 60 * 60):
        self.allowed_tools = list(allowed_tools)
        self.add_dirs = [str(d) for d in add_dirs]
        self.model = model
        self.timeout_s = timeout_s

    def run(self, prompt: str, *, cwd: Path, session_id: str | None = None) -> RunResult:
        cmd = ["claude", "-p", "--output-format", "json", "--permission-prompts", "none"]
        if session_id:
            cmd += ["--resume", session_id]
        if self.model:
            cmd += ["--model", self.model]
        if self.add_dirs:
            cmd += ["--add-dir", *self.add_dirs]
        cmd += ["--allowedTools", *self.allowed_tools]
        # The prompt goes in on stdin so the variadic flags above can't swallow it.
        cwd.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(cmd, input=prompt, cwd=cwd, capture_output=True, text=True,
                              timeout=self.timeout_s)
        try:
            out = json.loads(proc.stdout)
        except json.JSONDecodeError:
            raise AgentError(f"claude exited {proc.returncode}: {proc.stderr.strip() or proc.stdout[:500]}")
        usage = out.get("usage", {}) or {}
        context_tokens = (
            int(usage.get("input_tokens", 0) or 0)
            + int(usage.get("cache_read_input_tokens", 0) or 0)
            + int(usage.get("cache_creation_input_tokens", 0) or 0)
        )
        model_usage = out.get("modelUsage", {}) or {}
        context_window = next(
            (int(m["contextWindow"]) for m in model_usage.values() if isinstance(m, dict) and m.get("contextWindow")),
            0,
        )
        return RunResult(
            session_id=out["session_id"],
            text=out.get("result", ""),
            is_error=bool(out.get("is_error")),
            usage=usage,
            context_tokens=context_tokens,
            context_window=context_window,
            cost_usd=out.get("total_cost_usd", 0.0),
            permission_denials=out.get("permission_denials", []),
        )
