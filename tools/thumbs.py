"""Pictures for front-page items — the phone's home-screen feed shows a card
per story, and a card wants a picture.

A news item is text; its sources have the pictures. For each item this
looks, in order, at the picture the article names itself (`image`, the
curator's pick), the broadcaster clip attached to it (YouTube's own
thumbnail), the native article it passes through (`origin.url`) and the
sources it was written from, and keeps the first page's `og:image`, scaled
to a small JPEG beside the item: `<episode_dir>/thumb.jpg`. A story nothing
yields a picture for gets `thumb.none`, so it is asked once, not on every
request; a source that could not be reached at all leaves nothing behind and
is tried again later.

    python -m tools.thumbs warm [--date YYYY-MM-DD]   # every item of an edition
    python -m tools.thumbs show <episode_id>

Publishing grabs it: `tools.news add` (and `attach`, for the clip's
thumbnail) call `grab`. The server only reports and serves — GET /frontpage
stamps each item `image` (true · false · null = not looked yet) and, for
editions published before this existed, looks in the background; GET
/thumb/<id> serves the file.
"""
import argparse
import io
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from pathlib import Path
from urllib.parse import urljoin

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools._staging import episode_dir, read_json  # noqa: E402

WIDTH = 640  # the feed's cards are at most ~350 dp wide
MIN_W, MIN_H = 200, 120  # smaller is a logo or an icon, not a picture
MAX_HTML = 600_000
MAX_IMAGE = 12_000_000
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

_META_RE = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR_RE = re.compile(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_IMAGE_KEYS = ("og:image:secure_url", "og:image", "og:image:url", "twitter:image",
               "twitter:image:src")
# a site's stand-in for "this page has no picture": its logo on a flat card
_GENERIC_RE = re.compile(r"ogp?[_-]?default|default[_-]?og|[_/-]logo|logo[_.-]|no[_-]?image|"
                         r"placeholder|favicon|apple-touch-icon", re.I)
FLAT_SHARE = 0.5  # one colour over half the picture = a logo / a text card
_YT_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def thumb_path(cfg, episode_id):
    return episode_dir(cfg, episode_id) / "thumb.jpg"


def _none_path(cfg, episode_id):
    return episode_dir(cfg, episode_id) / "thumb.none"


def state(cfg, episode_id):
    """True: there is a picture · False: looked, there is none · None: not looked."""
    if thumb_path(cfg, episode_id).is_file():
        return True
    if _none_path(cfg, episode_id).exists():
        return False
    return None


def page_image(html, base_url):
    """The page's share picture (og:image, else twitter:image), absolute."""
    found = {}
    for tag in _META_RE.findall(html):
        attrs = {k.lower(): unescape(a or b) for k, a, b in _ATTR_RE.findall(tag)}
        key = (attrs.get("property") or attrs.get("name") or "").lower()
        if key in _IMAGE_KEYS and attrs.get("content", "").strip():
            found.setdefault(key, attrs["content"].strip())
    for key in _IMAGE_KEYS:
        if key in found:
            return urljoin(base_url, found[key])
    return None


def candidates(doc):
    """Where an item's picture may come from, best first: ("image", url) is a
    picture itself, ("page", url) a page to read the share picture off."""
    out = []
    if re.match(r"https?://", str(doc.get("image") or "")):
        out.append(("image", doc["image"]))
    video = str(doc.get("video") or "")
    vid = video[3:] if video.startswith("yt_") else video
    if _YT_RE.match(vid):
        out.append(("image", f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg"))
    urls = [(doc.get("origin") or {}).get("url")]
    urls += [(s or {}).get("url") for s in doc.get("sources") or []]
    seen = set()
    for u in urls:
        if not u or u in seen or not re.match(r"https?://", u):
            continue
        seen.add(u)
        out.append(("page", u))
    return out[:6]


class Unreachable(Exception):
    """The network (not the page) failed — worth another try later."""


def _get(url, limit):
    import requests
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "ja,en;q=0.8"},
                         timeout=(5, 10), stream=True)
    except requests.RequestException as e:
        raise Unreachable(str(e))
    try:
        if r.status_code != 200:
            return None, ""
        body = b""
        for chunk in r.iter_content(65536):
            body += chunk
            if len(body) >= limit:
                break
        return body, r.headers.get("Content-Type", "")
    except requests.RequestException as e:
        raise Unreachable(str(e))
    finally:
        r.close()


def to_jpeg(data):
    """Any picture → a JPEG at most WIDTH wide; None when it is too small to
    be one (a logo) or not a picture at all."""
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:
        return None
    if im.width < MIN_W or im.height < MIN_H:
        return None
    if im.mode in ("RGBA", "LA", "P"):
        rgba = im.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.split()[-1])
        im = flat
    else:
        im = im.convert("RGB")
    if is_flat(im):
        return None
    if im.width > WIDTH:
        im = im.resize((WIDTH, round(im.height * WIDTH / im.width)), Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=80, optimize=True)
    return out.getvalue()


