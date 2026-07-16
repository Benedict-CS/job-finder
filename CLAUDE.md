# CLAUDE.md

Guidance for AI coding agents (and humans) working in this repository.

## What this is

A single-user job aggregator, filter, and application tracker for Taiwan + remote
roles. It scrapes 20+ job boards, deduplicates, tiers matches, pulls interview
reviews, and serves an interactive single-page web UI. No web framework, no build
step — everything is the Python standard library plus `requests`.

The tool is deliberately **bilingual** and **Taiwan-market-specific**: search
keywords, company-name aliases, location regexes, and salary units (`萬` = 10,000)
are stored in Traditional Chinese because that is what the target job boards use.
Do not "translate away" that Chinese data — it is functional, not prose. Code
comments, docstrings, and docs are English.

## Layout

```
job_finder.py      Everything: DB, fetchers, review scraper, filters, HTTP server,
                   and the embedded HTML/CSS/JS single-page app (~6k lines)
config.py          Defaults: Greenhouse/Lever/Ashby/SmartRecruiters slugs, keyword
                   lists, company block/allow lists, locations
settings.py        Loads data/settings.json, merged over config.py defaults; bootstraps
                   on import (settings.load() runs at import time)
presets.py         Role keyword bundles (DevOps, Storage, Frontend, ML, Backend, Custom)
scrape_indeed.py   Standalone Indeed-via-Chromium helper (not imported by job_finder.py)
data/              Gitignored runtime state: jobs.db (SQLite), settings.json
                   (dead_slugs.json and settings.example.json are tracked)
tools/             Currently empty
```

`requirements.txt` pins only `requests`. Python 3.8+ (developed on 3.12).

## Runtime model

- `python job_finder.py` — run all fetchers once, filter, upsert to SQLite, print summary.
- `python job_finder.py --serve` — start the HTTP server immediately and run a fetch in a
  background thread so the UI is usable at once.
- `python job_finder.py --serve-only` — serve the cached DB without fetching.
- `--port N` overrides the default 8080.

The server is `ThreadingHTTPServer` with a single `Handler` (`do_GET`/`do_POST`). The
HTML page is built once by `build_html_page()` on first `serve()` and cached in the
module global `_HTML_PAGE`. `build_settings_page()` and `build_company_page()` are
rebuilt per request.

A daemon `_scheduler_loop()` wakes every 60s and triggers `_do_refresh()` /
`_do_reviews_refresh()` when `auto_fetch_hours` / `auto_reviews_hours` are set.

## Data flow

1. **Fetch** — `run_search()` calls each `fetch_*` function. ATS sources run in a thread
   pool via `_parallel_fetch()`. Every fetcher returns a list of normalized job dicts with
   a stable `id` (source-prefixed).
2. **Filter** — `filter_jobs()`: company block lists (`_skip_company`), intern guard,
   relevance (`_is_devops` / `_is_solution_architect`), experience cap, location rules
   (`_accept_location`, skipped for pre-scoped sources), then cross-source dedup keyed on
   `(_norm_title, _norm_company)` keeping the highest `_job_quality_score`.
3. **Store** — `upsert_jobs()` inserts new rows / updates volatile fields; salary text is
   parsed to `(min_twd, max_twd)` by `parse_annual_twd()`. Status/notes/snooze persist.
4. **Reviews** — `fetch_reviews()` queries PTT + DuckDuckGo (and Chromium-driven Dcard /
   Glassdoor where available), caches per company in the `reviews` table for 7 days, and
   flags live-coding via `LIVE_CODING_PATTERN`.
5. **Serve** — `/api/jobs` returns the deduped list; the embedded JS does tiering,
   scoring (title + JD + resume), badges, sorting, filtering, Kanban, and CSV export.

## Database (`data/jobs.db`)

- `jobs` — one row per posting; migrations add columns via `ALTER TABLE` wrapped in a
  try/except for the duplicate-column case (SQLite has no `ADD COLUMN IF NOT EXISTS`).
- `status_history` — one row per status change (timeline).
- `reviews` — cached interview-review links per company.

## Conventions & gotchas

- **The SPA lives inside Python f-strings.** All literal `{`/`}` in the embedded
  CSS/JS must be doubled (`{{` / `}}`). **JavaScript regex backslash escapes must be
  doubled too**: write `\\b`, `\\.`, `\\s` so the emitted JS keeps `\b`, `\.`, `\s`.
  A single `\b` in a non-raw f-string becomes a literal backspace (0x08) and silently
  breaks the browser-side regex. After editing embedded JS, build the pages and scan the
  output for control characters (see below).
- `from config import *` populates module globals; `_apply_settings()` overrides them from
  `settings.json` and can be re-run live after a `/api/settings` POST.
- Chromium-based scrapers hardcode `/snap/bin/chromium`; they return `[]` (no crash) where
  it is absent, so they are effectively Linux/snap-only.
- `enabled_sources` is persisted and shown in the settings UI but is **not** consulted by
  `run_search()` — every source runs each fetch.
- Never commit `data/jobs.db`, `data/settings.json`, or scraped data (all gitignored).

## Verify / lint

There is no test suite. Before committing changes to `job_finder.py`:

```bash
# Syntax + no invalid-escape warnings (catches broken embedded JS regex)
python -W error::SyntaxWarning -c "import py_compile; py_compile.compile('job_finder.py', doraise=True)"

# Static checks
python -m pyflakes job_finder.py settings.py config.py presets.py scrape_indeed.py

# Smoke-test that all three pages render and contain no corrupted escapes
python - <<'PY'
import tempfile, pathlib, job_finder as jf
jf.DB_PATH = pathlib.Path(tempfile.mkdtemp()) / "jobs.db"
jf.init_db(); jf.init_reviews_db()
for name, fn in [("main", jf.build_html_page),
                 ("company", lambda: jf.build_company_page("Test")),
                 ("settings", jf.build_settings_page)]:
    h = fn()
    assert not any(chr(c) in h for c in (7, 8, 11, 12)), f"{name}: control char in output"
print("pages OK")
PY
```
