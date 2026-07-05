#!/usr/bin/env node
// Parse `claude -p --output-format json` output on stdin.
// Prints one line: "<context_tokens> <session_id> <result_len>"
//
// context_tokens = input_tokens + cache_read_input_tokens + cache_creation_input_tokens
// summed across modelUsage (camelCase) OR the top-level usage block (snake_case),
// whichever is present. This is the CONTEXT OCCUPANCY sent to the model on the last
// turn — the reliable budget signal. We deliberately IGNORE output_tokens: the
// transcript/stream undercounts it ~2x (claude-code issue #27361), and it isn't
// part of context occupancy anyway.
//
// Exits non-zero (prints "ERR ...") if stdin isn't parseable JSON, so the caller
// can fail loud instead of treating a broken run as 0 tokens.

import { readFileSync } from "node:fs";

function readStdin() {
  try {
    return readFileSync(0, "utf8");
  } catch {
    return "";
  }
}

const raw = readStdin().trim();
if (!raw) {
  console.log("ERR empty-stdin");
  process.exit(3);
}

let obj;
try {
  obj = JSON.parse(raw);
} catch {
  // Some setups emit stream-json (one JSON object per line). Take the last line.
  const lines = raw.split(/\r?\n/).filter(Boolean);
  for (let i = lines.length - 1; i >= 0; i--) {
    try {
      obj = JSON.parse(lines[i]);
      break;
    } catch {
      /* keep scanning upward */
    }
  }
  if (!obj) {
    console.log("ERR unparseable-json");
    process.exit(3);
  }
}

// Pull the three input-side counters from a usage-shaped object, tolerating
// both camelCase (modelUsage) and snake_case (top-level usage / API style).
function ctxOf(u) {
  if (!u || typeof u !== "object") return 0;
  const g = (...keys) => {
    for (const k of keys) {
      const v = u[k];
      if (typeof v === "number" && Number.isFinite(v)) return v;
    }
    return 0;
  };
  return (
    g("input_tokens", "inputTokens") +
    g("cache_read_input_tokens", "cacheReadInputTokens") +
    g("cache_creation_input_tokens", "cacheCreationInputTokens")
  );
}

let ctx = 0;

// Prefer modelUsage — it's per-model and reflects the actual last-turn context.
// With multiple models in a session, take the MAX (the largest single context
// window seen), which is the closest proxy to "how full is the window now".
if (obj.modelUsage && typeof obj.modelUsage === "object") {
  for (const key of Object.keys(obj.modelUsage)) {
    ctx = Math.max(ctx, ctxOf(obj.modelUsage[key]));
  }
}

// Fall back to top-level usage if modelUsage was absent or yielded 0.
if (ctx === 0 && obj.usage) {
  ctx = ctxOf(obj.usage);
}

const sid = obj.session_id || obj.sessionId || "";
const resultLen =
  typeof obj.result === "string" ? obj.result.length : 0;

if (ctx === 0) {
  // Parseable JSON but no usage numbers — treat as an error, not "empty context".
  console.log(`ERR no-usage-fields ${sid}`);
  process.exit(4);
}

console.log(`${ctx} ${sid} ${resultLen}`);
