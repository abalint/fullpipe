#!/usr/bin/env python3
"""news — an authored article → a readable, measured front-page item.

The newsroom's dumb half (NEWSROOM.md). The /newsroom skill (an agent)
harvests, writes and checks; this tool takes the finished article file and
stages it the way tools.pages stages a 5ch thread, so coverage, paint,
definitions and taps work unchanged, and adds it to the day's edition.

An article file (JSON, authored by the agent):

    {
      "date":     "2026-11-28",          # edition day (device-local calendar)
      "desk":     "local",               # skills/newsroom/desks/<desk>.md
      "desk_label": "地元",              # what the phone shows for the desk
      "form":     "written",             # native | written | deep | digest
      "headline": "…",                   # simple Japanese, one line
      "summary":  "…",                   # 2–3 simple sentences
      "note":     "…",                   # optional — why this matters
      "body":     ["paragraph", …],
      "reactions": [                     # optional — real comments only
        {"text": "…", "site": "5ch", "native": true, "camp": "…"}
      ],
      "sources":  [{"title": "…", "url": "…", "lang": "en"}],
      "origin":   {"site": "NHK", "url": "…"},   # native pass-through text
      "story":    "denver-snow-2026-11", # links follow-ups across days
      "urgent":   false,
      "rank":     10,                    # order inside the edition (low first)
      "video":    "yt_…"                 # related episode id, if queued
    }

A reaction's `native` says whose Japanese it is: true = written in Japanese
by its author, shown as written; false = translated by the newsroom from
another language. The reader labels the two differently, always.

Stages under <work_dir>/episodes/news_<YYYYMMDD>_<key>/:
    transcript.json   the sentence track every text kind writes. Blocks carry
                      pseudo-seconds (block × BLOCK_SECS), as manga pages do,
                      so a `read` sitting credits the blocks actually shown
    news.json         the reader structure: blocks (headline · summary · note
                      · body · reaction) as runs of sentence idxs
    article.json      the authored file as received (raw text — the word
                      units are recomputed from it whenever the parser changes)
    coverage.json     tools.coverage

and the edition index <work_dir>/news/editions/<YYYY-MM-DD>.json.

News items are not queue jobs: nothing downloads or waits, and thirty items
a day would bury the Queue and Read tabs. The edition is their listing.

CLI:
    python -m tools.news check ARTICLE.json     known-word share of a draft
    python -m tools.news add ARTICLE.json       stage + add to the edition
    python -m tools.news status DATE "line"     the edition's status row
    python -m tools.news edition [DATE]         print an edition
    python -m tools.news unproofed [DATE]       items whose readings / word units
                                                are not proofed yet (tools.units)
    python -m tools.news clips "QUERY" [--date DAY] [--days N]
                                                broadcaster clips for a story
    python -m tools.news attach NEWS_ID VIDEO   pair a clip with an item

Related video (NEWSROOM.md): `clips` searches the Japanese broadcasters'
YouTube channels for a few keywords from a story and returns only clips
uploaded within N days of DAY — search results carry no date, and the top
hit for a running topic is often weeks old. Choosing the clip that is
actually the same story is the caller's judgment. `attach` queues it as a
light job (Stage 1 only: transcript, word colouring, viewing credit — no
curation) and writes its episode id onto the item, which lights the
article's video button once the clip is staged.
"""

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools._staging import episode_dir, read_json, write_json  # noqa: E402
from tools.pages import split_sentences  # noqa: E402

ID_PREFIX = "news_"
BLOCK_SECS = 30.0  # pseudo-seconds per block — the manga reader's page length
FORMS = ("native", "written", "deep", "digest")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


class ArticleError(ValueError):
    """The authored file is not publishable as written."""


def is_news_id(episode_id):
    return str(episode_id or "").startswith(ID_PREFIX)


def _text(v):
    return v.strip() if isinstance(v, str) else ""


