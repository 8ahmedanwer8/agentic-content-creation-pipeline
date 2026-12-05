"""Prompts sent to worker agents. Kept short: the playbook files carry the detail."""

from __future__ import annotations

import json
from pathlib import Path

from studio.config import TOOLS_DIR


def _idea_block(idea: dict) -> str:
    return json.dumps({k: idea[k] for k in ("id", "title", "summary", "angle", "plan",
                                            "sources", "my_notes")}, indent=2)


def first_video_draft(idea: dict, folder: Path) -> str:
    return f"""You are the worker agent for this YouTube Shorts idea. You make one video for it,
and you'll get review feedback on each draft until it's approved.

Idea:
{_idea_block(idea)}

Video-making tools and guides live in {TOOLS_DIR}. Start by reading its README.md and the
guides in its docs/ folder that match this kind of Short, and follow them.

Make draft v1 in this folder: {folder}
It must contain:
  - script.md  : the narration/script
  - video.mp4  : the rendered vertical Short
  - notes.md   : short note to the reviewer: your approach, open questions,
                 anything you couldn't do
Finish by replying with a one-paragraph summary."""


def revised_video_draft(version: int, folder: Path, feedback: str, script_diff: str | None) -> str:
    diff = f"\nThe reviewer edited the script themselves. Their changes (unified diff, keep them):\n{script_diff}\n" \
        if script_diff else ""
    return f"""Your last video draft was reviewed and sent back.

Reviewer feedback:
{feedback or '(none: see the script edits)'}
{diff}
Make draft v{version} in this folder: {folder}
Same files as before: script.md, video.mp4, notes.md. In notes.md, say how you handled
each piece of feedback and answer any [Q: ...] questions from the script edits.
Finish by replying with a one-paragraph summary."""


def details_draft(version: int, folder: Path, video_folder: str, feedback: str | None) -> str:
    fb = f"\nReviewer feedback on your previous upload details:\n{feedback}\n" if feedback else ""
    return f"""The video is approved (final files in {video_folder}). Now prepare the upload details.
Follow the thumbnail and upload guides in {TOOLS_DIR}/docs.
{fb}
Make upload-details draft v{version} in this folder: {folder}
It must contain:
  - thumbnail.png  : under 2MB
  - details.json   : {{"title": str, "description": str, "tags": [str], "hashtags": [str]}}
  - notes.md       : your reasoning, open questions
Finish by replying with a one-paragraph summary."""
