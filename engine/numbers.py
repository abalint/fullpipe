"""Readings for numbers written in digits, and the counter after them.

The segmenter reads a digit string digit by digit (29 → ニキュウ, 1100万 →
イチイチレイレイマン) and guesses the counter's reading from the last digit
alone (29日 → ニ|ココノ|カ). A number is read as a number, and the counter
bends with it: 29日 にじゅうく|にち, 20日 はつ|か, 2つ ふた|つ, 3本 さん|ぼん,
1回 いっ|かい, 4時 よ|じ, 24時間 にじゅうよ|じかん.

`fix(tokens)` is applied by engine.lemma.tokenize, so every text kind
(video subtitles, manga bubbles, 5ch pages, news) gets the same readings.
Only digit numerals are touched: kanji numerals (三日, 一人) are dictionary
words the segmenter already reads.
"""

import re

_FW = str.maketrans("０１２３４５６７８９．，", "0123456789.,")
_DIGIT = ["れい", "いち", "に", "さん", "よん", "ご", "ろく", "なな", "はち", "きゅう"]
_HUNDRED = {1: "ひゃく", 3: "さんびゃく", 6: "ろっぴゃく", 8: "はっぴゃく"}
_THOUSAND = {1: "せん", 3: "さんぜん", 8: "はっせん"}
_BIG = ["", "まん", "おく", "ちょう", "けい"]
_UNIT = {"百": 100, "千": 1000, "万": 10 ** 4, "億": 10 ** 8, "兆": 10 ** 12}
_NUM_RE = re.compile(r"^(?:\d+(?:\.\d+)?[百千万億兆]?)+$")
_PART_RE = re.compile(r"(\d+)(?:\.(\d+))?([百千万億兆]?)")


def _group(n, lead_one):
    """0 < n < 10000 → reading chunks. lead_one: 1000 reads いっせん (before
    万/億/兆) rather than せん."""
    out = []
    th, h, t, o = n // 1000, n // 100 % 10, n // 10 % 10, n % 10
    if th:
        out.append("いっせん" if th == 1 and lead_one else
                   _THOUSAND.get(th, _DIGIT[th] + "せん"))
    if h:
        out.append(_HUNDRED.get(h, _DIGIT[h] + "ひゃく"))
    if t:
        out.append("じゅう" if t == 1 else _DIGIT[t] + "じゅう")
    if o:
        out.append(_DIGIT[o])
    return out


def integer_chunks(n):
    """Reading chunks of a non-negative integer, last chunk = the part a
    counter bends (the ones digit, じゅう, ひゃく …)."""
    if n == 0:
        return ["れい"]
    groups = []
    while n:
        groups.append(n % 10000)
        n //= 10000
    if len(groups) > len(_BIG):
        return None
    out = []
    for i in range(len(groups) - 1, -1, -1):
        g = groups[i]
        if not g:
            continue
        chunks = _group(g, lead_one=i > 0)
        if i:
            last = chunks[-1]
            if _BIG[i] == "ちょう":  # いっちょう, はっちょう, じゅっちょう
                last = {"いち": "いっ", "はち": "はっ", "じゅう": "じゅっ"}.get(last, last)
                if last.endswith("じゅう"):
                    last = last[:-1] + "っ"
            chunks[-1] = last + _BIG[i]
        out.extend(chunks)
    return out


def number_chunks(surface):
    """(chunks, bends) for a digit numeral's surface, or None when it is not
    one we read (a code with a leading zero, an over-long string). `bends`
    is the integer whose last chunk a counter may bend, or None when the
    number ends in a unit character or a decimal (1100万, 3.5 never bend)."""
    s = surface.translate(_FW).replace(",", "")
    if not _NUM_RE.match(s) or len(s) > 24:
        return None
    parts = _PART_RE.findall(s)
    if len(parts) == 1 and not parts[0][1] and not parts[0][2]:
        digits = parts[0][0]
        if len(digits) > 1 and digits[0] == "0":
            return None  # 007, a phone prefix: read out digit by digit
        chunks = integer_chunks(int(digits))
        return (chunks, int(digits)) if chunks else None
    out = []
    for whole, frac, unit in parts:
        if len(whole) > 1 and whole[0] == "0":
            return None
        chunks = integer_chunks(int(whole))
        if chunks is None:
            return None
        if frac:
            chunks = chunks + ["てん"] + [_DIGIT[int(d)] for d in frac]
        if unit:
            if unit in "百千":
                n = int(whole)
                table = _HUNDRED if unit == "百" else _THOUSAND
                tail = "ひゃく" if unit == "百" else "せん"
                chunks = ([table.get(n, _DIGIT[n] + tail)] if not frac and 0 < n < 10
                          else chunks + [tail])
            else:
                big = {"万": "まん", "億": "おく", "兆": "ちょう"}[unit]
                last = chunks[-1]
                if unit == "兆" and not frac:
                    last = {"いち": "いっ", "はち": "はっ"}.get(last, last)
                    if last.endswith("じゅう"):
                        last = last[:-1] + "っ"
                elif unit == "万" and not frac and last == "せん" and len(chunks) == 1:
                    last = "いっせん"
                chunks = chunks[:-1] + [last + big]
        out.extend(chunks)
    return out, None


