"""The list a word is on — one value on the word's own row.

Every word sits on exactly one list, `lemmas.list` (grammar patterns:
`grammar_points.list`), and a word with no row is unknown:

  known        you know it (your ✓ / an import), or a spelling variant of a
               word you know (センパイ through 先輩) that you have not marked
  confirm      "think you know" — blue
  interest     "want to know" ★ — purple
  should_know  one of the most frequent words not on a list above — green
  unknown      everything else

Everything that colours a word reads this column. The evidence log is the
history behind it and is never read to decide a colour. The facts the value
is worked out from sit beside it on the row (status, confirm_candidate,
starred, rejected, and the variant keys), so moving one word touches that
word, its spelling variants and the should-know window: milliseconds.

`ledger_meta.list_rev` goes up whenever any list value changes. Triggers do
it, so no writer can forget; the phone compares it to know its copy is stale.
"""
import re

LISTS = ("known", "confirm", "interest", "should_know", "unknown")
SHOULD_KNOW_WINDOW = 100
_CHUNK = 500

# Frequency-table rows that aren't vocabulary: laughter / filler transcribed
# as tokens (ハハハ, フフッ, う~ん) and truncated fragments (ちょっ). Kept in
# the corpus ranks — they are genuinely frequent — but never worth painting.
NOT_VOCAB_RE = re.compile(r"[~〜]|[っッ]$")
NOT_VOCAB_POS = frozenset(("感動詞",))

_LEMMA_COLS = (
    ("list", "TEXT NOT NULL DEFAULT 'unknown'"),
    ("starred", "INTEGER NOT NULL DEFAULT 0"),    # ★'d at some point
    ("rejected", "INTEGER NOT NULL DEFAULT 0"),   # a ✗ stands: variants can't make it known
    # variant keys, filled once per word (NULL = not computed yet)
    ("base", "TEXT"), ("norm", "TEXT"), ("stem", "TEXT"), ("base_stem", "TEXT"),
)
_GRAMMAR_COLS = _LEMMA_COLS[:3]


def ensure_schema(conn):
    """Additive and idempotent; called by open_db on every connection."""
    for table, cols in (("lemmas", _LEMMA_COLS), ("grammar_points", _GRAMMAR_COLS)):
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col, decl in cols:
            if col not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'trg_grammar_points_list_del'").fetchone():
        return
    conn.execute("CREATE TABLE IF NOT EXISTS ledger_meta (key TEXT PRIMARY KEY, value INTEGER NOT NULL)")
    conn.execute("INSERT OR IGNORE INTO ledger_meta VALUES ('list_rev', 1)")
    for col in ("list", "base", "norm", "stem", "base_stem"):
        conn.execute(f"CREATE INDEX IF NOT EXISTS idx_lemmas_{col} ON lemmas({col})")
    bump = "UPDATE ledger_meta SET value = value + 1 WHERE key = 'list_rev'"
    for table in ("lemmas", "grammar_points"):
        for name, when in (
                ("upd", f"AFTER UPDATE OF list ON {table} WHEN OLD.list IS NOT NEW.list"),
                ("ins", f"AFTER INSERT ON {table} WHEN NEW.list != 'unknown'"),
                ("del", f"AFTER DELETE ON {table} WHEN OLD.list != 'unknown'")):
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS trg_{table}_list_{name} {when} "
                         f"BEGIN {bump}; END")


def chunks(items):
    items = list(items)
    for i in range(0, len(items), _CHUNK):
        part = items[i:i + _CHUNK]
        yield part, ",".join("?" * len(part))


def rev(conn):
    return conn.execute("SELECT value FROM ledger_meta WHERE key = 'list_rev'").fetchone()[0]


def on_list(conn, name, kind="word"):
    """The items on one list, as a set."""
    if kind == "grammar":
        return {r[0] for r in conn.execute(
            "SELECT pattern FROM grammar_points WHERE list = ?", (name,))}
    return {r[0] for r in conn.execute(
        "SELECT lemma FROM lemmas WHERE list = ? AND kind = ?", (name, kind))}


def snapshot(conn):
    """{rev, words, phrases, grammar} — each {item: list} for every item not
    on `unknown` (absent = unknown). What GET /words sends the phone."""
    # rev first: a change landing in between makes the copy look older than
    # it is (fetched again), never newer
    out = {"rev": rev(conn), "words": {}, "phrases": {}, "grammar": {}}
    for lemma, kind, name in conn.execute(
            "SELECT lemma, kind, list FROM lemmas WHERE list != 'unknown'"):
        out["phrases" if kind == "phrase" else "words"][lemma] = name
    out["grammar"] = {r[0]: r[1] for r in conn.execute(
        "SELECT pattern, list FROM grammar_points WHERE list != 'unknown'")}
    return out


# --- the rule ------------------------------------------------------------------

def list_of(status, confirm_candidate, starred, rejected, in_window=False, variant_known=False):
    """The one place the list is decided. First match wins."""
    if status == "known":
        return "known"
    if confirm_candidate:
        return "confirm"
    if starred:
        return "interest"
    if in_window:
        return "should_know"
    if variant_known and not rejected:
        return "known"
    return "unknown"


# --- spelling variants -----------------------------------------------------------

def _variant_keys(lemma):
    """(base, norm, stem, base_stem) — the keys engine.lemma.KnownSet matches
    variants on. base / norm only for a single-token word."""
    from engine.lemma import extract_kanji_stem, tokenize
    toks = tokenize(lemma)
    base, norm = (toks[0].lemma, toks[0].normalized or "") if len(toks) == 1 else ("", "")
    return base, norm, extract_kanji_stem(lemma), extract_kanji_stem(base) if base else ""