def validate(article):
    """Raise ArticleError listing everything wrong with an authored article.
    Strict on purpose: the run is unattended, and a half-formed item on the
    front page is worse than a missing one."""
    if not isinstance(article, dict):
        raise ArticleError("article must be a JSON object")
    errs = []
    if not _DATE_RE.match(_text(article.get("date"))):
        errs.append("date must be YYYY-MM-DD")
    if not _text(article.get("desk")):
        errs.append("desk is required")
    if article.get("form") not in FORMS:
        errs.append(f"form must be one of {', '.join(FORMS)}")
    if not _text(article.get("headline")):
        errs.append("headline is required")
    if not _text(article.get("summary")):
        errs.append("summary is required")
    body = article.get("body")
    if not isinstance(body, list) or not any(_text(p) for p in body):
        errs.append("body must be a non-empty list of paragraphs")
    for i, r in enumerate(article.get("reactions") or []):
        if not isinstance(r, dict) or not _text(r.get("text")):
            errs.append(f"reactions[{i}] needs text")
        elif not isinstance(r.get("native"), bool):
            errs.append(f"reactions[{i}] must say native: true|false")
        elif not _text(r.get("site")):
            errs.append(f"reactions[{i}] needs the site it came from")
    sources = article.get("sources") or []
    if not all(isinstance(s, dict) and _text(s.get("url")) for s in sources):
        errs.append("every source needs a url")
    # accuracy obligation: nothing is published without something to check
    # it against — the sources it was written from, or the page it came from
    origin = article.get("origin") or {}
    if article.get("form") == "native":
        if not _text(origin.get("url")):
            errs.append("a native item needs origin.url")
    elif not sources:
        errs.append("a created item needs at least one source")
    image = article.get("image")
    if image is not None and not re.match(r"https?://\S+$", str(image)):
        errs.append("image must be the http(s) address of a picture")
    key = article.get("key")
    if key is not None and not _KEY_RE.match(str(key)):
        errs.append("key must be lowercase letters, digits and hyphens")
    if errs:
        raise ArticleError("; ".join(errs))


def article_id(article):
    """news_<YYYYMMDD>_<key>. The key is the article's own (a stable slug the
    skill chose) or a hash of desk + headline, so re-adding a corrected
    draft of the same piece replaces it instead of duplicating it."""
    day = article["date"].replace("-", "")
    key = article.get("key") or hashlib.sha1(
        f"{article['desk']}|{article['headline']}".encode("utf-8")).hexdigest()[:10]
    return f"{ID_PREFIX}{day}_{key}"


def build_blocks(article):
    """Article → (sentences, blocks). A block is one unit of the reader
    (headline, summary, note, a body paragraph, one reaction); its lines are
    runs of sentence idxs, exactly as page posts are."""
    sentences, blocks = [], []

    def add(role, text, **meta):
        lines = []
        for line in text.split("\n"):
            idxs = []
            for chunk in split_sentences(line.strip()):
                idxs.append(len(sentences))
                sentences.append((len(blocks), chunk))
            lines.append(idxs)
        if any(lines):
            blocks.append({"role": role, "lines": lines, **meta})

    add("headline", _text(article["headline"]))
    add("summary", _text(article["summary"]))
    if _text(article.get("note")):
        add("note", _text(article["note"]))
    for para in article["body"]:
        if _text(para):
            add("body", _text(para))
    for r in article.get("reactions") or []:
        meta = {"site": _text(r["site"]), "native": r["native"]}
        for k in ("camp", "url", "author"):
            if _text(r.get(k)):
                meta[k] = _text(r[k])
        add("reaction", _text(r["text"]), **meta)
    return sentences, blocks


def _transcript(article, episode_id, sentences, now):
    source = ((article.get("origin") or {}).get("url")
              or next((s["url"] for s in article.get("sources") or []), "newsroom"))
    return {
        "episode": {
            "id": episode_id,
            "title": _text(article["headline"]),
            "uploader": f"news/{_text(article['desk'])}",
            "source": source,
            "kind": "news",
        },
        "acquired_at": now,
        "punctuation_restored": False,
        "sentences": [
            {"idx": i, "start": b * BLOCK_SECS, "end": (b + 1) * BLOCK_SECS, "text": t}
            for i, (b, t) in enumerate(sentences)],
    }


