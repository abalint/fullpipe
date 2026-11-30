# Newsroom sources

What a plain unattended script (no login, no cookies, no browser) can read.
Every entry was fetched for real on the date shown; re-verify anything that
starts failing rather than trusting this file. Volumes are rough.

## Japanese side — verified 2026-11-28 (Sunday midday JST)

### Front doors (what Japan is reading and arguing about)

| Source | Endpoint | Gives |
|---|---|---|
| はてなブックマーク hot entries | `https://b.hatena.ne.jp/hotentry.rss`, `https://b.hatena.ne.jp/hotentry/{social,economics,it,entertainment,game,fun,general,life,knowledge}.rss` | title, ~150-char summary, bookmark count, link. 総合 turns over ~40 items in 8 h |
| はてブ comments | `https://b.hatena.ne.jp/entry/jsonlite/?url=<article-url>` | every bookmark with its comment, user, time (time order, not star order) |
| Yahoo!ニュース topics | `https://news.yahoo.co.jp/rss/topics/{top-picks,domestic,world,business,entertainment,sports,it,science,local}.xml` | 8 headline-only items each; link → `/pickup/<id>` → `/articles/<hash>` |
| Yahoo!ニュース volume feeds | `https://news.yahoo.co.jp/rss/categories/domestic.xml`, `https://news.yahoo.co.jp/rss/media/kyodonews/all.xml` | 50 items, title + 100-char description |
| Yahoo!ニュース article body | `https://news.yahoo.co.jp/articles/<hash>` → `window.__PRELOADED_STATE__` → `articleDetail.paragraphs[].textDetails[].text` | full text. Undocumented; multi-page (`?page=N`) untested; articles expire in days–weeks |
| ヤフコメ | `https://news.yahoo.co.jp/articles/<hash>/comments` → `commentFull.userCommentList` | first 10 comments with reaction counts + expert comments; `commentRanking` = most-argued articles. Deeper pages untested |
| NHK news RSS | `https://news.web.nhk/n-data/conf/na/rss/cat{0..7}.xml` (0 main, 1 society, 3 science/culture, 4 politics, 5 business, 6 international, 7 sports) | title + ~90-char description, 15–25/day in the big categories |
| Togetter | `https://togetter.com/rss/hot`; pages `https://togetter.com/li/<id>` (`?page=2`…) | 10 hot まとめ; tweet text inline in the page HTML |
| Yahoo!リアルタイム検索 | `https://search.yahoo.co.jp/realtime` → `__NEXT_DATA__` → `pageData.buzzTrend.items`; posts: `https://search.yahoo.co.jp/realtime/search?p=<query>` → `pageData.timeline.entry` | the X trend list with related words, counts, genre, and 40 real posts per query. Undocumented structure |
| twittrend.jp | `https://twittrend.jp/` | server-rendered Japan X trend list with counts (third party) |
| 5ch | boards: `https://menu.5ch.net/bbsmenu.json` (hosts move — refresh); threads: `https://<host>.5ch.io/<board>/subject.txt` (cp932); read via classic read.cgi (tools/pages.py) | thread list with reply counts |

5ch boards: ニュース速報+ `asahi/newsplus` · 芸スポ速報+ `hayabusa9/mnewsplus` ·
科学ニュース+ `egg/scienceplus` · ポケモン `medaka/poke` · 家ゲーRPG
`pug/gamerpg` (Elden Ring / Nightreign console threads) · PCゲーム `egg/game`
(Elden Ring PC) · Steam `krsw/steam` (Steam Deck / UMPC thread) · ハード・業界
`krsw/ghard` · AI `krsw/ai` · 数学 `rio2016/math`. Added 2026-11-30: 家庭用ゲーム
`pug/famicom` (GTA6) · Apple `mao/apple2` · 新・mac `egg/mac` · スマートフォン
`egg/smartphone` (Galaxy) — details in the two sections further down.

Added 2026-11-29 (each fetched once, 200 with real items):
はてな匿名ダイアリー `https://anond.hatelabo.jp/rss` (newest posts, unfiltered —
はてブ hot entries say which ones are going round) · note 注目
`https://note.com/rss` · アニメ！アニメ！ `https://animeanime.jp/rss/index.rdf`
(anime / manga news) · Lobsters `https://lobste.rs/rss` (English tech talk).
Not readable the same day: ナタリー (405 on pages and feeds), オリコン RSS (410),
ニコニコ大百科 feed (403).