# --- counters ----------------------------------------------------------------
# class → {tail chunk: (number tail, sound change of the counter's first kana)}
_K = {"いち": "いっ", "ろく": "ろっ", "はち": "はっ", "じゅう": "じゅっ", "ひゃく": "ひゃっ"}
_S = {"いち": "いっ", "はち": "はっ", "じゅう": "じゅっ"}
_P = _K
_H = {"いち": "いっ", "ろく": "ろっ", "はち": "はっ", "じゅう": "じゅっ", "ひゃく": "ひゃっ"}
_HANDAKU = str.maketrans("はひふへほ", "ぱぴぷぺぽ")
_DAKU = str.maketrans("はひふへほ", "ばびぶべぼ")

# surface → (reading, class[, {exact tail chunk: (number tail, counter reading)}])
_COUNTERS = {}


def _add(cls, extra=None, **counters):
    for surface, reading in counters.items():
        _COUNTERS[surface] = (reading, cls, extra or {})


_add("K", 回="かい", 個="こ", 件="けん", 機="き", キロ="きろ", 曲="きょく", 巻="かん",
     球="きゅう", 区="く", 校="こう", 期="き", 局="きょく", 級="きゅう", か月="かげつ",
     ヶ月="かげつ", カ月="かげつ", ケ月="かげつ", か国="かこく", カ国="かこく", ヶ国="かこく",
     か所="かしょ", カ所="かしょ", ヶ所="かしょ", 箇所="かしょ", 回目="かいめ", 回戦="かいせん",
     カ月間="かげつかん", か月間="かげつかん", ヶ月間="かげつかん", キログラム="きろぐらむ",
     キロメートル="きろめーとる", 課="か", 価="か", 科="か", 棺="かん", 貫="かん", 句="く",
     クラス="くらす", ケース="けーす", コース="こーす", 項="こう", km="きろめーとる", kg="きろぐらむ")
_add("K", {"さん": ("さん", "がい")}, 階="かい")
_add("K", {"さん": ("さん", "げん")}, 軒="けん")
_add("S", 歳="さい", 才="さい", 冊="さつ", 週="しゅう", 週間="しゅうかん", 勝="しょう",
     世紀="せいき", 席="せき", 隻="せき", 社="しゃ", 種="しゅ", 種類="しゅるい", 色="しょく",
     センチ="せんち", 章="しょう", 食="しょく", 作="さく", 戦="せん", 選="せん", 世代="せだい",
     節="せつ", 審="しん", 層="そう", 車線="しゃせん", 試合="しあい", 世帯="せたい", 周="しゅう",
     周年="しゅうねん", セット="せっと", 症例="しょうれい", 室="しつ", 市="し", 氏="し", 紙="し",
     誌="し", 首="しゅ", 州="しゅう", 小節="しょうせつ", シーズン="しーずん", 世="せい", 寸="すん",
     cm="せんち")
_add("S", {"さん": ("さん", "ぞく")}, 足="そく")
_add("T", 点="てん", 頭="とう", 等="とう", 通="つう", 着="ちゃく", 丁目="ちょうめ", トン="とん",
     店="てん", 滴="てき", 体="たい", 対="たい", 棟="とう", 通り="とおり", 丁="ちょう",
     点差="てんさ", 等分="とうぶん", チーム="ちーむ", 嫡="ちゃく", 町="ちょう", 兆円="ちょうえん",
     テラ="てら", 等賞="とうしょう", 定="てい")
_add("Hb", 本="ほん", 匹="ひき", 杯="はい", 票="ひょう", 遍="へん")
_add("Hp", 発="はつ", 泊="はく", 敗="はい", 分="ふん", 品="ひん", 班="はん", 編="へん",
     歩="ほ", 拍="はく", 分間="ふんかん", 筆="ひつ", 犯="はん", 版="はん", 泊目="はくめ",
     分後="ふんご", 分前="ふんまえ", 本目="ほんめ", 分半="ふんはん", 票差="ひょうさ")
