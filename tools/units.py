#!/usr/bin/env python3
"""units — proofed readings and word units for any text episode.

The segmenter's draft is right most of the time and wrong in ways no rule
can see: 今日 read こんにち, 開いて read ひらいて, 市 glossed as a market,
コロラド州立大 cut as コロラド州|立|大, a surname read character by character.
An agent that reads the line knows. This is the one place that knowledge is
kept, for every text kind — a news item, a manga volume, a 5ch page:

    <episode>/units.json     corrections keyed by SENTENCE TEXT, so they
                             survive anything that renumbers sentences (a
                             news re-add, a manga re-read) and are dropped
                             only when the text itself is gone

    tools.coverage           applies them to every token it writes
                             (`tokenizer(ep_dir)`), so the reader's ruby,
                             the popup, the known-word colouring and the
                             ledger's exposures all see the corrected units

The loop (UNITS.md is the agent's brief):

    python -m tools.units sheet EPISODE [--from N --to M]   the draft to proof
    python -m tools.units apply EPISODE ANSWERS.json        validate + store + coverage
    python -m tools.units status EPISODE                    how much is proofed

The sheet prints every sentence with the draft's units. Tokens the draft is
likely to have wrong are marked ‹idx.tok› — a word with more than one
dictionary reading, a name, a word the dictionary lacks, a counter after a
number, a run of single kanji — and each of those needs an answer; the
agent reads every line, not just the marks.

The answers file:

    {"episode_id": "news_20261129_x", "from": 0, "to": 57,
     "checks": {"1.7": "きょう", "4.2": "あい"},
     "fixes": [
       {"idx": 12, "text": "州立大", "units": [
          {"s": "州立", "r": "しゅうりつ", "l": "州立"},
          {"s": "大", "r": "だい", "l": "大"}]},
       {"idx": 3, "text": "小野寺", "units": [
          {"s": "小野寺", "r": "おのでら", "l": "小野寺", "kind": "name"}]}]}

`checks`: marked token → how its surface is read here (kana). `fixes`: a
stretch of the sentence re-cut — `units` must spell `text` exactly; each
unit has its surface `s`, reading `r` (of the surface, kana) and dictionary
form `l`; `kind` is "name" for a proper name and "function" for grammar
glue (neither is vocabulary). `nth` picks the occurrence when `text`
appears more than once in the sentence (1-based, default 1).

Answers for a sentence that is already proofed amend it: the new fixes
replace the earlier ones they overlap, the rest stand, and no mark has to
be answered again.

A correction is a patch over the draft's tokens. When the segmenter changes
and a patch no longer lines up with its token boundaries the patch is
skipped, the sentence counts as unproofed again, and `status` says so.
"""

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import lemma as L  # noqa: E402
from engine import numbers as N  # noqa: E402
from tools._staging import episode_dir, load_transcript, read_json, write_json  # noqa: E402

FILE = "units.json"
VERSION = 1
_KANA = re.compile(r"^[ぁ-ゖァ-ヺー・]+$")
_KINDS = {"name": ("名詞", "固有名詞"), "function": ("助詞", "*")}
_KANJI_NUM = set("一二三四五六七八九十数何幾")
IRREGULAR = ("来る", "来れる", "する", "為る")


class UnitsError(ValueError):
    pass


def hira(s):
    return L.kata_to_hira(s or "")


def has_kanji(s):
    return bool(L.HAS_KANJI.search(s or ""))


# --- the stored corrections -------------------------------------------------------

def load(ep_dir):
    p = Path(ep_dir) / FILE
    if not p.exists():
        return {"version": VERSION, "sentences": {}}
    doc = read_json(p)
    doc.setdefault("sentences", {})
    return doc


def _spans(tokens):
    out, pos = [], 0
    for t in tokens:
        out.append((pos, pos + len(t.surface)))
        pos += len(t.surface)
    return out