def is_flat(im):
    """A logo on a plain background, or a card of text — not a picture of
    anything: one colour (coarsely) covers most of it."""
    small = im.resize((64, 36)).quantize(16)
    top = max(n for n, _ in small.getcolors())
    return top / (64 * 36) > FLAT_SHARE


def ensure(cfg, episode_id, get=_get):
    """Find and store the item's picture. Returns its path, or None."""
    st = state(cfg, episode_id)
    if st is not None:
        return thumb_path(cfg, episode_id) if st else None
    doc_path = episode_dir(cfg, episode_id) / "news.json"
    if not doc_path.exists():
        return None
    unreachable = False
    for kind, url in candidates(read_json(doc_path)):
        try:
            image_url = url
            if kind == "page":
                body, ctype = get(url, MAX_HTML)
                if not body or "html" not in ctype.lower():
                    continue
                image_url = page_image(body.decode("utf-8", "replace"), url)
                if not image_url or _GENERIC_RE.search(image_url):
                    continue
            data, _ = get(image_url, MAX_IMAGE)
            jpeg = to_jpeg(data) if data else None
        except Unreachable:
            unreachable = True
            continue
        if jpeg:
            tmp = thumb_path(cfg, episode_id).with_suffix(".tmp")
            tmp.write_bytes(jpeg)
            tmp.replace(thumb_path(cfg, episode_id))
            _src_path(cfg, episode_id).write_text(url)
            return thumb_path(cfg, episode_id)
    if not unreachable:
        _none_path(cfg, episode_id).write_text("")
    return None


def _src_path(cfg, episode_id):
    return episode_dir(cfg, episode_id) / "thumb.src"


def grab(cfg, episode_id, get=_get):
    """The publishing step: look for the item's picture now. Unlike `ensure`
    this looks again where an earlier look found nothing (a re-add may have
    new sources, an attach brings a clip), and replaces the picture when the
    article now names a different one itself. Returns True · False."""
    doc_path = episode_dir(cfg, episode_id) / "news.json"
    if not doc_path.exists():
        return False
    _none_path(cfg, episode_id).unlink(missing_ok=True)
    named = str(read_json(doc_path).get("image") or "")
    src = _src_path(cfg, episode_id)
    if named and thumb_path(cfg, episode_id).is_file() \
            and (src.read_text() if src.exists() else "") != named:
        thumb_path(cfg, episode_id).unlink()
    return ensure(cfg, episode_id, get=get) is not None


_warm_lock = threading.Lock()
_warming = set()


def warm(cfg, episode_ids, wait=False, workers=4):
    """Look for the pictures of every item not looked at yet — in the
    background unless `wait`. An id already being fetched is not started twice."""
    with _warm_lock:
        todo = [i for i in episode_ids if i not in _warming and state(cfg, i) is None]
        _warming.update(todo)
    if not todo:
        return None

    def one(i):
        try:
            ensure(cfg, i)
        except Exception:
            pass  # one bad page must not stop the rest
        finally:
            with _warm_lock:
                _warming.discard(i)

    def run():
        with ThreadPoolExecutor(workers) as pool:
            list(pool.map(one, todo))

    if wait:
        run()
        return None
    t = threading.Thread(target=run, name="thumbs-warm", daemon=True)
    t.start()
    return t


def main(argv=None):
    from lib_config import load_config
    from tools import news

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("warm")
    w.add_argument("--date")
    w.add_argument("--again", action="store_true",
                   help="look afresh for every item (after the rules changed)")
    s = sub.add_parser("show")
    s.add_argument("episode_id")
    args = ap.parse_args(argv)
    cfg = load_config()
    if args.cmd == "show":
        print(ensure(cfg, args.episode_id) or "no picture")
        return 0
    day = args.date or news.latest_edition_date(cfg)
    if not day:
        print("no edition yet")
        return 0
    ids = [it["id"] for it in news.load_edition(cfg, day)["items"]]
    if args.again:
        for i in ids:
            for p in (thumb_path(cfg, i), _none_path(cfg, i), _src_path(cfg, i)):
                p.unlink(missing_ok=True)
    warm(cfg, ids, wait=True)
    have = sum(1 for i in ids if state(cfg, i))
    print(f"{day}: {have}/{len(ids)} items have a picture")
    return 0


if __name__ == "__main__":
    sys.exit(main())
