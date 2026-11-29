# Desks

One section per desk. `desk` is the slug in the article file; `desk_label`
is what the phone shows. Endpoints are in SOURCES.md.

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
comments from はてブ, ヤフコメ or 5ch, `native: true`, copied exactly.
A long 5ch thread worth reading whole can instead be queued for the
thread reader (it is a page job, not a news item).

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

## culture — カルチャー

Pop culture in both countries: film, TV, music, anime, games as an
industry. Sources: Variety, Polygon, Kotaku, Eurogamer, AV Club,
Pitchfork; はてブ エンタメ / アニメとゲーム, 芸スポ速報+, the Japanese game
press. Events, releases, deaths, controversies people will reference.
Japanese items `native` where a body is available.

## games — ゲーム

The user's communities.

- **Pokémon, Elden Ring / Nightreign, handheld gaming PCs** — Japanese
  side is rich. Press items from 4Gamer, AUTOMATON (its search feed), Game
  Watch, PC Watch, ASCII, IGN Japan when something happens; the 5ch
  running threads (ポケモン, 家ゲーRPG, PCゲーム, Steam) for what players are
  saying — as a `digest` with real posts, or queue the thread itself.
  Skip merchandise announcements. Use the Japanese names of Pokémon, moves
  and items; the English name once in brackets where the user would not
  recognise it.
- **Old School RuneScape, Guild Wars, Hitman, Crimson Desert** — official
  posts via the Steam news API and the OSRS feed. `written`, from the
  English post: what changed, in the order a player cares about. Game
  terms stay in English where no Japanese version exists.
- **Comic books** — CBR, Bleeding Cool, AIPT: announcements, creative-team
  changes, notable releases of the week. `written`.

Publish for a community only when something happened.