def _unit_token(unit, base):
    """A corrected unit → Token. `base`: the draft tokens it replaces."""
    s, lemma = unit["s"], unit.get("l") or unit["s"]
    reading = unit.get("r") or ""
    if unit.get("kind") in _KINDS:
        pos, pos2 = _KINDS[unit["kind"]]
        return L.Token(s, lemma, lemma, reading, pos, pos2)
    if len(base) == 1 and base[0].surface == s:
        b = base[0]
        return b._replace(lemma=lemma, reading=reading or b.reading,
                          normalized=b.normalized if lemma == b.lemma else lemma)
    alone = L.tokenize(s)
    if len(alone) == 1:
        a = alone[0]
        return L.Token(s, lemma, a.normalized if lemma == a.lemma else lemma,
                       reading, a.pos, a.pos2)
    verb = next((a for a in alone if a.pos in ("動詞", "形容詞")), None)
    if verb is not None and alone[-1].pos in ("動詞", "形容詞", "助動詞", "助詞"):
        return L.Token(s, lemma, lemma, reading, verb.pos, verb.pos2)
    return L.Token(s, lemma, lemma, reading, "名詞", "普通名詞")


def patch_tokens(tokens, patches):
    """(tokens with the patches applied, how many patches no longer fit).
    A patch replaces the whole draft tokens its span covers; one whose span
    cuts through a token (the segmenter changed under it) is skipped."""
    if not patches:
        return list(tokens), 0
    spans = _spans(tokens)
    starts = {a: i for i, (a, _) in enumerate(spans)}
    ends = {b: i for i, (_, b) in enumerate(spans)}
    text = "".join(t.surface for t in tokens)
    repl, stale = {}, 0
    for p in patches:
        a, b = p["start"], p["end"]
        if a not in starts or b not in ends or text[a:b] != "".join(u["s"] for u in p["units"]):
            stale += 1
            continue
        i, j = starts[a], ends[b] + 1
        if any(k in repl for k in range(i, j)):
            stale += 1
            continue
        base = tokens[i:j]
        repl[i] = [_unit_token(u, base) for u in p["units"]]
        for k in range(i + 1, j):
            repl[k] = None
    out = []
    for i, t in enumerate(tokens):
        if i not in repl:
            out.append(t)
        elif repl[i] is not None:
            out.extend(repl[i])
    return out, stale


def tokenizer(ep_dir):
    """text → tokens with this episode's corrections applied, or None when
    the episode has none (the caller falls back to the plain segmenter)."""
    sents = load(ep_dir)["sentences"]
    by_text = {t: e["patches"] for t, e in sents.items() if e.get("patches")}
    if not by_text:
        return None

    def tokenize(text):
        toks = L.tokenize(text)
        patches = by_text.get(text)
        return patch_tokens(toks, patches)[0] if patches else toks
    return tokenize


def status_of(ep_dir, transcript):
    """How much of the episode is proofed: a sentence counts when it was in
    a proofed range and every one of its patches still fits the draft."""
    sents = load(ep_dir)["sentences"]
    total = proofed = stale = patched = 0
    for s in transcript["sentences"]:
        total += 1
        e = sents.get(s["text"])
        if e is None:
            continue
        bad = patch_tokens(L.tokenize(s["text"]), e.get("patches") or [])[1]
        stale += bad
        patched += len(e.get("patches") or []) - bad
        if not bad:
            proofed += 1
    return {"sentences": total, "proofed_sentences": proofed,
            "proofed": bool(total) and proofed == total,
            "patches": patched, "stale_patches": stale}


# --- what the draft is likely to have wrong ----------------------------------------

class Dictionary:
    """The readings JMdict lists for a written form ({} without jmdict.db —
    then every kanji token is marked)."""

    def __init__(self, cfg):
        self.conn = None
        self.cache = {}
        try:
            from tools import jmdict
            p = jmdict.db_path(cfg).expanduser()
            if p.exists():
                self.conn = jmdict.open_db(p)
        except Exception:
            self.conn = None

    def readings(self, key):
        """The first reading of every entry that writes itself `key`,
        common first — one per WORD: an entry's other readings are the same
        word said another way (さむい/さぶい), not a different word. None
        when there is no dictionary, [] when no entry."""
        got = self.entries(key)
        if got is None:
            return None
        out = []
        for rs in got:
            if rs and rs[0] not in out:
                out.append(rs[0])
        return out

    def entries(self, key):
        """[[reading, …], …] per entry that writes itself `key`."""
        if self.conn is None:
            return None
        if key not in self.cache:
            rows = self.conn.execute(
                "SELECT e.data FROM keys k JOIN entries e ON e.id = k.id"
                " WHERE k.key = ? ORDER BY e.pri DESC, e.id", (key,)).fetchall()
            out = []
            for (data,) in rows:
                e = json.loads(data)
                if e["k"] and key not in e["k"]:
                    continue
                out.append([hira(r) for r in e["r"]])
            self.cache[key] = out
        return self.cache[key]