def check(article, cfg):
    """How a draft reads against the ledger, without staging or recording
    anything: the known-word share and the words that are not known yet.
    The writer's loop is write → check → revise."""
    from ledger import ledgerctl as lc
    from tools.coverage import analyze
    from tools.repair import load_non_vocab

    validate(article)
    episode_id = article_id(article)
    sentences, blocks = build_blocks(article)
    conn = lc.open_db(cfg["ledger_db"])
    known = lc.materialize_known(conn)
    freq = dict(conn.execute("SELECT lemma, rank FROM freq").fetchall())
    cov = analyze(_transcript(article, episode_id, sentences, ""), known, freq,
                  non_vocab=load_non_vocab(cfg, episode_id) | lc.get_non_vocab(conn))
    unknown = {}
    for s in cov["sentences"]:
        for lemma in s.get("unknown") or []:
            unknown[lemma] = unknown.get(lemma, 0) + 1
    by_role = {}
    for (b, _), s in zip(sentences, cov["sentences"]):
        role = blocks[b]["role"]
        n, k = by_role.get(role, (0, 0))
        toks = [t for t in s.get("tokens") or [] if t.get("c")]
        by_role[role] = (n + len(toks), k + sum(1 for t in toks if t.get("k")))
    return {
        "id": episode_id,
        "known_share": cov["stats"]["token_comprehensibility"],
        "known_share_by_role": {r: round(k / n, 4) for r, (n, k) in by_role.items() if n},
        "sentences": cov["stats"]["total_sentences"],
        "too_hard_sentences": cov["stats"].get("too_hard", 0),
        "unknown": sorted(
            ({"lemma": l, "count": c, "freq_rank": freq.get(l)} for l, c in unknown.items()),
            key=lambda u: (-u["count"], u["freq_rank"] if u["freq_rank"] is not None else 10 ** 9)),
    }


def editions_dir(cfg):
    return Path(cfg["work_dir"]).expanduser() / "news" / "editions"


def edition_path(cfg, date):
    if not _DATE_RE.match(date or ""):
        raise ArticleError("date must be YYYY-MM-DD")
    return editions_dir(cfg) / f"{date}.json"


def load_edition(cfg, date):
    p = edition_path(cfg, date)
    return read_json(p) if p.exists() else {"date": date, "status": None, "items": []}


def latest_edition_date(cfg):
    d = editions_dir(cfg)
    dates = sorted(p.stem for p in d.glob("*.json") if _DATE_RE.match(p.stem)) if d.exists() else []
    return dates[-1] if dates else None


# The page is everything, not a newspaper (NEWSROOM.md): desks are dealt out
# in turn so the first screen spans the whole page. Coverage and talk desks
# alternate; a desk not listed takes its turn after these, in name order.
DESK_ROTATION = ("local", "buzz-jp", "games", "us", "tech", "culture", "ai",
                 "comics", "japan", "buzz-us", "science", "world", "issues")


def _order(items):
    """Urgent first (by rank). Then the desks in rotation, one item each per
    round — every desk's own items in the skill's rank order, then the order
    they were added — so no desk waits behind all of another."""
    def key(it):
        return (it.get("rank", 1000), it.get("added_at") or "")
    urgent = sorted((it for it in items if it.get("urgent")), key=key)
    by_desk = {}
    for it in sorted((it for it in items if not it.get("urgent")), key=key):
        by_desk.setdefault(it.get("desk") or "", []).append(it)
    desks = [d for d in DESK_ROTATION if d in by_desk]
    desks += sorted(d for d in by_desk if d not in DESK_ROTATION)
    out = list(urgent)
    while any(by_desk[d] for d in desks):
        for d in desks:
            if by_desk[d]:
                out.append(by_desk[d].pop(0))
    return out


