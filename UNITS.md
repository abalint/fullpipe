# Readings and word units — one proof layer for every text kind

What the reader shows over a word (its furigana), what a tap opens (the
word, its reading, its meaning) and what the ledger counts all come from
the same tokens. The segmenter's draft of those tokens is wrong in ways
only a reader of the line can see. This is the shared fix, used the same
way by news items, manga volumes and 5ch pages.

## The parts

| Part | Where | What it does |
|---|---|---|
| Numbers | `engine/numbers.py`, applied inside `engine.lemma.tokenize` | Digit numerals read as numbers, the counter bent to match: 29日 にじゅうく\|にち, 20日 はつ\|か, 2つ ふた\|つ, 3本 さん\|ぼん, 4時 よ\|じ. Every kind, no agent. |
| Proof layer | `tools/units.py`, `<episode>/units.json` | An agent's corrections, keyed by **sentence text**: a reading (今日 → きょう), or a stretch re-cut into the words a reader sees (コロラド州\|立\|大 → コロラド\|州立\|大). `tools.coverage` applies them to every token it writes. |
| Entry choice | `tools/jmdict.lookup_many(seen=…)`, mobile `readings.ts` | A written form is often several words (市 し / いち, 開く あく / ひらく). The entry that agrees with the line's reading leads the popup, and its reading is the one shown. |

Corrections are patches over the draft, not a second parse: when the
segmenter is replaced, patches that still line up keep working, the rest
are skipped and their sentences count as unproofed again
(`tools.units status`).

## Where it runs

- `/newsroom` — every item, after `tools.news add` (Step 6.5). The edition
  row carries `proofed`; `tools.news unproofed DAY` is the worklist.
- `/manga read` — after `read-apply`, in sentence ranges.
- Anything else with a `transcript.json` — same three commands.

```sh
$PY -m tools.units sheet  EPISODE [--from N --to M] [--out FILE]
$PY -m tools.units apply  EPISODE ANSWERS.json
$PY -m tools.units status EPISODE [EPISODE …]
```

---

# The brief — instructions for a proofing agent

You are checking how a Japanese text was cut into words and how each word
is read. A learner taps these words: the reading you leave is the furigana
they see, and the dictionary form you leave is the word the app looks up
and counts as met. Wrong furigana teaches a wrong reading. Be exact.

## What you get

`tools.units sheet` prints each sentence, then the draft's units:

```
#15  2601 W. 7th Ave. にある市の建物でも、24時間使えるシェルターが開いている。
    2601 W . 7th Ave<AVE . に ある 市[し]‹15.12 いち/し› の 建物[たてもの] で も 、 24 時間[じかん] 使える[つかえる] シェルター が 開い[ひらい]<開く‹15.23 あく/ひらく› て いる 。
```

- `表面[よみ]` — a unit and how the draft reads **that surface** (kanji
  units only). `<辞書形` follows when the dictionary form differs.
- `‹15.23 あく/ひらく›` — a **mark**: the draft may well be wrong here (the
  word has several readings, is a name, is missing from the dictionary,
  follows a number, or sits in a run of single kanji). **Every mark needs
  an answer.** The text after the id is why it was marked, not a menu —
  the right reading may be none of them.

## What you write

One JSON file per episode (or per sentence range you were given):

```json
{"episode_id": "news_20261129_denver-cold-shelter-1129", "from": 0, "to": 16,
 "checks": {"15.12": "し", "15.23": "あい"},
 "fixes": [
   {"idx": 4, "text": "コロラド州立大", "units": [
      {"s": "コロラド", "r": "ころらど", "l": "コロラド", "kind": "name"},
      {"s": "州立", "r": "しゅうりつ", "l": "州立"},
      {"s": "大", "r": "だい", "l": "大"}]}
 ]}
```

