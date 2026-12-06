"""Job 1: find recent YouTube videos/Shorts for search terms via the YouTube Data API.

Usage:
  python discover.py "gta 6" "gta6" "gta vi" --hours 2
  python discover.py "gta 6" "gta6" "gta vi" --hours 24 --window-minutes 120 --max-pages 1 --channels data/channels.csv
  python discover.py --hours 24 --channels data/channels.csv        # tracked creators only (~1 unit each)
  python discover.py --since 2026-11-18T00:00Z --channels data/channels.csv

Keyword search costs 100 units per request (up to 50 results), whatever it returns.
Followed creators cost 1 unit each: their uploads list, filtered to the time window and GTA titles.
"""
import csv
import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import requests

from common import DETAILS, FIELDS, Run, append_stats, clean, load_env, read_rows, write_rows

API = "https://www.googleapis.com/youtube/v3"
quota_used = 0


def api_get(endpoint, params, cost):
    global quota_used
    r = requests.get(f"{API}/{endpoint}", params=params, timeout=30)
    if r.status_code == 403 and "quotaExceeded" in r.text:
        sys.exit(f"Daily API quota exhausted (used ~{quota_used} units this run). Try again tomorrow.")
    r.raise_for_status()
    quota_used += cost
    return r.json()


def iso_duration_to_s(d):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", d or "")
    if not m:
        return ""
    days, h, mi, s = (int(x or 0) for x in m.groups())
    return days * 86400 + h * 3600 + mi * 60 + s


def check_short(video_id, duration_s):
    """Shorts are <= 3 min. Confirm via /shorts/<id>: 200 = Short, redirect = normal video."""
    if duration_s == "" or duration_s > 180:
        return "False"
    try:
        time.sleep(0.5)  # gentle: a burst of these got us bot-checked on Nov 21
        r = requests.head(f"https://www.youtube.com/shorts/{video_id}",
                          allow_redirects=False, timeout=8)
        return "True" if r.status_code == 200 else "False"
    except requests.RequestException:
        return "True"  # fall back to duration heuristic


def search_window(key, term, after, before, max_pages):
    ids, token = [], None
    for _ in range(max_pages):
        params = {
            "key": key, "part": "id", "type": "video", "q": term, "order": "date",
            "maxResults": 50, "relevanceLanguage": "en",
            "publishedAfter": after.isoformat().replace("+00:00", "Z"),
            "publishedBefore": before.isoformat().replace("+00:00", "Z"),
        }
        if token:
            params["pageToken"] = token
        data = api_get("search", params, cost=100)
        items = data.get("items", [])
        ids += [it["id"]["videoId"] for it in items]
        token = data.get("nextPageToken")
        if not token or len(items) < 50:  # only pay for another page when this one came back full
            break
    return ids


def load_channels(path):
    """data/channels.csv: channel_id, channel_title, english, track (yes/no), note.
    Only rows with track=yes are checked; the rest stay in the file for reference."""
    with open(path, newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f)
                if r.get("channel_id") and (r.get("track") or "").strip().lower() == "yes"]


def channel_uploads(key, channel_id, after, before, title_re):
    """A channel's uploads in [after, before) whose title matches title_re. ~1 unit per 50 uploads."""
    playlist = "UU" + channel_id[2:]  # every channel's uploads playlist
    ids, token = [], None
    while True:
        params = {"key": key, "part": "snippet,contentDetails", "playlistId": playlist, "maxResults": 50}
        if token:
            params["pageToken"] = token
        try:
            data = api_get("playlistItems", params, cost=1)
        except requests.HTTPError:
            return ids  # channel gone / no public uploads
        oldest = None
        for it in data.get("items", []):
            pub = it["contentDetails"].get("videoPublishedAt") or it["snippet"].get("publishedAt", "")
            when = datetime.fromisoformat(pub.replace("Z", "+00:00")) if pub else None
            oldest = when if oldest is None or (when and when < oldest) else oldest
            if when and after <= when < before and title_re.search(it["snippet"].get("title", "")):
                ids.append(it["contentDetails"]["videoId"])
        token = data.get("nextPageToken")
        if not token or (oldest and oldest < after):  # uploads are newest-first: stop once past the window
            return ids