def add(article, cfg, log=print):
    """Stage one article and list it in its edition. Idempotent on the id:
    re-adding replaces the staged files and the edition row."""
    from tools.coverage import run_coverage

    validate(article)
    episode_id = article_id(article)
    sentences, blocks = build_blocks(article)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    ep_dir = episode_dir(cfg, episode_id, create=True)

    write_json(ep_dir / "article.json", article)
    write_json(ep_dir / "transcript.json", _transcript(article, episode_id, sentences, now))
    doc = {
        "episode_id": episode_id,
        "date": article["date"],
        "desk": _text(article["desk"]),
        "desk_label": _text(article.get("desk_label")) or _text(article["desk"]),
        "form": article["form"],
        "headline": _text(article["headline"]),
        "urgent": bool(article.get("urgent")),
        "story": article.get("story") or None,
        "video": article.get("video") or None,
        # a picture the curator picked for the card; without one tools.thumbs
        # takes the share picture of the origin / first source that has one
        "image": article.get("image") or None,
        "origin": article.get("origin") or None,
        "sources": article.get("sources") or [],
        "page_secs": BLOCK_SECS,
        "block_count": len(blocks),
        "duration": len(blocks) * BLOCK_SECS,
        "published_at": now,
        "blocks": blocks,
    }
    write_json(ep_dir / "news.json", doc)
    cov = run_coverage(cfg, episode_id)

    edition = load_edition(cfg, article["date"])
    row = {
        "id": episode_id,
        "desk": doc["desk"],
        "desk_label": doc["desk_label"],
        "form": doc["form"],
        "headline": doc["headline"],
        "urgent": doc["urgent"],
        "story": doc["story"],
        "video": doc["video"],
        "rank": article.get("rank", 1000),
        "blocks": len(blocks),
        "chars": sum(len(t) for _, t in sentences),
        "known_share": cov["stats"]["token_comprehensibility"],
        # readings and word units proofed (tools.units) — a re-add keeps
        # the corrections of every sentence whose text did not change
        "proofed": bool((cov.get("units") or {}).get("proofed")),
        "added_at": now,
    }
    kept = [it for it in edition["items"] if it["id"] != episode_id]
    prior = next((it for it in edition["items"] if it["id"] == episode_id), None)
    if prior:
        row["added_at"] = prior.get("added_at") or now
        row["updated_at"] = now
        if prior.get("dismissed"):  # a correction does not un-hide it
            row["dismissed"] = True
            row["dismissed_at"] = prior.get("dismissed_at")
    edition["items"] = _order(kept + [row])
    edition["built_at"] = now
    write_json(edition_path(cfg, article["date"]), edition)
    log(f"staged {episode_id}: {len(blocks)} blocks / {len(sentences)} sentences, "
        f"known share {row['known_share']:.1%}")
    return row


def mark_proofed(cfg, episode_id, proofed, now):
    """tools.units re-ran coverage with corrected readings / word units:
    refresh the edition row (known share, proofed) and stamp it updated so
    the phone drops its cached copy."""
    m = re.match(r"^news_(\d{4})(\d{2})(\d{2})_", episode_id)
    if not m:
        return None
    date = "-".join(m.groups())
    edition = load_edition(cfg, date)
    cov_p = episode_dir(cfg, episode_id) / "coverage.json"
    for it in edition["items"]:
        if it["id"] == episode_id:
            it["proofed"] = bool(proofed)
            it["updated_at"] = now
            if cov_p.exists():
                it["known_share"] = read_json(cov_p)["stats"]["token_comprehensibility"]
            write_json(edition_path(cfg, date), edition)
            return it
    return None


def unproofed(cfg, date):
    """Ids of the edition's items whose readings / word units are not
    proofed — the newsroom's worklist before it sets the status line."""
    return [it["id"] for it in load_edition(cfg, date)["items"] if not it.get("proofed")]


