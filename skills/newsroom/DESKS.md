# Desks

One section per desk. `desk` is the slug in the article file; `desk_label`
is what the phone shows. Endpoints are in SOURCES.md.

**The page is not a newspaper** (user, 2026-11-29: "the news pane isn't
just news, it's everything … X, Reddit, the Japanese blogs, 5ch,
everything"). It is the one place the user reads the internet: current
events, pop culture, what people are just talking about, comic books,
games — all of it, every day, none of it second-class to hard news.

Two kinds of desk follow from that:

- **Coverage desks** (local, issues, world, AI, science, tech): the test is
  "would an informed adult want to have known this?".
- **Talk desks** (buzz-jp, buzz-us, culture, comics, games): the test is
  **"are people talking about it?"** — not "did something newsworthy
  happen". A thread everyone is in, a blog post going round, a trailer, a
  meme, an argument about a patch, a creator's long post: all of it is the
  page's business. Harvest every talk desk on every run, from where the
  talking happens (below), and publish what is there. There is still no
  quota: a desk whose places really are quiet today publishes nothing and
  says so in the status line — but "no press release today" is not quiet.

Where the talking happens, and how each is read (SOURCES.md has the
endpoints and what is closed):

- **X** — not readable directly (login wall). Read through Yahoo!リアルタイム
  検索 (the trend list plus real posts for any query), Togetter (threads of
  posts) and twittrend. Quote real posts, `site: "X"`, `native: true`.
- **5ch** — thread lists per board, threads via `tools/pages.py`. There is
  no separate thread reader any more (removed 2026-11-29): a thread worth
  reading becomes an item here — a `digest` whose `reactions` are a long,
  honest run of its real posts (dozens when the thread earns it), in thread
  order, `site: "5ch"`, `native: true`, with the body saying what the
  thread is and why it took off.
- **Japanese blogs** — はてなブックマーク hot entries are the front door to
  them (はてなブログ, note, Zenn, personal sites); はてな匿名ダイアリー and
  note's 注目 feed directly. A strong post is a `native` pass-through with a
  note; the はてブ comments on it are its reactions.
- **Hacker News** (and Lobsters) — the open English discussion, translated
  and marked `native: false`.
- **X, through the browser** (user, 2026-11-29: a throwaway account is
  signed in on the desktop PC's Chrome, reachable with Claude in Chrome —
  "only use that instance"). A plain request hits the login wall, so the
  signed-in view is read **only** through the Claude in Chrome tools, only
  in that browser (`list_connected_browsers` shows one Windows browser; if
  it shows anything else, skip the lane), and only when the session
  actually has those tools — never with curl, cookies copied out of a
  browser, or any other browser. Tested 2026-11-29 (read works):
  - **The lead reads, the writers write.** The lead opens the pages, saves
    what it read as text files in the run's scratch directory
    (`browser/x-<topic>.txt`: post, author handle, counts, permalink), and
    hands each writer the files for its desks. Writers and checkers never
    touch the browser.
  - **Read only.** No posting, liking, following, messaging, settings or
    account changes. Open pages in a new tab and close it afterwards. A
    captcha, a re-login prompt or a "confirm it's you" screen ends the
    browser lane for the night — say so in the status line.
  - **The trends tab is not Japan.** `x.com/explore/tabs/trending` gives
    the account's region (US sports and politics). Take the Japan trend
    *names* from Yahoo!リアルタイム / twittrend as before, then read the posts
    on X by search: `x.com/search?q=<trend>%20lang%3Aja&f=top`, or the day's
    biggest Japanese posts with `lang:ja min_faves:10000 since:<yesterday>`.
  - **Posts come back machine-translated into English** ("Translated from
    Japanese" over each one — an account setting we do not change). That
    text is never quotable. For a post going into an item, open its
    permalink and press "Show original" (a display toggle, not an account
    change), then copy the Japanese exactly: `native: true`, `site: "X"`.
    If the original cannot be shown, describe the post, do not quote it.
  - **Use `read_page`, not `get_page_text`.** `get_page_text` returns one
    post; `read_page` (filter all) returns every loaded post with handle,
    permalink and exact reply / repost / like / view counts — about five
    per screen, more after scrolling; long posts are cut at "Show more"
    until the permalink is opened.
  - English-language X only where a story on another desk is being argued
    there. A pause of a few seconds between pages; a few dozen pages a
    night, not a crawl.
  Without the browser tools, read X through Yahoo!リアルタイム and Togetter
  and put `X：ブラウザなし` in the status line.
- **Reddit — closed, the browser included** (tested 2026-11-29): the Claude
  in Chrome extension refuses reddit.com outright ("This site is not
  allowed due to safety restrictions"), on top of the block page a plain
  request gets. Do not look for a way round it. Its communities (OSRS,
  Guild Wars, Hitman, Crimson Desert, Elden Ring / Nightreign, Pokémon,
  GTA6, Steam Deck, comics) are covered from the press and each game's official
  feeds. Reddit is dropped for good (user, 2026-11-29: not paying for API
  access, "we can just forget it") — do not propose it again.

## local — 地元 *(coverage desk: not taste-ranked)*

Denver and Colorado. Sources: the full-text local feeds (Denverite, CPR,
Denver7, CBS Colorado, Colorado Newsline), Colorado Sun and Westword
pages, the city's releases; 9News and KDVR headlines as a cross-check that
nothing big was missed.

Cover: weather that changes plans, road and transit disruption, city and
state decisions (council, legislature, ballot measures, taxes, utilities,
housing, schools), public safety events with ongoing risk, openings and
closures people will notice, the major teams' results in a line or two.
Skip: individual crimes with no wider consequence, feel-good features,
restaurant listicles. Form: `written`.

A daily short weather item is always written from the NWS forecast: today
and tomorrow, in a few sentences.

## issues — 生活 *(coverage desk)*

Things the user may need to act on or will be directly affected by:
federal and Colorado policy on taxes, health insurance, housing, consumer
protection, deadlines, recalls, outages, scams going around, price changes
in utilities and services. Sources: the national feeds and the local
policy outlets. Say plainly what changes, for whom, from when, and what to
do. If nothing qualifies today, publish nothing. Form: `written`.

## us — アメリカ

US national news: politics, economy, courts, major events. Sources: Axios,
Politico, NPR, BBC US & Canada; The Hill headlines as a cross-check. The
day's few stories everyone will be talking about, each with enough
background to follow it cold. Where a Japanese outlet has covered the same
story (NHK international feed, Yahoo!ニュース world), consider a second,
`native` item beside it.

## world — 世界 *(coverage desk)*

International news that is neither US nor Japanese domestic: wars and
ceasefires, elections, disasters, summits, anything the reader would be
embarrassed not to know about. Added 2026-11-29 after the first two
editions missed a running war, an election result and climate talks
because no desk owned them.

Sources: Yahoo!ニュース world topics (`…/rss/topics/world.xml`, full article
text) and the NHK international feed (cat6, headline and summary) on the
Japanese side — prefer a `native` pass-through of the Yahoo article with a
note giving the background; the BBC and NPR feeds for anything Japanese
outlets did not carry (`written`). A long-running story gets one article
when something changes, under its `story` key, opening with where things
stand — not a daily recap. Rank range 36–39.

## japan — 日本

Japanese national news: politics, economy, society, disasters. Sources:
NHK RSS for what happened (headline and summary only — bodies are gated),
Yahoo!ニュース for article text. Mostly `native` pass-through of the Yahoo
article with a note giving the context a resident already has. Earthquake
and typhoon items are short and exact.

## buzz-jp — 日本のネット *(taste-blind)*

What the Japanese internet is reading and arguing about today. Sources:
はてなブックマーク hot entries (all categories) and their comments,
Togetter hot, Yahoo!リアルタイム trends with posts, ヤフコメ's
most-commented list, 5ch ニュース速報+ and 芸スポ速報+ thread lists.

This is the desk for what the user does not know exists. Do not filter by
their interests. Pick what is biggest and most characteristic, including
things that need explaining: a meme, a person everyone suddenly has an
opinion on, an anniversary, a TV moment. Forms: `native` for a strong
original piece (a blog post, an anond entry, a Togetter thread) with a
note explaining it; `digest` when the story is the argument — real
comments from はてブ, ヤフコメ, X (via Yahoo!リアルタイム) or 5ch,
`native: true`, copied exactly. Also: はてな匿名ダイアリー and note posts
that are going round, and a 5ch thread worth reading as a long `digest`
of its real posts (see the top of this file).

## buzz-us — アメリカの話題

What the English-speaking internet is talking about beyond hard news.
Sources: Hacker News front page (with comment trees), the culture and
games press. `digest` works here with Hacker News comments translated and
marked `native: false`. Reddit is not available.

## ai — AI *(coverage desk)*

Model releases, research results that matter, lab and policy news, tools.
Sources: lab blogs, Hacker News, arXiv / Hugging Face papers, the
newsletters; ITmedia AI+, GIGAZINE, Publickey on the Japanese side. The
user works with these tools and follows the field closely: be specific
(what was released, what it does, numbers as published, who can use it),
no hype, no explaining what a language model is. A paper gets an article
only when it is a real result; say what was shown and what was not. Where
a Japanese outlet covered it, add the `native` piece too.

## tech — テック *(coverage desk)*

Consumer technology, added 2026-11-30 (user: "new tech news, especially
Apple and Samsung"). Phones, tablets, watches, earbuds, computers, the
operating systems on them, and the companies that make them. **Apple and
Samsung first**: every real development from either is an item — a product
announced or released, an OS or One UI update and what it changes, a
credible leak about the next model (say plainly that it is a leak and who
reports it), prices in Japan and the US, a lawsuit or regulation that
changes what a product can do. Other makers (Google Pixel, Sony, Nothing,
Xiaomi, the chip makers) when the story is big enough that an Apple or
Samsung owner would hear about it anyway.

Sources: the Japanese side is rich, so most items are `native` — すまほん!!,
iPhone Mania and 気になる、記になる… carry full text in the feed; ITmedia
Mobile, ケータイ Watch and Gizmodo Japan are summary-only (fetch the page);
Apple's and Samsung's own Japanese newsrooms for what was officially said;
はてブ テクノロジー and Yahoo!ニュース IT for what broke out of the tech
press. English side for what Japan has not carried yet (`written`):
9to5Mac, MacRumors, SamMobile, The Verge, Ars Technica.

What people are saying is part of the desk: the 5ch model threads (Apple
板, 新・mac, スマートフォン for Galaxy) and Yahoo!リアルタイム on launch
days — a `digest` with real posts when owners are arguing about a new
model, a price or an update that broke something.

Skip: sale and coupon posts (ブラックフライデー, ポイント還元, carrier
campaigns — most of the feeds on a quiet day), accessory round-ups, "N
tips" pieces, benchmark-leak items with nothing but a number. AI model
news belongs to the `ai` desk even when Apple or Samsung ships it — keep
it there and give it the same `story` key; the device and the OS stay
here. Rank range 100–109.

## science — 科学・数学 *(coverage desk)*

Breakthroughs in maths and the sciences. Sources: Quanta, ScienceDaily,
Live Science, Science News, Ars Technica, Terry Tao's blog, arXiv math;
ナゾロジー and sorae on the Japanese side (full text — good `native`
items). Maths has no Japanese source: write it. Explain the idea, not just
the announcement — this replaces the Numberphile / Veritasium-style
content the user watched in English, so a `deep` piece that actually walks
through the mathematics or the experiment is welcome. A new upload on
those channels is a prompt to write up its subject, never a video to
queue.

## culture — カルチャー *(talk desk)*

Pop culture in both countries: film, TV, music, anime, games as an
industry. Sources: Variety, Polygon, Kotaku, Eurogamer, AV Club,
Pitchfork; はてブ エンタメ / アニメとゲーム, 芸スポ速報+, アニメ！アニメ！, the
Japanese game press; Yahoo!リアルタイム for what X is saying about a
show, a film or a person today. Events, releases, trailers, deaths,
controversies, and the things people are simply quoting at each other
this week. Japanese items `native` where a body is available; a `digest`
with real posts when the reaction is the story.

## comics — コミック *(talk desk)*

Comic books (the user reads American comics) and manga as news. Sources:
CBR, Bleeding Cool, AIPT, The Beat: announcements, creative-team changes,
the week's notable releases and what readers made of them, solicitations
worth knowing, adaptations. `written`. On the Japanese side: manga and
anime news from アニメ！アニメ！ and はてブ アニメとゲーム, and 5ch / X talk
about a series the user is reading (the manga volumes in the queue are
the list) — spoiler rule: nothing past the volume the user has reached.

## games — ゲーム *(talk desk)*

Three things since 2026-11-30 (user: "general gaming news and upcoming
releases … actively playing GTA6"): the games world at large, what is
coming out, and the user's own communities.

- **General gaming news** — what anyone who plays games would have heard
  today: a big announcement or trailer, a release date set or slipped, a
  showcase (Nintendo Direct, State of Play, The Game Awards — one article
  with everything announced, not one per trailer), hardware and platform
  news (Switch 2, PS5, Xbox, Steam, handhelds), studio closures and
  acquisitions, a launch that went very well or very badly, sales figures
  that say something. Japanese side first and mostly `native`. **IGN
  Japan leads** (user, 2026-11-30: "pretty good" — full text in both its
  feeds, pages open): read it first, and prefer its piece when several
  outlets carry the same story, features and opinion pieces included.
  Then AUTOMATON, 4Gamer, Game*Spark, GAME Watch, the PlayStation and
  Xbox Japanese blogs; Gematsu, VGC and Eurogamer for what Japan has
  not carried. The `culture` desk keeps film / TV / music; a games story
  lives here.
- **Upcoming releases** — once a week (the Monday edition, or the first
  edition after a week without one) a short `written` calendar item,
  `story: "game-releases"`: what comes out in the next two weeks, from
  ファミ通's schedule — date, title, platforms, one line on what each
  notable one is. Pick the ones worth knowing, not all two hundred.
  Between calendars, a date announced, moved or cancelled for a game people
  are waiting for is its own item.
- **GTA6 (グランド・セフト・オートVI)** — the game the user is playing now
  (PS5 / Xbox; released November 2026). Every patch and what it changes,
  GTA Online additions, Rockstar's announcements, sales and records, and
  above all what players are finding and saying: the 5ch 家庭用ゲーム
  running thread (`【GTA6】Grand Theft Auto VI`) and X via Yahoo!リアルタイム
  as a `digest` with real posts; for the press, IGN Japan first (its
  news feed is the richest on the game — pass its pieces through
  `native`), then AUTOMATON's `GTA6` search feed and Game*Spark. ハード・業界 threads about it are mostly
  console-war bait — use one only when the thing being argued about is
  itself news. **Spoiler rule:** no story beats, mission outcomes or
  endings in headline, summary or body; discoveries, systems, vehicles,
  bugs, money methods and the map are fine. A guide-shaped piece ("how to
  find X") is not an item.

- **Pokémon, Elden Ring / Nightreign, handheld gaming PCs** — Japanese
  side is rich. Press items from 4Gamer, AUTOMATON (its search feed), Game
  Watch, PC Watch, ASCII, IGN Japan when something happens; the 5ch
  running threads (ポケモン, 家ゲーRPG, PCゲーム, Steam) for what players are
  saying — as a `digest` with real posts (a long one when the thread is
  good). Skip merchandise announcements. Use the Japanese names of Pokémon, moves
  and items; the English name once in brackets where the user would not
  recognise it.
- **Old School RuneScape, Guild Wars, Hitman, Crimson Desert** — official
  posts via the Steam news API and the OSRS feed. `written`, from the
  English post: what changed, in the order a player cares about. Game
  terms stay in English where no Japanese version exists.
Publish for a community when something happened **or when its players
are talking about something** — a strategy argument, a discovery, a
complaint about a patch is an item.
