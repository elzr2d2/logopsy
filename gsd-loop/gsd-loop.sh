#!/usr/bin/env bash
# gsd-loop.sh — automated detect → checkpoint → respawn loop for Claude Code.
#
# Owns the loop OUTSIDE any session (a session cannot respawn itself). Drives
# headless `claude -p`, reads real context occupancy from --output-format json
# (Stop hooks do NOT fire in -p, so detection lives here, not in a hook), and
# when context crosses the trip threshold: writes a handoff in the old session,
# then starts a FRESH session that resumes from it.
#
# Requires: claude CLI, node (for parse-usage.mjs), git repo with .planning/.
# Run from the PROJECT ROOT (where .planning/ lives):
#   bash gsd-loop/gsd-loop.sh "Build the thing described in .planning/ROADMAP.md"
# If a HANDOFF.json already exists, the arg is ignored and it resumes instead.
#
# Tunables via env: WINDOW, TRIP_PCT, MAX_HANDOFFS, MAX_CHUNKS, WORK_SEED, MODEL.
set -uo pipefail

# ---- Config -----------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WINDOW="${WINDOW:-1000000}"          # Opus 4.8 / Sonnet 5 = 1M standard
TRIP_PCT="${TRIP_PCT:-70}"           # trip EARLY (while still smart), not at 90
MAX_HANDOFFS="${MAX_HANDOFFS:-12}"   # hard cap on respawns (loop-forever backstop)
MAX_CHUNKS="${MAX_CHUNKS:-200}"      # hard cap on total work invocations
MODEL_FLAG=""; [ -n "${MODEL:-}" ] && MODEL_FLAG="--model ${MODEL}"

# One bounded step per invocation so budget is checked BETWEEN chunks. Override
# for coarser/finer granularity. Keep it bounded — a seed that runs a whole
# phase can balloon past the trip point with no chance to check in between.
WORK_SEED="${WORK_SEED:-Resume via /gsd-resume-work, then perform ONLY the single next concrete action (one task, or one plan). Commit it. Then STOP. Do not run the whole phase.}"

CLAUDE_BASE="claude -p --dangerously-skip-permissions --output-format json ${MODEL_FLAG}"
PARSE="node ${SCRIPT_DIR}/parse-usage.mjs"
DONE_CHECK="${SCRIPT_DIR}/done-check.sh"
STATE_DIR=".planning"
RUN_DIR="${STATE_DIR}/.loop-runs"
mkdir -p "$RUN_DIR"

# ---- Preflight --------------------------------------------------------------
command -v claude >/dev/null 2>&1 || { echo "FATAL: claude CLI not on PATH"; exit 2; }
command -v node   >/dev/null 2>&1 || { echo "FATAL: node not on PATH"; exit 2; }
[ -d "$STATE_DIR" ] || { echo "FATAL: no ${STATE_DIR}/ here — run from project root"; exit 2; }
git rev-parse --git-dir >/dev/null 2>&1 || echo "WARN: not a git repo — handoff commits + delta guard degrade"

# ---- Helpers ----------------------------------------------------------------
handoffs=0
chunks=0
CONT=""          # empty on a fresh session's first call; "--continue" thereafter

log() { printf '[gsd-loop] %s\n' "$*"; }

# Run one headless invocation. $1 = prompt, $2 = "fresh" to force a new session.
# Echoes context-token count to stdout (via global CTX/SID); returns claude's exit.
CTX=0; SID=""
run() {
  local prompt="$1" mode="${2:-}"
  local flag="$CONT"
  [ "$mode" = "fresh" ] && flag=""      # respawn: no --continue = clean context
  chunks=$((chunks + 1))
  local out="${RUN_DIR}/chunk-$(printf '%03d' "$chunks").json"

  log "chunk ${chunks} ${mode:+[$mode] }→ ${prompt:0:70}"
  # shellcheck disable=SC2086
  $CLAUDE_BASE $flag "$prompt" > "$out" 2>"${out}.err"
  local rc=$?
  if [ $rc -ne 0 ]; then
    log "claude exited ${rc}; stderr:"; sed 's/^/    /' "${out}.err" | tail -5
  fi

  local parsed; parsed="$($PARSE < "$out")" || {
    log "usage parse failed: ${parsed}"; CTX=0; SID=""; return $rc
  }
  CTX="${parsed%% *}"
  SID="$(echo "$parsed" | awk '{print $2}')"
  CONT="--continue"                     # after any successful call, continue it
  return $rc
}

pct_of() { echo $(( $1 * 100 / WINDOW )); }

# ---- Seed: resume if a handoff is waiting, else start the given task ---------
if [ -f "${STATE_DIR}/HANDOFF.json" ]; then
  log "unconsumed HANDOFF.json found — resuming instead of starting fresh task"
  SEED="Run /gsd-resume-work and continue."
  run "$SEED" fresh
else
  SEED="${1:-Run /gsd-resume-work and continue.}"
  run "$SEED" fresh
fi

# ---- Main loop --------------------------------------------------------------
while :; do
  # 1. Terminate on machine-checkable done-signal.
  if bash "$DONE_CHECK"; then
    log "✅ done-signal met after ${chunks} chunks / ${handoffs} handoffs"
    exit 0
  fi

  # 2. Hard backstops.
  if [ "$chunks" -ge "$MAX_CHUNKS" ]; then
    log "⛔ chunk cap ${MAX_CHUNKS} hit — aborting, surface to human"; exit 1
  fi
  if [ "$handoffs" -ge "$MAX_HANDOFFS" ]; then
    log "⛔ handoff cap ${MAX_HANDOFFS} hit — loop not converging, aborting"; exit 1
  fi

  # 3. Detect: context occupancy vs trip threshold.
  pct=$(pct_of "$CTX")
  log "context: ${CTX}/${WINDOW} tokens (${pct}%), trip at ${TRIP_PCT}%"

  if [ "$pct" -ge "$TRIP_PCT" ]; then
    # ---- CHECKPOINT: write handoff in the CURRENT (still-smart) session ----
    log "trip → writing handoff (pause-work) in current session"
    run "Run /gsd-pause-work. Pointers not payloads; capture rejected alternatives and dead-ends; commit in-flight work first." || true

    if [ ! -f "${STATE_DIR}/HANDOFF.json" ]; then
      log "⛔ pause-work did not produce HANDOFF.json — aborting (won't respawn blind)"; exit 1
    fi

    # ---- RESPAWN: brand-new session, resume from the handoff --------------
    handoffs=$((handoffs + 1))
    log "respawn #${handoffs} → fresh session, /gsd-resume-work"
    CONT=""
    run "Run /gsd-resume-work and continue." fresh
    # resume-work runs the loop_guard_check + verification gate internally;
    # if it detected a stall/cap it will have halted and CTX/HANDOFF reflect that.
    continue
  fi

  # 4. Under budget → keep momentum in the SAME session (amortizes re-reads).
  run "$WORK_SEED"
done