def set_dismissed(cfg, episode_id, dismissed=True):
    """The reader swiped an item off the front page (or brought it back).
    A flag on its edition row, nothing more: the staged files and the ledger
    are untouched, so it is fully reversible — and it is a signal for triage
    (what the reader did not want). KeyError when no edition lists the id."""
    m = re.match(rf"^{ID_PREFIX}(\d{{4}})(\d{{2}})(\d{{2}})_", str(episode_id))
    if not m:
        raise KeyError(episode_id)
    date = "-".join(m.groups())
    edition = load_edition(cfg, date)
    row = next((it for it in edition["items"] if it["id"] == episode_id), None)
    if row is None:
        raise KeyError(episode_id)
    if dismissed:
        if not row.get("dismissed"):
            row["dismissed"] = True
            row["dismissed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    else:
        row.pop("dismissed", None)
        row.pop("dismissed_at", None)
    write_json(edition_path(cfg, date), edition)
    return row


# The broadcasters whose clips pair with a story (SOURCES.md). The NHK channel
# is programme promotion, not news.
CLIP_CHANNELS = {
    "ANNnewsCH": "UCGCZAYq5Xxojl_tSXcVJhiQ",
    "TBS NEWS DIG": "UC6AG81pAkf6Lbi_1VC5NmPA",
    "日テレNEWS": "UCuTAXTexrhetbOe3zgskJBQ",
    "FNNプライムオンライン": "UCoQBJMzcwmXrRSHBFAlTsIw",
}
# live streams, digests and round-ups are not a story's clip
_CLIP_SKIP = re.compile(r"ライブ|LIVE|イッキ見|まとめ|ノーカット|ダイジェスト", re.I)
CLIP_MIN_SECS, CLIP_MAX_SECS = 20, 900
_YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _ydl(flat, playlistend=None):
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True,
            # Japanese titles: without it YouTube machine-translates them
            "extractor_args": {"youtube": {"lang": ["ja"]}}}
    if flat:
        opts["extract_flat"] = True
    if playlistend:
        opts["playlistend"] = playlistend
    return yt_dlp.YoutubeDL(opts)


def clip_window(day, days):
    """(earliest, latest) upload dates, YYYYMMDD, a clip may carry to count
    as this day's story: `days` back, and one forward — Japan is most of a
    day ahead of the edition's Denver date."""
    from datetime import date, timedelta
    d = date.fromisoformat(day)
    return ((d - timedelta(days=days)).strftime("%Y%m%d"),
            (d + timedelta(days=1)).strftime("%Y%m%d"))


def find_clips(query, day, days=2, per_channel=3, channels=None, pause=1.0, log=print):
    """Search each broadcaster channel for `query` and return the clips
    uploaded inside the window, newest first: [{id, url, channel, title,
    duration, upload_date}]. One search request per channel plus one lookup
    per plausible hit (that is where the date comes from)."""
    import time
    lo, hi = clip_window(day, days)
    out, seen = [], set()
    for name, cid in (channels or CLIP_CHANNELS).items():
        try:
            with _ydl(flat=True, playlistend=per_channel + 3) as y:
                info = y.extract_info(
                    f"https://www.youtube.com/channel/{cid}/search?query={query}",
                    download=False)
        except Exception as e:  # one channel failing is not the search failing
            log(f"{name}: search failed — {str(e)[:120]}")
            continue
        picked = 0
        for e in info.get("entries") or []:
            vid, title, dur = e.get("id"), e.get("title") or "", e.get("duration")
            if not vid or vid in seen or picked >= per_channel:
                continue
            if _CLIP_SKIP.search(title):
                continue
            if dur is not None and not (CLIP_MIN_SECS <= dur <= CLIP_MAX_SECS):
                continue
            seen.add(vid)
            picked += 1
            time.sleep(pause)
            try:
                with _ydl(flat=False) as y:
                    full = y.extract_info(f"https://www.youtube.com/watch?v={vid}",
                                          download=False)
            except Exception as ex:
                log(f"{name}: {vid} lookup failed — {str(ex)[:120]}")
                continue
            up = full.get("upload_date") or ""
            if not (lo <= up <= hi):
                continue
            out.append({
                "id": vid,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "channel": name,
                "title": full.get("title") or title,
                "duration": full.get("duration") or dur,
                "upload_date": up,
            })
        time.sleep(pause)
    out.sort(key=lambda c: c["upload_date"], reverse=True)
    return out


def _video_id(video):
    """A YouTube id from an id, a watch URL or a yt_<id> episode id."""
    v = str(video or "").strip()
    if v.startswith("yt_"):
        v = v[3:]
    m = re.search(r"(?:v=|youtu\.be/|/shorts/)([A-Za-z0-9_-]{11})", v)
    if m:
        v = m.group(1)
    if not _YT_ID_RE.match(v):
        raise ArticleError(f"not a YouTube video: {video!r}")
    return v