def _fill_variant_keys(conn, lemmas=None):
    if lemmas is None:
        todo = [r[0] for r in conn.execute(
            "SELECT lemma FROM lemmas WHERE norm IS NULL AND kind = 'word'")]
    else:
        todo = [r[0] for part, q in chunks(lemmas) for r in conn.execute(
            f"SELECT lemma FROM lemmas WHERE norm IS NULL AND kind = 'word' AND lemma IN ({q})", part)]
    rows = [(*_variant_keys(w), w) for w in todo]  # outside the write lock
    conn.executemany(
        "UPDATE lemmas SET base = ?, norm = ?, stem = ?, base_stem = ? WHERE lemma = ?", rows)


def _known_keys(conn, where="", args=()):
    """(bases, norms, stems) over the words known in their own right."""
    bases, norms, stems = set(), set(), set()
    for b, n, s, bs in conn.execute(
            "SELECT base, norm, stem, base_stem FROM lemmas "
            f"WHERE status = 'known' AND kind = 'word' {where}", args):
        bases.add(b), norms.add(n), stems.add(s), stems.add(bs)
    for s in (bases, norms, stems):
        s.discard(""), s.discard(None)
    return bases, norms, stems


def _family(conn, lemmas):
    """`lemmas` plus every word a change to one of them can make, or stop
    being, known as a variant."""
    out, keys = set(lemmas), {"base": set(), "norm": set(), "stem": set()}
    for part, q in chunks(lemmas):
        for b, n, s, bs in conn.execute(
                f"SELECT base, norm, stem, base_stem FROM lemmas WHERE lemma IN ({q})", part):
            keys["base"].add(b), keys["norm"].add(n), keys["stem"].update((s, bs))
    for col, vals in (("lemma", keys["base"]), ("norm", keys["norm"]), ("stem", keys["stem"])):
        for part, q in chunks(v for v in vals if v):
            out.update(r[0] for r in conn.execute(
                f"SELECT lemma FROM lemmas WHERE kind = 'word' AND {col} IN ({q})", part))
    return out


# --- should know -------------------------------------------------------------------

def should_know_window(conn, n=None):
    """The n most frequent corpus words (show-penetration ranks, not the
    Leeds fallback) that are not known, blue or ★, most frequent first. As
    words leave, the next ranks move in."""
    n = SHOULD_KNOW_WINDOW if n is None else n
    out = []
    for lemma, pos in conn.execute(
            """SELECT f.lemma, l.pos FROM freq f LEFT JOIN lemmas l ON l.lemma = f.lemma
               WHERE f.source = 'show_graph' AND COALESCE(l.status, 'unknown') != 'known'
                 AND COALESCE(l.confirm_candidate, 0) = 0 AND COALESCE(l.starred, 0) = 0
               ORDER BY f.rank"""):
        if len(out) >= n:
            break
        if pos not in NOT_VOCAB_POS and not NOT_VOCAB_RE.search(lemma):
            out.append(lemma)
    return out


# --- keeping the column right ---------------------------------------------------------

def refresh(conn, keys=None, ts=None):
    """Bring `list` in line with the facts on the rows: for `keys` (words /
    phrases / patterns whose facts just changed) and whatever they pull along,
    or for everything. Does not commit. Returns how many values changed."""
    window = should_know_window(conn)
    in_window = set(window)
    listed = {r[0] for r in conn.execute("SELECT lemma FROM lemmas WHERE list = 'should_know'")}
    # a frequent word never met yet has no row; it needs one to be on a list
    if in_window - listed:
        conn.executemany(
            "INSERT OR IGNORE INTO lemmas (lemma, kind, freq_rank, updated_at) "
            "SELECT lemma, 'word', rank, ? FROM freq WHERE lemma = ?",
            [(ts or "", w) for w in in_window - listed])
    sel = ("SELECT lemma, kind, status, confirm_candidate, starred, rejected, list, "
           "base, norm, stem FROM lemmas")
    if keys is None:
        _fill_variant_keys(conn)
        rows = conn.execute(sel).fetchall()
        patterns = conn.execute(
            "SELECT pattern, status, confirm_candidate, starred, rejected, list FROM grammar_points").fetchall()
        bases, norms, stems = _known_keys(conn)
    else:
        keys = set(keys)
        touched = keys | (in_window ^ listed)
        _fill_variant_keys(conn, touched)
        touched = _family(conn, touched)
        rows = [r for part, q in chunks(touched)
                for r in conn.execute(f"{sel} WHERE lemma IN ({q})", part)]
        patterns = [r for part, q in chunks(keys) for r in conn.execute(
            "SELECT pattern, status, confirm_candidate, starred, rejected, list "
            f"FROM grammar_points WHERE pattern IN ({q})", part)]
        bases, norms, stems = set(), set(), set()
        for cols, vals in ((("base",), {r[0] for r in rows}), (("norm",), {r[8] for r in rows}),
                           (("stem", "base_stem"), {r[9] for r in rows})):
            for col in cols:
                for part, q in chunks(v for v in vals if v):
                    b, n, s = _known_keys(conn, f"AND {col} IN ({q})", part)
                    bases |= b
                    norms |= n
                    stems |= s
    changed = []
    for lemma, kind, status, cc, star, rej, now, _b, norm, stem in rows:
        word = kind == "word"
        variant = word and (lemma in bases or norm in norms or stem in stems)
        want = list_of(status, cc, star, rej, word and lemma in in_window, variant)
        if want != now:
            changed.append((want, lemma))
    conn.executemany("UPDATE lemmas SET list = ? WHERE lemma = ?", changed)
    gchanged = [(want, r[0]) for r in patterns
                if (want := list_of(r[1], r[2], r[3], r[4])) != r[5]]
    conn.executemany("UPDATE grammar_points SET list = ? WHERE pattern = ?", gchanged)
    return len(changed) + len(gchanged)