_COUNTERS["本目"] = ("ほんめ", "Hb", {})
_add("P", ページ="ぺーじ", パーセント="ぱーせんと", ポイント="ぽいんと", パック="ぱっく",
     ペア="ぺあ", ポンド="ぽんど")
_COUNTERS["%"] = _COUNTERS["％"] = ("ぱーせんと", "P", {})
# no sound change, only an irregular digit
_add("-", {"よん": ("よ", None), "なな": ("しち", None), "きゅう": ("く", None)},
     時="じ", 時間="じかん", 時半="じはん", 時台="じだい", 時過ぎ="じすぎ", 時頃="じごろ",
     時間半="じかんはん", 時間目="じかんめ", 時間後="じかんご", 時間前="じかんまえ", 月="がつ")
_COUNTERS["月"] = ("がつ", "-", {"よん": ("し", None), "なな": ("しち", None), "きゅう": ("く", None)})
_add("-", {"よん": ("よ", None)}, 年="ねん", 年間="ねんかん", 年生="ねんせい", 年度="ねんど",
     年目="ねんめ", 年後="ねんご", 年前="ねんまえ", 年半="ねんはん", 年ぶり="ねんぶり",
     年代="ねんだい", 年分="ねんぶん", 年連続="ねんれんぞく", 年越し="ねんごし",
     円="えん", 円玉="えんだま", 円台="えんだい", 人="にん", 人前="にんまえ", 人分="にんぶん",
     人目="にんめ", 人組="にんぐみ", 人中="にんちゅう", 人以上="にんいじょう", 限="げん")
_add("-", 位="い", 番="ばん", 号="ごう", 枚="まい", 台="だい", 倍="ばい", 名="めい",
     割="わり", 代="だい", 度="ど", 秒="びょう", 番目="ばんめ", 番手="ばんて", 号機="ごうき",
     号線="ごうせん", 万="まん", 億="おく", 両="りょう", 連勝="れんしょう", 連敗="れんぱい",
     連覇="れんぱ", 連休="れんきゅう", 度目="どめ", 位以内="いいない", 文字="もじ", 問="もん",
     面="めん", 名様="めいさま", 枚目="まいめ", 台目="だいめ", 例="れい", 例目="れいめ",
     語="ご", 行="ぎょう", 列="れつ", 輪="りん", 羽="わ", 話="わ", 部="ぶ", 膳="ぜん",
     票目="ひょうめ", 秒間="びょうかん", 段="だん", 打="だ", 打点="だてん", 塁="るい",
     ミリ="みり", メートル="めーとる", グラム="ぐらむ", ドル="どる", ユーロ="ゆーろ",
     ゴール="ごーる", ヤード="やーど", マイル="まいる", 夜="や", 浪="ろう", 類="るい",
     月間="げつかん", 月期="がつき", 月号="がつごう", 月末="がつまつ", 月分="がつぶん")
for _s in ("月期", "月号", "月末", "月分"):
    _COUNTERS[_s] = (_COUNTERS[_s][0], "-", _COUNTERS["月"][2])

_NATIVE = ["", "ひと", "ふた", "みっ", "よっ", "いつ", "むっ", "なな", "やっ", "ここの"]
# day of the month / a count of days: (number, counter)
_DAYS = {2: ("ふつ", "か"), 3: ("みっ", "か"), 4: ("よっ", "か"), 5: ("いつ", "か"),
         6: ("むい", "か"), 7: ("なの", "か"), 8: ("よう", "か"), 9: ("ここの", "か"),
         10: ("とお", "か"), 14: ("じゅうよっ", "か"), 20: ("はつ", "か"),
         24: ("にじゅうよっ", "か")}
_DAY_TAIL = {"なな": "しち", "きゅう": "く"}  # 17日 じゅうしちにち, 29日 にじゅうくにち
_DAY_SUFFIX = {"日": "", "日間": "かん", "日目": "め", "日後": "ご", "日前": "まえ",
               "日分": "ぶん", "日連続": "れんぞく", "日付": "づけ", "日夜": "よる",
               "日午前": "ごぜん", "日午後": "ごご", "日朝": "あさ", "日以降": "いこう",
               "日以内": "いない", "日ぶり": "ぶり", "日未明": "みめい", "日夕": "ゆう"}


