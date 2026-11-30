#!/usr/bin/env python3
"""pages — 5ch thread fetch + parse, for the newsroom.

5ch reaches the phone through the news view (NEWSROOM.md): the newsroom's
writers read threads with `fetch_thread` + `parse_thread` and carry real
posts into an article's `reactions`. The standalone thread reader (queue a
thread URL, read it on the phone's Read tab as a `page_` job) was removed
2026-11-29 — the server now refuses a thread URL at enqueue.

The itest frontend is a JS shell; the classic read.cgi HTML on the board
host carries the full thread as parseable Shift_JIS markup, so that is what
is fetched whichever URL form was given. `split_sentences` is the sentence
splitter every written-text kind shares (tools.news).
"""

import html as HT
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# https://itest.5ch.io/<server>/test/read.cgi/<board>/<thread>[/...]
_ITEST_RE = re.compile(
    r"^https?://itest\.5ch\.(?:net|io)/(?P<server>[a-z0-9]+)"
    r"/test/read\.cgi/(?P<board>[A-Za-z0-9_]+)/(?P<thread>\d+)")
# https://<server>.5ch.net/test/read.cgi/<board>/<thread>[/...]
_CLASSIC_RE = re.compile(
    r"^https?://(?P<server>[a-z0-9]+)\.5ch\.(?:net|io)"
    r"/test/read\.cgi/(?P<board>[A-Za-z0-9_]+)/(?P<thread>\d+)")

SENTENCE_ENDERS = "。！？…‼⁉"


def parse_5ch_url(url):
    """5ch thread URL (itest or classic, .net or .io) → {server, board,
    thread}, or None for anything that isn't one."""
    url = (url or "").strip()
    m = _ITEST_RE.match(url) or _CLASSIC_RE.match(url)
    if not m or m["server"] == "itest":
        return None
    return {"server": m["server"], "board": m["board"], "thread": m["thread"]}


def is_page_source(source):
    return parse_5ch_url(source) is not None


def page_episode_id(source):
    """Stable id derivable from the URL alone (jobqueue.derive_job_id calls
    this pre-network, the same way yt_<vid> works). The page_ prefix is what
    marks a job/episode as a page everywhere downstream."""
    ref = parse_5ch_url(source)
    if not ref:
        return None
    return f"page_5ch_{ref['board']}_{ref['thread']}"


def canonical_url(ref):
    return (f"https://{ref['server']}.5ch.net/test/read.cgi/"
            f"{ref['board']}/{ref['thread']}/")


def fetch_thread(ref, log=print):
    """GET the classic read.cgi HTML (follows the .net → .io redirect) and
    decode it — Shift_JIS unless the page head says otherwise."""
    import requests
    url = canonical_url(ref)
    log(f"fetching {url}")
    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    r.raise_for_status()
    head = r.content[:2048].decode("ascii", errors="ignore").lower()
    enc = "utf-8" if "utf-8" in head else "cp932"
    return r.content.decode(enc, errors="replace")


# Tolerant of extra attributes: the 2026-11 markup (read.cgi ver 07.8.46)
# added schema.org itemprop/itemscope attributes to the post div, the name
# span and the content div, and turned the date <span> into a <time>.
_POST_RE = re.compile(
    r'<div id="(?P<n>\d+)" [^>]*data-userid="(?P<uid>[^"]*)"[^>]*class="clear post"[^>]*>'
    r'.*?<span class="postusername"[^>]*>(?P<name>.*?)</span>'
    r'.*?<(?:span|time) class="date"[^>]*>(?P<date>[^<]*)</(?:span|time)>'
    r'.*?<div class="post-content"[^>]*>(?P<content>.*?)</div></div>',
    re.S)


def _clean_body(content):
    """post-content markup → plain text with \\n line breaks. Reply anchors
    become bare >>N (the reader re-linkifies them); other anchors keep just
    their href; remaining tags drop."""
    c = re.sub(r'<a [^>]*class="reply_link"[^>]*>&gt;&gt;(\d+)</a>', r'>>\1', content)
    c = re.sub(r'<a [^>]*href="([^"]+)"[^>]*>.*?</a>', r'\1', c)
    c = re.sub(r'<br\s*/?>', '\n', c)
    c = re.sub(r'<[^>]+>', '', c)
    c = HT.unescape(c)
    return '\n'.join(line.strip() for line in c.split('\n')).strip()


def parse_thread(html):
    """Classic read.cgi HTML → {title, posts:[{n,name,date,uid,body,
    replies_to}]}. body keeps the post's own line breaks."""
    m = re.search(r'<h1 id="threadtitle">(.*?)</h1>', html, re.S)
    if not m:
        m = re.search(r'<title>(.*?)</title>', html, re.S)
    title = HT.unescape(re.sub(r'<[^>]+>', '', m.group(1))).strip() if m else ""

    posts = []
    for pm in _POST_RE.finditer(html):
        body = _clean_body(pm["content"])
        name = HT.unescape(re.sub(r'<[^>]+>', '', pm["name"])).strip()
        posts.append({
            "n": int(pm["n"]),
            "name": name,
            "date": pm["date"].strip(),
            "uid": pm["uid"].removeprefix("ID:"),
            "body": body,
            "replies_to": sorted({int(x) for x in re.findall(r'>>(\d+)', body)}),
        })
    if not posts:
        raise RuntimeError("no posts found — 5ch markup changed or thread is gone")
    return {"title": title, "posts": posts}


def split_sentences(line):
    """One post line → sentence-sized chunks for coverage classification.
    Splits after sentence enders; a line without any stays whole (AA, URLs,
    fragments — all still tokenize fine)."""
    parts = re.split(f"(?<=[{SENTENCE_ENDERS}])", line)
    return [p.strip() for p in parts if p.strip()]
