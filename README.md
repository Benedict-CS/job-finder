# Job Finder

[![Python](https://img.shields.io/badge/Python-3.8+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![SQLite](https://img.shields.io/badge/SQLite-Storage-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Requests](https://img.shields.io/badge/Requests-HTTP-FF6B35)](https://requests.readthedocs.io/)
[![Vanilla JS](https://img.shields.io/badge/Frontend-Vanilla_JS-F7DF1E?logo=javascript&logoColor=black)](https://developer.mozilla.org/en-US/docs/Web/JavaScript)
[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE)

Personal job aggregator, filter, and application tracker for Taiwan and remote roles. Scrapes **15+ job boards**, deduplicates listings, tiers matches (foreign / local / SWE-with-infra), and pulls interview reviews from PTT and DuckDuckGo.

Originally built for DevOps/SRE searches; configurable via presets for Storage, Frontend, ML, Backend, or custom keywords.

## Tech stack

| Layer | Technology |
|-------|------------|
| Runtime | Python 3.8+ |
| HTTP / scraping | `requests`, optional headless Chromium (`scrape_indeed.py`) |
| Storage | SQLite (`data/jobs.db`) |
| Config | JSON (`data/settings.json`, gitignored) |
| Web server | `http.server.ThreadingHTTPServer` (stdlib, no framework) |
| Frontend | Single-page HTML + vanilla JavaScript embedded in `job_finder.py` |
| Captcha | 1111 ALTCHA — SHA-256 proof-of-work solved in Python |

No build step, no Node.js, no Docker required for the default workflow.

## Features

- **20+ sources** — mostly public APIs/RSS; no login for core boards
  - Taiwan: [104](https://www.104.com.tw/), [1111](https://www.1111.com.tw/), CakeResume, Yourator, LinkedIn guest search, MeetJobs
  - Global ATS: Greenhouse, Lever, Ashby, SmartRecruiters (100+ companies in `config.py`)
  - Remote: RemoteOK, Remotive, Himalayas, WeWorkRemotely, 4DayWeek.io, WorkingNomads
  - Community: HN Who-is-hiring (Algolia)
  - Direct career pages: Anthropic, Carousell, KKBox (and Indeed TW/US) — these use a
    headless Chromium subprocess and only run where `/snap/bin/chromium` exists (Linux/snap);
    they no-op gracefully on other platforms
  - Yes123 has a working fetcher but is disabled in `run_search()` (noisy results)
- **Smart filtering** — title keywords, JD body keywords, soft-trigger mode for generic SWE titles
- **Tier buckets** — A foreign / B TW local / C SWE+infra / D solution architect / E SG onsite
- **Interview reviews** — PTT Soft_Job & Tech_Job + DuckDuckGo (Glassdoor, levels.fyi, Dcard, etc.)
- **Live-coding flags** — regex on review text
- **Pipeline tracking** — Applied / Interviewing / Offer / Rejected, notes, snooze, CSV export
- **Salary parsing** — USD / TWD / monthly → annual TWD for sorting and badges
- **UI** — dark mode, keyboard shortcuts, Kanban view, match score vs resume, strict filters

## Quick start

```bash
git clone <this-repo-url>
cd job-finder

pip install -r requirements.txt

# CLI: fetch all sources and print summary
python job_finder.py

# Web UI (recommended)
python job_finder.py --serve
python job_finder.py --serve-only    # serve cached DB only
python job_finder.py --port 9090 --serve
```

Open [http://localhost:8080](http://localhost:8080).

### First-time setup

1. Open [http://localhost:8080/settings](http://localhost:8080/settings)
2. Choose a **Profile Preset** (DevOps / Storage / Frontend / ML / Backend / Custom)
3. Click **Apply Preset**
4. Edit keywords or company lists if needed
5. Save → main page → **Fetch latest**

Scraped job titles and descriptions stay in their original language (often Traditional Chinese on Taiwan boards). The web UI itself is bilingual (English + Traditional Chinese), and matching/dedup logic intentionally embeds Chinese company names, location terms, and salary units (`萬`) because it targets the Taiwan job market.

## Architecture

```mermaid
flowchart LR
  subgraph sources [Job sources]
    TW[104 / 1111 / Cake / Yourator]
    ATS[Greenhouse / Lever / Ashby]
    REM[RemoteOK / Remotive / Himalayas]
    OTHER[LinkedIn / HN / MeetJobs]
  end

  subgraph app [job-finder]
    JF[job_finder.py\nfetchers + filters]
    CFG[config.py\ndefaults + company slugs]
    SET[settings.py\nsettings.json merge]
    PRE[presets.py\nrole bundles]
    DB[(data/jobs.db)]
    UI[Embedded HTML/JS\n:8080]
  end

  sources --> JF
  CFG --> SET
  PRE --> SET
  SET --> JF
  JF --> DB
  DB --> UI
  JF --> UI
```

```
job_finder.py      Main module: scrapers, matching, SQLite, HTTP API, SPA
config.py          Defaults, Greenhouse/Lever/Ashby slugs, keyword lists
settings.py        Loads data/settings.json over config defaults
presets.py         Role keyword bundles (DevOps, Storage, Frontend, …)
scrape_indeed.py   Optional Indeed fetch via headless Chromium
data/jobs.db       Jobs, reviews metadata, notes, snooze (gitignored)
data/settings.json User settings (gitignored)
```

### Request flow

1. **Fetch** — enabled sources run sequentially; jobs normalized and upserted by stable `id`
2. **Filter** — title/JD keywords, company blocklists, location rules, intern/senior guards
3. **Tier** — client-side tier labels in the UI; match score uses title + JD + resume tokens
4. **Reviews** — background thread queries PTT/DDG per company; live-coding pattern applied

## Configuration

Editable via `/settings` or `data/settings.json`:

| Key | Purpose |
|-----|---------|
| `title_keywords` | Strong title match |
| `software_hidden_trigger` | Soft titles; need ≥2 `jd_keywords` in body |
| `jd_keywords` | Technical terms in description |
| `applied_companies` / `closed_companies` / `skip_companies` | Hidden from results |
| `tier_b_companies` | Boost within Tier B |
| `target_annual_twd` | Salary badge threshold |
| `search_keywords_*` | Per-board search terms (may include Chinese for TW sites) |
| `live_coding_pattern` | Regex for review warnings |
| `enabled_sources` | Persisted from the `/settings` checkboxes. **Note:** `run_search()` currently fetches every source regardless; this list is stored for the UI and is not yet enforced at fetch time |
| `auto_fetch_hours` / `auto_reviews_hours` | Background scheduler cadence (0 = off) |
| `resume_text` | Pasted resume; drives the UI match score |

Add Greenhouse boards in `config.py`:

```python
GREENHOUSE_COMPANIES = {
    "Datadog": "datadog",
    "Stripe": "stripe",
}
```

Verify slug: `curl -s -o /dev/null -w "%{http_code}\n" https://boards-api.greenhouse.io/v1/boards/datadog/jobs`

## Sources not supported

| Source | Reason |
|--------|--------|
| Wellfound | Cloudflare 403 |
| Indeed (default) | Cloudflare 403; optional Chromium path in `scrape_indeed.py` |
| Glassdoor jobs | 403; reviews via DuckDuckGo |
| Dcard jobs API | 403; search links in UI |
| Bahamut jobs | Unstable HTML |
| Medium / iThome jobs | JS-rendered, no stable API |
| Workday | Per-tenant custom |

## License

MIT — see [LICENSE](LICENSE).