def attach(cfg, episode_id, video, log=print):
    """Pair a clip with a staged item: queue the clip as a light job (the
    server's worker, or `python -m server.worker`, runs its Stage 1) and
    write its episode id onto the item's news.json and edition row.
    Idempotent; attaching a different clip replaces the pairing (the old
    clip's job is left alone). KeyError when the item is not staged."""
    from server import jobqueue as q

    doc_path = episode_dir(cfg, episode_id) / "news.json"
    if not is_news_id(episode_id) or not doc_path.exists():
        raise KeyError(episode_id)
    vid = _video_id(video)
    clip_id = f"yt_{vid}"
    conn = q.open_queue(Path(cfg["work_dir"]).expanduser() / "queue.db")
    job, created = q.enqueue(conn, f"https://www.youtube.com/watch?v={vid}", light=True)
    conn.close()

    doc = read_json(doc_path)
    doc["video"] = clip_id
    write_json(doc_path, doc)
    art_path = episode_dir(cfg, episode_id) / "article.json"
    if art_path.exists():  # so a later re-add of the article keeps the pairing
        art = read_json(art_path)
        art["video"] = clip_id
        write_json(art_path, art)
    edition = load_edition(cfg, doc["date"])
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for row in edition["items"]:
        if row["id"] == episode_id:
            row["video"] = clip_id
            row["updated_at"] = now  # the phone re-pulls the item's bundle
    write_json(edition_path(cfg, doc["date"]), edition)
    log(f"{episode_id} ← {clip_id} ({'queued' if created else job['state']})")
    return {"id": episode_id, "video": clip_id, "job_state": job["state"], "queued": created}


def set_status(cfg, date, line):
    """The edition's first row: what the nightly run built, what failed,
    what is waiting. An edition can exist with a status and no items — that
    is how a failed night shows up on the phone."""
    edition = load_edition(cfg, date)
    edition["status"] = line.strip() or None
    edition["built_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    write_json(edition_path(cfg, date), edition)
    return edition


def main(argv=None):
    from lib_config import load_config
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "add"):
        p = sub.add_parser(name)
        p.add_argument("article", help="path to the authored article JSON")
    p = sub.add_parser("status")
    p.add_argument("date")
    p.add_argument("line")
    p = sub.add_parser("edition")
    p.add_argument("date", nargs="?")
    p = sub.add_parser("unproofed")
    p.add_argument("date", nargs="?")
    p = sub.add_parser("clips")
    p.add_argument("query", help="a few keywords from the story, in Japanese")
    p.add_argument("--date", help="the story's day (default: today in Denver)")
    p.add_argument("--days", type=int, default=2, help="how far back a clip may be")
    p = sub.add_parser("attach")
    p.add_argument("news_id")
    p.add_argument("video", help="YouTube id or URL")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)

    try:
        if args.cmd in ("check", "add"):
            article = read_json(args.article)
            out = (check(article, cfg) if args.cmd == "check"
                   else add(article, cfg, log=lambda m: print(m, file=sys.stderr)))
            if args.cmd == "add":  # the card's picture, from the sources
                from tools import thumbs
                out["image"] = thumbs.grab(cfg, out["id"])
                print(f"picture: {'yes' if out['image'] else 'none found'}", file=sys.stderr)
        elif args.cmd == "status":
            out = set_status(cfg, args.date, args.line)
        elif args.cmd == "unproofed":
            day = args.date or latest_edition_date(cfg)
            out = unproofed(cfg, day) if day else []
        elif args.cmd == "clips":
            from zoneinfo import ZoneInfo
            day = args.date or datetime.now(ZoneInfo("America/Denver")).date().isoformat()
            out = find_clips(args.query, day, days=args.days,
                             log=lambda m: print(m, file=sys.stderr))
        elif args.cmd == "attach":
            try:
                out = attach(cfg, args.news_id, args.video,
                             log=lambda m: print(m, file=sys.stderr))
                from tools import thumbs
                if not thumbs.state(cfg, args.news_id):  # the clip's thumbnail will do
                    out["image"] = thumbs.grab(cfg, args.news_id)
            except KeyError:
                print(f"no staged news item {args.news_id}", file=sys.stderr)
                return 2
        else:
            date = args.date or latest_edition_date(cfg)
            if not date:
                print("no editions yet", file=sys.stderr)
                return 1
            out = load_edition(cfg, date)
    except ArticleError as e:
        print(f"not publishable: {e}", file=sys.stderr)
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
