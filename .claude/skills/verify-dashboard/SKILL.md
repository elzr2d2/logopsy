---
name: verify-dashboard
description: Use when changing render.py or command_center.py and needing to see the result, verifying dashboard/report HTML visually, or before committing any HTML/CSS change in logopsy.
---

# Verify Dashboard Rendering

## Overview

`render.py` and `command_center.py` are pure string functions — tests assert
substrings, but layout/spacing/color regressions only show in a browser.
Render fixture data, open it, look at it. Substring tests are not visual QA.

## Steps

1. Run the render tests first:
   ```bash
   pytest tests/test_render.py tests/test_command_center.py -q
   ```
2. Generate fixture HTML (no Datadog needed). Write a scratch script that
   builds `AutopsyReport` + `CorrelationResult` fixtures with:
   - ≥2 clusters (one with findings + errors, one without — exercises the
     "no findings derived" placeholder)
   - history list with mixed counts including 0 (exercises clean-run ticks)
   - one configured + one unconfigured source (exercises health strip)
   Call `render_command_center(...)` / `render_autopsy(...)`, write to a temp
   HTML file.
3. Open it (or use the browse skill headless + screenshot). Check:
   - both light and dark (the LIGHT toggle button)
   - hover tooltips on timeline beats and ledger bars
   - a narrow viewport (~560px) — cards must stack, nothing overflows
4. Zero external requests rule: the page must contain no `http(s)://` asset
   URLs except Datadog deep-links inside `<a href>`.

## Common mistakes

| Mistake | Fix |
|---|---|
| Trusting substring tests as visual proof | Always open the rendered page |
| Fixtures with only happy-path clusters | Include a no-findings + clean-run case |
| Checking dark mode only | Click the theme toggle too |