- **`checks`** — mark id → the reading of that unit's surface **in this
  sentence**, hiragana. Answer every mark, including the ones the draft
  got right (repeat the draft's reading).
- **`fixes`** — anything else that is wrong, marked or not: a stretch of
  the sentence (`text`, exactly as printed; `nth` if it occurs more than
  once in the sentence, 1-based) re-cut into `units`. The units' `s`
  joined must equal `text`. Each unit: `s` surface, `r` reading of the
  surface in hiragana (required when it has kanji), `l` dictionary form,
  and `kind`: `"name"` for a proper name (person, place, organisation,
  product, title), `"function"` for grammar glue (a particle, a copula).
  Leave `kind` out for ordinary words. A fix must cover whole draft units;
  the tool tells you the stretch to cover if yours cuts through one. A fix
  over a marked unit answers its mark — leave that mark out of `checks`.

To amend a sentence that is already proofed (the sheet shows it as
`(proofed)`, without marks), send only the new fixes with `from`/`to` set
to that sentence: they replace the earlier fixes they overlap and the rest
stand.

Then `tools.units apply EPISODE FILE`. It refuses and lists every problem
until the file is clean; fix them and run it again. It is done when apply
prints `N/N sentences proofed`.

## How to read

Read **every sentence**, not only the marks — unmarked units are wrong
too. For each kanji unit ask: is this how the word is said *here*?

- **Homographs by meaning**: 今日 きょう (こんにち only in 今日では "nowadays"),
  開く あく (it is open / opens by itself) vs ひらく (someone opens it; a
  meeting is held), 行った いった vs おこなった, 辛い からい / つらい, 人気
  にんき / ひとけ, 市場 しじょう / いちば, 上手 じょうず / うわて / かみて, 方
  ほう / かた, 後 あと / ご / のち / うしろ, 間 あいだ / ま / かん, 家 いえ /
  うち / け / や, 何 なに / なん (何が / 何を / 何で "by what" are なに), 今
  いま but 今シーズン / 今大会 こん, 寒気 さむけ (a chill) / かんき (cold air), 私 わたし (わたくし only in formal speech),
  日本 にほん unless the name fixes にっぽん, 明日 あした / あす, 一日 いちにち /
  ついたち, 一人 ひとり, 大人 おとな, 今年 ことし, 昨日 きのう, 他 ほか / た,
  生 なま / せい, 金 きん / かね, 月 つき / がつ / げつ, 日 ひ / にち / か / び.
- **Days of the week in brackets**: （月） げつ, （火） か, （水） すい, （木）
  もく, （金） きん, （土） ど, （日） にち.
- **After a number**: the sheet already reads digits as numbers and the
  common counters correctly (29日 にち, 20日 はつか, 3本 ぼん). Check the
  marked ones: 1日 is ついたち as a date and いちにち as a span (answer the
  日 unit with たち or にち); an unlisted counter gets its plain reading.
- **Names**: people, places, teams, companies. Read them as they are
  actually read (小野寺 おのでら, 宮城 みやぎ, 茨城 いばらき). If you do not
  know a person's reading, use the most common reading of that name. Give
  the whole name as one unit with `kind: "name"`; a family name and a
  given name are two units. A title after it (氏, さん, 選手, 知事) is its
  own ordinary unit.
- **Wrong cuts**: a word split into fragments (州|立, 追い|つく, ひさし|ぶり,
  a katakana name cut in two) → one unit. A unit that swallowed its
  neighbour, or a long compound that is not itself a dictionary word
  (出産費用 → 出産|費用, 健康保険組合 → 健康保険|組合, 経営悪化 → 経営|悪化)
  → the largest pieces that are dictionary words. Leave real dictionary
  compounds whole (注意報, 厚生労働省, 産婦人科, 帝王切開). A place name is
  one name unit per level (沖縄県|名護市|辺野古, 千葉県|柏市); an
  organisation's proper name is one name unit (共同通信, 欧州宇宙機関). A
  kanji numeral with its counter is one word when the dictionary has it
  (一粒 ひとつぶ, 一杯 いっぱい, 一度 いちど, 一つ ひとつ). Kana words the
  draft broke up are one unit: ので, では / でも / だから / それでも opening a
  clause, ところが, まもなく, なんと. Do not re-cut conjugation: 書か|れ|て|い|ない and 勝ち|まし|た
  stay as the draft has them — the app explains conjugation from those
  pieces. Do not merge a word with its particle.
- **Wrong dictionary form**: `l` is what you would look up — 開い → 開く,
  寒かっ → 寒い. A potential form looks up its verb (買える → 買う, 勝て →
  勝つ, 見れ → 見る); 感じ is 感じる, not 感ずる. Fix a draft that points at the wrong word (で → だ where
  the で is the particle "at/by": `{"s": "で", "l": "で", "kind": "function"}`).
- **Kana words** need no reading; only fix their cut or dictionary form.
- Readings are of the **surface as printed**: 開い → あい, not あく.
- Latin text, digits, punctuation, addresses, URLs: leave alone.
- Never change the text. If the sentence itself has a typo, proof what is
  printed and say so in your report.

Other agents may be proofing other episodes at the same time: keep your
files in the directory you were given, one answers file per episode.

When you finish, report per episode: sentences, marks answered, how many
readings you changed and how many stretches you re-cut, and anything
systematic the draft keeps getting wrong.