def reading_fits(entry_reading, lemma, surface, reading):
    """Does a dictionary reading of `lemma` agree with how `surface` is read
    in the line? Uninflected: the same kana. Inflected (開い ← 開く): the
    line's reading runs along the dictionary reading up to its last kana
    (あい ~ あく, not ひらく). Mirrored in the app (mobile gloss-popup.ts)."""
    R, r = hira(entry_reading), hira(reading)
    if not R or not r:
        return False
    if surface == lemma:
        return R == r
    if lemma in IRREGULAR:
        return False
    cp = 0
    for a, b in zip(R, r):
        if a != b:
            break
        cp += 1
    return cp >= max(1, len(R) - 1)


def flags(tokens, dic):
    """{token index: why} — the tokens an agent must answer for."""
    out = {}
    n = len(tokens)
    for i, t in enumerate(tokens):
        if not has_kanji(t.surface):
            continue
        if t.pos2 == "数詞":
            # 一粒 ひとつぶ, 一杯 いっぱい, 一日 ついたち: a kanji numeral and
            # what follows are usually one word the draft read in two pieces
            if t.surface in _KANJI_NUM and i + 1 < n and has_kanji(tokens[i + 1].surface):
                out[i] = "number word — one unit with what follows?"
            continue
        prev = tokens[i - 1] if i else None
        if t.pos2 == "固有名詞":
            out[i] = "name"
            continue
        if prev is not None and N.is_digit_numeral(prev.surface):
            _, ctr = N.read_pair(prev.surface, t.surface, hira(t.reading))
            # a counter the number rules read is settled, bar the two that
            # are a date or a span depending on the line
            if ctr is None or (t.surface == "日" and prev.surface.translate(N._FW) == "1"):
                out[i] = "counter"
            continue
        rs = dic.readings(t.lemma)
        if rs is None:
            out[i] = "check"
        elif not rs:
            if len(t.surface) > 1 or t.pos.startswith("名詞"):
                out[i] = "not in dictionary"
        elif len(rs) > 1:
            out[i] = "/".join(rs[:4])
        elif not reading_fits(rs[0], t.lemma, t.surface, t.reading) and t.lemma not in IRREGULAR:
            # one word, but the draft reads it some other way (今日 こんにち)
            out[i] = "/".join(dic.entries(t.lemma)[0][:4])
        if i not in out and len(t.surface) == 1:
            nxt = tokens[i + 1] if i + 1 < n else None
            if any(x is not None and len(x.surface) == 1 and has_kanji(x.surface)
                   for x in (prev, nxt)):
                out[i] = "run of single kanji"
    return out


# --- sheet ----------------------------------------------------------------------

def _show(t):
    s = t.surface
    if has_kanji(s) and t.reading:
        s += f"[{hira(t.reading)}]"
    if t.lemma and t.lemma != t.surface and t.pos not in ("補助記号", "空白"):
        s += f"<{t.lemma}"
    return s


def sheet(cfg, episode_id, lo=None, hi=None):
    """The draft to proof, as text, plus {mark id: draft reading}."""
    ep_dir = episode_dir(cfg, episode_id)
    transcript = load_transcript(cfg, episode_id)
    tok = tokenizer(ep_dir) or L.tokenize
    done = load(ep_dir)["sentences"]
    dic = Dictionary(cfg)
    lines, marks = [], {}
    sents = transcript["sentences"]
    lo = 0 if lo is None else lo
    hi = len(sents) - 1 if hi is None else min(hi, len(sents) - 1)
    for s in sents[lo:hi + 1]:
        toks = tok(s["text"])
        fl = {} if s["text"] in done else flags(toks, dic)
        parts = []
        for i, t in enumerate(toks):
            if not t.surface.strip():
                continue
            p = _show(t)
            if i in fl:
                mid = f"{s['idx']}.{i}"
                marks[mid] = hira(t.reading)
                p += f"‹{mid} {fl[i]}›"
            parts.append(p)
        lines.append(f"#{s['idx']}{' (proofed)' if s['text'] in done else ''}  {s['text']}")
        lines.append("    " + " ".join(parts))
    head = (f"episode {episode_id} — sentences {lo}–{hi} of {len(sents)}, "
            f"{len(marks)} marked tokens to answer")
    return "\n".join([head, ""] + lines) + "\n", marks


