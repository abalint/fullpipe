"""daily.py — the daily shows: today's episode, every day, no judging.

Some programmes are wanted as a standing order — the newest episode, every
day it exists — not as a /recommend pick that may or may not come up (and
that once came up a day late: the 1 Dec Cozy up was picked on the night the
2 Dec one was already out). The night run calls `daily enqueue`; it reads
each show's channel feed, takes the newest upload whose title matches the
show's episode pattern, and enqueues it. When that newest episode is already
watched (no new one yet), it takes the newest unwatched one from the backlog
instead. One episode per show per night; a night whose pick is already
queued does nothing.

    python -m tools.daily list       # the shows and each one's newest episode
    python -m tools.daily enqueue    # enqueue every show's newest (idempotent)

Shows come from config `daily.shows` when set, else SHOWS below. Each is
{"name", "channel_id", "title_re"}; `title_re` tells a full episode from the
channel's clips and specials.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib_config import load_config  # noqa: E402
from server import jobqueue as Q  # noqa: E402
from tools.harvest import channel_rss  # noqa: E402


def channel_uploads(channel_id, n=15):
    """The channel's newest uploads from its /videos page (yt-dlp, flat),
    newest first, no publish dates. The fallback for a night the Atom feed
    answers with an error or an empty list."""
    import subprocess
    from engine.paths import ytdlp_path, ytdlp_extra_args, _NOWWIN
    cmd = [ytdlp_path(), *ytdlp_extra_args(), "--flat-playlist", "--dump-json",
           "--playlist-end", str(n),
           "--extractor-args", "youtube:lang=ja",      # original titles, not English
           "--extractor-args", "youtubetab:lang=ja",
           f"https://www.youtube.com/channel/{channel_id}/videos"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180, **_NOWWIN)
    except (OSError, subprocess.SubprocessError):
        return []
    out = []
    for line in res.stdout.splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if d.get("id"):
            out.append({"video_id": d["id"], "title": d.get("title"),
                        "channel_id": channel_id, "edge": "uploads", "meta": {}})
    return out


def channel_feed(channel_id, tries=3, wait=4, sleep=None):
    """The channel's Atom feed, tried a few times, then the /videos page.
    The feed alone is not dependable: on the nights of 2026-12-14 and -20
    a new episode had been out for hours and the run still reported "no
    unwatched episode" (the feed came back empty or stale — the tool did
    not record which), so there was no Cozy up the next morning."""
    import time
    sleep = sleep or time.sleep
    for i in range(tries):
        items = channel_rss(channel_id)
        if items:
            return items
        if i < tries - 1:
            sleep(wait)
    return channel_uploads(channel_id)

SHOWS = [
    # Nippon Broadcasting's weekday morning news show; one full episode per
    # broadcast day, titled "2026年 12月2日（水）コメンテーター：…".
    {"name": "飯田浩司のOK!Cozy up!", "channel_id": "UCCq8ulhTyxBdD6IVLyJHNFQ",
     "title_re": r"\d+月\s*\d+日.*コメンテーター"},
]


def shows(cfg):
    return (cfg.get("daily") or {}).get("shows") or SHOWS


DONE = ("watched", "reconciled")


def episodes(show, feed=channel_feed):
    """The feed's full episodes, newest first."""
    pat = re.compile(show["title_re"])
    items = [e for e in feed(show["channel_id"]) if pat.search(e.get("title") or "")]
    items.sort(key=lambda e: (e.get("meta") or {}).get("published") or "", reverse=True)
    return items


def newest(show, feed=channel_feed):
    """The newest feed entry that is a full episode, or None."""
    items = episodes(show, feed)
    return items[0] if items else None


def pick(show, conn, feed=channel_feed):
    """The newest episode not yet watched. When the newest one is already
    watched (no new episode since — a weekend, a holiday), fall back to the
    unwatched backlog, newest first. None when the whole feed is watched."""
    for e in episodes(show, feed):
        job = Q.get_job(conn, f"yt_{e['video_id']}") if conn is not None else None
        if not job or job["state"] not in DONE:
            return e
    return None


def run(cfg, do_enqueue, feed=channel_feed, uploads=None):
    if feed is channel_feed and uploads is None:
        uploads = channel_uploads
    cache = {}

    def feed_once(cid, _feed=feed):     # one fetch per show per run
        if cid not in cache:
            cache[cid] = _feed(cid)
        return cache[cid]
    feed = feed_once
    conn = Q.open_queue(Path(cfg["work_dir"]) / "queue.db")
    out = []
    for show in shows(cfg):
        e = pick(show, conn, feed)
        if e is None and uploads is not None:
            # nothing new in the feed: it may be stale — ask the channel page
            cache[show["channel_id"]] = uploads(show["channel_id"]) or cache.get(show["channel_id"], [])
            e = pick(show, conn, feed)
        row = {"show": show["name"]}
        if e is None:
            # an unreadable feed is a failure to report, not "nothing new"
            row["error"] = ("no unwatched episode in the feed" if episodes(show, feed)
                            else "feed unreadable: no episodes listed (feed and /videos both empty)")
        else:
            newest_e = newest(show, feed)
            row["backlog"] = e["video_id"] != newest_e["video_id"]
            row.update(video_id=e["video_id"], title=e["title"],
                       published=(e.get("meta") or {}).get("published"))
            if do_enqueue:
                job, created = Q.enqueue(
                    conn, f"https://www.youtube.com/watch?v={e['video_id']}",
                    title=e["title"])
                row.update(job_id=job["id"], state=job["state"], created=created)
        out.append(row)
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="daily", description=__doc__.split("\n")[0])
    ap.add_argument("--config")
    ap.add_argument("verb", choices=["list", "enqueue"])
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    print(json.dumps(run(cfg, a.verb == "enqueue"), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
