"""Drive the pipeline from the terminal until the web app exists.

    python -m studio.cli add "Title" --summary "..." --source URL --notes "..."
    python -m studio.cli list [--status new]
    python -m studio.cli execute ID                 # runs the worker until the first review
    python -m studio.cli pending ID
    python -m studio.cli approve ID
    python -m studio.cli feedback ID "text" [--script edited.md]
    python -m studio.cli confirm ID [--at 2026-12-10T17:00:00Z]
"""

from __future__ import annotations

import argparse
import json

from studio import db, repo
from studio.agents import ClaudeCodeRunner
from studio.config import TOOLS_DIR
from studio.pipeline import Pipeline, open_checkpointer


def not_wired_upload(conn, upload_row):
    print(f"[upload] YouTube upload not wired yet; upload {upload_row['id']} left queued.")
    return None


def main() -> None:
    p = argparse.ArgumentParser(prog="studio")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add"); a.add_argument("title"); a.add_argument("--summary", default="")
    a.add_argument("--angle", default=""); a.add_argument("--source", action="append", default=[])
    a.add_argument("--notes", default="")
    l = sub.add_parser("list"); l.add_argument("--status")
    for name in ("execute", "pending", "approve"):
        sub.add_parser(name).add_argument("id", type=int)
    f = sub.add_parser("feedback"); f.add_argument("id", type=int); f.add_argument("text")
    f.add_argument("--script")
    c = sub.add_parser("confirm"); c.add_argument("id", type=int); c.add_argument("--at")
    args = p.parse_args()

    conn = db.connect()
    if args.cmd == "add":
        print(repo.create_idea(conn, title=args.title, summary=args.summary, angle=args.angle,
                               sources=args.source, my_notes=args.notes))
        return
    if args.cmd == "list":
        for i in repo.list_ideas(conn, args.status):
            print(f"{i['id']:>4}  {i['status']:<20} {i['title']}")
        return

    pipe = Pipeline(conn, ClaudeCodeRunner(add_dirs=[TOOLS_DIR]), not_wired_upload, open_checkpointer())
    if args.cmd == "execute":
        result = pipe.execute(args.id)
    elif args.cmd == "pending":
        result = pipe.pending(args.id)
    elif args.cmd == "approve":
        result = pipe.respond(args.id, {"action": "approve"})
    elif args.cmd == "feedback":
        result = pipe.respond(args.id, {"action": "feedback", "feedback": args.text,
                                        "script_path": args.script})
    else:
        result = pipe.respond(args.id, {"publish_at": args.at})
    print(json.dumps(result, indent=2) if result else "nothing pending")


if __name__ == "__main__":
    main()