# --- apply ----------------------------------------------------------------------

def _find(text, piece, nth):
    pos = -1
    for _ in range(max(1, int(nth or 1))):
        pos = text.find(piece, pos + 1)
        if pos < 0:
            return -1
    return pos


def build_patches(sentences, answers, dic, tok=None, known_marks=True, done=None):
    """Answers → ({sentence text: [patch]}, problems). Nothing is written.
    A problem is a line the agent can act on; apply refuses while any stand."""
    tok = tok or L.tokenize
    by_idx = {int(s["idx"]): s for s in sentences}
    lo = int(answers.get("from", min(by_idx, default=0)))
    hi = int(answers.get("to", max(by_idx, default=-1)))
    problems, out = [], {}
    drafts = {}

    def draft(idx):
        if idx not in drafts:
            drafts[idx] = tok(by_idx[idx]["text"])
        return drafts[idx]

    per = {}  # idx -> [(start, end, units)]
    for f in answers.get("fixes") or []:
        try:
            idx = int(f["idx"])
            piece, units = f["text"], f["units"]
        except (KeyError, TypeError, ValueError):
            problems.append(f"fix needs idx, text and units: {json.dumps(f, ensure_ascii=False)}")
            continue
        if idx not in by_idx:
            problems.append(f"fix #{idx}: no such sentence")
            continue
        text = by_idx[idx]["text"]
        start = _find(text, piece, f.get("nth"))
        if start < 0:
            problems.append(f"fix #{idx}: “{piece}” is not in the sentence"
                            + (f" {f.get('nth')} times" if f.get("nth") else ""))
            continue
        if "".join(str(u.get("s", "")) for u in units) != piece:
            problems.append(f"fix #{idx} “{piece}”: the units' surfaces must spell the text exactly")
            continue
        bad = False
        for u in units:
            r = u.get("r") or ""
            if has_kanji(u["s"]) and not r:
                problems.append(f"fix #{idx} “{u['s']}”: a unit with kanji needs its reading")
                bad = True
            elif r and not _KANA.match(r):
                problems.append(f"fix #{idx} “{u['s']}”: reading “{r}” must be kana only")
                bad = True
            if u.get("kind") not in (None, "name", "function"):
                problems.append(f"fix #{idx} “{u['s']}”: kind is name, function or absent")
                bad = True
        if bad:
            continue
        end = start + len(piece)
        spans = _spans(draft(idx))
        a = max((x for x, _ in spans if x <= start), default=0)
        b = min((y for _, y in spans if y >= end), default=len(text))
        if (a, b) != (start, end):
            problems.append(
                f"fix #{idx} “{piece}”: cuts through a draft unit — cover whole units "
                f"(“{text[a:b]}”)")
            continue
        clean = [{k: u[k] for k in ("s", "r", "l", "kind") if u.get(k)} for u in units]
        for u in clean:
            u.setdefault("l", u["s"])
            if u.get("r"):
                u["r"] = hira(u["r"])
        per.setdefault(idx, []).append((start, end, clean))

    answered = set()
    for mid, reading in (answers.get("checks") or {}).items():
        try:
            idx, ti = (int(x) for x in str(mid).split("."))
            t = draft(idx)[ti]
        except (ValueError, KeyError, IndexError):
            problems.append(f"check {mid}: no such marked token")
            continue
        answered.add((idx, ti))
        reading = hira(str(reading or "").strip())
        if not reading or not _KANA.match(reading):
            problems.append(f"check {mid} “{t.surface}”: the reading must be kana")
            continue
        start, end = _spans(draft(idx))[ti]
        if any(a < end and start < b for a, b, _ in per.get(idx, [])):
            continue  # a fix already re-cuts this stretch
        if reading != hira(t.reading):
            per.setdefault(idx, []).append(
                (start, end, [{"s": t.surface, "r": reading, "l": t.lemma}]))

    for idx in range(lo, hi + 1):
        if idx not in by_idx:
            continue
        fixes = sorted(per.get(idx, []))
        for (a1, b1, _), (a2, b2, _) in zip(fixes, fixes[1:]):
            if a2 < b1:
                problems.append(f"#{idx}: two fixes overlap at “{by_idx[idx]['text'][a2:b1]}”")
        prior = (done or {}).get(by_idx[idx]["text"])
        if prior is not None:
            # proofed before: this is an amendment — the new fixes replace
            # the old ones they overlap, the rest stand, no mark is re-asked
            keep = [(p["start"], p["end"], p["units"]) for p in prior.get("patches") or []
                    if not any(a < p["end"] and p["start"] < b for a, b, _ in fixes)]
            fixes = sorted(keep + fixes)
        elif known_marks:
            spans = _spans(draft(idx))
            for ti, why in flags(draft(idx), dic).items():
                a, b = spans[ti]
                if (idx, ti) in answered or any(x < b and a < y for x, y, _ in fixes):
                    continue
                problems.append(f"#{idx}: marked token {idx}.{ti} “{draft(idx)[ti].surface}” "
                                f"({why}) has no answer")
        out[by_idx[idx]["text"]] = [{"start": a, "end": b, "units": u} for a, b, u in fixes]
    for idx in per:
        if not lo <= idx <= hi:
            problems.append(f"#{idx}: outside the answered range {lo}–{hi}")
    return out, problems


