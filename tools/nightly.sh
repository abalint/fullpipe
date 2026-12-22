#!/bin/zsh
# nightly.sh — start the night run and exit when it is done.
#
# The sync server's clock (server/nightly.py) runs this once a night; the
# launchd plist (server/app.fullpipe.nightly.plist) is the alternative for a
# machine where the server is not kept running — use one, not both. It is
# a plain program, not a waiting session: it makes sure the sync server is
# up, starts one headless Claude Code run of the /nightly skill, keeps the
# Mac awake for exactly as long as that run lasts, and leaves a transcript
# under ~/immersion/nightly/. If the run dies before publishing anything,
# it writes the edition's status line itself so the phone shows why.
#
#   tools/nightly.sh            run now (what the server's clock calls)
#   tools/nightly.sh --dry      print what would run, start nothing

set -u
REPO="${0:A:h:h}"
cd "$REPO" || exit 1
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

PY="$REPO/.venv/bin/python"
DAY=$(TZ=America/Denver date +%F)
OUT="$HOME/immersion/nightly"
LOCK="$OUT/.running"
mkdir -p "$OUT"

# What an unattended run may never do, whatever it decides it needs.
# (Interactive sessions are not restricted by this — only this launch.)
DENY=(
  "Bash(adb *)" "Bash(*/adb *)" "Bash(*pm clear*)" "Bash(*adb uninstall*)"
  "Bash(git commit*)" "Bash(git push*)" "Bash(git reset*)" "Bash(git checkout*)"
  "Bash(sudo *)" "Bash(launchctl *)" "Bash(pmset *)"
  "Bash(rm -rf $HOME/immersion*)" "Bash(rm -rf ~/immersion*)"
  "Bash(*rm *-r* /Volumes/*)" "Bash(mv /Volumes/library*)"
)
# --chrome: a headless (-p) run is not given the Claude in Chrome tools
# unless asked, even with them on by default for interactive sessions —
# without it the newsroom's X lane falls back to Yahoo!リアルタイム/Togetter.
# --model opus: the lead must be Opus. Left on the session default (Fable) it
# hit the Fable usage limit at 22:13 on 2026-11-30, the run exited, and the
# exit killed the recommend agent before its picks were curated (12 videos
# left at `prepared`).
CMD=(claude -p "/nightly" --model opus --chrome --permission-mode auto
     --disallowedTools "${DENY[@]}"
     --output-format stream-json --verbose)

# A -p run waits only 10 minutes after the lead's last turn for background
# agents, then kills them. On 2026-12-02 the lead finished the news side at
# 22:28 and ended its turn while the recommend agent was still curating; at
# 22:38 the CLI killed it and its curate agents, leaving 7 picks `prepared`.
# The recommend lane runs 1–3 h, so let background work finish (bounded at
# 6 h — the lock below treats an 8 h run as crashed).
export CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=$((6 * 3600 * 1000))

# Second chance: YouTube jobs the run left `prepared`/`curating` (killed lane,
# usage limit) get one follow-up run that only curates them to `staged`.
SWEEP_PROMPT='Unattended curate sweep for the fullPipe Immersion Workstation, run by tools/nightly.sh after the /nightly run. Never ask anything. Run `.venv/bin/python -m server.jobqueue list` and take every job whose id starts with yt_ and whose state is prepared or curating. For each: set-state <id> curating, then spawn one Opus curate subagent per episode (all in parallel) using the prompt template in skills/autopilot/SKILL.md step 2a, plus: read skills/recommend/CURATE_BRIEFING.md in full, and keep scratch files in a per-episode subdir of the scratchpad. Wait for every subagent; report each episode as staged or failed with the reason. Touch nothing else.'
SWEEP=(claude -p "$SWEEP_PROMPT" --model opus --permission-mode auto
       --disallowedTools "${DENY[@]}"
       --output-format stream-json --verbose)

leftover() {   # count YouTube jobs stuck before `staged`
  "$PY" -c "
import os, sqlite3
c = sqlite3.connect('file:' + os.path.expanduser('~/immersion/queue.db') + '?mode=ro', uri=True)
print(c.execute(\"select count(*) from jobs where id like 'yt\\_%' escape '\\\\' and state in ('prepared','curating')\").fetchone()[0])" 2>/dev/null || print 0
}

if [[ "${1:-}" == "--dry" ]]; then
  print -r -- "day:  $DAY"
  print -r -- "log:  $OUT/$DAY.jsonl"
  print -r -- "run:  caffeinate -i -s ${(q)CMD[@]}"
  exit 0
fi

# one run at a time; a lock older than 8 hours is a crashed run
if [[ -d "$LOCK" ]] && [[ -z $(find "$LOCK" -maxdepth 0 -mmin +480 2>/dev/null) ]]; then
  print -r -- "$(date +%FT%T) already running — skipped" >> "$OUT/launcher.log"
  exit 0
fi
rm -rf "$LOCK"; mkdir "$LOCK"
trap 'rmdir "$LOCK" 2>/dev/null' EXIT

# the sync server (and its worker) must be up for Stage 1 and for the phone
# (config host "tailscale" means this machine's tailnet address — resolve it
# the way the server does)
SERVER=$("$PY" -c "
import json, sys
sys.path.insert(0, '.')
from server.app import resolve_host
s = json.load(open('config.json')).get('server', {})
print('http://%s:%s' % (resolve_host(s.get('host', 'tailscale')), s.get('port', 8321)))" 2>/dev/null)
if ! curl -s -m 5 "$SERVER/health" >/dev/null 2>&1; then
  nohup "$PY" -m server.app >> "$REPO/server.log" 2>&1 &
  disown
  sleep 10
fi

print -r -- "$(date +%FT%T) start $DAY" >> "$OUT/launcher.log"
caffeinate -i -s "${CMD[@]}" >> "$OUT/$DAY.jsonl" 2>> "$OUT/$DAY.err"
rc=$?
print -r -- "$(date +%FT%T) end $DAY rc=$rc" >> "$OUT/launcher.log"

n=$(leftover)
if (( n > 0 )); then
  print -r -- "$(date +%FT%T) sweep $DAY: $n video(s) left before staged" >> "$OUT/launcher.log"
  caffeinate -i -s "${SWEEP[@]}" >> "$OUT/$DAY.sweep.jsonl" 2>> "$OUT/$DAY.err"
  print -r -- "$(date +%FT%T) sweep end $DAY rc=$? left=$(leftover)" >> "$OUT/launcher.log"
fi

# safety net: no edition for today, or one with neither items nor a status
# line → say so on the phone
"$PY" - "$DAY" "$rc" <<'PYEOF'
import sys
sys.path.insert(0, ".")
from lib_config import load_config
from tools import news as N
day, rc = sys.argv[1], sys.argv[2]
cfg = load_config()
e = N.load_edition(cfg, day)
if not e["items"] and not e.get("status"):
    N.set_status(cfg, day, f"夜の実行が終わりませんでした（終了コード {rc}）。記録：~/immersion/nightly/{day}.err")
PYEOF
exit $rc
