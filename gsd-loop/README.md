# gsd-loop — automated detect → checkpoint → respawn

Runs a GSD project to completion across many fresh Claude sessions, checkpointing
and respawning before context degrades. The loop lives in a wrapper process, not
in any session — **a Claude session cannot respawn itself.**

## Why it's built this way (confirmed constraints)

- **Stop hooks do NOT fire in `claude -p` headless mode.** So detection can't be a
  hook — it's the wrapper reading `--output-format json`.
- **`output_tokens` in transcripts/streams is ~2x undercounted** (claude-code
  #27361). We ignore it. We use `input_tokens + cache_read + cache_creation` =
  actual **context occupancy**, which is reliable and is what we care about.
- **Opus 4.8 / Sonnet 5 window = 1,000,000 tokens** (standard, not beta).
- `--continue`, `--resume`, `--dangerously-skip-permissions` all work in `-p`, and
  the process exits when the turn ends, so the bash loop regains control.

## The loop

```
seed (resume if HANDOFF.json exists, else your task) ─ fresh session
      │
      ▼
  ┌── run one bounded chunk (--continue for momentum)
  │   read context occupancy from --output-format json
  │   done-check.sh passes? ──────────────► exit 0  ✅
  │   chunks ≥ MAX_CHUNKS / handoffs ≥ MAX_HANDOFFS ► abort 1  ⛔
  │   context ≥ TRIP_PCT (70%)?
  │        no ─► loop (keep same session)
  │        yes ─► /gsd-pause-work  (handoff in the STILL-SMART session)
  │              assert HANDOFF.json exists (else abort — no blind respawn)
  │              /gsd-resume-work  in a FRESH session (no --continue)
  └───────────────► loop
```

Trip at **70%, not 90%** — the handoff must be written while the model is still
sharp, or the handoff itself is degraded and poisons the next session at birth.

## Run

```bash
# from the PROJECT ROOT (where .planning/ lives), in Git Bash:
bash gsd-loop/gsd-loop.sh "Build what .planning/ROADMAP.md describes"

# resume an interrupted loop — just rerun; it consumes any waiting HANDOFF.json:
bash gsd-loop/gsd-loop.sh
```

### First, configure the done-signal

`done-check.sh` fails closed by default — the loop won't stop until you edit it.
It is the loop's ONLY clean terminator. Make it a real command (a passing test,
a `status: complete`, an artifact exists). If your done-signal can't be a command,
fix the spec before running — an unfalsifiable goal makes the loop never stop.

### Tunables (env)

| Var | Default | Meaning |
|-----|---------|---------|
| `TRIP_PCT` | `70` | % of window that triggers handoff |
| `WINDOW` | `1000000` | context window tokens |
| `MAX_HANDOFFS` | `12` | respawn cap (loop-forever backstop) |
| `MAX_CHUNKS` | `200` | total invocation cap |
| `WORK_SEED` | bounded next-action | prompt per work chunk — keep it BOUNDED |
| `MODEL` | (unset) | pass a specific model id |

## How it composes with the in-session guards (already added to GSD)

The wrapper's caps are the outer backstop. The real convergence detection lives
inside `/gsd-resume-work`, which runs on every respawn:

- **loop_guard_check** — reads `.planning/HANDOFF-LOG.jsonl`; halts if the last 3
  handoffs made zero committed progress (stall) or the handoff cap is hit.
- **verification gate** — handoff pointers must resolve, git SHA must match, the
  FULL spec is re-read, `next_action` is cross-checked against the done-signal.
- **reasoning ledger** — `rejected_alternatives` + `dead_ends` load so the fresh
  session doesn't re-walk paths already proven wrong.

So a stuck loop is caught from BOTH sides: the wrapper counts hops, the resume
step checks whether the hops actually advanced.

## Known limits

- **Ballooning inside one chunk.** No in-session interrupt exists headless, so if a
  single chunk runs long it can blow past 70% before the wrapper checks. Mitigate
  by keeping `WORK_SEED` bounded (one task/plan per chunk). This is the price of
  no headless Stop hook.
- **No live TUI.** Full automation is headless. You watch via `.planning/.loop-runs/`
  JSON dumps and git history, not an interactive screen.
- **Secondary degradation signals** (re-reading same files, rising tool-error rate)
  are not yet wired — detection is context-% only. Add later if 70% proves too late.
- **Concurrency / atomic handoff writes** not handled — single-runner assumption.

## Interactive alternative (semi-auto)

If you want to keep the live TUI: a `Stop` hook CAN read `transcript_path` and warn
"context at 72% — run /gsd-pause-work" in interactive mode (hooks fire there). But
the session still can't self-respawn — you (or a terminal-watching wrapper) relaunch.
Ask if you want that hook built as a separate, optional piece.