def apply(cfg, episode_id, answers, log=print, rerun=True):
    """Validate the answers, merge them into units.json, re-run coverage.
    Raises UnitsError listing every problem; nothing is stored then."""
    if answers.get("episode_id") not in (None, episode_id):
        raise UnitsError(f"answers are for {answers.get('episode_id')!r}, not {episode_id!r}")
    ep_dir = episode_dir(cfg, episode_id)
    # agents proof ranges of one volume in parallel: one apply at a time
    # per episode, or the later write drops the earlier one's sentences
    import fcntl
    with open(ep_dir / (FILE + ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _apply(cfg, episode_id, ep_dir, answers, log, rerun)


def _apply(cfg, episode_id, ep_dir, answers, log, rerun):
    transcript = load_transcript(cfg, episode_id)
    doc = load(ep_dir)
    # a sentence proofed before is re-proofed against the plain draft
    patches, problems = build_patches(transcript["sentences"], answers, Dictionary(cfg),
                                      done=doc["sentences"])
    if problems:
        raise UnitsError("\n".join(problems))
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    live = {s["text"] for s in transcript["sentences"]}
    sents = {t: e for t, e in doc["sentences"].items() if t in live}
    for text, ps in patches.items():
        sents[text] = {"patches": ps, "at": now}
    doc.update(version=VERSION, sentences=sents, updated_at=now)
    write_json(ep_dir / FILE, doc)
    st = status_of(ep_dir, transcript)
    if rerun:
        from tools.coverage import run_coverage
        run_coverage(cfg, episode_id)
        _republished(cfg, episode_id, st, now)
    log(f"{episode_id}: {st['proofed_sentences']}/{st['sentences']} sentences proofed, "
        f"{st['patches']} corrections" + ("" if st["proofed"] else " — NOT complete"))
    return st


def _republished(cfg, episode_id, st, now):
    """Tell the kind's own listing the item changed, so the phone refetches."""
    from tools import news
    if news.is_news_id(episode_id):
        news.mark_proofed(cfg, episode_id, st["proofed"], now)


def status(cfg, episode_id):
    return status_of(episode_dir(cfg, episode_id), load_transcript(cfg, episode_id))


def main(argv=None):
    from lib_config import load_config
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("sheet", help="print the draft to proof")
    p.add_argument("episode_id")
    p.add_argument("--from", dest="lo", type=int)
    p.add_argument("--to", dest="hi", type=int)
    p.add_argument("--out", help="write the sheet here instead of stdout")
    p = sub.add_parser("apply", help="store an answers file and re-run coverage")
    p.add_argument("episode_id")
    p.add_argument("answers")
    p = sub.add_parser("status")
    p.add_argument("episode_id", nargs="+")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    if args.cmd == "sheet":
        text, marks = sheet(cfg, args.episode_id, args.lo, args.hi)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"{args.out}: {len(marks)} marked tokens")
        else:
            sys.stdout.write(text)
    elif args.cmd == "apply":
        try:
            apply(cfg, args.episode_id, read_json(Path(args.answers)))
        except UnitsError as e:
            print(f"not applied — fix these and run apply again:\n{e}", file=sys.stderr)
            return 1
    else:
        for ep in args.episode_id:
            print(json.dumps({"episode_id": ep, **status(cfg, ep)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
