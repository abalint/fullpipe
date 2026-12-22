"""What the media server holds that has never been ingested: the shows and
films of the library, for the "in the library, not curated" shelf on the
phone's Series page.

The library's own layout is the catalogue: `anime/`, `anime/retro/` and
`drama/` hold one folder per show, and a film is a single video — loose, or
alone in its folder. Read-only: this lists the mount and never writes there.

A walk of the share takes half a minute, so GET /series/library answers from
<work_dir>/holdings.json and a background thread refreshes it (`Kept`). The
manga folders (minutes to walk) are kept the same way for GET /manga/library.
Whether something is ingested is not part of the walk: it is taken off when
the list is served, so a new `/series ingest` shows at once.
"""
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tools import library as lib
from tools import series as series_tool
from tools._staging import read_json, write_json

ROOTS = (("anime", "anime"), ("anime/retro", "anime"), ("drama", "drama"))
STALE_SECS = 6 * 3600

_YEAR_RE = re.compile(r"\s*\(((?:19|20)\d{2})(?:\s*[-–]\s*\d{2,4})?\)\s*")
_BARE_YEAR_RE = re.compile(r"^(.+?)[ .]((?:19|20)\d{2})[ .)]")
_TAGS_RE = re.compile(r"\[[^\]]*\]|\((?:no_sub\w*|\d{3,4}p|x26[45]|japanese|jdrama)\)", re.I)


def title_of(name):
    """(title, year|None) from a folder or file name: release tags dropped,
    the year taken out ("Akagi (2015)" → "Akagi", 2015)."""
    name = _TAGS_RE.sub(" ", name)
    m = _YEAR_RE.search(name)
    if m and m.start():
        year, name = int(m.group(1)), f"{name[:m.start()]} {name[m.end():]}"
    else:
        m = _BARE_YEAR_RE.match(name)
        year = int(m.group(2)) if m else None
        if m:  # release name: everything past the year is encoding details
            name = m.group(1) if " " in m.group(1) else m.group(1).replace(".", " ")
    return re.sub(r"\s+", " ", name).strip(" -") or None, year


def _is_video(name):
    return not name.startswith(".") and os.path.splitext(name)[1].lower() in series_tool.VIDEO_EXTS


def _videos_under(path):
    return [os.path.join(d, f) for d, _, files in os.walk(path) for f in files if _is_video(f)]


def walk(cfg):
    """Every show and film: [{path, kind, videos: [path, …]}]. Raises OSError
    when the library is not mounted, so an absent share never reads as an
    empty one."""
    base = series_tool.series_cfg(cfg)["series_root"]
    if not os.path.isdir(base):
        raise OSError(f"library not mounted: {base}")
    roots = {os.path.join(base, r) for r, _ in ROOTS}
    found = []
    for rel, kind in ROOTS:
        root = os.path.join(base, rel)
        if not os.path.isdir(root):
            continue
        with os.scandir(root) as it:
            for e in it:
                if e.name.startswith(".") or e.path in roots:
                    continue
                if e.is_dir():
                    found.append((e.path, kind, True))
                elif _is_video(e.name):
                    found.append((e.path, kind, False))
    with ThreadPoolExecutor(max_workers=4) as ex:  # gentle on the Pi
        videos = list(ex.map(lambda f: _videos_under(f[0]) if f[2] else [f[0]], found))
    return [{"path": p, "kind": kind, "videos": v} for (p, kind, _), v in zip(found, videos) if v]


def not_ingested(cfg, entries):
    """The walk minus what the pipeline already has, as the phone lists it.
    A folder of several shows (terrace house) stays for the ones left.
    `episodes` counts video files, extras and double copies included."""
    old = lib.library_cfg(cfg)["legacy_roots"]
    taken = []
    for man in series_tool.list_series(cfg):
        d = str(man.get("remote_dir") or "").replace("\\", "/")
        for a, b in old.items():
            if d.startswith(a):
                d = b + d[len(a):]
        if d:
            taken.append(d.rstrip("/").casefold())  # the share ignores case; so do we
    out = []
    for e in entries:
        left = [v for v in e["videos"] if not any((v.casefold() + "/").startswith(t + "/") for t in taken)]
        if not left:
            continue
        name = os.path.basename(e["path"])
        title, year = title_of(name if e["path"] not in left else os.path.splitext(name)[0])
        out.append({"title": title or name, "year": year, "episodes": len(left),
                    "kind": "movie" if len(e["videos"]) == 1 else e["kind"]})
    out.sort(key=lambda x: x["title"].casefold())
    return out


class Kept:
    """A slow walk of the media server, kept on disk: whoever asks gets the
    last one at once, and an old or missing one is renewed behind them."""

    def __init__(self, cfg, name, walk):
        self.path = Path(cfg["work_dir"]).expanduser() / name
        self.walk = walk
        self.lock = threading.Lock()
        self.thread = None

    def get(self, refresh=False):
        """(entries, scanning)."""
        try:
            kept = read_json(self.path)
        except (OSError, ValueError):
            kept = {"at": 0, "entries": []}
        if refresh or time.time() - kept["at"] > STALE_SECS:
            self.refresh()
        return kept["entries"], bool(self.thread and self.thread.is_alive())

    def refresh(self):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            self.thread = threading.Thread(target=self._run, daemon=True, name=self.path.stem)
            self.thread.start()

    def _run(self):
        try:
            write_json(self.path, {"at": time.time(), "entries": self.walk()})
        except Exception as e:  # the share is off: keep the list we have
            print(f"library walk failed: {str(e)[:200]}")


def shows(cfg):
    return Kept(cfg, "holdings.json", lambda: walk(cfg))


def manga(cfg):
    from tools import manga as manga_tool
    return Kept(cfg, "holdings_manga.json", lambda: manga_tool.library(cfg))