**Reddit** (re-tested 2026-11-29): `www.reddit.com/*.json` 403, `.rss` 404,
`old.reddit.com/*.json` answers 200 with an HTML block page, robots.txt
disallows everything, and the Claude in Chrome extension refuses the site
too. Dropped for good (user, 2026-11-29) — not a source, do not revisit.

**Blocked:** X itself (login wall) — read it through Yahoo!リアルタイム検索,
Togetter and twittrend above. NHK NEWS WEB EASY text (401, token behind
a consent screen). Full NHK article bodies (lead only without consent). The
old NHK RSS at `www3.nhk.or.jp/rss/news/` answers 200 but froze 2026-08-08.
Yahoo!ニュース has no NHK media feed (`rss/media/nhknews/all.xml` and
`rss/media/nhk/all.xml` are 404, 2026-11-30) — NHK is read from its own RSS
above.

### Text with a full body (native pass-through candidates)

| Source | Feed | Body |
|---|---|---|
| ナゾロジー (science) | `https://nazology.kusuguru.co.jp/feed` | full text, ~5,500 chars, 10–13/day |
| sorae (space) | `https://sorae.info/feed` | ~1,800 chars, ~4/day |
| IGN Japan | `https://jp.ign.com/feed.xml` | ~1,000 chars, ~4/day |
| Yahoo!ニュース articles | see above | full text via embedded JSON |

Summary-only feeds (headline + 70–250 chars; the article page must be
fetched for a body, untested per site): GIGAZINE
`https://gigazine.net/news/rss_2.0/` · ITmedia AI+
`https://rss.itmedia.co.jp/rss/2.0/aiplus.xml` · ITmedia NEWS
`…/news_bursts.xml` · ITmedia PC USER `…/pcuser.xml` · Publickey
`https://www.publickey1.jp/atom.xml` · カラパイア `https://karapaia.com/feed` ·
Zenn AI `https://zenn.dev/topics/ai/feed` · Qiita
`https://qiita.com/popular-items/feed`.

Nothing maths-specific exists in any feed; the maths desk is created text
plus 5ch 数学 and ナゾロジー when they touch it.

### Games and hardware

4Gamer `https://www.4gamer.net/rss/index.xml` (~34/day) · AUTOMATON
`https://automaton-media.com/feed/` (~15/day) and its search feed
`https://automaton-media.com/?s=<query>&feed=rss2` (the only working
per-topic feed: ポケモン, Steam Deck…) · Game*Spark
`https://www.gamespark.jp/rss/index.rdf` · INSIDE
`https://www.inside-games.jp/rss/index.rdf` · GAME Watch
`https://game.watch.impress.co.jp/data/rss/1.0/gmw/feed.rdf` · PC Watch
`https://pc.watch.impress.co.jp/data/rss/1.0/pcw/feed.rdf` · ASCII
`https://ascii.jp/rss.xml`. ファミ通 and 電撃オンライン have no RSS (homepage
`__NEXT_DATA__` only); GameWith has guides, not news.

Per-topic yield from title matching is small: a few Pokémon items a day
(much of it merchandise), Elden Ring and handheld PCs a few times a week.
"ROG" alone matches mice and desktops. The 5ch running threads are the
daily pulse for those communities; the press is the occasional news.

### Gaming news at large, releases and GTA6 — verified 2026-11-30