def read_pair(num_surface, counter_surface, counter_reading=None):
    """(number reading, counter reading or None) for a digit numeral and the
    token after it. The counter reading is None when the token is not a
    counter we know — the caller keeps its own. counter_reading: what the
    segmenter read the counter as (分 as ぶん in 3分の1 is left alone)."""
    got = number_chunks(num_surface)
    if got is None:
        return None, None
    chunks, n = got
    plain = "".join(chunks)
    c = counter_surface
    if n is None or not c:
        if c in _COUNTERS and n is None:
            return plain, _COUNTERS[c][0]
        if c in _DAY_SUFFIX and n is None:
            return plain, "にち" + _DAY_SUFFIX[c]
        return plain, None
    if c in _DAY_SUFFIX:
        suffix = _DAY_SUFFIX[c]
        if n in _DAYS:
            num, ctr = _DAYS[n]
            return num, ctr + suffix
        tail = chunks[-1]
        if not suffix or suffix in ("よる", "ごぜん", "ごご", "あさ", "みめい", "ゆう", "づけ"):
            tail = _DAY_TAIL.get(tail, tail)  # a date; a count of days keeps なな/きゅう
        return "".join(chunks[:-1]) + tail, "にち" + suffix
    if c in ("つ", "つ目"):
        if 1 <= n <= 9:
            return _NATIVE[n], "つ" + ("め" if c == "つ目" else "")
        return plain, None
    if c in ("人", "人目", "人分", "人組", "人前") and n in (1, 2) and c in ("人", "人目", "人分", "人組"):
        tail = _COUNTERS[c][0][2:]  # にん… → what follows it
        return ("ひと", "ふた")[n - 1], "り" + tail
    if c in ("歳", "才") and n == 20:
        return "はた", "ち"
    if c not in _COUNTERS:
        return plain, None
    reading, cls, extra = _COUNTERS[c]
    if c in ("分", "分間", "分後", "分前", "分半") and counter_reading and \
            not counter_reading.startswith(("ふん", "ぷん")):
        return plain, None  # 3分の1 (ぶん), 5分5分 (ぶ)
    tail = chunks[-1]
    head = "".join(chunks[:-1])
    if tail in extra:
        num_tail, ctr = extra[tail]
        return head + num_tail, ctr or reading
    if cls in ("K", "S", "T", "P"):
        table = {"K": _K, "S": _S, "T": _S, "P": _P}[cls]
        return head + table.get(tail, tail), reading
    if cls in ("Hb", "Hp"):
        if tail in _H:
            return head + _H[tail], reading[0].translate(_HANDAKU) + reading[1:]
        if tail == "さん" or tail.endswith("せん") or tail.endswith("まん"):
            voiced = _DAKU if cls == "Hb" else _HANDAKU
            return plain, reading[0].translate(voiced) + reading[1:]
        if tail == "よん" and c in ("分", "分間", "分後", "分前", "分半"):
            return plain, "ぷん" + reading[2:]
        return plain, reading
    return plain, reading


def is_digit_numeral(surface):
    return bool(surface) and surface[0] in "0123456789０１２３４５６７８９" and \
        number_chunks(surface) is not None


# The segmenter's default for a few everyday words is the formal or the
# proper-name reading; the everyday one is right far more often, and the
# proof pass (tools.units) restores the exception where the line needs it.
def everyday(tokens):
    out = []
    for t in tokens:
        r = t.reading or ""
        if "日本" in t.surface and "ニッポン" in r:      # 日本, 西日本, 日本海, 日本馬
            t = t._replace(reading=r.replace("ニッポン", "ニホン"))
        elif t.surface == "私" and r == "ワタクシ":
            t = t._replace(reading="ワタシ")
        out.append(t)
    return out


def fix(tokens):
    """Tokens with digit numerals read as numbers and the counter after
    each bent to match. Tokens are namedtuples with surface / reading."""
    out = everyday(tokens)
    for i, t in enumerate(out):
        if not is_digit_numeral(t.surface):
            continue
        nxt = out[i + 1] if i + 1 < len(out) else None
        nxt_reading = _hira(nxt.reading) if nxt is not None else None
        num, ctr = read_pair(t.surface, nxt.surface if nxt is not None else "", nxt_reading)
        if num is None:
            continue
        out[i] = t._replace(reading=num)
        if ctr is not None:
            out[i + 1] = nxt._replace(reading=ctr)
    return out


def _hira(s):
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s or "")
