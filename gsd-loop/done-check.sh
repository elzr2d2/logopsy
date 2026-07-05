#!/usr/bin/env bash
# done-check.sh — the loop's ONLY clean terminator.
#
# The autonomous respawn loop cannot know it is finished unless "done" is
# reducible to a machine-checkable command (adversary finding #9). This script
# must exit 0 when the objective's done-signal is met, non-zero otherwise.
#
# EDIT THIS per project. It must reflect the immutable spec's done-signal —
# NOT a vibe. If your phase's done-signal can't be expressed as a command,
# fix the spec before running the loop; an unfalsifiable goal makes the loop
# either stop early or never stop.
#
# Examples (uncomment / adapt ONE or combine):
#
#   # 1. A test suite passes:
#   npm test --silent >/dev/null 2>&1 || exit 1
#
#   # 2. A specific sentinel the run is instructed to write on completion:
#   grep -q '^status: complete$' .planning/STATE.md 2>/dev/null || exit 1
#
#   # 3. All roadmap phases marked complete (GSD milestone done):
#   #    (uses the SDK the workflows already resolve)
#   # node get-shit-done/bin/gsd-tools.cjs query roadmap.analyze \
#   #   | grep -q '"all_complete":true' || exit 1
#
#   # 4. A build artifact exists:
#   test -f dist/bundle.js || exit 1

set -euo pipefail

# ---- DEFAULT: fail closed. Replace with your real check. --------------------
echo "done-check: no check configured — edit gsd-loop/done-check.sh" >&2
exit 1
