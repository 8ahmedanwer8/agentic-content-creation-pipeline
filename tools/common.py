"""Shared paths, CSV storage and yt-dlp settings used by every job."""
import csv
import html
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("STUDIO_DATA", ROOT / "data")) / "discovery"
VIDEOS_CSV = DATA / "videos.csv"
TRANSCRIPTS = DATA / "transcripts"
MEDIA = DATA / "media"
TMP = DATA / "tmp"
DETAILS = DATA / "details"     # <id>.json: description, tags (kept out of the CSV)
COMMENTS = DATA / "comments"   # <id>.json: top comments

# One short line per video. Long text lives in details/ and transcripts/.
FIELDS = [
    "video_id", "published_at", "is_short", "live_status", "was_live", "duration_s",
    "views", "likes", "comments", "title", "channel_title", "url",
    "caption_status", "caption_source", "comments_status", "download_status",
    "language",              # uploader-declared (often wrong)
    "spoken_lang",           # detected from YouTube speech recognition
    "width", "height", "channel_id",
    "search_terms",          # every term that found this video, "|"-separated
    "discovered_at", "first_seen_run",
    "has_manual_captions",   # from the API: True only for uploader-provided captions
    "caption_checked_at", "transcript_path", "caption_error", "media_path",
]
# caption_status: pending | ok | none | non_english | failed     caption_source: manual | auto | whisper
# comments_status: (blank) | ok | disabled | failed

RUNS_CSV = DATA / "runs.csv"                     # one row per job run
RUN_FIELDS = ["run_id", "job", "started_at", "finished_at", "params",
              "window_start", "window_end", "results", "new", "quota_used", "notes"]
STATS_CSV = DATA / "stats_history.csv"           # append-only snapshots of changing stats
STATS_FIELDS = ["video_id", "fetched_at", "run_id", "views", "likes", "comments", "title"]


def utcnow():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _append_csv(path, fields, rows):
    DATA.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerows(rows)


class Run:
    """Records one job run in runs.csv. Use: run = Run("captions", vars(args)); ...; run.finish()."""

    def __init__(self, job, params):
        self.started = utcnow()
        self.id = f"{job}-{self.started:%Y%m%dT%H%M%SZ}"
        self.row = dict.fromkeys(RUN_FIELDS, "")
        self.row.update(run_id=self.id, job=job, started_at=self.started.isoformat(),
                        params=json.dumps(params, ensure_ascii=False))

    def finish(self, **fields):
        self.row.update({k: (json.dumps(v) if isinstance(v, (dict, list)) else v)
                         for k, v in fields.items()})
        self.row["finished_at"] = utcnow().isoformat()
        _append_csv(RUNS_CSV, RUN_FIELDS, [self.row])


def append_stats(rows):
    _append_csv(STATS_CSV, STATS_FIELDS, rows)


def clean(text):
    """Keep CSV cells on one line."""
    return " ".join(str(text).split())


def load_env():
    """Tiny .env loader so we don't need python-dotenv."""
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def read_rows():
    if not VIDEOS_CSV.exists():
        return []
    with VIDEOS_CSV.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:  # migrate old single-term column
        if not r.get("search_terms") and r.get("search_term"):
            r["search_terms"] = r["search_term"]
    return [{k: r.get(k) or "" for k in FIELDS} for r in rows]


def write_rows(rows):
    """Write atomically (temp file + rename) so a crash never corrupts the CSV.

    Videos another job added to the file since we read it are kept (merged in), so two jobs
    running at once can't drop each other's new rows. For a video both jobs hold, ours wins.
    """
    DATA.mkdir(parents=True, exist_ok=True)
    ours = {r["video_id"] for r in rows}
    rows.extend(r for r in read_rows() if r["video_id"] not in ours)
    rows.sort(key=lambda r: r["published_at"], reverse=True)  # newest first
    tmp = VIDEOS_CSV.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(VIDEOS_CSV)


def has_cookies():
    load_env()
    return bool(os.environ.get("YTDLP_COOKIES_FILE") or os.environ.get("YTDLP_COOKIES_BROWSER"))


def ytdlp_base_opts(use_cookies=True):
    """Options that make yt-dlp more resilient to YouTube's bot checks."""
    load_env()
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 5,
        "extractor_retries": 3,
        "sleep_interval_requests": 1,
    }
    if use_cookies:
        browser = os.environ.get("YTDLP_COOKIES_BROWSER")  # e.g. firefox, chrome
        if browser:
            opts["cookiesfrombrowser"] = (browser,)
        cookie_file = os.environ.get("YTDLP_COOKIES_FILE")  # Netscape cookies.txt
        if not cookie_file:
            default_cookies = Path(os.environ.get("STUDIO_SECRETS_DIR", ROOT / "secrets")) / "cookies.txt"
            if default_cookies.exists():
                cookie_file = str(default_cookies)
        if cookie_file:
            opts["cookiefile"] = cookie_file
    proxy = os.environ.get("YTDLP_PROXY")
    if proxy:
        opts["proxy"] = proxy
    return opts


def is_bot_block(err: Exception) -> bool:
    msg = str(err).lower()
    return "confirm you" in msg and "bot" in msg or "http error 429" in msg


def vtt_to_text(vtt: str) -> str:
    """Flatten a VTT file to plain text, removing YouTube auto-caption's rolling duplicate lines."""
    out = []
    for line in vtt.splitlines():
        line = line.strip()
        if not line or "-->" in line or line.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")):
            continue
        line = html.unescape(re.sub(r"<[^>]+>", "", line)).strip()
        if line and (not out or out[-1] != line):
            out.append(line)
    return "\n".join(out)
