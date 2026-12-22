# Manga — volumes from the media server, read on the phone (2026-09-14)

The reading sibling of the video pipeline. A manga volume goes through the
same spine — a sentence track → coverage → any-word popup → ledger
exposures — but the "transcript" starts as what the desktop GPU reads off the page
scans (the pages themselves come off the media server's mount), and the phone renders it as an invisible, tappable, colour-washed
layer over the original art instead of playing anything. Nothing new lives in
the ledger: manga rows are episodes of kind `manga`, their marks are ordinary
tap batches (encounter mode `manga`), and exposure credit is the same
"the line played" rule — with page pseudo-times, so it reads as "the page was
on screen".

## Topology

```
Media server (Raspberry Pi, SMB share `library` mounted on the Mac — read-only user data)
  └─ /Volumes/library/Japanese/manga/<Series>/<VOL n (JA)>/NNN.jpg
PC (GPU box only — tools/pcremote.py over ssh)
  └─ I:/transcribe/fullpipe_manga_src/<slug>/vNN/   the pages, parked by the Mac for the boxing (dropped after)
  └─ gpu_service/ocr_volume.py  (mokuro venv, RTX 2070S)
       comic-text-detector → bubble boxes · manga-ocr → text per line
       cache: I:/transcribe/fullpipe_manga/<slug>/vNN/<page>.json (+ _done.json)
Mac (tools/manga.py, run by the worker)
  └─ episodes/manga_<slug>_vNN/
       pages/NNN.jpg      copied off the mount as-is
       ocr/NNN.json       mokuro's raw result (kept for rebuilds)
       transcript.json    bubble sentences in reading order, pseudo-timed
       manga.json         per page: file, size, blocks {box, vertical, font_size,
                          lines (chars per printed line), sents (idxs)}
       coverage.json      the usual Stage 1 output (tokens, candidates, exposures)
       curate.json        the /immerse manga pass: defs + synopsis (→ staged)
Phone (mobile: manga.ts · manga-layout.ts · views/manga-reader.ts · Read tab)
  └─ manga/<id>/{manga.json, transcript.json, definitions.json, pages/*}
```

## Identity and lifecycle

- Source `manga://<slug>/<n>` → job/episode id `manga_<slug>_vNN` (derivable
  offline, like `ser_` / `page_`). Rows carry `series`, `series_title`,
  `ep_no` (= volume) — the phone groups volumes under one header in order.
- `queued → downloading` (pages off the mount, pushed to the PC, OCR there —
  narrated "ocr: page 12/215" on the row — JSON pulled back)
  `→ tokenizing → prepared`. Readable at `prepared`.
- `/immerse` Step 1.6 (manga pass) writes `curate.json` (defs for names,
  sound words, slang; a synopsis) and the row goes `staged`. No cards, no
  prep doc, no picks, no recommender footprint.
- "Finished" = `POST /watched` from the reader's ✓ (never mints cards), or
  the play-fraction rule once the sittings cover 80 % of the pages.
- `DELETE /jobs/{id}` refuses manga rows without `?force=true` (they carry
  `series`); the phone's swipe-delete is local. `tools.manga remove <slug>
  [--remote]` is the real removal. The scans on the media server are never touched.

## Pseudo-time (why nothing in the ledger changed)

Every bubble sentence gets `start = page_index × 30 + k × 0.1` (k = bubble
order on the page). The reader records a viewtime sitting (kind `read` — a third VIEW_KIND, active like `watch` for exposure credit and the finished marker, tallied on its own on the Progress tab)
whose `played` ranges are page spans `[p×30, (p+1)×30]` for each page that was
on screen ≥ 1 s (capped at 5 min per page, paused in the background), with
`duration = pages × 30`. `ledgerctl.load_coverage` / `_exposure_credit` then
credit exactly the words on the pages read, a revisited page counts twice,
and the Progress tab counts the reading time as immersion. `manga.page_secs`
carries the constant to the phone.

## OCR

mokuro 0.2.5 (`MangaPageOcr`) in `I:/transcribe/mokuro/.venv` (Python 3.11,
torch 2.6+cu124 — transformers 4.x refuses `torch.load` below 2.6;
`transformers<5` — 5.x cannot load manga-ocr's image-processor config).
~3 s/page on the 2070 Super (~10 min per volume). Progress streams over ssh.

Reading order is reconstructed without panel detection
(`tools.manga.sort_blocks`): tiers by vertical overlap top→bottom, columns by
horizontal overlap right→left within a tier, top→bottom within a column. Good
enough for a transcript; the reader itself doesn't depend on it.

manga-ocr reads base text and mostly ignores furigana — but see "The AI
read": since 2026-09-14 its text is a draft only. Measured on the two
test volumes: Dandadan (no furigana) reads cleanly; Dragon Ball Color
(furigana) has ~1 in 5 bubbles with a ruby merged into the text (`どうしや`
for 自動車, `じいっい` for じい). Those are left as OCR misses — the manga
pass skips them — rather than hand-fixed.

## The AI read (2026-09-14, later the same day)

mokuro's text is only a **draft**. The real transcription is done by Opus
subagents reading the lettering (`/manga read <id>` — skills/manga/READ_PROMPT.md):

```
tools.manga read-prep   → ocr/read/sheets/<stem>.png (every mokuro box cut out of
                          the clean scan, upscaled 2–3×, tiled on white in reading
                          order under its number — the default read, 2026-10-18)
                          ocr/read/pages/<stem>.png (the page with every box
                          outlined + numbered — the "page read", on request)
                          ocr/read/manifest.json (boxes + drafts + order + both renders)
Opus agents (5–6 in parallel, ~45 pages each, 10–15 min)
                        → ocr/read/<stem>.json  {blocks: {k: {lines, gloss, speaker, say}}, cast, missed}
tools.manga read-apply  → transcript.json / manga.json rebuilt from the read
                          (empty boxes dropped: watermarks, logos), read/lines.json
                          (bubble gloss → every sentence idx of the bubble),
                          coverage re-run; manga.json read_by = "opus"
```

The reading agent transcribes **and writes the bubble's plain-English
meaning in the same pass** — glosses reflect the conversation on the page,
puns, references.

**Why sheets (2026-10-18).** Measured over the eleven volumes read so far
(~14,000 bubbles with both a mokuro draft and an Opus read), the draft is
content-exact on 82–93 % of bubbles, so a text-only pass over it would ship
7–14 % wrong bubbles (同収 for 回収, 聖城 for 聖域, whole bubbles swapped for
other sentences) that no text model can see — the lettering has to be read.
But it does not have to be read *in the artwork*: the full-page read stalled
on fanservice pages (Dragon Ball v1 044–045, Nagatoro's teasing chapters)
and needed per-box crops anyway for dense lettering. A sheet is the crops
alone — nothing on it to decline, every tile already zoomed, the furigana
still visible for the `say` names. The cost: no panels, so no speaker
attribution — a sheet-read volume is voiced by one **narrator**
(`manga.voice.default_voices.narration`, Kaori — a confident adult woman,
conversational rather than story-narration, and no character's voice), and
glosses that would need the picture stay literal. The page read remains for
a volume the user wants voiced per character. `/transcript` serves `read/lines.json`
glosses under the curate pass's `lines` (overrides only). The `/immerse`
manga pass now requires `read-status … applied: true` and does defs +
synopsis; it keys on sentence idxs, which the read rewrites, so order matters.

**Readings and word units** (2026-11-29, UNITS.md). After `read-apply` the
volume goes through the shared proof layer the newsroom uses
(`tools.units sheet | apply | status`): agents correct how each bubble's
words are cut and read, the corrections live in `<episode>/units.json`
keyed by bubble text, and coverage applies them — so the furigana and the
popup reading come from a reader, not from the segmenter's guess. Digit
numerals and their counters are read by rule for every kind
(`engine/numbers.py`).

Why keep mokuro at all: the detector's boxes are the geometry the overlay
needs, and a vision model can't return pixel-accurate boxes. Its draft is
shown to the agent as a hint, labelled as often wrong.

## The reader (phone)

Behaviours ported from the comicReader app (Kotlin/Compose, the user's
reader): its reading modes — page order RTL (default) or LTR, or a vertical
scroll — and its "Scroll" checkbox, continuous scrolling (every page in one
strip: fit to the stage width and stacked when vertical, fit to the height
and side by side otherwise, page 0 at the right end for RTL; flung with the
finger; only the pages within a viewport of the window are mounted) versus
one page at a time; both remembered per series and as the default for the
next series, exactly as the app does. Paged: tap zones (far side in the
reading direction turns forward — top/bottom thirds when vertical — centre
toggles the chrome), swipe to turn at 1× (the page rides with the finger,
springs back if the swipe doesn't commit), spreads (w/h > 1.2) fit to
width. A zoomed page only pans — comicReader's pull-past-the-edge turn was
dropped on 2026-09-14 at the user's request: reading a panel up close must
never skip a page. Always: pinch 1–5× and double-tap 1↔2× about the finger,
pans keep their momentum after the finger lifts, zoom kept across page
turns, resume at the last page, page slider. In continuous mode the page under the viewport's
centre is the current page — the counter, the resume point and the
ReadRecorder's page follow it, so exposure credit still goes to the pages
that were actually on screen. The overlay lays each
bubble's tokens back into its printed lines by character count
(`manga-layout.blockLines`) and each line onto its own OCR box — `line_boxes`
per block in manga.json, from mokuro's `lines_coords`, whenever the polygons
pair one-to-one with the read's lines (97 % of Dandadan's bubbles, 87 % of
Dragon Ball's); the glyphs are sized to the line's pitch and spread with
letter-spacing so each sits on the printed one; then, since mokuro's boxes
run loose (a tenth longer than the lettering, which is packed tighter than
one em), the phone measures the scan itself once it loads (mobile
`manga-ink.ts`: ink runs along each line's axis, reconciled with the read's
character count) and pins each token to its glyphs' ink — and a bubble
without boxes shares its block box evenly as before (`tools.manga rebuild <id>` re-emits
the structure for a volume already read, without touching coverage) — so the
washes sit on the printed words — the
player's paints (mobile `highlight.ts`, one pass for both surfaces: the
global lists, high-value candidates, the i+1 target, unknowns, phrase spans
and grammar units from their own state) under the player's off / focus /
learn tiers; `T` shows the OCR text (checking a bubble), `◨` cycles the tier. The gloss popup,
mark cycle, lookups and live sync are the player's, unchanged.

## The voice track (2026-10-04)

Every bubble of a volume is also a short ElevenLabs clip — pre-rendered
once on the Mac, shipped with the pages, played by the reader on demand
(long-press a bubble, or ▶ in the popup's foot). Pre-rendered, not
generated at tap time, because the reader is offline-tolerant and a
volume is 10–30k characters (≈ one to three dollars at list price,
roughly a Starter plan's month at the user's three-volumes-a-month pace);
see tools/manga_voice.py for the full rationale.

```
read agents (READ_PROMPT.md)   per block: speaker + say (names in kana, flavour
                               cleaned, null = not voiced) + a per-file cast
tools.manga voice prep <id>    voice/manifest.json (bubbles + series cast + synopsis);
                               pages whose read lacks the fields → VOICE_PROMPT.md
                               agents write voice/pages/<stem>.json (text-only pass)
tools.manga voice apply <id>   voice/script.json — read fields first, voice pages
                               second, lettered text last; cast merged into
                               <work_dir>/manga/<slug>/cast.json (name → kana, gender,
                               age, note, voice_id)
tools.manga voice cast <slug> --set 名前=<voice_id>   (else manga.voice.default_voices, most
                               specific key first: gender:age:dialect → gender:dialect →
                               gender:age → dialect → gender → neutral; the read's cast
                               carries age + dialect — kansai / kyushu / tohoku / inaka /
                               rough / archaic — so "female:old" or "male:kansai" needs no
                               per-character mapping)
tools.manga voice tts <id> [--dry-run] [--pages a-b]   one request per bubble (eleven_v4,
                               language ja, neighbours as previous/next_text), 3 in
                               flight; clips.json keeps a signature per clip so a
                               re-run renders only bubbles whose text/voice/model
                               changed; usage checked against the account first;
                               each clip levelled as it lands (below)
tools.manga voice normalize <id> [--force]   re-level clips/ from raw/ — a track
                               rendered before the step or after a target change;
                               no ElevenLabs traffic
voice/index.json               what the phone fetches: clips with sentence idxs
                               (+ the loudness the track was levelled to)
```

**Loudness (2026-10-14).** ElevenLabs returns each bubble at whatever level
the voice happened to produce: vol 3 of Nagatoro measured −40 to −9 LUFS
across its 995 clips (p10 −24.7, median −19.5, p90 −15.3), and most clips
already peak within a few dB of full scale — so the track was quiet overall
and uneven bubble to bubble, and turning it up alone would have clipped half
of it. Every clip now gets one measured gain to
`manga.voice.loudness.target_lufs` (−16 LUFS, the podcast/phone norm)
through a lookahead limiter at `true_peak_db` (−1 dBTP): quiet, dynamic
bubbles simply get louder, peaky ones lose a few dB of transients. The
render as returned stays in `voice/raw/`, the levelled copy in
`voice/clips/` is what the server serves; `clips.json` records the measured
in/out loudness and gain per clip. Both directories are mirrored by the
archive. On the vol 3 sample the spread went from 14.5 dB to ~2.5 dB
(levelled clips land at −16.4…−18.8; the limiter's gain reduction accounts
for the low end). Set `loudness` to null in config.json to ship raw.

Phone: `downloadMangaVoice` (mobile `manga.ts`) pulls the index (404 = no
track) and the clips not on disk, in the background on every reader open,
so a volume already on the phone picks the track up when the Mac renders
it, and a re-render (new `built_at`) replaces it. The reader maps the
tapped sentence to its clip (`voiceBySent`); playback is a plain `Audio`
element on the local file (never the passive-audio service — a bubble is
not a listening sitting). Once a bubble has been read aloud a floating
"▶ <next speaker>" button appears above the bottom bar (2026-10-09):
each tap plays the following bubble in the track's reading order
(`nextVoiceClip`), turning the page / scrolling the strip first when the
next bubble is on another page, and disappears after the volume's last
bubble. Drag it to wherever the thumb likes it — the spot is remembered
(stage fractions, clamped on resize); a still press plays, a drag only moves. Nothing about exposure changes: hearing a bubble is not a mark.

## Retention (2026-10-04)

| where | what | reclaim | restore |
|---|---|---|---|
| phone | pages + sidecars + voice clips under `manga/<id>/` | swipe-delete = **phone-local only** (the row stays, the ledger keeps every mark and exposure) | ⬇ / open the volume again |
| Mac | `episodes/manga_<slug>_vNN/` (pages, ocr + read, voice, coverage, curate) | `tools.manga remove` — **refuses unless the archive is current** (`--force`) | `tools.manga restore <slug>` |
| media server (t7) | `fullpipe_archive/manga/<slug>/` — everything derived (reads with speaker/say, voice clips, coverage, curate, manifest, cast, queue snapshot); not the scans | never | — |
| media server (library) | the scans | **never** | — |

The mirror is written three ways: `tools.manga archive <slug>|--all` by hand,
by the server the moment a volume flips to read/watched (same hook as a
series episode), by `tools.manga voice tts` right after a render, and by
the nightly backup (`tools/backup_ledger.sh`). Nothing is ever deleted
from the archive. So deleting a volume on the phone costs nothing, and a
dead Mac costs nothing but the page copies, which come back off the share.

## Server API additions

| route | role |
|---|---|
| `GET /manga/library[?refresh=true]` | the manga root on the media server: series → volumes (+ queue state, + the slug each was ingested under), `scanning`. The walk takes a minute or more over SMB, so it is kept in `<work_dir>/holdings_manga.json` and renewed in the background (`tools/holdings.py`, 6 h) |
| `GET /manga/cover/{slug}` | a manga's cover, ingested or not: its first volume's first page, small (`tools/posters.py`, kept in `<work_dir>/series_posters/manga/`) |
| `POST /manga/ingest {remote_dir, volumes?, title?, slug?}` | manifest + enqueue (the Read tab's 📚 picker) |
| `GET /manga/{id}` | `manga.json` |
| `GET /manga/{id}/page/{file}` | one page scan (`media_auth`: header or `?t=`) |
| `GET /manga/{id}/voice` | the voice track index (`voice/index.json`); 404 = none yet |
| `GET /manga/{id}/voice/{file}` | one bubble clip, audio/mpeg (`media_auth`) |

`/transcript`, `/definitions`, `/episodes/{id}/paint`, `/taps`, `/watched`,
`/viewtime` work unchanged (`is_text_kind` covers the no-cards branches).