**IGN Japan is the lead source for this desk** (user, 2026-11-30: "IGN
Japan is pretty good"). Two feeds, both with the article text in the feed
(median ~1,000 chars, features up to ~4,000; gallery items are empty):
`https://jp.ign.com/feed.xml` — everything, 40 items, ~3–4 a day — and
`https://jp.ign.com/news.xml` — news only, 40 items reaching back a month
(16 of the 40 were GTA6 on the day checked). Article pages open to a plain
request (200, full text in the HTML), so a truncated feed body can be
completed from the page. Its topic pages (`/grand-theft-auto-vi`, `/tech`)
load their lists by script — use the feeds and match on the URL slug
(`jp.ign.com/grand-theft-auto-vi/…`) or the title. Skip its Amazon sale
posts (slug `gaming-device`, "タイムセール"). Also: PlayStation.Blog 日本語 `https://blog.ja.playstation.com/feed/`
(full text, 10 items) · Xbox Wire Japan `https://news.xbox.com/ja-jp/feed/`
(full text, 10 items).

Release calendar: ファミ通 `https://www.famitsu.com/schedule/` →
`__NEXT_DATA__` → `props.pageProps.scheduleTitleGroupsData.data[]` — one
entry per release day (`releaseDateFull`, `releaseDateOrder` as YYYYMMDD)
with `gameTitles[].gameTitleItems[]` (`nameJa`, `platform`, `price`,
`releaseDateType`). The page served is the coming month; other months
untested. Undocumented structure. 4Gamer's schedule page answers 403 and
GAME Watch has no schedule page; Steam's
`store.steampowered.com/api/featuredcategories?cc=jp&l=japanese`
`coming_soon` is DLC and demos, not a calendar — not used.

GTA6: AUTOMATON search feed `https://automaton-media.com/?s=GTA6&feed=rss2`
(~20 items a week in launch month; summaries ~800 chars, pages readable) ·
5ch 家庭用ゲーム `pug/famicom` — the running thread is titled
`【GTA6】Grand Theft Auto VI [グランド・セフト・オート6]` (find the current
part in `subject.txt`); ハード・業界 `krsw/ghard` has many high-count GTA6
threads but they are console-war threads · Yahoo!リアルタイム
`…/realtime/search?p=GTA6` (40 real posts) · Game*Spark and IGN Japan by
title match. English: VGC `https://www.videogameschronicle.com/feed/` (10
items, summaries; patch notes and sales) · Gematsu
`https://www.gematsu.com/feed` (release dates and announcements, 20 items,
summaries) · Eurogamer (above). Rockstar's Newswire
(`rockstargames.com/newswire`, `/jp/newswire`) is an empty JavaScript shell
to a plain request — official posts are read through the press that
quotes them. GTA6 is not on Steam, so the Steam news API has nothing.

### Consumer tech (Apple, Samsung, phones) — verified 2026-11-30

Full text in the feed: すまほん!! `https://smhn.info/feed` (~10/day, phones
and gadgets, ~5,000 chars) · iPhone Mania `https://iphone-mania.jp/feed/`
(30 items, ~5/day, Apple with a lot of sale posts mixed in) · 気になる、
記になる… `https://taisy0.com/feed` (Apple-leaning, ~8/day) · Samsung
Newsroom 日本 `https://news.samsung.com/jp/feed` (official, a few a week).

Summary only (fetch the page for a body, untested per site): ITmedia
Mobile `https://rss.itmedia.co.jp/rss/2.0/mobile.xml` (~20/day) · ケータイ
Watch `https://k-tai.watch.impress.co.jp/data/rss/1.0/ktw/feed.rdf` (~10/day,
many carrier-campaign posts) · AV Watch
`https://av.watch.impress.co.jp/data/rss/1.0/avw/feed.rdf` · Gizmodo Japan
`https://www.gizmodo.jp/index.xml` (~20/day, half shopping) · Apple
Newsroom 日本 `https://www.apple.com/jp/newsroom/rss-feed.rss` (official;
titles and a line — the press-release page has the text). Also はてブ
テクノロジー (`hotentry/it.rss`) and Yahoo!ニュース IT (`topics/it.xml`),
listed above. macotakara has no feed at `/feed` (404).

5ch model threads (`subject.txt`, find the current part by name): Apple
`mao/apple2` (iPhone, iPad, Apple Watch — one running thread per model) ·
新・mac `egg/mac` · スマートフォン `egg/smartphone` (one thread per Galaxy
model) · Android `egg/android` (Galaxy Tab). The old iOS board `fate/ios`
is dead threads about old models.

English: 9to5Mac `https://9to5mac.com/feed/` (full text, ~15/day) ·
MacRumors `https://feeds.macrumors.com/MacRumors-All` (full text) ·
SamMobile `https://www.sammobile.com/feed/` (full text, 10 items — turns
over within a day, so a nightly read sees only the last ~8 hours) · Samsung
Global Newsroom `https://news.samsung.com/global/feed` · The Verge
`https://www.theverge.com/rss/index.xml` · 9to5Google
`https://9to5google.com/feed/` · Android Authority
`https://www.androidauthority.com/feed/` · Ars Technica gadgets
`https://arstechnica.com/gadgets/feed/` · Engadget
`https://www.engadget.com/rss.xml`. On Cyber Monday (the day checked)
about half of every one of these was deal posts.

### Audio (direct mp3 enclosures, all tested)

News:

| Show | Feed | Length · cadence |
|---|---|---|
| NHKラジオニュース | `https://www.nhk.or.jp/s-media/news/podcast/list/v1/all.xml` | hourly 5-min bulletins, 正午 ~10 min, きょうのニュース ~15 min, NHKジャーナル ~55 min; ~24/day; rolls off after 7 days |
| NHKやさしいことばニュース | `https://www.nhk.or.jp/s-media/F1164/podcast/list/v1/all.xml` | 5 min, weekdays — easy Japanese |
| ながら日経 | `https://feeds.megaphone.fm/nagara` | ~9 min daily |
| ヤング日経 | `https://feeds.megaphone.fm/young` | ~10 min weekdays |
| TBSラジオニュース | `https://feeds.megaphone.fm/TBS9658464326` | ~5 min daily |
| 荻上チキ・Session | `https://feeds.megaphone.fm/TBS7072964704` | ~12 min segments by topic, ~5/weekday |
| 森本毅郎・スタンバイ！ | `https://feeds.megaphone.fm/TBS3478276531` | ~10 min segments, ~3/weekday |
| 日テレNEWS NNN AUDIO | `https://feeds.megaphone.fm/NIPPONTELEVISIONNETWORKCORPORATION2532012091` | ~7 min, several/day |
| 長野智子アップデート | `https://feeds.megaphone.fm/up` | ~17 min weekdays |
| 朝日 ニュースの現場から | `https://www.omnycontent.com/d/playlist/1e3bd144-9b57-451a-93cf-ac0e00e74446/50382bb4-3af3-4250-8ddc-ac0f0033ceb5/684015f9-2396-4ac4-bc1f-ac0f0033d08c/podcast.rss` | ~57 min daily, reporters talking |

Easy / conversational, all in Japanese (warm-up candidates):

| Show | Feed | Length · cadence |
|---|---|---|
| Nihongo con Teppei for Beginners | `http://nihongoconteppei.com/feed/podcast` | short; ~3/week |
| Let's Talk in Japanese! | `https://anchor.fm/s/c56bd1c/podcast/rss` | ~16 min weekly; JLPT level in titles |
| 日本語の聴解のためのPodcast | `https://anchor.fm/s/1fe5323c/podcast/rss` | ~17 min, 2/week |
| Learn Japanese with Noriko | `https://anchor.fm/s/1380f800/podcast/rss` | ~19 min weekly |
| The Bite size Japanese Podcast | `https://anchor.fm/s/463a19c0/podcast/rss` | ~24 min, 2/week |
| YUYUの日本語Podcast | `https://anchor.fm/s/cda85d4/podcast/rss` | ~42 min, 2/week |
| ゆる言語学ラジオ (native) | `https://api.robotstart.jp/api/v1/feeds/35d00481/get-feeds/podcast` | ~38 min weekly |

More shows: the iTunes Search API
(`https://itunes.apple.com/search?term=…&country=jp&media=podcast`) returns
feed URLs without a key.

Caveats: Megaphone / Omny enclosures insert ads per download, so length
varies between fetches. 朝日アルキキ titles say "AI編集長" — likely a synthetic
voice; excluded under the no-TTS taste rule until heard. ニッポン放送 feeds
keep only the latest episode. Voicy has no feed.

### Broadcaster clips on YouTube

Channel RSS (`https://www.youtube.com/feeds/videos.xml?channel_id=<id>`)
works but holds only the newest 15 entries, with no durations:

ANNnewsCH `UCGCZAYq5Xxojl_tSXcVJhiQ` (~100+/day) · TBS NEWS DIG
`UC6AG81pAkf6Lbi_1VC5NmPA` (~60/day) · 日テレNEWS
`UCuTAXTexrhetbOe3zgskJBQ` (~45/day) · FNNプライムオンライン
`UCoQBJMzcwmXrRSHBFAlTsIw` (~16/day).

A once-a-day poll misses most uploads, so the feed cannot be the index.
Titles are full dated headlines that line up with the day's NHK / Yahoo
headlines — find a story's clip by searching the channel for the headline
instead. Straight clips run 45–90 s, features 5–11 min; skip 【ニュースライブ】
【イッキ見】【ニュースまとめ】. The NHK channel is programme promotion, not news.

### note and 匿名ダイアリー

Both are firehoses on their own. The usable filter is Hatena:
`https://b.hatena.ne.jp/entrylist?url=https%3A%2F%2Fanond.hatelabo.jp%2F&sort=hot&mode=rss`
and the same with `https%3A%2F%2Fnote.com%2F`. anond bodies are in the page
HTML (`<div class="section">`); note bodies untested.

## English side — verified 2026-11-28 (Saturday of Thanksgiving week)

### Reddit: not available

Every unauthenticated form is blocked: `.json` → 403 block page, `.rss` →
404 stub, old.reddit → login redirect, `robots.txt` disallows everything.
Per secondary reporting (not confirmed on a Reddit page — its help pages
block fetches too): unauthenticated JSON closed mid-2026, RSS ended
2026-11-13, new public API access requests closed 2026-10-31, and the
remaining public API shuts by March 2027. **Do not build on Reddit and do
not try to get around the block.** The interests it covered are served by
the feeds below: the zeitgeist from the national and culture press and
Hacker News, each game community from its own official feed.

### Urgent local (check every run, first)

| Source | Endpoint | Gives |
|---|---|---|
| NWS alerts, Denver | `https://api.weather.gov/alerts/active?zone=COZ040` (county: `?zone=COC031`; point: `?point=39.7392,-104.9903`) | GeoJSON; each alert has event, severity, urgency, onset, expires, headline, description, instruction |
| NWS forecast | `https://api.weather.gov/gridpoints/BOU/63,62/forecast` (+ `/hourly`) | 14 periods with temperature, wind, precipitation chance, text |
| NWS forecast discussion | `https://api.weather.gov/products/types/AFD/locations/BOU` | the forecasters' reasoning |
| Denver emergency banner | any `denvergov.org` page, `class="oc-emergency-announcement-container"` | shelter activations, closures |
| CDOT news | `https://www.codot.gov/news` (HTML) | planned closures. Live road data needs a key; closures also surface in the TV feeds |

### Local — Denver / Colorado

Full text in the feed: Denverite `https://denverite.com/feed/` (~3/day) ·
CPR News `https://www.cpr.org/feed/` (~5/day) · Denver7
`https://www.denver7.com/news/local-news.rss` (~10/day) · CBS Colorado
`https://www.cbsnews.com/colorado/latest/rss/main` (~18/day, national items
mixed in) · Colorado Newsline `https://coloradonewsline.com/feed/` (~4/day,
statehouse and policy) · Boulder Reporting Lab
`https://boulderreportinglab.org/feed/` · Chalkbeat Colorado
`https://www.chalkbeat.org/arc/outboundfeeds/rss/category/colorado/`.

Feed summary + readable article page: Colorado Sun
`https://coloradosun.com/feed/` · Westword `https://www.westword.com/feed/`.

Headline + summary only (article pages 403): 9News
`https://www.9news.com/feeds/syndication/rss/news/local` · KDVR
`https://kdvr.com/news/local/feed/` — use as a cross-check that nothing big
was missed. City releases: the Mayor's Office news page on denvergov.org
(HTML, 1–2 a week). Blocked: Denver Post feeds, Axios Denver.

### US national

Full text: Axios `https://api.axios.com/feed/` (~9/day) · Politico
`https://rss.politico.com/politics-news.xml` · NPR
`https://feeds.npr.org/1001/rss.xml` and `/1003/rss.xml` (10 items; full text
at `https://text.npr.org/<story-id>`). Feed + readable page: BBC US & Canada
`https://feeds.bbci.co.uk/news/world/us_and_canada/rss.xml`. Summary only:
The Hill `https://thehill.com/feed/`. Blocked: AP, Reuters, PBS NewsHour.

Checked 2026-11-30: the 403s on 9News (Akamai), and on The Hill and KDVR
(same owner) article pages are deliberate bot blocks — feed only, never the
pages. The Hill and KDVR feeds also answer 429 "too many requests" after
about three requests in a minute from one address, and stay that way for
minutes: fetch each feed once per run, from one agent.

### AI

| Source | Endpoint | Notes |
|---|---|---|
| Hacker News | `https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=N`; comments `https://hn.algolia.com/api/v1/items/<id>` | front page with scores, and full comment trees — the one open English discussion source |
| arXiv | `https://export.arxiv.org/api/query?search_query=cat:cs.AI&sortBy=submittedDate&sortOrder=descending&max_results=N` (also cs.LG, cs.CL, math.*) | title + abstract. The RSS is empty at weekends; use the API |
| Hugging Face papers | `https://huggingface.co/api/daily_papers?limit=N` | the day's curated papers |
| Lab blogs | OpenAI `https://openai.com/news/rss.xml` · DeepMind `https://deepmind.google/blog/rss.xml` · Google AI `https://blog.google/technology/ai/rss/` · Google Research `https://research.google/blog/rss/` · Hugging Face `https://huggingface.co/blog/feed.xml` · Anthropic `https://www.anthropic.com/news` (HTML list, no RSS) | summaries; article pages readable. Meta AI blog blocked. The DeepMind feed arrives gzip-encoded under a browser User-Agent — fetch with `curl --compressed` (2026-11-30) |
| Newsletters, full text | Import AI `https://importai.substack.com/feed` (Mondays) · `https://thezvi.substack.com/feed` · `https://www.latent.space/feed` · `https://simonwillison.net/atom/everything/` · MIT Tech Review AI `https://www.technologyreview.com/topic/artificial-intelligence/feed` | |

### Maths and science

Quanta `https://www.quantamagazine.org/feed/` (~3/week, article pages
readable, ~15k chars) · ScienceDaily `https://www.sciencedaily.com/rss/all.xml`
(~10/day, pages readable) · Live Science `https://www.livescience.com/feeds/all`
(full text) · Science News `https://www.sciencenews.org/feed` (pages readable) ·
Ars Technica science `https://arstechnica.com/science/feed/` · Terry Tao
`https://terrytao.wordpress.com/feed/` (full text) · arXiv math via the
export API. Headlines only: Phys.org `https://phys.org/rss-feed/`, Science
`https://www.science.org/rss/news_current.xml`. Partly paywalled: Nature,
Scientific American. Blocked: New Scientist.

Video (channel RSS, newest 15): Numberphile `UCoxcjq-8xIDTYp3uz647V5A` ·
Veritasium `UCHnyfMqiRRG1u-2MsSQLbXA` · 3Blue1Brown
`UCYO_jab_esuFRV4b17AJtAw`. English audio — a new upload is a story to
write up, never a video to queue.

### Pop culture

Variety `https://variety.com/feed/` · Polygon `https://www.polygon.com/feed/` ·
Kotaku `https://kotaku.com/feed` · Eurogamer `https://www.eurogamer.net/feed/news` ·
IGN `https://www.ign.com/rss/articles/feed` (full text; many deal posts) ·
GamesRadar `https://www.gamesradar.com/feeds.xml` · PC Gamer
`https://www.pcgamer.com/rss/` · AV Club `https://www.avclub.com/rss` ·
Pitchfork `https://pitchfork.com/feed/feed-news/rss`. Paywall-flagged:
Hollywood Reporter, Deadline.

Comics: CBR `https://www.cbr.com/feed/category/comics/` · Bleeding Cool
`https://bleedingcool.com/comics/feed/` (~12/day) · AIPT
`https://aiptcomics.com/feed/` (full text) · The Beat
`https://www.comicsbeat.com/feed/` (summaries; pages blocked).

### The user's game communities (official)

Steam news, no key, full post body:
`https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=<id>&count=5&maxlength=0&format=json`
— keep only `feedlabel == "Community Announcements"` (the rest is
third-party syndication).

| Game | appid | Cadence | Also |
|---|---|---|---|
| Old School RuneScape | 1343370 | weekly | `https://secure.runescape.com/m=news/latest_news.rss?oldschool=true` (~4/week; article pages full text) |
| Guild Wars (Reforged) | 29720 | a few a month | `https://www.guildwars2.com/en/feed/` carries franchise posts |
| HITMAN World of Assassination | 1659040 | weekly-ish | `https://ioi.dk/hitman/news` (HTML) |
| Crimson Desert | 3321460 | weekly-ish | `https://crimsondesert.pearlabyss.com/en-US/News/Notice` (HTML) |
| ELDEN RING | 1245620 | rare | `https://www.bandainamcoent.com/news` (HTML, all titles) |
| ELDEN RING NIGHTREIGN | 2622380 | rare | |

Pokémon: `https://www.pokemon.com/api/1/us/news/get-news.json` answered once
and then served a bot page — unreliable; the Japanese side covers Pokémon.
