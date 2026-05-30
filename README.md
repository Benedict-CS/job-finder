# Job Finder

A personal job aggregator + filter + tracker. Scrapes 13+ job boards (104, 1111, LinkedIn, CakeResume, Yourator, Greenhouse, Lever, Ashby, RemoteOK, Remotive, Himalayas, WeWorkRemotely, 4DayWeek.io, WorkingNomads, HN Who-is-hiring), filters by your role/keywords, and fetches interview reviews from PTT + DuckDuckGo.

Built originally for a DevOps/SRE job hunt in Taiwan but configurable for any role (Storage, Frontend, ML, Backend, etc.).

## Features

- **13+ job sources** — most via public API/RSS, no login required
  - 104.com.tw (via `/jobs/search/api/jobs` — works with plain `requests`)
  - 1111.com.tw (ALTCHA captcha solved in Python — pure SHA-256 PoW)
  - LinkedIn (guest search HTML)
  - CakeResume, Yourator
  - Greenhouse, Lever, Ashby (100+ foreign companies)
  - RemoteOK, Remotive, Himalayas, WeWorkRemotely, 4DayWeek.io, WorkingNomads
  - HN Who-is-hiring (Algolia)
- **Smart filtering** — title keyword + JD body keyword + "soft trigger" loose mode
- **Tier categorization** — A 外商 / B TW local / C SWE-with-Infra / D Solution Architect / E SG-onsite
- **Interview reviews** — PTT Soft_Job + Tech_Job + DDG search (Glassdoor, levels.fyi, Reddit, Dcard, etc.)
- **Live-coding detection** — auto-flags companies whose reviews mention live coding / whiteboard / leetcode
- **Application tracking** — Status dropdown (Applied / Interviewing / Offer / Rejected), notes, snooze
- **Salary parsing** — converts USD/TWD/月薪 to annual TWD
- **UI features** — Dark mode, keyboard shortcuts, CSV export, date/tag/source/salary filters, NEW badge, group-by-company, dashboard with response rate

## Quick start

```bash
git clone <this repo>
cd job_finder

# Run once (CLI mode — fetches and prints summary)
python3 job_finder.py

# Run as web server (recommended)
python3 job_finder.py --serve         # fetch + serve on :8080
python3 job_finder.py --serve-only    # serve existing data (no fetch)
python3 job_finder.py --port 9090 --serve
```

Then open <http://localhost:8080>.

### First-time setup

1. Open <http://localhost:8080/settings>
2. Pick a **Profile Preset** (DevOps / Storage / Frontend / ML / Backend / Custom)
3. Click "套用 Preset"
4. Optionally edit any keyword list or location preference
5. Save → back to main page → click "🔄 Fetch Latest"

## Configuration

User-editable settings live in `data/settings.json` (created on first run). The `/settings` UI is the easiest editor, but you can edit the JSON directly.

Key settings:
- `title_keywords` — strong title match (catches "DevOps Engineer" outright)
- `software_hidden_trigger` — soft titles that need ≥2 JD keywords to qualify (catches "Software Engineer (Platform)")
- `jd_keywords` — technical terms in JD body
- `applied_companies` / `closed_companies` / `skip_companies` — never shown
- `tier_b_companies` — local companies promoted to top of Tier B
- `target_annual_twd` — salary threshold for badge / filter
- `accept_locations` / `reject_locations` — location-based gating
- `search_keywords_*` — per-source keyword arrays
- `live_coding_pattern` — regex to detect live-coding in interview reviews

### Adding sources

To add Greenhouse/Lever/Ashby companies, edit `config.py`:

```python
GREENHOUSE_COMPANIES = {
    "Datadog":    "datadog",
    "Stripe":     "stripe",   # company name → board slug
    ...
}
```

Test a slug with: `curl -s -o /dev/null -w "%{http_code}\n" https://boards-api.greenhouse.io/v1/boards/<slug>/jobs`

## Architecture

```
job_finder.py     ← main: fetchers, filters, web server, HTML SPA
config.py         ← default values + source company lists
settings.py       ← runtime loader; reads data/settings.json, overrides config
presets.py        ← role bundles (DevOps / Storage / Frontend / ML / Backend)
data/jobs.db      ← SQLite (jobs + reviews + per-job notes + snooze)
data/settings.json ← user-editable settings (gitignored)
```

All state is in `data/jobs.db` (SQLite). The web server is plain Python `http.server` — no framework dependency. The frontend is a single embedded HTML page in `job_finder.py` (vanilla JS, no build step).

## Sources NOT supported

These were tested and blocked / unusable:
- Wellfound (AngelList) — Cloudflare 403
- Indeed — Cloudflare 403
- Glassdoor job board — Cloudflare 403 (but reviews surfaced via DuckDuckGo)
- Dcard 工作板 API — Cloudflare 403 (心得 still surfaced via DuckDuckGo)
- 巴哈姆特工作板 — board structure unstable
- Medium / iThome — JS-rendered, no public API
- Workday corporate boards — each tenant custom

## Dependencies

Python 3.8+ with `requests` (which ships with most distros). No other dependencies — uses only stdlib for the web server, SQLite, and HTTP.

Optionally `cloudscraper` for 104 (NO LONGER NEEDED — the `/jobs/search/api/jobs` endpoint works with plain requests).

## License

MIT — see [LICENSE](LICENSE).
