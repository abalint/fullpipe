"""A picture per series for the phone's Series page: one representative frame
of its first episode, cut from our own 480p copy.

Names alone do not tell forty dramas apart, so the page shows a picture beside
each. The server cuts it the first time the phone asks (GET
/series/<slug>/poster, about a second) and keeps it under
<work_dir>/series_posters/. Nothing is written when the video cannot be
reached (the share is off): the next request simply tries again.
"""
import os
import re
import subprocess
import threading
from pathlib import Path

from tools import library as lib
from tools import manga as manga_tool
from tools import series as series_tool
from tools._staging import episode_dir, video_file

WIDTH = 480
AT = 0.3        # past the cold open and the titles
SPAN = 200      # frames ffmpeg's `thumbnail` picks the most typical one from
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_cutting = threading.Lock()  # one ffmpeg at a time; a page asks for dozens at once


def poster_path(cfg, slug):
    return Path(cfg["work_dir"]).expanduser() / "series_posters" / f"{slug}.jpg"


def grab(cfg, slug):
    """Path of the series' picture, cutting it if need be; None when there is
    no such series or no episode's video can be reached."""
    if not _SLUG_RE.match(slug):
        return None
    out = poster_path(cfg, slug)
    if out.is_file():
        return out
    with _cutting:
        if out.is_file():  # cut while we waited
            return out
        try:
            episodes = series_tool.load_manifest(cfg, slug)["episodes"]
        except FileNotFoundError:
            return None
        for ep in sorted(episodes, key=lambda e: e["ep_no"])[:3]:
            video = video_file(cfg, ep["id"])
            if video and _cut(video, (ep.get("duration") or 0) * AT, out):
                return out
    return None


def _first_page(folder):
    try:
        names = [n for n in os.listdir(folder)
                 if not n.startswith(".") and lib.suffix_of(n) in manga_tool.IMAGE_EXTS]
    except OSError:
        return None
    return Path(folder) / min(names, key=manga_tool.natural_key) if names else None


def manga_cover(cfg, slug, library):
    """Path of a manga's cover: the first page of its first volume, from our
    own copy when ingested, else off the media server (`library()` → the kept
    walk). None when neither can be read."""
    if not _SLUG_RE.match(slug):
        return None
    out = poster_path(cfg, slug).parent / "manga" / f"{slug}.jpg"
    if out.is_file():
        return out
    with _cutting:
        if out.is_file():
            return out
        folders = []
        try:
            for v in manga_tool.load_manifest(cfg, slug)["volumes"][:2]:
                folders += [episode_dir(cfg, v["id"]) / "pages",
                            manga_tool.resolve_series_dir(cfg, v["remote_dir"])]
        except FileNotFoundError:
            pass
        folders += [v["remote_dir"] for e in library() if e["slug"] == slug for v in e["volumes"]]
        for folder in folders[:4]:
            page = _first_page(folder)
            if page and _shrink(page, out):
                return out
    return None


def _shrink(page, out):
    from PIL import Image
    try:
        with Image.open(page) as im:
            im = im.convert("RGB")
            im.thumbnail((WIDTH, WIDTH * 2))
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".part.jpg")
            im.save(tmp, "JPEG", quality=82)
        os.replace(tmp, out)
        return True
    except (OSError, ValueError):
        return False


def _cut(video, at, out):
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".part.jpg")
    try:
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.1f}", "-i", str(video),
             "-vf", f"thumbnail={SPAN},scale={WIDTH}:-2", "-frames:v", "1", str(tmp)],
            capture_output=True, timeout=30)
        if r.returncode != 0 or not tmp.is_file() or not tmp.stat().st_size:
            return False
        os.replace(tmp, out)
        return True
    except (OSError, subprocess.TimeoutExpired):
        return False
    finally:
        tmp.unlink(missing_ok=True)