def fetch_details(key, ids):
    out = []
    for i in range(0, len(ids), 50):
        data = api_get("videos", {
            "key": key, "part": "snippet,contentDetails,statistics,liveStreamingDetails",
            "id": ",".join(ids[i:i + 50]),
        }, cost=1)
        out += data.get("items", [])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("terms", nargs="*")
    ap.add_argument("--hours", type=float, default=2, help="how far back to look")
    ap.add_argument("--since", help="start of the range instead of --hours, e.g. 2026-11-18T00:00Z")
    ap.add_argument("--window-minutes", type=int, default=30,
                    help="split the range into windows to get past the ~500 results/query cap")
    ap.add_argument("--max-pages", type=int, default=4, help="50 results per page, 100 quota units each")
    ap.add_argument("--no-shorts-check", action="store_true", help="use duration only")
    ap.add_argument("--max-quota", type=int, default=0,
                    help="stop keyword searching before this many units are used (0 = no cap)")
    ap.add_argument("--channels", help="CSV of creators to follow (channel_id, channel_title, active)")
    ap.add_argument("--channel-filter", default=r"gta|grand theft auto",
                    help="regex a followed creator's title must match ('' = keep all uploads)")
    args = ap.parse_args()
    if not args.terms and not args.channels:
        ap.error("give search terms and/or --channels")

    load_env()
    key = os.environ.get("YOUTUBE_API_KEY")
    if not key:
        sys.exit("Set YOUTUBE_API_KEY in .env (see README.md).")

    run = Run("discover", vars(args))
    now = run.started
    start = (datetime.fromisoformat(args.since.replace("Z", "+00:00")) if args.since
             else now - timedelta(hours=args.hours))
    rows = read_rows()
    by_id = {r["video_id"]: r for r in rows}

    found = {}  # video_id -> list of terms that found it
    total_results, capped, skipped = 0, [], []
    if args.channels:
        chans = load_channels(args.channels)
        title_re = re.compile(args.channel_filter, re.I)
        print(f"Checking uploads of {len(chans)} followed creators...")
        from_channels = 0
        for c in chans:
            vids = channel_uploads(key, c["channel_id"], start, now, title_re)
            from_channels += len(vids)
            for vid in vids:
                tags = found.setdefault(vid, [])
                if "@followed" not in tags:
                    tags.append("@followed")
        total_results += from_channels
        print(f"  {from_channels} matching uploads from followed creators ({quota_used} units)")

    rate_limited = False
    for term in args.terms:
        t = start
        while t < now:
            t2 = min(t + timedelta(minutes=args.window_minutes), now)
            # leave room for this window's pages plus ~1 unit per 50 videos of details
            if args.max_quota and quota_used + 100 * args.max_pages + len(found) // 50 + 5 > args.max_quota:
                skipped.append(f"{term}@{t:%m-%d %H:%M}-{t2:%H:%M}")
                t = t2
                continue
            if rate_limited:
                skipped.append(f"{term}@{t:%m-%d %H:%M}-{t2:%H:%M}")
                t = t2
                continue
            try:
                ids = search_window(key, term, t, t2, args.max_pages)
            except requests.HTTPError as e:  # 429 rate limit etc.: keep what we have, skip the rest
                print(f"  [{term}] API error ({e.response.status_code}); saving results so far, skipping the rest")
                rate_limited = True
                skipped.append(f"{term}@{t:%m-%d %H:%M}-{t2:%H:%M}")
                t = t2
                continue
            total_results += len(ids)
            hit_cap = len(ids) >= 50 * args.max_pages - 5
            if hit_cap:
                capped.append(f"{term}@{t:%H:%M}-{t2:%H:%M}")
            print(f"  [{term}] {t:%m-%d %H:%M}-{t2:%H:%M} UTC: {len(ids)} results"
                  + ("  <- hit page cap, likely more exist" if hit_cap else ""))
            for vid in ids:
                terms = found.setdefault(vid, [])
                if term not in terms:
                    terms.append(term)
            t = t2

    if skipped:
        print(f"Quota cap reached: skipped {len(skipped)} windows (logged in runs.csv for a later run)")

    # add newly matching terms to videos we already had
    for vid, terms in found.items():
        if vid in by_id:
            have = [x for x in by_id[vid]["search_terms"].split("|") if x]
            by_id[vid]["search_terms"] = "|".join(have + [x for x in terms if x not in have])

    new_ids = [v for v in found if v not in by_id]
    print(f"{len(found)} unique videos found, {len(new_ids)} new")

    stamp = now.isoformat()
    DETAILS.mkdir(parents=True, exist_ok=True)
    print("Fetching video details...")
    items = fetch_details(key, new_ids)
    durations = {it["id"]: iso_duration_to_s(it["contentDetails"].get("duration")) for it in items}

    shorts = {}
    candidates = [v for v, d in durations.items() if d != "" and d <= 180]
    if args.no_shorts_check:
        shorts = {v: "True" for v in candidates}
    elif candidates:
        print(f"Checking {len(candidates)} videos (<=3 min) for Shorts...")
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futs = {pool.submit(check_short, v, durations[v]): v for v in candidates}
                for n, fut in enumerate(as_completed(futs), 1):
                    shorts[futs[fut]] = fut.result()
                    if n % 25 == 0 or n == len(candidates):
                        print(f"  {n}/{len(candidates)} checked")
        except KeyboardInterrupt:
            print("Interrupted: unchecked videos fall back to the duration rule; saving.")
            for v in candidates:
                shorts.setdefault(v, "True")

    added = 0
    for item in items:
        sn, cd, st = item["snippet"], item["contentDetails"], item.get("statistics", {})
        dur = durations[item["id"]]
        is_short = shorts.get(item["id"], "False")
        row = dict.fromkeys(FIELDS, "")
        row.update({
            "video_id": item["id"],
            "url": f"https://www.youtube.com/{'shorts/' if is_short == 'True' else 'watch?v='}{item['id']}",
            "title": clean(sn.get("title", "")),
            "channel_title": clean(sn.get("channelTitle", "")),
            "channel_id": sn.get("channelId", ""),
            "published_at": sn.get("publishedAt", ""),
            "duration_s": dur,
            "is_short": is_short,
            "live_status": sn.get("liveBroadcastContent", ""),  # live | upcoming | none
            "was_live": str("liveStreamingDetails" in item),       # is/was a live stream
            "views": st.get("viewCount", ""),
            "likes": st.get("likeCount", ""),
            "comments": st.get("commentCount", ""),
            "language": sn.get("defaultAudioLanguage") or sn.get("defaultLanguage", ""),
            "search_terms": "|".join(found[item["id"]]),
            "discovered_at": stamp,
            "first_seen_run": run.id,
            "has_manual_captions": str(cd.get("caption") == "true"),
            "caption_status": "pending",
        })
        rows.append(row)
        added += 1
        (DETAILS / f"{item['id']}.json").write_text(json.dumps({
            "video_id": item["id"], "title": sn.get("title", ""),
            "description": sn.get("description", ""), "tags": sn.get("tags", []),
            "category_id": sn.get("categoryId", ""),
            "thumbnail": (sn.get("thumbnails", {}).get("high") or {}).get("url", ""),
        }, ensure_ascii=False, indent=1), encoding="utf-8")

    write_rows(rows)
    append_stats([{"video_id": r["video_id"], "fetched_at": stamp, "run_id": run.id, "views": r["views"],
                   "likes": r["likes"], "comments": r["comments"], "title": r["title"]}
                  for r in rows if r["first_seen_run"] == run.id])
    run.finish(window_start=start.isoformat(), window_end=now.isoformat(), results=total_results,
               new=added, quota_used=quota_used, notes="; ".join(x for x in [
                   "capped: " + ", ".join(capped) if capped else "",
                   "skipped (quota cap): " + ", ".join(skipped) if skipped else ""] if x))
    n_shorts = sum(1 for r in rows if r["first_seen_run"] == run.id and r["is_short"] == "True")
    print(f"Added {added} rows ({n_shorts} Shorts, {added - n_shorts} long-form). "
          f"Quota used this run: ~{quota_used} / 10000 daily units.")


if __name__ == "__main__":
    main()
