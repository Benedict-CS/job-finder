#!/usr/bin/env python3
"""
DevOps/SRE/Platform/Cloud Job Finder
• Greenhouse / Lever / Ashby APIs  (foreign companies — fully automated)
• 104.com.tw search API            (automated — search list JSON endpoint)
• Interactive web UI               (filter, hide, star, fetch-latest)

Usage:
  python3 job_finder.py             # fetch + print summary
  python3 job_finder.py --serve     # fetch + serve at http://localhost:8080
  python3 job_finder.py --serve-only
  python3 job_finder.py --port 9090 --serve
"""

import requests, json, time, re, sys, sqlite3, argparse
import html as html_lib, threading
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlparse, parse_qs
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from config import *
import settings as _S
from presets import PRESETS

BASE_DIR = Path(__file__).parent
DB_PATH  = BASE_DIR / "data" / "jobs.db"


def _apply_settings():
    """Override module globals from settings.json. Safe to call any time
    (e.g. after /api/settings POST) without restarting the server."""
    global TITLE_KEYWORDS, SOFTWARE_HIDDEN_TRIGGER, JD_KEYWORDS
    global SOLUTION_ARCHITECT_KEYWORDS, APPLIED_COMPANIES, CLOSED_COMPANIES
    global NO_FIT_COMPANIES, SKIP_COMPANIES, TIER_B_COMPANIES
    global TARGET_ANNUAL_TWD, MAX_EXPERIENCE_YEARS
    global ACCEPT_LOCATIONS, REJECT_LOCATIONS
    global SEARCH_KEYWORDS_104, LIVE_CODING_PATTERN
    s = _S.get_all()
    TITLE_KEYWORDS              = s.get('title_keywords') or TITLE_KEYWORDS
    SOFTWARE_HIDDEN_TRIGGER     = s.get('software_hidden_trigger') or SOFTWARE_HIDDEN_TRIGGER
    JD_KEYWORDS                 = s.get('jd_keywords') or JD_KEYWORDS
    SOLUTION_ARCHITECT_KEYWORDS = s.get('solution_architect_keywords') or SOLUTION_ARCHITECT_KEYWORDS
    APPLIED_COMPANIES           = s.get('applied_companies') or APPLIED_COMPANIES
    CLOSED_COMPANIES            = s.get('closed_companies') or CLOSED_COMPANIES
    NO_FIT_COMPANIES            = s.get('no_fit_companies') or globals().get('NO_FIT_COMPANIES', [])
    SKIP_COMPANIES              = s.get('skip_companies') or SKIP_COMPANIES
    TIER_B_COMPANIES            = s.get('tier_b_companies') or TIER_B_COMPANIES
    TARGET_ANNUAL_TWD           = s.get('target_annual_twd') or TARGET_ANNUAL_TWD
    MAX_EXPERIENCE_YEARS        = s.get('max_experience_years') or MAX_EXPERIENCE_YEARS
    ACCEPT_LOCATIONS            = s.get('accept_locations') or ACCEPT_LOCATIONS
    REJECT_LOCATIONS            = s.get('reject_locations') or REJECT_LOCATIONS
    SEARCH_KEYWORDS_104         = s.get('search_keywords_104') or SEARCH_KEYWORDS_104
    LIVE_CODING_PATTERN         = s.get('live_coding_pattern') or LIVE_CODING_PATTERN
    # Also reload module-level lists in fetcher modules (set AFTER they're defined)
    for var_name, setting_key in [
        ('CR_KEYWORDS',              'search_keywords_cakeresume'),
        ('KEYWORDS_YOURATOR',        'search_keywords_yourator'),
        ('SEARCH_KEYWORDS_104_API',  'search_keywords_104'),
        ('LI_SEARCH_KEYWORDS',       'search_keywords_linkedin'),
        ('KEYWORDS_1111',            'search_keywords_1111'),
    ]:
        val = s.get(setting_key)
        if val and var_name in globals():
            globals()[var_name] = list(val)


# ═══════════════════════════════════════════════════════════════
# DATABASE
# ═══════════════════════════════════════════════════════════════

def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY,
        source TEXT, title TEXT, company TEXT, location TEXT,
        salary TEXT, experience TEXT, is_foreign INT, is_remote INT,
        url TEXT, description TEXT, tags TEXT,
        first_seen TEXT, last_seen TEXT,
        status TEXT DEFAULT 'new'
    )""")
    # Migrations — added columns by date. SQLite has no IF NOT EXISTS for
    # ADD COLUMN, so swallow duplicate-column errors.
    for col in ("salary_min_twd INTEGER",
                "salary_max_twd INTEGER",
                "note TEXT DEFAULT ''",
                "snoozed_until TEXT DEFAULT NULL",
                "status_changed_at TEXT DEFAULT NULL",
                "applied_at TEXT DEFAULT NULL"):
        try:
            con.execute(f"ALTER TABLE jobs ADD COLUMN {col}")
        except sqlite3.OperationalError:
            pass
    # Status change history (one row per change for timeline view)
    con.execute("""CREATE TABLE IF NOT EXISTS status_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL,
        status TEXT NOT NULL,
        changed_at TEXT NOT NULL
    )""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_history_job ON status_history(job_id)")
    con.commit(); con.close()


USD_TWD_RATE = 32   # rough conversion for foreign-board salary fields

def parse_annual_twd(salary_str, job=None):
    """Best-effort parse of salary text into (min_twd_year, max_twd_year).
    Handles: '120k - 180k USD', 'TWD 80萬~120萬/年', '$150,000', and
    structured Himalayas/Remotive fields on the job dict."""
    if job is not None:
        # Himalayas: structured min/max + currency
        smin = job.get("_min_salary"); smax = job.get("_max_salary")
        cur  = (job.get("_currency") or "").upper()
        if smin or smax:
            mult = USD_TWD_RATE if cur in ("USD", "EUR", "GBP", "CAD", "AUD", "SGD") else 1
            if cur == "TWD" or cur == "NTD": mult = 1
            return (int((smin or 0) * mult) or None, int((smax or 0) * mult) or None)
    if not salary_str:
        return (None, None)
    s = salary_str.lower().replace(",", "").replace(" ", "")
    is_usd = any(t in s for t in ("usd", "$"))
    is_twd = any(t in s for t in ("twd", "ntd", "新台幣", "台幣"))
    is_month = any(t in s for t in ("月", "/mo", "month"))
    # Chinese 萬 (10000)
    m = re.search(r"(\d+(?:\.\d+)?)\s*萬\s*[~～\-到至]\s*(\d+(?:\.\d+)?)\s*萬", salary_str)
    if m:
        lo, hi = float(m.group(1)) * 10000, float(m.group(2)) * 10000
        if is_month: lo, hi = lo * 12, hi * 12
        return (int(lo), int(hi))
    m = re.search(r"(\d+(?:\.\d+)?)\s*萬", salary_str)
    if m:
        v = float(m.group(1)) * 10000
        if is_month: v *= 12
        return (int(v), None)
    # Range like '120k-180k' or '120000-180000'
    m = re.search(r"(\d+(?:\.\d+)?)\s*k?\s*[~\-–to]+\s*(\d+(?:\.\d+)?)\s*k?", s)
    if m:
        lo, hi = float(m.group(1)), float(m.group(2))
        if "k" in s: lo *= 1000; hi *= 1000
        if is_usd:   lo *= USD_TWD_RATE; hi *= USD_TWD_RATE
        if is_month: lo *= 12; hi *= 12
        if lo < 100:  # likely already in 萬
            lo *= 10000; hi *= 10000
        return (int(lo), int(hi))
    # Single number
    m = re.search(r"(\d+(?:\.\d+)?)\s*k?", s)
    if m:
        v = float(m.group(1))
        if "k" in s: v *= 1000
        if is_usd:   v *= USD_TWD_RATE
        if is_month: v *= 12
        if v < 100:  v *= 10000
        return (int(v), None)
    return (None, None)


def upsert_jobs(jobs):
    con = sqlite3.connect(DB_PATH)
    now = datetime.now().strftime("%Y-%m-%d")
    for j in jobs:
        smin, smax = parse_annual_twd(j.get("salary", ""), j)
        ex = con.execute("SELECT status FROM jobs WHERE id=?", (j["id"],)).fetchone()
        if ex:
            con.execute(
                "UPDATE jobs SET last_seen=?,title=?,location=?,salary=?,description=?,tags=?,"
                "salary_min_twd=?,salary_max_twd=? WHERE id=?",
                (now, j["title"], j["location"], j["salary"],
                 (j.get("description") or "")[:600],
                 json.dumps(j.get("tags", [])), smin, smax, j["id"])
            )
        else:
            con.execute("""INSERT INTO jobs
                (id,source,title,company,location,salary,experience,is_foreign,
                 is_remote,url,description,tags,first_seen,last_seen,status,
                 salary_min_twd,salary_max_twd)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'new',?,?)""", (
                j["id"], j["source"], j["title"], j["company"], j["location"],
                j["salary"], j["experience"],
                1 if j.get("is_foreign") else 0,
                1 if j.get("is_remote")  else 0,
                j["url"], (j.get("description") or "")[:600],
                json.dumps(j.get("tags", [])), now, now, smin, smax
            ))
    con.commit(); con.close()


def load_jobs(include_hidden=False):
    con = sqlite3.connect(DB_PATH); con.row_factory = sqlite3.Row
    # Auto-unsnooze: clear status='hidden' for jobs whose snoozed_until is past
    today = datetime.now().strftime("%Y-%m-%d")
    con.execute(
        "UPDATE jobs SET status='new', snoozed_until=NULL "
        "WHERE snoozed_until IS NOT NULL AND snoozed_until <= ?", (today,))
    con.commit()
    where = "" if include_hidden else "WHERE status != 'hidden'"
    rows = con.execute(f"""
        SELECT * FROM jobs {where}
        ORDER BY
          CASE status WHEN 'starred' THEN 0 ELSE 1 END,
          is_foreign DESC,
          last_seen DESC
    """).fetchall()
    con.close()
    jobs = [dict(r) for r in rows]
    # Cross-source dedup at load time — same (title, company) shows once,
    # picking the most recent / most-info entry.
    seen = {}
    out_jobs = []
    for j in jobs:
        key = ((j.get("title") or "").strip().lower(),
               (j.get("company") or "").strip().lower())
        if not key[0] or not key[1]:
            out_jobs.append(j); continue
        if key not in seen:
            seen[key] = j
            out_jobs.append(j)
        else:
            # Already have one. Replace if this has more info.
            prev = seen[key]
            cur_score = (len(j.get("description") or "") +
                         (50 if j.get("salary") else 0) +
                         (10 if j.get("status") in ("starred","applied","interviewing","offer") else 0))
            prev_score = (len(prev.get("description") or "") +
                          (50 if prev.get("salary") else 0) +
                          (10 if prev.get("status") in ("starred","applied","interviewing","offer") else 0))
            if cur_score > prev_score:
                idx = out_jobs.index(prev)
                out_jobs[idx] = j
                seen[key] = j
    jobs = out_jobs
    # Attach review data per company (cached). New schema: links list.
    try:
        rcon = sqlite3.connect(DB_PATH); rcon.row_factory = sqlite3.Row
        rev_rows = rcon.execute(
            "SELECT company,links,has_live FROM reviews"
        ).fetchall()
        rcon.close()
        rev = {}
        for r in rev_rows:
            rev[r["company"]] = {
                "links":    json.loads(r["links"] or "[]") if r["links"] else [],
                "has_live": bool(r["has_live"]),
            }
        for j in jobs:
            j["reviews"] = rev.get((j["company"] or "").lower(),
                                   {"links": [], "has_live": False})
    except sqlite3.OperationalError:
        for j in jobs:
            j["reviews"] = {"links": [], "has_live": False}
    return jobs


def set_job_status(job_id, status):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    con = sqlite3.connect(DB_PATH)
    # Stamp applied_at when first marked applied
    if status == "applied":
        con.execute("UPDATE jobs SET status=?, status_changed_at=?, "
                    "applied_at=COALESCE(applied_at, ?) WHERE id=?",
                    (status, now, now, job_id))
    else:
        con.execute("UPDATE jobs SET status=?, status_changed_at=? WHERE id=?",
                    (status, now, job_id))
    # Append to history (for timeline)
    con.execute("INSERT INTO status_history(job_id,status,changed_at) VALUES(?,?,?)",
                (job_id, status, now))
    con.commit(); con.close()


def db_stats():
    con = sqlite3.connect(DB_PATH)
    total   = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    visible = con.execute("SELECT COUNT(*) FROM jobs WHERE status!='hidden'").fetchone()[0]
    starred = con.execute("SELECT COUNT(*) FROM jobs WHERE status='starred'").fetchone()[0]
    hidden  = con.execute("SELECT COUNT(*) FROM jobs WHERE status='hidden'").fetchone()[0]
    con.close()
    return {"total": total, "visible": visible, "starred": starred, "hidden": hidden}


# ═══════════════════════════════════════════════════════════════
# FETCHERS
# ═══════════════════════════════════════════════════════════════

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; JobFinder/1.0)",
    "Accept": "application/json",
}

def _get(url, headers=None, **kw):
    try:
        r = requests.get(url, timeout=14, headers=headers or HEADERS, **kw)
        r.raise_for_status()
        return r
    except Exception:
        return None


def _post(url, headers=None, **kw):
    try:
        r = requests.post(url, timeout=14, headers=headers or HEADERS, **kw)
        r.raise_for_status()
        return r
    except Exception:
        return None


def fetch_greenhouse(display_name, slug):
    r = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
    if not r:
        print(f"  [GH] {display_name}: failed")
        return []
    jobs = r.json().get("jobs", [])
    print(f"  [GH] {display_name}: {len(jobs)} postings")
    out = []
    for j in jobs:
        loc = j.get("location", {})
        location = loc.get("name", "") if isinstance(loc, dict) else str(loc)
        content  = j.get("content") or ""
        out.append({
            "id":          f"gh_{j.get('id','')}",
            "source":      "Greenhouse",
            "title":       j.get("title", ""),
            "company":     display_name,
            "location":    location,
            "salary":      "",
            "experience":  "",
            "is_foreign":  True,
            "is_remote":   "remote" in location.lower(),
            "url":         j.get("absolute_url", ""),
            "description": re.sub(r"<[^>]+>", " ", content)[:600],
            "tags":        [],
            "date":        (j.get("updated_at") or "")[:10],
        })
    return out


def fetch_lever(display_name, slug):
    r = _get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if not r:
        print(f"  [LV] {display_name}: failed")
        return []
    data = r.json()
    jobs = data if isinstance(data, list) else []
    print(f"  [LV] {display_name}: {len(jobs)} postings")
    out = []
    for j in jobs:
        cats     = j.get("categories", {}) or {}
        location = cats.get("location", "") or ""
        ts       = j.get("createdAt") or 0
        date     = datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d") if ts else ""
        out.append({
            "id":          f"lv_{j.get('id','')}",
            "source":      "Lever",
            "title":       j.get("text", ""),
            "company":     display_name,
            "location":    location,
            "salary":      "",
            "experience":  "",
            "is_foreign":  True,
            "is_remote":   "remote" in location.lower(),
            "url":         j.get("hostedUrl", ""),
            "description": (j.get("descriptionPlain") or "")[:600],
            "tags":        [cats.get("team", "")] if cats.get("team") else [],
            "date":        date,
        })
    return out


CR_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8",
}
CR_KEYWORDS = [
    "DevOps", "SRE", "維運工程師", "雲端工程師",
    "Platform Engineer", "Cloud Engineer", "Infrastructure Engineer",
    "Kubernetes", "Site Reliability",
]
CR_MAX_PAGES = 5   # 10 jobs/page × 5 pages = up to 50 per keyword
CR_MAX_EXP    = 4   # filter out jobs requiring more than 4 years experience


def fetch_cakeresume():
    seen_ids, out = set(), []

    for kw in CR_KEYWORDS:
        kw_count = 0
        page = 1
        while page <= CR_MAX_PAGES:
            r = _get(
                "https://www.cakeresume.com/jobs",
                headers=CR_HEADERS,
                params={"q": kw, "refinementList[location_list][0]": "Taiwan", "page": page},
            )
            if not r:
                break
            import re as _re
            m = _re.search(
                r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
                r.text, _re.S
            )
            if not m:
                break
            try:
                js = json.loads(m.group(1))["props"]["pageProps"]["initialState"]["jobSearch"]
            except Exception:
                break
            entities   = js.get("entityByPathId", {})
            views      = js.get("viewsByFilterKey", {})
            total_pgs  = 1
            if views:
                total_pgs = list(views.values())[0].get("pagination", {}).get("total_pages", 1)

            for job in entities.values():
                path = job.get("path", "")
                if not path or path in seen_ids:
                    continue
                # Experience filter
                min_exp = job.get("minWorkExpYear") or 0
                if min_exp > CR_MAX_EXP:
                    continue
                seen_ids.add(path)
                kw_count += 1

                locs = job.get("locations") or []
                location = locs[0] if locs else "台灣"
                company = (job.get("page") or {}).get("name", "")
                sal = job.get("salary") or {}
                if sal.get("min") and sal.get("max"):
                    sal_str = f"TWD {int(sal['min'])//10000}萬~{int(sal['max'])//10000}萬/年"
                elif sal.get("min"):
                    sal_str = f"TWD {int(sal['min'])//10000}萬+/年"
                else:
                    sal_str = ""
                exp_str = f"{min_exp}年以上" if min_exp else ""

                out.append({
                    "id":          f"cr_{path}",
                    "source":      "CakeResume",
                    "title":       job.get("title", ""),
                    "company":     company,
                    "location":    location,
                    "salary":      sal_str,
                    "experience":  exp_str,
                    "is_foreign":  False,
                    "is_remote":   "remote" in (locs[0] if locs else "").lower(),
                    "url":         f"https://www.cakeresume.com/jobs/{path}",
                    "description": (job.get("description") or "")[:600],
                    "tags":        job.get("tags") or [],
                    "date":        (job.get("contentUpdatedAt") or "")[:10],
                })

            if not entities or page >= total_pgs:
                break
            page += 1
            time.sleep(1.8)

        print(f"  [CR] '{kw}': {kw_count} new jobs")
        time.sleep(2.0)

    print(f"  [CR] CakeResume Taiwan: {len(out)} unique DevOps/SRE jobs")
    return out


# ── 1111.com.tw ──────────────────────────────────────────────────
# ALTCHA proof-of-work captcha — algorithm is open SHA-256 PoW, solvable in
# pure Python (~60 ms). Server gates the search HTML behind a captcha token;
# once verified, the HTML contains JSON-LD with full JobPosting records.

import hashlib, base64 as _b64

_1111_BASE = "https://www.1111.com.tw"
_1111_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

KEYWORDS_1111 = [
    "DevOps", "SRE", "Platform Engineer", "Cloud Engineer", "Kubernetes",
    "維運工程師", "雲端工程師", "Site Reliability", "容器工程師",
]


def _altcha_solve(salt, target_hex, maxnumber):
    target = bytes.fromhex(target_hex)
    for n in range(maxnumber + 1):
        if hashlib.sha256(f"{salt}{n}".encode()).digest() == target:
            return n
    return None


def _1111_verified_session(referer):
    s = requests.Session()
    s.headers.update({"User-Agent": _1111_UA, "Referer": _1111_BASE + "/"})
    # Seed appfw_id cookie
    try:
        s.get(referer, timeout=10)
    except Exception:
        return None
    try:
        ch = s.get(f"{_1111_BASE}/api/v1/captcha-gate/captcha/challenge?page=search",
                   timeout=10).json()
    except Exception:
        return None
    n = _altcha_solve(ch["salt"], ch["challenge"], ch["maxnumber"])
    if n is None:
        return None
    payload = _b64.b64encode(json.dumps({
        "algorithm": ch["algorithm"], "challenge": ch["challenge"],
        "number":    n, "salt": ch["salt"], "signature": ch["signature"],
    }).encode()).decode()
    try:
        r = s.post(f"{_1111_BASE}/api/v1/captcha-gate/captcha/verify",
                   json={"payload": payload, "page": "search"},
                   headers={"Referer": referer}, timeout=10)
        r.raise_for_status()
    except Exception:
        return None
    return s


def _1111_walk_ld(node, out):
    if isinstance(node, dict):
        if node.get("@type") == "JobPosting":
            out.append(node)
        for v in node.values():
            _1111_walk_ld(v, out)
    elif isinstance(node, list):
        for v in node:
            _1111_walk_ld(v, out)


def fetch_1111():
    out = []
    seen = set()
    for kw in KEYWORDS_1111:
        kw_count = 0
        ref = f"{_1111_BASE}/search/job?ks={quote(kw)}&page=1"
        s = _1111_verified_session(ref)
        if s is None:
            print(f"  [1111] '{kw}': captcha verify failed")
            time.sleep(1.0)
            continue
        for page in range(1, 4):  # up to 3 pages per keyword
            try:
                r = s.get(f"{_1111_BASE}/search/job",
                          params={"ks": kw, "page": page}, timeout=15)
                r.raise_for_status()
            except Exception:
                break
            postings = []
            for m in re.finditer(
                r'<script type="application/ld\+json">(.*?)</script>',
                r.text, re.S
            ):
                try:
                    _1111_walk_ld(json.loads(m.group(1)), postings)
                except Exception:
                    continue
            if not postings:
                break
            for p in postings:
                url = p.get("url") or ""
                jid = url.rsplit("/", 1)[-1] if url else ""
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                org = p.get("hiringOrganization") or {}
                company = org.get("name", "") if isinstance(org, dict) else str(org)
                loc_obj = p.get("jobLocation") or {}
                if isinstance(loc_obj, list):
                    loc_obj = loc_obj[0] if loc_obj else {}
                addr = (loc_obj.get("address") or {}) if isinstance(loc_obj, dict) else {}
                location = addr.get("addressLocality") or addr.get("addressRegion") or "台灣"
                # Salary
                bs = p.get("baseSalary") or {}
                val = bs.get("value") if isinstance(bs, dict) else None
                sal_lo = sal_hi = None
                sal_desc = ""
                if isinstance(val, dict):
                    sal_lo = val.get("minValue")
                    sal_hi = val.get("maxValue")
                    unit = (val.get("unitText") or "").upper()
                    cur  = (bs.get("currency") or "TWD").upper()
                    if sal_lo or sal_hi:
                        sal_desc = f"{cur} {sal_lo or ''}-{sal_hi or ''} /{unit or 'YEAR'}"
                        if unit == "MONTH":
                            sal_lo = (sal_lo or 0) * 12 or None
                            sal_hi = (sal_hi or 0) * 12 or None
                desc = p.get("description") or ""
                desc = re.sub(r"<[^>]+>", " ", desc)
                desc = re.sub(r"\s+", " ", desc).strip()[:600]
                kw_count += 1
                out.append({
                    "id":          f"1111_{jid}",
                    "source":      "1111",
                    "title":       p.get("title", ""),
                    "company":     company,
                    "location":    location,
                    "salary":      sal_desc,
                    "experience":  p.get("experienceRequirements", "") or "",
                    "is_foreign":  False,
                    "is_remote":   False,
                    "url":         url,
                    "description": desc,
                    "tags":        [],
                    "date":        (p.get("datePosted") or "")[:10],
                    "_min_salary": sal_lo,
                    "_max_salary": sal_hi,
                    "_currency":   "TWD",
                })
            time.sleep(1.2)
        print(f"  [1111] '{kw}': {kw_count} new jobs")
        time.sleep(1.5)
    print(f"  [1111] Total: {len(out)} unique 1111.com.tw jobs")
    return out


# ── Yourator ─────────────────────────────────────────────────────

YOURATOR_API_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": "https://www.yourator.co/jobs",
}
KEYWORDS_YOURATOR = [
    "DevOps", "SRE", "Platform Engineer", "Cloud Engineer",
    "Infrastructure Engineer", "Kubernetes", "Site Reliability",
    "維運", "雲端工程師",
]
MAX_PAGES_YOURATOR = 5


def fetch_yourator():
    seen_ids, out = set(), []

    for kw in KEYWORDS_YOURATOR:
        kw_count = 0
        page = 1
        while page <= MAX_PAGES_YOURATOR:
            r = _get(
                "https://www.yourator.co/api/v4/jobs",
                headers={**YOURATOR_API_HEADERS, "Referer": f"https://www.yourator.co/jobs?term={quote(kw)}"},
                params={"term": kw, "page": page},
            )
            if not r:
                break
            try:
                payload = r.json()["payload"]
            except Exception:
                break

            jobs = payload.get("jobs") or []
            if not jobs:
                break

            for job in jobs:
                jid = str(job.get("id") or "")
                if not jid or jid in seen_ids:
                    continue
                seen_ids.add(jid)

                co           = job.get("company") or {}
                company_name = co.get("brand") or co.get("name") or ""
                title        = job.get("name") or ""
                location     = job.get("location") or "Taiwan"
                salary       = job.get("salary") or ""
                tags         = job.get("tags") or []
                path         = job.get("path") or f"/jobs/{jid}"
                url          = f"https://www.yourator.co{path}"
                is_remote    = "remote" in (title + location + " ".join(tags)).lower()

                if _skip_company(company_name):
                    continue

                # Use tags as pseudo-description for JD keyword matching
                tags_str = " ".join(tags)

                kw_count += 1
                out.append({
                    "id":          f"yr_{jid}",
                    "source":      "Yourator",
                    "title":       title,
                    "company":     company_name,
                    "location":    location,
                    "salary":      salary,
                    "experience":  "",
                    "is_foreign":  False,
                    "is_remote":   is_remote,
                    "url":         url,
                    "description": tags_str[:600],
                    "tags":        tags,
                    "date":        "",
                })

            if not payload.get("hasMore"):
                break
            page = payload.get("nextPage", page + 1)
            time.sleep(1.2)

        print(f"  [YR] '{kw}': {kw_count} new jobs")
        time.sleep(1.5)

    print(f"  [YR] Yourator Taiwan: {len(out)} unique DevOps/SRE jobs")
    return out


HEADERS_104 = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Referer":    "https://www.104.com.tw/jobs/search/",
    "Accept":     "application/json, text/plain, */*",
}
TAIWAN_AREAS = "6001001000,6001002000,6001003000,6001005000,6001006000,6001008000,6001014000,6001016000"
SEARCH_KEYWORDS_104_API = [
    "DevOps", "SRE", "維運工程師", "雲端工程師",
    "Platform Engineer", "Cloud Engineer", "Infrastructure Engineer",
    "Site Reliability", "Kubernetes", "容器工程師",
    "Solution Architect", "解決方案架構師",
]


def fetch_104_api():
    """104.com.tw — uses /jobs/search/api/jobs (the /list path was deprecated).
    Plain requests works; just need realistic UA + Referer on 104.com.tw."""
    session = requests.Session()
    seen_ids, out = set(), []
    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8",
    }

    for kw in SEARCH_KEYWORDS_104_API:
        kw_count = 0
        page = 1
        max_pages = 8  # up to 8 × 30 = 240 jobs/keyword
        while page <= max_pages:
            try:
                r = session.get(
                    "https://www.104.com.tw/jobs/search/api/jobs",
                    headers={**base_headers,
                             "Referer": f"https://www.104.com.tw/jobs/search/?keyword={quote(kw)}"},
                    params={
                        "ro": 0, "kwop": 7, "keyword": kw,
                        "area": TAIWAN_AREAS,
                        "order": 2, "asc": 0,
                        "page": page, "mode": "s",
                        "jobsource": "2018indexpoc",
                    },
                    timeout=15,
                )
            except Exception as e:
                print(f"  [104] '{kw}' page {page}: error {e}")
                break
            if r.status_code != 200:
                if page == 1:
                    print(f"  [104] '{kw}': HTTP {r.status_code}")
                break
            try:
                body = r.json()
            except Exception:
                print(f"  [104] '{kw}': JSON parse failed")
                break
            # New API: data is a list at body.data; pagination at body.metadata
            items = body.get("data") or []
            meta  = body.get("metadata") or {}
            total_pages = (meta.get("pagination") or {}).get("lastPage", 1)
            if not items:
                break
            for item in items:
                job_no = str(item.get("jobNo") or "")
                if not job_no or job_no in seen_ids:
                    continue
                seen_ids.add(job_no)
                # Salary fields are structured on new API
                sal_lo = item.get("salaryLow") or 0
                sal_hi = item.get("salaryHigh") or 0
                sal_desc = item.get("salaryDesc") or ""
                if not sal_desc and (sal_lo or sal_hi):
                    sal_desc = f"TWD {sal_lo:,}-{sal_hi:,}"
                desc = item.get("description") or item.get("descSnippet") or ""
                desc = re.sub(r"\s+", " ", desc).strip()[:600]
                tags = []
                for k in ("tags", "pcSkills", "languageRequirements"):
                    v = item.get(k)
                    if isinstance(v, list):
                        tags.extend([str(x) for x in v if x])
                kw_count += 1
                out.append({
                    "id":          f"104_{job_no}",
                    "source":      "104",
                    "title":       item.get("jobName", ""),
                    "company":     item.get("custName", ""),
                    "location":    item.get("jobAddrNoDesc", "台灣"),
                    "salary":      sal_desc,
                    "experience":  item.get("periodDesc", ""),
                    "is_foreign":  False,
                    "is_remote":   bool(item.get("remoteWorkType")),
                    "url":         f"https://www.104.com.tw/job/{job_no}",
                    "description": desc,
                    "tags":        tags,
                    "date":        item.get("appearDate", ""),
                    "_min_salary": sal_lo if sal_lo else None,
                    "_max_salary": sal_hi if sal_hi else None,
                    "_currency":   "TWD",
                })
            if page >= total_pages:
                break
            page += 1
            time.sleep(0.8)
        if kw_count:
            print(f"  [104] '{kw}': {kw_count} new jobs")
        time.sleep(1.0)

    print(f"  [104] Total: {len(out)} unique Taiwan jobs")
    return out


LI_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9,zh-TW;q=0.8",
}
LI_SEARCH_KEYWORDS = [
    "DevOps", "SRE", "Site Reliability Engineer",
    "Platform Engineer", "Cloud Engineer", "Infrastructure Engineer",
    "Kubernetes", "維運工程師", "GitOps", "CI/CD engineer",
    "容器工程師", "雲端工程師",
]
LI_SENIORITY_MAP = {
    "entry level": 0, "associate": 1, "not applicable": 0, "internship": 0,
    "mid-senior level": 4, "director": 10, "executive": 10,
}


def _li_parse_html(html):
    """Parse LinkedIn guest search result HTML → list of raw job dicts."""
    ids       = re.findall(r'data-entity-urn="urn:li:jobPosting:(\d+)"', html)
    titles    = re.findall(r'class="base-search-card__title">\s*(.*?)\s*</h3>', html, re.S)
    companies = re.findall(r'class="base-search-card__subtitle">.*?<a[^>]+>\s*(.*?)\s*</a>', html, re.S)
    locs      = re.findall(r'class="job-search-card__location">\s*(.*?)\s*</span>', html, re.S)
    dates     = re.findall(r'<time[^>]+datetime="([^"]+)"', html)
    urls      = re.findall(r'href="(https://[a-z]{2}\.linkedin\.com/jobs/view/[^"]+)"', html)
    out = []
    for i, job_id in enumerate(ids):
        out.append({
            "id":      job_id,
            "title":   titles[i].strip()   if i < len(titles)    else "",
            "company": companies[i].strip() if i < len(companies) else "",
            "location": locs[i].strip()    if i < len(locs)      else "",
            "date":    dates[i]            if i < len(dates)     else "",
            "url":     re.sub(r'\?.*', '', urls[i]).replace("//tw.", "//www.").replace("//sg.", "//www.")
                       if i < len(urls) else f"https://www.linkedin.com/jobs/view/{job_id}",
        })
    return out


def _li_get_seniority(job_id):
    """Fetch job detail page to get seniority level → years estimate."""
    r = _get(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}",
             headers=LI_HEADERS)
    if not r:
        return 0, ""
    html = r.text
    # seniority
    labels   = re.findall(r'<h3 class="description__job-criteria-subheader">\s*(.*?)\s*</h3>', html, re.S)
    criteria = re.findall(r'<span class="description__job-criteria-text[^"]*">\s*(.*?)\s*</span>', html, re.S)
    seniority = ""
    for lb, cr in zip(labels, criteria):
        if "seniority" in lb.lower():
            seniority = cr.strip().lower()
            break
    years = LI_SENIORITY_MAP.get(seniority, 0)
    # also grab short description snippet
    desc_m = re.search(r'class="show-more-less-html__markup[^"]*">(.*?)</div>', html, re.S)
    desc = ""
    if desc_m:
        desc = re.sub(r"<[^>]+>", " ", desc_m.group(1))
        desc = re.sub(r"\s+", " ", desc).strip()[:600]
    return years, desc


def fetch_linkedin(location="Taiwan", seen_ids=None):
    if seen_ids is None:
        seen_ids = set()
    out = []
    total_fetched = 0

    for kw in LI_SEARCH_KEYWORDS:
        kw_jobs = []
        for start in range(0, 100, 25):   # 4 pages × 25 = up to 100 per keyword
            r = _get(
                "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
                params={"keywords": kw, "location": location, "start": start, "f_TPR": "r2592000"},
                headers=LI_HEADERS,
            )
            if not r:
                break
            page = _li_parse_html(r.text)
            if not page:
                break
            for j in page:
                if j["id"] not in seen_ids:
                    seen_ids.add(j["id"])
                    kw_jobs.append(j)
            if len(page) < 10:    # reached end
                break
            time.sleep(1.2)

        total_fetched += len(kw_jobs)
        # First pass filter (title only) before fetching details
        relevant = [j for j in kw_jobs
                    if not _skip_company(j["company"])
                    and _is_devops(j["title"], "")]
        for j in relevant:
            years, desc = _li_get_seniority(j["id"])
            out.append({
                "id":          f"li_{j['id']}",
                "source":      "LinkedIn",
                "title":       j["title"],
                "company":     j["company"],
                "location":    j["location"],
                "salary":      "",
                "experience":  f"{years}年以上" if years else "",
                "is_foreign":  False,   # unknown; user can star/check manually
                "is_remote":   "remote" in j["location"].lower(),
                "url":         j["url"],
                "description": desc,
                "tags":        [],
                "date":        j["date"],
            })
            time.sleep(0.8)
        time.sleep(1.5)

    print(f"  [LI] LinkedIn {location}: {total_fetched} raw → {len(out)} DevOps/SRE relevant")
    return out


def fetch_ashby(display_name, slug):
    # Correct GraphQL — note: no isRemote field on JobPostingBriefs
    query = """query ApiJobBoardWithTeams($organizationHostedJobsPageName:String!){
      jobBoard:jobBoardWithTeams(organizationHostedJobsPageName:$organizationHostedJobsPageName){
        jobPostings{id title locationName employmentType}
      }
    }"""
    r = _post(
        "https://jobs.ashbyhq.com/api/non-user-graphql",
        json={
            "operationName": "ApiJobBoardWithTeams",
            "variables":     {"organizationHostedJobsPageName": slug},
            "query":         query,
        },
    )
    if r:
        try:
            body     = r.json()
            board    = (body.get("data") or {}).get("jobBoard")
            if not board:
                print(f"  [AB] {display_name}: no board (slug may be wrong)")
                return []
            postings = board.get("jobPostings", [])
            print(f"  [AB] {display_name}: {len(postings)} postings")
            out = []
            for j in postings:
                loc = j.get("locationName") or ""
                out.append({
                    "id":          f"ab_{j['id']}",
                    "source":      "Ashby",
                    "title":       j.get("title", ""),
                    "company":     display_name,
                    "location":    loc,
                    "salary":      "",
                    "experience":  "",
                    "is_foreign":  True,
                    "is_remote":   "remote" in loc.lower(),
                    "url":         f"https://jobs.ashbyhq.com/{slug}/{j['id']}",
                    "description": "",
                    "tags":        [],
                    "date":        "",
                })
            return out
        except Exception as e:
            print(f"  [AB] {display_name}: parse error — {e}")
    print(f"  [AB] {display_name}: failed")
    return []


# ── RemoteOK ─────────────────────────────────────────────────────
# Public JSON dump of recent listings. ~99 jobs/day across all categories.

def fetch_remoteok():
    r = _get("https://remoteok.com/api", headers={
        "User-Agent": "Mozilla/5.0 (compatible; JobFinder/1.0)",
        "Accept": "application/json",
    })
    if not r:
        print("  [ROK] failed")
        return []
    try:
        data = r.json()
    except Exception:
        print("  [ROK] parse failed")
        return []
    # First entry is metadata
    jobs = [d for d in data if isinstance(d, dict) and d.get("id")]
    out = []
    for j in jobs:
        title    = j.get("position", "")
        company  = j.get("company", "")
        tags     = j.get("tags", []) or []
        desc_raw = j.get("description", "") or ""
        desc     = re.sub(r"<[^>]+>", " ", desc_raw)
        desc     = re.sub(r"\s+", " ", desc).strip()[:600]
        # Cheap pre-filter so we don't keep marketing/sales jobs
        combo = (title + " " + " ".join(tags) + " " + desc).lower()
        if not any(k in combo for k in ("devops", "sre", "platform", "infrastructure",
                                        "kubernetes", "k8s", "cloud", "site reliability",
                                        "ci/cd", "docker")):
            continue
        sal_raw  = j.get("salary", "") or ""
        if not sal_raw and (j.get("salary_min") or j.get("salary_max")):
            sal_raw = f"${j.get('salary_min','')} - ${j.get('salary_max','')} USD"
        out.append({
            "id":          f"rok_{j['id']}",
            "source":      "RemoteOK",
            "title":       title,
            "company":     company,
            "location":    j.get("location", "Remote") or "Remote",
            "salary":      sal_raw,
            "experience":  "",
            "is_foreign":  True,
            "is_remote":   True,
            "url":         j.get("url") or f"https://remoteok.com/remote-jobs/{j.get('slug','')}",
            "description": desc,
            "tags":        tags,
            "date":        (j.get("date") or "")[:10],
            "_min_salary": j.get("salary_min"),
            "_max_salary": j.get("salary_max"),
            "_currency":   "USD",
        })
    print(f"  [ROK] RemoteOK: {len(out)} DevOps/Platform jobs")
    return out


# ── Remotive ─────────────────────────────────────────────────────
# Category-scoped JSON dump. Only the `devops` category returns
# coherent results — `sysadmin` and `software-dev` return mixed bag
# from a fuzzy match. Use search instead for broader coverage.

def fetch_remotive():
    out = []
    seen = set()
    # Strict category endpoint
    r = _get("https://remotive.com/api/remote-jobs?category=devops",
             headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    if r:
        try:
            for j in r.json().get("jobs", []):
                jid = str(j.get("id") or "")
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                title = j.get("title", "")
                desc_raw = j.get("description", "") or ""
                desc = re.sub(r"<[^>]+>", " ", desc_raw)
                desc = re.sub(r"\s+", " ", desc).strip()[:600]
                loc = j.get("candidate_required_location", "Worldwide") or "Worldwide"
                ll  = loc.lower()
                if any(b in ll for b in ("usa only", "us only", "uk only",
                                         "europe only", "emea only")):
                    continue
                out.append({
                    "id":          f"rmv_{jid}",
                    "source":      "Remotive",
                    "title":       title,
                    "company":     j.get("company_name", ""),
                    "location":    loc,
                    "salary":      j.get("salary", "") or "",
                    "experience":  "",
                    "is_foreign":  True,
                    "is_remote":   True,
                    "url":         j.get("url", ""),
                    "description": desc,
                    "tags":        j.get("tags", []) or [],
                    "date":        (j.get("publication_date") or "")[:10],
                })
        except Exception as e:
            print(f"  [RMV] parse error: {e}")
    # Search endpoint for additional keywords (covers SRE/Platform/etc)
    for kw in ("sre", "platform engineer", "kubernetes", "site reliability"):
        time.sleep(1.0)
        r = _get("https://remotive.com/api/remote-jobs",
                 headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
                 params={"search": kw})
        if not r:
            continue
        try:
            for j in r.json().get("jobs", []):
                jid = str(j.get("id") or "")
                if not jid or jid in seen:
                    continue
                title = j.get("title", "")
                desc_raw = j.get("description", "") or ""
                desc = re.sub(r"<[^>]+>", " ", desc_raw)
                desc = re.sub(r"\s+", " ", desc).strip()[:600]
                if not _is_devops(title, desc):
                    continue
                seen.add(jid)
                loc = j.get("candidate_required_location", "Worldwide") or "Worldwide"
                out.append({
                    "id":          f"rmv_{jid}",
                    "source":      "Remotive",
                    "title":       title,
                    "company":     j.get("company_name", ""),
                    "location":    loc,
                    "salary":      j.get("salary", "") or "",
                    "experience":  "",
                    "is_foreign":  True,
                    "is_remote":   True,
                    "url":         j.get("url", ""),
                    "description": desc,
                    "tags":        j.get("tags", []) or [],
                    "date":        (j.get("publication_date") or "")[:10],
                })
        except Exception:
            continue
    print(f"  [RMV] Remotive total: {len(out)} jobs")
    return out


# ── Himalayas ────────────────────────────────────────────────────
# Big remote board (~100k jobs). API ignores `categories` filter and
# returns all postings, so we client-side filter by category match
# and timezone compatibility (UTC+8 = Taiwan).

HIM_DEVOPS_CATS = {
    "devops", "devops-and-sysadmin", "site-reliability-engineer",
    "site-reliability", "platform-engineer", "platform-engineering",
    "infrastructure", "cloud-engineer", "cloud-engineering",
    "kubernetes", "sysadmin", "systems-administrator",
    "backend-engineer",  # often hides DevOps
}

def fetch_himalayas():
    out = []
    seen = set()
    # Paginate API — API ignores category param so we fetch broad pages
    # and filter client-side. Cap at 1000 entries to stay polite.
    for offset in range(0, 1000, 50):
        r = _get(
            "https://himalayas.app/jobs/api",
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
            params={"limit": 50, "offset": offset},
        )
        if not r:
            break
        try:
            payload = r.json()
            jobs = payload.get("jobs", [])
        except Exception:
            break
        if not jobs:
            break
        for j in jobs:
            title = j.get("title", "")
            cats  = [c.lower() for c in (j.get("categories") or [])]
            pcats = [c.lower() for c in (j.get("parentCategories") or [])]
            all_cats = set(cats + pcats)
            # Match by category OR by title keywords
            cat_match = bool(all_cats & HIM_DEVOPS_CATS)
            title_match = any(k in title.lower() for k in
                              ("devops", "sre", "site reliability", "platform",
                               "kubernetes", "cloud engineer", "infra"))
            if not (cat_match or title_match):
                continue
            # Reject if timezone explicitly excludes UTC+8 (Taiwan)
            tz_restr = j.get("timezoneRestrictions") or []
            if tz_restr and 8 not in tz_restr and 7 not in tz_restr and 9 not in tz_restr:
                continue
            # Reject if location restrictions explicitly exclude APAC
            loc_restr = [s.lower() for s in (j.get("locationRestrictions") or [])]
            if loc_restr:
                allowed_markers = ("worldwide", "global", "asia", "taiwan",
                                   "anywhere", "remote")
                if not any(m in " ".join(loc_restr) for m in allowed_markers):
                    continue
            jid = j.get("companySlug", "") + "-" + str(j.get("title",""))[:50]
            if jid in seen:
                continue
            seen.add(jid)
            desc_raw = j.get("description", "") or j.get("excerpt", "") or ""
            desc = re.sub(r"<[^>]+>", " ", desc_raw)
            desc = re.sub(r"\s+", " ", desc).strip()[:600]
            company = j.get("companyName", "")
            slug    = j.get("companySlug", "")
            url     = f"https://himalayas.app/companies/{slug}/jobs/{j.get('id') or ''}" if slug else ""
            out.append({
                "id":          f"him_{slug}_{abs(hash(title)) % 10**8}",
                "source":      "Himalayas",
                "title":       title,
                "company":     company,
                "location":    ", ".join(loc_restr) if loc_restr else "Worldwide",
                "salary":      "",
                "experience":  ", ".join(j.get("seniority", []) or []),
                "is_foreign":  True,
                "is_remote":   True,
                "url":         url or f"https://himalayas.app/jobs/{slug}",
                "description": desc,
                "tags":        j.get("categories", []) or [],
                "date":        "",
                "_min_salary": j.get("minSalary"),
                "_max_salary": j.get("maxSalary"),
                "_currency":   j.get("currency", ""),
            })
        time.sleep(0.6)
    print(f"  [HIM] Himalayas: {len(out)} jobs")
    return out


# ── SmartRecruiters tenant API ───────────────────────────────────
# Public JSON, no auth. Filter to APAC + DevOps/SRE/Platform titles.

def fetch_smartrecruiters(display_name, slug):
    """Fetch a SmartRecruiters tenant's postings; filter to DevOps + APAC/remote."""
    out = []
    seen = set()
    for kw in ("devops", "sre", "platform", "infrastructure"):
        offset = 0
        while offset < 100:   # cap at 100/keyword
            try:
                r = _get(
                    f"https://api.smartrecruiters.com/v1/companies/{slug}/postings",
                    params={"q": kw, "limit": 20, "offset": offset},
                    headers={"User-Agent": "Mozilla/5.0",
                             "Accept": "application/json"},
                )
            except Exception:
                break
            if not r:
                break
            try:
                body = r.json()
            except Exception:
                break
            content = body.get("content") or []
            if not content:
                break
            for j in content:
                jid = j.get("id") or ""
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                loc_obj = j.get("location") or {}
                country = loc_obj.get("country", "")
                city    = loc_obj.get("city") or loc_obj.get("region") or ""
                location = f"{city}, {country}".strip(", ")
                # Only keep APAC/remote-friendly
                country_lc = country.lower()
                if country_lc and country_lc not in (
                    "tw", "taiwan", "sg", "singapore", "hk", "hong kong",
                    "jp", "japan", "kr", "korea", "in", "india", "vn", "vietnam",
                    "cn", "china", "my", "malaysia", "id", "indonesia",
                    "th", "thailand", "ph", "philippines", "au", "australia",
                    "nz", "new zealand"
                ):
                    continue
                # Filter very strict — only TW/SG/remote
                if country_lc and country_lc not in ("tw","taiwan","sg","singapore"):
                    if not j.get("remote"):
                        continue
                title = j.get("name", "")
                desc  = j.get("jobAd", {}).get("sections", {}) or {}
                # Description: collect text from sections
                desc_parts = []
                if isinstance(desc, dict):
                    for k, v in desc.items():
                        if isinstance(v, dict):
                            text = v.get("text", "")
                            if text: desc_parts.append(text)
                desc_str = re.sub(r"<[^>]+>", " ", " ".join(desc_parts))[:600]
                out.append({
                    "id":          f"sr_{slug}_{jid}",
                    "source":      "SmartRecruiters",
                    "title":       title,
                    "company":     display_name,
                    "location":    location or country or "Remote",
                    "salary":      "",
                    "experience":  j.get("experienceLevel", {}).get("label", "") if isinstance(j.get("experienceLevel"), dict) else "",
                    "is_foreign":  True,
                    "is_remote":   bool(j.get("remote")) or "remote" in location.lower(),
                    "url":         f"https://jobs.smartrecruiters.com/{slug}/{jid}",
                    "description": desc_str,
                    "tags":        [],
                    "date":        (j.get("releasedDate") or "")[:10],
                })
            offset += 20
            if len(content) < 20:
                break
            time.sleep(0.5)
        time.sleep(0.5)
    print(f"  [SR] {display_name}: {len(out)} jobs (APAC/remote filtered)")
    return out


# ── MeetJobs (meet.jobs) ─────────────────────────────────────────
def fetch_meetjobs():
    try:
        r = requests.get(
            "https://api.meet.jobs/api/v1/jobs",
            params={"per_page": 100},
            headers={"User-Agent": "Mozilla/5.0",
                     "Accept": "application/json",
                     "Referer": "https://meet.jobs/"},
            timeout=15,
        )
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        print(f"  [MJ] failed: {e}")
        return []
    out = []
    for j in data.get("collection", []):
        title = j.get("title", "")
        desc_raw = j.get("description") or ""
        desc = re.sub(r"<[^>]+>", " ", desc_raw)
        desc = re.sub(r"\s+", " ", desc).strip()[:600]
        sal = j.get("salary") or {}
        lo, hi = sal.get("minimum"), sal.get("maximum")
        cur = (sal.get("currency") or "TWD").upper()
        period = (sal.get("paid_period") or "").lower()
        sd = f"{cur} {lo or ''}-{hi or ''}/{period}" if (lo or hi) else ""
        addr = (j.get("address") or {}).get("place") or {}
        slug = j.get("slug") or j.get("id")
        out.append({
            "id":          f"mj_{j['id']}",
            "source":      "MeetJobs",
            "title":       title,
            "company":     (j.get("employer") or {}).get("name", ""),
            "location":    addr.get("city") or addr.get("country") or "Taiwan",
            "salary":      sd,
            "experience":  "",
            "is_foreign":  (addr.get("country") or "Taiwan") != "Taiwan",
            "is_remote":   bool((j.get("contract") or {}).get("remote_working")),
            "url":         f"https://meet.jobs/zh-TW/jobs/{j['id']}/{slug}",
            "description": desc,
            "tags":        [s.get("name") for s in (j.get("required_skills") or [])
                            if s.get("name")],
            "date":        (j.get("published_at") or "")[:10],
            "_min_salary": lo,
            "_max_salary": hi,
            "_currency":   cur,
        })
    print(f"  [MJ] MeetJobs: {len(out)} jobs")
    return out


# ── Chromium-driven scrapers (DataDome/Cloudflare bypass) ───────
# These use the snap chromium installed for Dcard. Each maintains its
# own persistent profile dir for cookie warming.

import subprocess as _sp

def _chromium_fetch(url, profile_dir, timeout=25, vtb=15000):
    """Run headless chromium and return rendered HTML (or '' on error)."""
    Path(profile_dir).mkdir(parents=True, exist_ok=True)
    try:
        r = _sp.run(
            [CHROMIUM_BIN, "--headless=new", "--no-sandbox",
             "--disable-gpu", "--disable-dev-shm-usage",
             f"--user-data-dir={profile_dir}",
             f"--virtual-time-budget={vtb}",
             "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
             "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
             "--dump-dom", url],
            timeout=timeout, capture_output=True, text=True,
        )
        return r.stdout or ""
    except Exception:
        return ""


# ── Indeed (TW + US) via chromium ───────────────────────────────
INDEED_PROFILE = "/tmp/chprofile_indeed"
INDEED_KEYWORDS_TW = ["devops", "sre", "platform engineer", "kubernetes", "雲端工程師"]
INDEED_KEYWORDS_US = ["devops remote", "sre remote", "platform engineer remote"]


def _parse_indeed_html(html_str, source_label, base_url, is_tw):
    """Parse Indeed search results HTML — uses data-jk attribute pattern."""
    out = []
    # Each job card has data-jk="<jobkey>" and tabbed content
    # Title from <h2 class="jobTitle"><a><span title="...">...</span></a></h2>
    cards = re.split(r'data-jk="([a-f0-9]{12,})"', html_str)
    # cards[0] is preamble, then pairs of (jk, content)
    for i in range(1, len(cards), 2):
        jk = cards[i]
        chunk = cards[i+1] if i+1 < len(cards) else ""
        title_m = re.search(r'<span title="([^"]+)"', chunk[:4000])
        if not title_m:
            title_m = re.search(r'class="jobTitle[^"]*"[^>]*>([^<]+)<', chunk[:4000])
        if not title_m:
            continue
        title = title_m.group(1).strip()
        company_m = re.search(r'data-testid="company-name"[^>]*>([^<]+)<', chunk[:4000])
        company = company_m.group(1).strip() if company_m else ""
        loc_m = re.search(r'data-testid="text-location"[^>]*>([^<]+)<', chunk[:4000])
        loc = loc_m.group(1).strip() if loc_m else ("Taiwan" if is_tw else "Remote")
        sal_m = re.search(r'data-testid="attribute_snippet_testid"[^>]*>([^<]+)<', chunk[:4000])
        salary = sal_m.group(1).strip() if sal_m else ""
        out.append({
            "id":          f"indeed_{jk}",
            "source":      source_label,
            "title":       title,
            "company":     company,
            "location":    loc,
            "salary":      salary,
            "experience":  "",
            "is_foreign":  not is_tw,
            "is_remote":   "remote" in loc.lower() or "remote" in title.lower(),
            "url":         f"{base_url}/viewjob?jk={jk}",
            "description": "",
            "tags":        [],
            "date":        "",
        })
    return out


# ── Yes123 (yes123.com.tw) — POST form, parse HTML ──────────────
def fetch_yes123():
    """Scrape Yes123 job listings via POST search. Filter loosely-related
    titles client-side since yes123's keyword filter is wide. Returns up
    to ~30 hits per keyword query × multiple keywords."""
    out = []
    seen_urls = set()
    keywords = [
        "DevOps", "SRE", "Site Reliability", "Kubernetes",
        "Cloud Engineer", "雲端工程師", "維運工程師", "Platform Engineer",
    ]
    base = "https://www.yes123.com.tw"
    title_relevance_re = re.compile(
        r"(devops|sre|site\s*reliability|kubernetes|k8s|cloud\s*engineer|"
        r"platform\s*engineer|infrastructure|container|雲端|維運工程|平台工程)",
        re.IGNORECASE,
    )
    # one record block regex
    block_re = re.compile(
        r'<div id="([^"]+)"\s+class="Job_opening box_detail_list"[^>]*>'
        r'(.*?)<div class="more_btn">',
        re.DOTALL,
    )
    title_re = re.compile(
        r'<a href="(job\.asp\?p_id=[^"]+)"\s+target=_blank>([^<]+)</a>',
        re.IGNORECASE,
    )
    company_re = re.compile(
        r'<a href="comp_info\.asp\?p_id=[^"]+"\s+target=_blank>([^<]+)</a>',
        re.IGNORECASE,
    )
    salary_re = re.compile(r'payment_icon"></div>\s*<span>([^<]+)</span>')
    loc_re = re.compile(r'location_icon"></div>\s*</div>\s*<span>([^<]+)</span>')

    for kw in keywords:
        try:
            r = requests.post(
                base + "/wk_index/joblist.asp",
                data={"keywords": kw, "order_by": "relevance"},
                headers={"User-Agent": "Mozilla/5.0",
                         "Referer": base + "/wk_index/index.asp"},
                timeout=15,
            )
            r.raise_for_status()
            html = r.text
        except Exception as e:
            print(f"  [Y123] {kw} failed: {e}")
            continue

        n_kw = 0
        for m in block_re.finditer(html):
            block = m.group(2)
            tm = title_re.search(block)
            if not tm:
                continue
            href = tm.group(1)
            title = re.sub(r"\s+", " ", tm.group(2)).strip()
            if not title_relevance_re.search(title):
                continue
            cm = company_re.search(block)
            company = re.sub(r"\s+", " ", cm.group(1)).strip() if cm else "?"
            sm = salary_re.search(block)
            salary = re.sub(r"\s+", " ", sm.group(1)).strip() if sm else ""
            lm = loc_re.search(block)
            location = re.sub(r"&nbsp;", " ", lm.group(1)).strip() if lm else "台灣"
            url = base + "/wk_index/" + href
            if url in seen_urls:
                continue
            seen_urls.add(url)
            out.append({
                "source":      "Yes123",
                "title":       title,
                "company":     company,
                "location":    location,
                "salary":      salary,
                "experience":  "",
                "is_foreign":  False,
                "is_remote":   "remote" in location.lower() or "遠端" in location,
                "url":         url,
                "description": "",
                "tags":        [],
                "date":        "",
            })
            n_kw += 1
        print(f"  [Y123] {kw}: {n_kw} relevant")
        time.sleep(1.0)

    print(f"  [Y123] total {len(out)} jobs")
    return out


def fetch_indeed_tw():
    out = []
    seen = set()
    # Warm
    _chromium_fetch("https://tw.indeed.com/", INDEED_PROFILE, timeout=20, vtb=12000)
    for kw in INDEED_KEYWORDS_TW:
        for page in range(0, 30, 10):   # 3 pages × 15 jobs ≈ 45
            url = f"https://tw.indeed.com/jobs?q={quote(kw)}&l=taiwan&start={page}"
            html_str = _chromium_fetch(url, INDEED_PROFILE, timeout=20, vtb=10000)
            if not html_str or "Just a moment" in html_str[:2000]:
                break
            jobs = _parse_indeed_html(html_str, "Indeed-TW", "https://tw.indeed.com", is_tw=True)
            new = [j for j in jobs if j["id"] not in seen]
            for j in new:
                seen.add(j["id"])
            out.extend(new)
            if len(new) < 5:
                break    # likely last page
        time.sleep(1)
    print(f"  [Indeed-TW] {len(out)} jobs")
    return out


def fetch_indeed_us_remote():
    out = []
    seen = set()
    _chromium_fetch("https://www.indeed.com/", INDEED_PROFILE, timeout=20, vtb=12000)
    for kw in INDEED_KEYWORDS_US:
        url = f"https://www.indeed.com/jobs?q={quote(kw)}&sc=0kf%3Aattr(DSQF7)%3B"
        html_str = _chromium_fetch(url, INDEED_PROFILE, timeout=20, vtb=10000)
        if not html_str or "Just a moment" in html_str[:2000]:
            continue
        jobs = _parse_indeed_html(html_str, "Indeed-Remote", "https://www.indeed.com", is_tw=False)
        new = [j for j in jobs if j["id"] not in seen]
        for j in new:
            seen.add(j["id"])
        out.extend(new)
        time.sleep(1)
    print(f"  [Indeed-Remote] {len(out)} jobs")
    return out


# ── Anthropic direct careers page ───────────────────────────────
ANTHROPIC_PROFILE = "/tmp/chprofile_anth"

def fetch_anthropic_direct():
    """Anthropic's /jobs page is SSR — 418+ jobs. We already use Ashby but
    this can supplement with newer entries."""
    html_str = _chromium_fetch("https://www.anthropic.com/jobs", ANTHROPIC_PROFILE,
                                timeout=25, vtb=12000)
    if not html_str or len(html_str) < 50000:
        return []
    out = []
    seen = set()
    # Anthropic uses class jobRole p.caption — also <a href="/jobs/SLUG"
    for m in re.finditer(r'<a[^>]+href="(/jobs/[^"]+)"[^>]*>(.*?)</a>', html_str, re.S):
        path = m.group(1)
        inner = re.sub(r"<[^>]+>", " ", m.group(2))
        inner = re.sub(r"\s+", " ", inner).strip()
        # Pick title-like text (≥10 chars, not nav)
        if not inner or len(inner) < 10 or path in seen:
            continue
        seen.add(path)
        # Skip non-job paths
        if path == "/jobs" or path.count("/") < 2:
            continue
        out.append({
            "id":          f"anth_{path.rsplit('/', 1)[-1]}",
            "source":      "Anthropic-Direct",
            "title":       inner[:120],
            "company":     "Anthropic",
            "location":    "Remote/SF/NYC",   # often listed in inner — best-effort
            "salary":      "",
            "experience":  "",
            "is_foreign":  True,
            "is_remote":   "remote" in inner.lower(),
            "url":         f"https://www.anthropic.com{path}",
            "description": "",
            "tags":        [],
            "date":        "",
        })
    print(f"  [Anthropic] {len(out)} jobs from direct careers")
    return out


# ── Carousell careers (SmartRecruiters underneath) ──────────────
CAROUSELL_PROFILE = "/tmp/chprofile_car"

def fetch_carousell_direct():
    html_str = _chromium_fetch("https://careers.carousell.com/openings/",
                                CAROUSELL_PROFILE, timeout=25, vtb=12000)
    if not html_str or len(html_str) < 30000:
        return []
    out = []
    for m in re.finditer(
        r'href="/job-posting/\?jid=(\d+)"[^>]*>([^<]+)</a>',
        html_str
    ):
        jid = m.group(1)
        title = m.group(2).strip()
        out.append({
            "id":          f"car_{jid}",
            "source":      "Carousell",
            "title":       title,
            "company":     "Carousell Group",
            "location":    "APAC (SG/HK/TW/VN)",
            "salary":      "",
            "experience":  "",
            "is_foreign":  True,
            "is_remote":   "remote" in title.lower(),
            "url":         f"https://careers.carousell.com/job-posting/?jid={jid}",
            "description": "",
            "tags":        [],
            "date":        "",
        })
    print(f"  [Carousell] {len(out)} jobs")
    return out


# ── KKBox / KKCompany careers ───────────────────────────────────
KKBOX_PROFILE = "/tmp/chprofile_kk"

def fetch_kkbox_direct():
    html_str = _chromium_fetch("https://careers.kkbox.com", KKBOX_PROFILE,
                                timeout=25, vtb=10000)
    if not html_str or len(html_str) < 50000:
        return []
    out = []
    seen = set()
    # KKBox structure: <h3 class="job-title">TITLE</h3> + nearby href
    # Try paired anchor + h3 pattern
    for m in re.finditer(
        r'<a[^>]+href="([^"]+)"[^>]*>.*?<h3[^>]*class="[^"]*job-title[^"]*"[^>]*>([^<]+)</h3>',
        html_str, re.S
    ):
        url2 = m.group(1)
        if not url2.startswith("http"):
            url2 = "https://careers.kkbox.com" + url2
        title = m.group(2).strip()
        if title in seen:
            continue
        seen.add(title)
        out.append({
            "id":          f"kk_{abs(hash(url2)) % 10**10}",
            "source":      "KKBox",
            "title":       title,
            "company":     "KKCompany Group",
            "location":    "Taipei",
            "salary":      "",
            "experience":  "",
            "is_foreign":  False,
            "is_remote":   False,
            "url":         url2,
            "description": "",
            "tags":        [],
            "date":        "",
        })
    print(f"  [KKBox] {len(out)} jobs")
    return out


# ── HN "Who is hiring" via Algolia ───────────────────────────────
# Highest signal-to-noise — real engineers post their teams' roles.

def fetch_hn_whoishiring():
    # Find the most recent "Who is hiring?" thread by whoishiring author
    r = _get(
        "https://hn.algolia.com/api/v1/search_by_date",
        params={"tags": "story,author_whoishiring", "hitsPerPage": "20"},
        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
    )
    if not r:
        print("  [HN] failed to find thread")
        return []
    hits = r.json().get("hits", [])
    thread_id = None
    for h in hits:
        title = (h.get("title") or "").lower()
        if "who is hiring" in title and "ask hn" in title:
            thread_id = h.get("objectID")
            break
    if not thread_id:
        print("  [HN] no thread found")
        return []
    # Fetch full thread with all comments
    r = _get(f"https://hn.algolia.com/api/v1/items/{thread_id}",
             headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    if not r:
        print("  [HN] failed to fetch thread")
        return []
    thread = r.json()
    comments = thread.get("children") or []
    out = []
    for c in comments:
        text = c.get("text") or ""
        if not text:
            continue
        plain = re.sub(r"<[^>]+>", " ", text)
        plain = re.sub(r"\s+", " ", plain).strip()
        if len(plain) < 50:
            continue
        plain_lc = plain.lower()
        # Keep only DevOps/SRE/Platform/Infra-relevant + remote/APAC
        is_devops = any(k in plain_lc for k in
                        ("devops", " sre ", "site reliab", "platform engineer",
                         "infrastructure engineer", "cloud engineer", "kubernetes",
                         "terraform", "platform team"))
        if not is_devops:
            continue
        is_remote = any(k in plain_lc for k in
                        ("remote", "remote-friendly", "anywhere", "global"))
        is_apac = any(k in plain_lc for k in
                      ("taiwan", "taipei", "singapore", "tokyo", "asia",
                       "apac", "hong kong", "seoul"))
        if not (is_remote or is_apac):
            continue
        # HN posts often have "Company | Role | Location | TIMEZONE | REMOTE" structure
        first_chunk = plain.split(".")[0][:300]
        parts = [p.strip() for p in first_chunk.split("|")]
        company = parts[0][:60] if parts else "(HN post)"
        # Title: pick the part that looks like a job title (Engineer/Developer etc.)
        title = ""
        for part in parts[1:5]:
            if re.search(r"\b(engineer|developer|architect|specialist|sre|devops|administrator|consultant|lead)\b", part, re.I):
                title = part[:120]
                break
        if not title:
            # Fallback: first regex match
            title_m = re.search(
                r"(senior\s+|staff\s+|principal\s+|junior\s+)?"
                r"(devops|sre|site reliability|platform|infrastructure|cloud|production|backend|software|systems?)\s+"
                r"(engineer|developer|architect|specialist)",
                plain, re.I)
            title = title_m.group(0).title() if title_m else "DevOps/SRE/Platform Role"
        out.append({
            "id":          f"hn_{c.get('id')}",
            "source":      "HN-WhoIsHiring",
            "title":       title,
            "company":     company,
            "location":    "APAC/Remote (HN post)",
            "salary":      "",
            "experience":  "",
            "is_foreign":  True,
            "is_remote":   is_remote,
            "url":         f"https://news.ycombinator.com/item?id={c.get('id')}",
            "description": plain[:600],
            "tags":        [],
            "date":        (c.get("created_at") or "")[:10],
        })
    print(f"  [HN] Who-is-hiring: {len(out)} APAC/Remote DevOps mentions")
    return out


# ── We Work Remotely (RSS) ───────────────────────────────────────

def fetch_weworkremotely():
    out = []
    seen = set()
    for slug, src_label in [
        ("remote-devops-sysadmin-jobs", "WeWorkRemotely"),
        ("remote-back-end-programming-jobs", "WeWorkRemotely"),
    ]:
        r = _get(f"https://weworkremotely.com/categories/{slug}.rss",
                 headers={"User-Agent": "Mozilla/5.0",
                          "Accept": "application/rss+xml,application/xml,*/*"})
        if not r:
            continue
        # Parse RSS items
        items = re.findall(r"<item>(.*?)</item>", r.text, re.S)
        for item in items:
            def grab(tag):
                m = re.search(rf"<{tag}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{tag}>", item, re.S)
                return (m.group(1).strip() if m else "")
            title_full = grab("title")
            link  = grab("link")
            desc  = grab("description")
            pub   = grab("pubDate")
            region = grab("region") or "Worldwide"
            # Title format: "Company Name: Role Title"
            if ":" in title_full:
                company, role = title_full.split(":", 1)
                company, role = company.strip(), role.strip()
            else:
                company, role = "", title_full
            jid = link.split("/")[-1] or title_full[:50]
            if jid in seen:
                continue
            seen.add(jid)
            desc_plain = re.sub(r"<[^>]+>", " ", desc)
            desc_plain = re.sub(r"\s+", " ", desc_plain).strip()[:600]
            # Apply _is_devops on backend category
            if slug == "remote-back-end-programming-jobs" and not _is_devops(role, desc_plain):
                continue
            out.append({
                "id":          f"wwr_{abs(hash(jid)) % 10**10}",
                "source":      "WeWorkRemotely",
                "title":       role,
                "company":     company,
                "location":    region or "Worldwide",
                "salary":      "",
                "experience":  "",
                "is_foreign":  True,
                "is_remote":   True,
                "url":         link,
                "description": desc_plain,
                "tags":        [],
                "date":        pub[:16],
            })
        time.sleep(1.0)
    print(f"  [WWR] WeWorkRemotely: {len(out)} jobs")
    return out


# ── 4DayWeek.io ──────────────────────────────────────────────────

def fetch_4dayweek():
    out = []
    seen = set()
    for kw in ("devops", "sre", "platform", "infrastructure", "kubernetes"):
        for page in range(1, 4):  # ~75 jobs/keyword max
            r = _get("https://4dayweek.io/api/jobs",
                     params={"q": kw, "page": page},
                     headers={"User-Agent": "Mozilla/5.0",
                              "Accept": "application/json"})
            if not r:
                break
            try:
                data = r.json()
                jobs = data.get("data") or data.get("jobs") or []
            except Exception:
                break
            if not jobs:
                break
            for j in jobs:
                jid = str(j.get("id") or j.get("slug") or "")
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                title = j.get("title", "") or j.get("position", "")
                company = (j.get("company") or {}).get("name") if isinstance(j.get("company"), dict) \
                          else (j.get("company_name") or j.get("company") or "")
                stack = j.get("stack") or []
                desc  = j.get("description", "") or ""
                desc  = re.sub(r"<[^>]+>", " ", desc)
                desc  = re.sub(r"\s+", " ", desc).strip()[:600]
                # Check remote eligibility for APAC/Worldwide
                ra = j.get("remote_allowed") or []
                ok_remote = (j.get("work_arrangement") == "remote") or any(
                    (c.get("country") if isinstance(c, dict) else str(c)).lower() in
                    ("worldwide", "global", "anywhere", "asia", "taiwan", "singapore")
                    for c in ra
                ) or not ra  # If empty, assume worldwide
                if not ok_remote:
                    continue
                out.append({
                    "id":          f"4dw_{jid}",
                    "source":      "4DayWeek",
                    "title":       title,
                    "company":     company,
                    "location":    "Remote (4-day week)",
                    "salary":      j.get("salary", "") or "",
                    "experience":  j.get("level", "") or "",
                    "is_foreign":  True,
                    "is_remote":   True,
                    "url":         j.get("url", "") or f"https://4dayweek.io/job/{jid}",
                    "description": desc,
                    "tags":        [s for s in stack if s],
                    "date":        (j.get("posted_at") or "")[:10],
                })
            time.sleep(0.7)
    print(f"  [4DW] 4DayWeek: {len(out)} jobs")
    return out


# ── Working Nomads ───────────────────────────────────────────────

def fetch_working_nomads():
    out = []
    for cat in ("devops-sysadmin", "development"):
        r = _get(f"https://www.workingnomads.com/api/exposed_jobs/?category={cat}",
                 headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        if not r:
            continue
        try:
            jobs = r.json()
            if not isinstance(jobs, list):
                jobs = jobs.get("results", [])
        except Exception:
            continue
        for j in jobs:
            title = j.get("title", "")
            desc  = j.get("description", "") or ""
            desc  = re.sub(r"<[^>]+>", " ", desc)
            desc  = re.sub(r"\s+", " ", desc).strip()[:600]
            if cat == "development" and not _is_devops(title, desc):
                continue
            loc = j.get("location") or "Worldwide"
            ll  = loc.lower()
            if any(b in ll for b in ("usa only", "us only", "europe only", "eu only")):
                continue
            tags = j.get("tags", "") or ""
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            out.append({
                "id":          f"wn_{abs(hash(j.get('url',''))) % 10**10}",
                "source":      "WorkingNomads",
                "title":       title,
                "company":     j.get("company_name", ""),
                "location":    loc,
                "salary":      "",
                "experience":  "",
                "is_foreign":  True,
                "is_remote":   True,
                "url":         j.get("url", ""),
                "description": desc,
                "tags":        tags,
                "date":        (j.get("pub_date") or "")[:10],
            })
        time.sleep(1.0)
    print(f"  [WN] WorkingNomads: {len(out)} jobs")
    return out


# ═══════════════════════════════════════════════════════════════
# INTERVIEW REVIEW AGGREGATOR (PTT + DDG)
# ═══════════════════════════════════════════════════════════════

LIVE_PAT = re.compile(LIVE_CODING_PATTERN, re.I)
PTT_ROW  = re.compile(
    r'<div class="title">\s*<a href="(/bbs/[^"]+)">([^<]+)</a>', re.S)
DDG_RES  = re.compile(
    r'<a[^>]*class="result__a"[^>]*href="(//duckduckgo\.com/l/\?uddg=[^"&]+)[^"]*"[^>]*>([^<]+)</a>')

REVIEW_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8",
}

# Domain → display label. Generic fallback uses bare domain.
DOMAIN_LABELS = {
    "ptt.cc": "PTT", "dcard.tw": "Dcard", "interview.tw": "interview.tw",
    "goodjob.life": "GoodJob", "medium.com": "Medium",
    "ithome.com.tw": "iThome", "ithelp.ithome.com.tw": "iT邦",
    "youtube.com": "YT", "blog.csdn.net": "CSDN",
    "104.com.tw": "104評論", "104jobs.tw": "104評論",
    "tw.linkedin.com": "LinkedIn", "linkedin.com": "LinkedIn",
    "glassdoor.com": "Glassdoor", "glassdoor.tw": "Glassdoor",
    "comparably.com": "Comparably",
    "levels.fyi": "Levels.fyi", "reddit.com": "Reddit",
    "kanzhun.com": "看准網", "blog.51cto.com": "51CTO",
    "zhihu.com": "知乎", "1111.com.tw": "1111評論",
    "matters.news": "Matters", "vocus.cc": "方格子",
    "potatomedia.co": "PotatoMedia", "blogger.com": "Blogger",
    "wordpress.com": "Wordpress", "blogspot.com": "Blogspot",
    "ithelp.ithome.com.tw": "iT邦",
    "leetcode.com": "Leetcode 心得",
    "1on1.today": "1on1", "engineeringblog.tw": "TWeng Blog",
}

def _domain_label(url):
    try:
        d = urlparse(url).netloc.lower().lstrip("www.")
        if d in DOMAIN_LABELS:
            return DOMAIN_LABELS[d]
        # Try strip www.
        if d.startswith("www."): d = d[4:]
        if d in DOMAIN_LABELS:
            return DOMAIN_LABELS[d]
        # Look for known suffix
        for k, v in DOMAIN_LABELS.items():
            if k in d:
                return v
        # Strip TLD chunks
        parts = d.split(".")
        return parts[0] if parts else d
    except Exception:
        return "link"


def init_reviews_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS reviews (
        company   TEXT PRIMARY KEY,
        ts        INTEGER,
        links     TEXT,
        has_live  INTEGER
    )""")
    # Migrate from old schema if needed
    cols = [r[1] for r in con.execute("PRAGMA table_info(reviews)").fetchall()]
    if "links" not in cols:
        try:
            con.execute("ALTER TABLE reviews ADD COLUMN links TEXT")
        except sqlite3.OperationalError:
            pass
    con.commit(); con.close()


def get_reviews(company):
    """Return cached reviews for company, or None if not cached / stale."""
    init_reviews_db()
    con = sqlite3.connect(DB_PATH); con.row_factory = sqlite3.Row
    row = con.execute(
        "SELECT * FROM reviews WHERE company=?", (company.lower(),)
    ).fetchone()
    con.close()
    if not row:
        return None
    if time.time() - (row["ts"] or 0) > 7 * 86400:
        return None
    return {
        "links":    json.loads(row["links"] or "[]") if row["links"] else [],
        "has_live": bool(row["has_live"]),
    }


# ── Dcard scraper via headless Chromium ─────────────────────────
# Dcard is Cloudflare-protected. We use subprocess chromium --dump-dom
# with a persistent profile dir so cookies/CF tokens are reused.
import subprocess

CHROMIUM_BIN = "/snap/bin/chromium"
DCARD_PROFILE = "/tmp/chprofile_dcard"
_DCARD_WARMED = False

def _dcard_ensure_warmed():
    """Visit Dcard home once per process to seed Cloudflare cookies."""
    global _DCARD_WARMED
    if _DCARD_WARMED:
        return
    Path(DCARD_PROFILE).mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(
            [CHROMIUM_BIN, "--headless=new", "--no-sandbox",
             "--disable-gpu", "--disable-dev-shm-usage",
             f"--user-data-dir={DCARD_PROFILE}",
             "--virtual-time-budget=15000",
             "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
             "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
             "--dump-dom", "https://www.dcard.tw/"],
            timeout=25, capture_output=True,
        )
    except Exception:
        pass
    _DCARD_WARMED = True


def _dcard_search(company, max_posts=15):
    """Search Dcard for multiple query variants — returns list of {url,label,title}.
    Searches interview/experience queries per company to surface more posts."""
    _dcard_ensure_warmed()
    items = []
    titles_blob = []
    seen_urls = set()
    queries = [f"{company} 面試", f"{company} 心得", f"{company} 工作"]
    for query in queries:
        if len(items) >= max_posts:
            break
        url = f"https://www.dcard.tw/search/posts?query={quote(query)}"
        try:
            r = subprocess.run(
                [CHROMIUM_BIN, "--headless=new", "--no-sandbox",
                 "--disable-gpu", "--disable-dev-shm-usage",
                 f"--user-data-dir={DCARD_PROFILE}",
                 "--virtual-time-budget=10000",
                 "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                 "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
                 "--dump-dom", url],
                timeout=20, capture_output=True, text=True,
            )
        except Exception:
            continue
        html_str = r.stdout
        if "Attention Required" in html_str or "Cloudflare" in html_str[:2000]:
            continue
        for m in re.finditer(
            r'<script type="application/ld\+json"[^>]*>(.*?)</script>',
            html_str, re.S
        ):
            try:
                data = json.loads(m.group(1))
            except Exception:
                continue
            if isinstance(data, dict) and data.get("@type") == "SocialMediaPosting":
                title = data.get("headline", "") or ""
                title = (title.replace("&lt;", "<").replace("&gt;", ">")
                              .replace("&amp;", "&").replace("&quot;", '"'))
                title = re.sub(r"<[^>]+>", "", title).strip()
                url2 = data.get("url", "")
                if url2 and title and url2 not in seen_urls:
                    seen_urls.add(url2)
                    items.append({"url": url2, "label": "Dcard", "title": title})
                    titles_blob.append(title)
    has_live = bool(LIVE_PAT.search(" ".join(titles_blob)))
    return items[:max_posts], has_live


GLASSDOOR_PROFILE = "/tmp/chprofile_gd"
_GLASSDOOR_WARMED = False

def _glassdoor_ensure_warmed():
    """Visit Glassdoor home once per process to seed Cloudflare cookies."""
    global _GLASSDOOR_WARMED
    if _GLASSDOOR_WARMED:
        return
    Path(GLASSDOOR_PROFILE).mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(
            [CHROMIUM_BIN, "--headless=new", "--no-sandbox",
             "--disable-gpu", "--disable-dev-shm-usage",
             f"--user-data-dir={GLASSDOOR_PROFILE}",
             "--virtual-time-budget=15000",
             "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
             "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
             "--dump-dom", "https://www.glassdoor.com/"],
            timeout=25, capture_output=True,
        )
    except Exception:
        pass
    _GLASSDOOR_WARMED = True


def _glassdoor_search(company):
    """Search Glassdoor for {company} interview/review pages.

    Returns (items, has_live_coding) where items is a list of
    {url,label,title}. has_live_coding is always False here (Glassdoor
    anchor titles don't carry post-content keywords) but the signature
    matches _dcard_search for consistency.
    """
    _glassdoor_ensure_warmed()
    url = f"https://www.glassdoor.com/Search/results.htm?keyword={quote(company)}"
    try:
        r = subprocess.run(
            [CHROMIUM_BIN, "--headless=new", "--no-sandbox",
             "--disable-gpu", "--disable-dev-shm-usage",
             f"--user-data-dir={GLASSDOOR_PROFILE}",
             "--virtual-time-budget=12000",
             "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
             "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36",
             "--dump-dom", url],
            timeout=25, capture_output=True, text=True,
        )
    except Exception:
        return [], False
    html_str = r.stdout or ""
    head = html_str[:2000]
    if ("Attention Required" in head or "Just a moment" in head
            or "cf-challenge" in head):
        return [], False

    items = []
    seen_ids = set()
    # Primary signal: <a href="/Overview/Working-at-<Name>-EI_IE<ID>.<offsets>.htm">
    # whose inner text starts with the company display name. The same row
    # also yields the Interview-Questions URL.
    overview_re = re.compile(
        r'<a[^>]+href="(/Overview/Working-at-([^"/]+)-EI_IE(\d+)\.[^"]+\.htm)"'
        r'[^>]*>(.*?)</a>',
        re.S,
    )
    company_norm = re.sub(r"[^a-z0-9]", "", company.lower())
    candidates = []
    for m in overview_re.finditer(html_str):
        slug = m.group(2)
        emp_id = m.group(3)
        inner = re.sub(r"<[^>]+>", " ", m.group(4))
        inner = re.sub(r"\s+", " ", inner).strip()
        if not inner:
            continue
        # Strip trailing " 626 jobs 2.4K reviews 3.1K salaries"
        name = re.split(r"\s+\d", inner, maxsplit=1)[0].strip()
        if not name:
            continue
        slug_norm = re.sub(r"[^a-z0-9]", "", slug.lower())
        name_norm = re.sub(r"[^a-z0-9]", "", name.lower())
        # Prefer exact (case-insensitive) match on company name, but also
        # accept substring hits so e.g. "TSMC Arizona" still surfaces.
        if (company_norm == name_norm or company_norm in slug_norm
                or company_norm in name_norm):
            candidates.append((emp_id, slug, name, inner))

    # Dedupe by employer ID, preserving order (search ranks best match first).
    for emp_id, slug, name, inner in candidates:
        if emp_id in seen_ids:
            continue
        seen_ids.add(emp_id)
        rev_url = f"https://www.glassdoor.com/Reviews/{slug}-Reviews-E{emp_id}.htm"
        intv_url = (f"https://www.glassdoor.com/Interview/"
                    f"{slug}-Interview-Questions-E{emp_id}.htm")
        items.append({
            "url": rev_url,
            "label": "Glassdoor reviews",
            "title": f"{name} reviews",
        })
        items.append({
            "url": intv_url,
            "label": "Glassdoor interviews",
            "title": f"{name} interviews ({inner})",
        })
        if len(seen_ids) >= 2:
            break

    return items[:4], False


def _ptt_search(company):
    """Returns list of {url,label,title} from PTT Soft_Job/Tech_Job for live-coding scan + URLs."""
    items = []
    titles_blob = []
    for board in ("Soft_Job", "Tech_Job"):
        try:
            r = requests.get(
                f"https://www.ptt.cc/bbs/{board}/search",
                params={"q": company}, cookies={"over18": "1"},
                headers=REVIEW_HEADERS, timeout=10,
            )
            r.raise_for_status()
        except Exception:
            continue
        for u, t in PTT_ROW.findall(r.text)[:3]:
            items.append({
                "url":   f"https://www.ptt.cc{u}",
                "label": f"PTT-{board.replace('_Job','')}",
                "title": t.strip(),
            })
            titles_blob.append(t)
    has_live = bool(LIVE_PAT.search(" ".join(titles_blob)))
    return items, has_live


def _ddg_search(query, max_links=8):
    """Fetch DDG HTML search → list of {url,label,title} entries.
    Uses short connect/read timeout — DDG rate-limits aggressively under
    concurrent load. If we hit a hang, skip and let the next query run."""
    try:
        r = requests.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query}, headers=REVIEW_HEADERS,
            timeout=(3, 6),   # (connect, read) — bail fast on slow servers
        )
        r.raise_for_status()
    except Exception:
        return [], False
    items = []
    from urllib.parse import unquote
    for href, title in DDG_RES.findall(r.text)[:max_links]:
        try:
            url = unquote(re.search(r"uddg=([^&]+)", href).group(1))
        except Exception:
            continue
        # Skip duckduckgo self-links + non-http
        if not url.startswith("http"):
            continue
        # Skip results that are clearly the company's own site
        items.append({
            "url":   url,
            "label": _domain_label(url),
            "title": re.sub(r"<[^>]+>", "", title).strip(),
        })
    snippets = re.findall(
        r'class="result__snippet"[^>]*>(.*?)</a>', r.text, re.S)
    snippets_text = " ".join(re.sub(r"<[^>]+>", " ", s) for s in snippets)
    has_live = bool(LIVE_PAT.search(snippets_text))
    return items, has_live


def _company_search_variants(company):
    """Generate clean search variants from messy company strings.
    Handles 104-style "English_Chinese" + corp suffixes. Returns at most
    2 cleaned variants (drops the messy original) to keep query count low."""
    raw = company.strip()
    suffixes_re = re.compile(
        r"\s*[（(]?(股份有限公司|有限公司|Inc\.?|Ltd\.?|Limited|Corp\.?|"
        r"Corporation|Co\.?,?\s?Ltd\.?|GmbH|LLC|集團)[）)]?\s*$",
        re.I)
    candidates = []
    # 104 format: "EnglishName_ChineseName" → split, drop the raw concat
    if "_" in raw:
        for part in raw.split("_"):
            part = suffixes_re.sub("", part).strip()
            if part and len(part) >= 2:
                candidates.append(part)
    else:
        cleaned = suffixes_re.sub("", raw).strip()
        if cleaned and len(cleaned) >= 2:
            candidates.append(cleaned)
        elif raw:
            candidates.append(raw)
    # Dedupe & cap at 2
    seen = set(); out = []
    for v in candidates:
        if v not in seen:
            seen.add(v); out.append(v)
        if len(out) >= 2: break
    return out or [raw]


def fetch_reviews(company):
    """Fetch + cache interview reviews for one company.
    Tries multiple queries per company across PTT + DDG → maximizes hit rate."""
    cached = get_reviews(company)
    if cached:
        return cached
    init_reviews_db()
    items_all = []
    has_live = False

    # Search variants — try cleaned-up names first
    variants = _company_search_variants(company)
    primary = variants[0]    # for query labels
    # PTT: search each variant (covers EN + Chinese names)
    for v in variants:
        ptt_items, ptt_live = _ptt_search(v)
        items_all.extend(ptt_items)
        if ptt_live: has_live = True
    # Dcard: chromium-driven scrape (only for primary variant — chromium is slow)
    try:
        dcard_items, dcard_live = _dcard_search(primary)
        items_all.extend(dcard_items)
        if dcard_live: has_live = True
    except Exception:
        pass
    # Glassdoor: chromium-driven, finds reviews + interviews
    try:
        gd_items, gd_live = _glassdoor_search(primary)
        items_all.extend(gd_items)
        if gd_live: has_live = True
    except Exception:
        pass

    # Per-variant query mix — kept minimal to keep total fetch time per
    # company around 20-30s.
    queries = []
    for v in variants:
        queries.extend([
            f"{v} 面試 心得",
            f"{v} interview review",
            f"site:dcard.tw {v}",
            f"site:glassdoor.com {v}",
        ])
    # Throttle DDG more aggressively — it rate-limits under concurrent load.
    # Skip remaining queries early if we get 2 consecutive empty results
    # (sign of throttling) AND we already have ≥3 results from PTT.
    empty_streak = 0
    for q in queries:
        time.sleep(1.2)   # DDG-friendly throttle
        try:
            ddg_items, ddg_live = _ddg_search(q, max_links=5)
        except Exception:
            continue
        if not ddg_items:
            empty_streak += 1
            if empty_streak >= 3 and len(items_all) >= 3:
                break    # likely rate-limited; have enough from PTT
        else:
            empty_streak = 0
        items_all.extend(ddg_items)
        if ddg_live: has_live = True

    # Dedupe by URL, keep order, drop generic / homepage hits
    seen_urls = set()
    links = []
    company_lc = company.lower().split()[0] if company else ""
    for it in items_all:
        u = it["url"]
        if u in seen_urls:
            continue
        seen_urls.add(u)
        # Skip results that are clearly the company's own site or job page
        if company_lc and len(company_lc) > 3 and company_lc in urlparse(u).netloc.lower():
            continue
        links.append(it)

    con = sqlite3.connect(DB_PATH)
    con.execute(
        "INSERT OR REPLACE INTO reviews (company,ts,links,has_live) VALUES (?,?,?,?)",
        (company.lower(), int(time.time()),
         json.dumps(links, ensure_ascii=False), 1 if has_live else 0)
    )
    con.commit(); con.close()
    return {"links": links, "has_live": has_live}


def fetch_reviews_for_companies(companies, max_total=400, workers=3):
    """Batch fetch reviews for distinct companies. Uses thread pool for ~10x
    speedup. Each worker handles its own session + sleep, so we stay polite
    while running concurrently."""
    init_reviews_db()
    from concurrent.futures import ThreadPoolExecutor, as_completed
    # Dedupe + skip already-cached
    seen = set()
    todo = []
    for c in companies:
        if not c: continue
        cl = c.strip().lower()
        if cl in seen: continue
        seen.add(cl)
        if get_reviews(c): continue
        todo.append(c)
        if len(todo) >= max_total:
            print(f"  [REV] capped at {max_total} new lookups")
            break
    print(f"  [REV] {len(todo)} companies to fetch ({workers} workers)...")
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_reviews, c): c for c in todo}
        for fut in as_completed(futures):
            done += 1
            if done % 25 == 0:
                print(f"  [REV] {done}/{len(todo)} done")
    print(f"  [REV] fetched {done} new company reviews")


# ═══════════════════════════════════════════════════════════════
# FILTERING
# ═══════════════════════════════════════════════════════════════

def _exp_years(text):
    if not text or any(x in text for x in ["不拘", "no req", "n/a"]):
        return 0
    m = re.search(r"(\d+)\s*(yr|year|年)", text, re.I)
    return int(m.group(1)) if m else 0


def _is_solution_architect(title):
    t = title.lower()
    return any(k.lower() in t for k in SOLUTION_ARCHITECT_KEYWORDS)


def _is_devops(title, desc):
    t     = title.lower()
    combo = (t + " " + (desc or "")).lower()
    desc_lc = (desc or "").lower()
    # Strong title match
    for kw in TITLE_KEYWORDS:
        if kw.lower() in t:
            return True
    # Multi-word title phrase in description (e.g. Yourator tag "cloud engineer") —
    # catches hidden DevOps roles. Single-word keys (kubernetes, sre...) are skipped
    # here to avoid false positives from tool-mention in non-DevOps JDs.
    for kw in TITLE_KEYWORDS:
        if " " in kw and re.search(r'\b' + re.escape(kw.lower()) + r'\b', desc_lc):
            return True
    # Loose mode: software/backend/IT title + ≥2 infra keywords in JD
    for trig in SOFTWARE_HIDDEN_TRIGGER:
        if trig.lower() in t:
            jd_hits = sum(1 for kw in JD_KEYWORDS if kw.lower() in desc_lc)
            if jd_hits >= 2:
                return True
            break
    # Multiple JD technical keywords (regardless of title)
    return sum(1 for kw in JD_KEYWORDS if kw.lower() in combo) >= 2


def _is_relevant(title, desc):
    """A job is relevant if it's a DevOps role OR a Solution Architect role
    (Solution Architect is shown separately in Tier D)."""
    return _is_devops(title, desc) or _is_solution_architect(title)


def _skip_company(name):
    n = name.lower()
    nofit = NO_FIT_COMPANIES if 'NO_FIT_COMPANIES' in globals() else []
    return any(
        s.strip().lower() in n
        for s in SKIP_COMPANIES + APPLIED_COMPANIES + CLOSED_COMPANIES + nofit
    )


def _accept_location(location):
    if not location:
        return True
    loc = location.lower()
    # Rejects take absolute priority — even "Remote - US" is rejected
    for bad in REJECT_LOCATIONS:
        if bad.lower() in loc:
            return False
    # Accept known-good locations (includes "remote", "worldwide", "taiwan", etc.)
    for good in ACCEPT_LOCATIONS:
        if good and good.lower() in loc:
            return True
    return False


INTERN_PAT = re.compile(
    r"(\bintern\b|\binternship\b|實習生|實習工程師|建教生|工讀生)", re.I)


def _job_quality_score(j):
    """Higher score = more info-rich. Used to pick winner when merging dups."""
    s = 0
    if j.get("salary") or j.get("_min_salary") or j.get("_max_salary"): s += 10
    s += min(len(j.get("description") or ""), 600) // 100
    if j.get("tags"): s += 3
    if j.get("date"): s += 2
    if j.get("experience"): s += 2
    return s


# ── Cross-source dedup with title & company normalization ─────────
_COMPANY_ALIASES = {
    "tsmc": "tsmc", "台積電": "tsmc", "taiwan semiconductor manufacturing": "tsmc",
    "台灣積體電路製造": "tsmc", "tsmc 台積電": "tsmc",
    "mediatek": "mediatek", "聯發科技": "mediatek", "聯發科": "mediatek",
    "novatek": "novatek", "聯詠": "novatek", "聯詠科技": "novatek",
    "umc": "umc", "聯電": "umc", "聯華電子": "umc",
    "phison": "phison", "群聯": "phison", "群聯電子": "phison",
    "winbond": "winbond", "華邦電子": "winbond",
    "macronix": "macronix", "旺宏": "macronix", "旺宏電子": "macronix",
    "vis": "vis", "世界先進": "vis",
    "realtek": "realtek", "瑞昱": "realtek",
    "foxconn": "foxconn", "鴻海": "foxconn", "鴻海精密": "foxconn",
    "quanta": "quanta", "廣達": "quanta", "廣達電腦": "quanta",
    "compal": "compal", "仁寶": "compal", "仁寶電腦": "compal",
    "wistron": "wistron", "緯創": "wistron", "緯創資通": "wistron",
    "wiwynn": "wiwynn", "緯穎": "wiwynn",
    "inventec": "inventec", "英業達": "inventec",
    "pegatron": "pegatron", "和碩": "pegatron",
    "asus": "asus", "華碩": "asus", "asustek": "asus",
    "acer": "acer", "宏碁": "acer",
    "delta electronics": "delta", "台達電": "delta", "台達電子": "delta",
    "trend micro": "trend micro", "趨勢科技": "trend micro", "trendai": "trend micro",
    "garmin": "garmin", "台灣國際航電": "garmin",
    "synology": "synology", "群暉": "synology", "群暉科技": "synology",
    "appier": "appier", "沛星互動": "appier", "沛星": "appier",
    "google": "google", "google taiwan": "google", "美商科高": "google",
    "amazon web services": "aws", "aws": "aws", "amazon": "amazon",
    "nvidia": "nvidia", "輝達": "nvidia",
    "amd": "amd", "超微": "amd",
    "intel": "intel", "英特爾": "intel",
    "qualcomm": "qualcomm", "高通": "qualcomm",
    "micron": "micron", "美光": "micron",
    "cisco": "cisco", "思科": "cisco",
    "kkbox": "kkbox", "kkstream": "kkcompany", "kkcompany": "kkcompany",
    "linepay": "line", "line bank": "line", "line taiwan": "line",
    "line pay": "line", "連加網路商業": "line",
    "玉山銀行": "esun", "玉山金": "esun", "esun bank": "esun",
    "國泰金控": "cathay", "國泰世華": "cathay", "國泰人壽": "cathay",
    "富邦金": "fubon", "富邦銀行": "fubon", "富邦人壽": "fubon",
    "元大金控": "yuanta", "元大銀行": "yuanta", "元大證券": "yuanta",
    "中國信託": "ctbc", "ctbc": "ctbc", "中信金": "ctbc",
    "凱基金控": "kgi", "凱基證券": "kgi", "凱基銀行": "kgi",
}

def _norm_company(co):
    """Map company name to a canonical key for dedup."""
    if not co:
        return ""
    c = co.strip().lower()
    # Try aliases via substring match (longest first)
    for k in sorted(_COMPANY_ALIASES.keys(), key=len, reverse=True):
        if k in c:
            return _COMPANY_ALIASES[k]
    return c

def _norm_title(t):
    """Strip Senior/Sr. prefix + bracketed tags, lowercase."""
    if not t:
        return ""
    s = t.strip().lower()
    # Remove leading rank prefixes
    s = re.sub(r'^(senior|sr\.?|資深|principal|staff|lead)\s+', '', s, flags=re.I)
    # Remove (), [], 【】, brackets and contents
    s = re.sub(r'[\(\[【].*?[\)\]】]', '', s)
    # Remove req IDs like "TWII01296" or "F102" or "F69P"
    s = re.sub(r'\b[a-z]{2,}\d{3,}\b', '', s, flags=re.I)
    s = re.sub(r'\b[a-z]\d{2,}[a-z]?\b', '', s, flags=re.I)
    # Normalize whitespace + strip
    s = re.sub(r'[\s\-_:：、,，/]+', ' ', s).strip()
    # Common synonyms
    s = s.replace('工程師', '').replace('engineer', '').strip()
    return s


def filter_jobs(jobs):
    seen, out = {}, []
    for j in jobs:
        if _skip_company(j["company"]):
            continue
        if INTERN_PAT.search(j.get("title", "") or ""):
            continue
        if INTERN_PAT.search(j.get("description", "") or "") and \
           "intern" in (j.get("title", "") or "").lower():
            continue
        if not _is_relevant(j["title"], j.get("description", "")):
            continue
        if _exp_years(j.get("experience", "")) > MAX_EXPERIENCE_YEARS:
            continue
        # Sources that pre-scope to Taiwan/SG/remote — skip location check
        scoped = ("LinkedIn", "104", "CakeResume", "1111", "Yourator",
                  "RemoteOK", "Remotive", "Himalayas",
                  "WeWorkRemotely", "4DayWeek", "WorkingNomads", "HN-WhoIsHiring",
                  "SmartRecruiters", "MeetJobs", "Yes123",
                  "Indeed-TW", "Indeed-Remote", "Anthropic-Direct",
                  "Carousell", "KKBox")
        if j.get("source") not in scoped and not _accept_location(j.get("location", "")):
            continue
        # Smart cross-source dedup:
        # - Normalize company via alias map (TSMC / Taiwan Semi → one key)
        # - Normalize title (strip Sr./Senior, drop req IDs, drop engineer suffix)
        # Keep the highest-quality entry per normalized key.
        key = (_norm_title(j["title"]), _norm_company(j["company"]))
        if key in seen:
            prev = seen[key]
            if _job_quality_score(j) > _job_quality_score(prev):
                idx = out.index(prev)
                out[idx] = j
                seen[key] = j
            continue
        seen[key] = j
        out.append(j)
    return out


# ═══════════════════════════════════════════════════════════════
# SEARCH
# ═══════════════════════════════════════════════════════════════

def _parallel_fetch(name, fetcher, items, workers=8):
    """Run `fetcher(name, slug)` over `items` (dict of name→slug) in parallel.
    Records dead slugs (any fetcher returning [] with explicit fail) to
    `data/dead_slugs.json` so future runs skip them."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    dead_file = BASE_DIR / "data" / "dead_slugs.json"
    try:
        dead = json.loads(dead_file.read_text()) if dead_file.exists() else {}
    except Exception:
        dead = {}
    live_items = {n: s for n, s in items.items()
                  if dead.get(f"{name}:{s}", 0) < 3}
    print(f"  [{name}] fetching {len(live_items)} slugs in parallel ({workers} workers)")
    if dead:
        skipped = len(items) - len(live_items)
        if skipped:
            print(f"  [{name}] skipped {skipped} dead slugs (cached failures)")
    out = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(fetcher, n, s): (n, s) for n, s in live_items.items()}
        for fut in as_completed(futs):
            n, s = futs[fut]
            try:
                jobs = fut.result()
                out.extend(jobs)
                # Reset failure count on success
                key = f"{name}:{s}"
                if not jobs and dead.get(key, 0) > 0:
                    pass  # don't reset on empty (could be no current postings)
                elif jobs:
                    dead[key] = 0
            except Exception:
                dead[f"{name}:{s}"] = dead.get(f"{name}:{s}", 0) + 1
    # Persist dead slugs
    try:
        dead_file.write_text(json.dumps(dead, ensure_ascii=False, indent=2))
    except Exception:
        pass
    return out


def _track_failure(source, slug):
    """Increment failure count for a slug."""
    dead_file = BASE_DIR / "data" / "dead_slugs.json"
    try:
        dead = json.loads(dead_file.read_text()) if dead_file.exists() else {}
    except Exception:
        dead = {}
    key = f"{source}:{slug}"
    dead[key] = dead.get(key, 0) + 1
    try:
        dead_file.write_text(json.dumps(dead, ensure_ascii=False, indent=2))
    except Exception:
        pass


def run_search():
    init_db()
    all_jobs = []

    print("\n── Greenhouse ──────────────────────────────")
    all_jobs.extend(_parallel_fetch("Greenhouse", fetch_greenhouse, GREENHOUSE_COMPANIES, workers=10))

    print("\n── Lever ───────────────────────────────────")
    all_jobs.extend(_parallel_fetch("Lever", fetch_lever, LEVER_COMPANIES, workers=6))

    print("\n── Ashby ───────────────────────────────────")
    all_jobs.extend(_parallel_fetch("Ashby", fetch_ashby, ASHBY_COMPANIES, workers=6))

    print("\n── SmartRecruiters ─────────────────────────")
    for name, slug in (SMARTRECRUITERS_COMPANIES.items() if 'SMARTRECRUITERS_COMPANIES' in globals() else []):
        all_jobs.extend(fetch_smartrecruiters(name, slug))

    print("\n── MeetJobs ────────────────────────────────")
    all_jobs.extend(fetch_meetjobs())

    # Yes123: mostly retail/service listings; DevOps filter is unreliable — disabled for now.
    # Function kept for a future fix (e.g. POST + session cookies).
    # all_jobs.extend(fetch_yes123())

    print("\n── Indeed Taiwan (chromium) ────────────────")
    all_jobs.extend(fetch_indeed_tw())

    print("\n── Indeed Remote US (chromium) ─────────────")
    all_jobs.extend(fetch_indeed_us_remote())

    print("\n── Anthropic direct careers ────────────────")
    all_jobs.extend(fetch_anthropic_direct())

    print("\n── Carousell direct careers ────────────────")
    all_jobs.extend(fetch_carousell_direct())

    print("\n── KKBox direct careers ────────────────────")
    all_jobs.extend(fetch_kkbox_direct())

    print("\n── CakeResume (Taiwan) ─────────────────────")
    all_jobs.extend(fetch_cakeresume())

    print("\n── 1111.com.tw (ALTCHA solved) ─────────────")
    all_jobs.extend(fetch_1111())

    print("\n── Yourator (Taiwan) ───────────────────────")
    all_jobs.extend(fetch_yourator())

    print("\n── 104.com.tw API ──────────────────────────")
    all_jobs.extend(fetch_104_api())

    print("\n── RemoteOK ────────────────────────────────")
    all_jobs.extend(fetch_remoteok())

    print("\n── Remotive ────────────────────────────────")
    all_jobs.extend(fetch_remotive())

    print("\n── Himalayas ───────────────────────────────")
    all_jobs.extend(fetch_himalayas())

    print("\n── HN Who-is-hiring ────────────────────────")
    all_jobs.extend(fetch_hn_whoishiring())

    print("\n── WeWorkRemotely (RSS) ────────────────────")
    all_jobs.extend(fetch_weworkremotely())

    print("\n── 4DayWeek.io ─────────────────────────────")
    all_jobs.extend(fetch_4dayweek())

    print("\n── WorkingNomads ───────────────────────────")
    all_jobs.extend(fetch_working_nomads())

    print("\n── LinkedIn ────────────────────────────────")
    li_seen = set()
    all_jobs.extend(fetch_linkedin("Taiwan", li_seen))
    all_jobs.extend(fetch_linkedin("Singapore", li_seen))

    print(f"\n── Filtering {len(all_jobs)} raw jobs ──────────────")
    filtered = filter_jobs(all_jobs)
    print(f"  → {len(filtered)} match criteria")
    upsert_jobs(filtered)
    stats = db_stats()
    print(f"  → DB: {stats['visible']} visible, {stats['hidden']} hidden, {stats['starred']} starred")

    # Background-fetch interview reviews for companies we haven't seen yet
    # (capped per run; cached 7 days in reviews table).
    print("\n── Interview reviews (PTT + DDG) ───────────")
    distinct = list({j["company"] for j in filtered if j.get("company")})
    fetch_reviews_for_companies(distinct, max_total=40)

    return filtered


# ═══════════════════════════════════════════════════════════════
# HTML PAGE (embedded SPA)
# ═══════════════════════════════════════════════════════════════

def _build_104_links_html():
    items = ""
    for kw in SEARCH_KEYWORDS_104:
        enc = quote(kw)
        url = (
            f"https://www.104.com.tw/jobs/search/?keyword={enc}"
            "&order=15&asc=0&mode=s&langFlag=0&jobsource=2018indexpoc"
            "&wf=8"  # foreign companies filter on 104
        )
        items += f'<li><a href="{url}" target="_blank">{html_lib.escape(kw)}</a></li>\n'
    return items


def _build_1111_links_html():
    kws = [
        "DevOps", "SRE", "維運工程師", "雲端工程師", "Platform Engineer",
        "Cloud Engineer", "Infrastructure Engineer", "Kubernetes", "容器工程師",
    ]
    items = ""
    for kw in kws:
        enc = quote(kw)
        url = f"https://www.1111.com.tw/search/job?ks={enc}"
        items += f'<li><a href="{url}" target="_blank">{html_lib.escape(kw)}</a></li>\n'
    return items


def build_html_page():
    links_104  = _build_104_links_html()
    links_1111 = _build_1111_links_html()
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DevOps/SRE Job Finder</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:-apple-system,"PingFang TC",sans-serif;background:#f0f2f5;color:#222;min-height:100vh}}
#app-header{{background:#1a1a2e;color:#eee;padding:13px 20px;display:flex;align-items:center;gap:16px;flex-wrap:wrap}}
#app-header h1{{font-size:16px;font-weight:700;flex:1;min-width:200px}}
#stats-bar{{font-size:12px;color:#9ab;white-space:nowrap}}
#controls{{background:#fff;padding:10px 20px;border-bottom:2px solid #e0e4ea;
  display:flex;gap:10px;align-items:center;flex-wrap:wrap;position:sticky;top:0;z-index:10;
  box-shadow:0 2px 6px rgba(0,0,0,.08)}}
#search{{padding:7px 12px;border:1px solid #ccc;border-radius:5px;font-size:14px;width:280px;outline:none}}
#search:focus{{border-color:#0066cc}}
.ctrl-btn{{padding:7px 14px;border:none;border-radius:5px;font-size:13px;cursor:pointer;font-weight:600;transition:all .15s}}
#refresh-btn{{background:#0066cc;color:#fff}}
#refresh-btn:hover{{background:#0052a3}}
#refresh-btn:disabled{{background:#aaa;cursor:wait}}
#show-hidden-btn{{background:#eee;color:#555}}
#show-hidden-btn.active{{background:#ffd700;color:#333}}
#source-filter{{padding:6px 10px;border:1px solid #ccc;border-radius:5px;font-size:13px;background:#fff}}
.wrap{{padding:0 0 60px}}
.tier-hdr{{background:#2c2c3e;color:#fff;padding:9px 20px;font-size:13px;font-weight:700;
  position:sticky;top:49px;z-index:9}}
table{{width:100%;border-collapse:collapse;background:#fff;font-size:13px}}
th{{background:#3a3a5c;color:#eee;padding:8px 14px;text-align:left;white-space:nowrap;position:sticky;top:120px;z-index:6}}
.jr{{border-bottom:1px solid #e8eaed;transition:background .1s}}
.jr:hover{{background:#f0f7ff}}
.jr.starred{{background:#fffbea}}
.jr.starred:hover{{background:#fff5c0}}
.jr.hidden-row{{opacity:.55;background:#fafafa}}
td{{padding:8px 14px;vertical-align:top;max-width:300px}}
.td-title{{min-width:200px}}
.jt{{font-weight:600;color:#0052cc;text-decoration:none;line-height:1.4}}
.jt:hover{{text-decoration:underline}}
.src-tag{{display:inline-block;padding:1px 5px;border-radius:3px;font-size:10px;
  margin-left:5px;background:#e8eaed;color:#555;vertical-align:middle}}
.badge{{display:inline-block;padding:1px 5px;border-radius:3px;font-size:10px;
  margin-left:4px;vertical-align:middle}}
.remote{{background:#cce5ff;color:#004085}}
.tw-remote{{background:#d4f5d4;color:#155724;font-weight:600}}
.foreign{{background:#e8e0ff;color:#3d2196}}
.listed{{background:#d8f0ff;color:#1d4d80;font-weight:600}}
.unknown{{background:#f5f5f5;color:#888;font-weight:400}}
.high-sal{{background:#d1f5d8;color:#155724}}
.mid-sal{{background:#fff5cc;color:#7c5b00}}
.live-bad{{background:#ffd7d7;color:#a00;font-weight:600}}
.cb-lbl{{font-size:13px;color:#444;display:inline-flex;align-items:center;gap:4px;cursor:pointer;user-select:none}}
.cb-lbl input{{cursor:pointer;margin:0}}
.status-sel{{font-size:11px;border:1px solid #ccc;border-radius:3px;padding:2px 4px;background:#fff;cursor:pointer;margin:0 2px}}
.status-sel.status-applied{{background:#d4f5d4;border-color:#5fc25f;color:#155724}}
.status-sel.status-rejected{{background:#fbe0e0;border-color:#d99;color:#a00}}
.status-sel.status-interviewing{{background:#fff3cd;border-color:#e0c060;color:#5c3d11}}
.status-sel.status-offer{{background:#cce5ff;border-color:#5a8cc0;color:#004085;font-weight:700}}
.rev-hit{{background:#fffbe6;border-color:#d4b800!important;color:#5c4500!important;font-weight:600;white-space:nowrap}}
.rev-more{{background:#e3f2fd;border-color:#5a8cc0!important;color:#1c3a5e!important;font-weight:700;white-space:nowrap}}
.rev-more:hover{{background:#bbdefb}}
.rev-search{{background:#f0f0f0;border:1px solid #ccc!important;color:#555!important;cursor:pointer;font-size:11px}}
.rev-search:hover{{background:#e0e0e0}}
#search-menu{{position:fixed;background:#fff;border:1px solid #ccc;border-radius:6px;padding:6px;z-index:9999;box-shadow:0 4px 16px rgba(0,0,0,.15);min-width:200px}}
#search-menu a{{display:block;padding:6px 10px;font-size:12px;color:#34495e;text-decoration:none;border-radius:4px}}
#search-menu a:hover{{background:#e8f0fb;color:#0066cc}}
#search-menu .sm-title{{font-size:11px;color:#888;padding:4px 10px;font-weight:600;border-bottom:1px solid #eee;margin-bottom:3px}}
body.dark #search-menu{{background:#161b22;border-color:#30363d}}
body.dark #search-menu a{{color:#c9d1d9}}
body.dark #search-menu a:hover{{background:#21262d;color:#58a6ff}}
body.dark #search-menu .sm-title{{color:#8b949e;border-color:#30363d}}
.td-act{{max-width:380px;white-space:normal!important}}
.td-act > *{{display:inline-flex;margin:1px 2px;vertical-align:middle}}
.applied-row{{background:#f0fff0!important;opacity:.7}}
.rejected-row{{background:#fff0f0!important;opacity:.6;text-decoration:line-through}}
.interview-row{{background:#fffbe6!important;border-left:3px solid #e0a800}}
.offer-row{{background:#e6f4ff!important;border-left:4px solid #0066cc;font-weight:600}}
.live-warn{{background:linear-gradient(to right,#fff8f8,transparent 60px)}}
.tag-chips{{display:inline-flex;gap:4px;flex-wrap:wrap}}
.tchip{{background:#eef2f7;border:1px solid #c6d0dc;color:#34495e;font-size:11px;padding:3px 8px;border-radius:11px;cursor:pointer;user-select:none}}
.tchip:hover{{background:#dde6ef}}
.tchip.on{{background:#0066cc;border-color:#0052a3;color:#fff;font-weight:600}}
.tchip-n{{color:#888;font-size:10px;margin-left:3px}}
.tchip.on .tchip-n{{color:rgba(255,255,255,0.7)}}
.jd-hl{{background:#ffe680;color:#5c4500;padding:0 2px;border-radius:2px;font-weight:600}}
mark.hl{{background:#ffeb3b;color:#5c4500;padding:0 2px;border-radius:2px;font-weight:600}}
#quick-filters{{display:flex;gap:6px;padding:6px 20px;background:#fafbfc;border-bottom:1px solid #e8eaed;flex-wrap:wrap;align-items:center}}
.qfilter{{background:#fff;border:1px solid #ccd5e0;color:#34495e;font-size:12px;padding:5px 12px;border-radius:14px;cursor:pointer;user-select:none;font-weight:500}}
.qfilter:hover{{background:#e3eef9;border-color:#0066cc;color:#0066cc}}
.qfilter.on{{background:#0066cc;border-color:#0052a3;color:#fff}}
body.dark #quick-filters{{background:#161b22;border-color:#30363d}}
body.dark .qfilter{{background:#0d1117;border-color:#30363d;color:#c9d1d9}}
body.dark .qfilter:hover{{background:#21262d;border-color:#58a6ff;color:#58a6ff}}
body.dark .qfilter.on{{background:#58a6ff;border-color:#1f6feb;color:#0d1117}}
body.compact td{{padding:4px 8px;font-size:12px}}
body.compact .tier-hdr{{padding:5px 14px;font-size:11px}}
body.compact .src-tag,body.compact .badge,body.compact .new-badge,body.compact .match-badge{{font-size:9px;padding:1px 4px}}
body.compact .btn-star,body.compact .btn-hide{{font-size:13px;padding:1px 3px}}
body.compact .status-sel{{font-size:10px;padding:1px 3px}}
body.compact .link-btn{{font-size:10px;padding:1px 3px}}
@keyframes status-flash-applied{{0%{{background:#d4edda}}100%{{background:transparent}}}}
@keyframes status-flash-rejected{{0%{{background:#ffd7d7}}100%{{background:transparent}}}}
@keyframes status-flash-starred{{0%{{background:#fff3b0}}100%{{background:transparent}}}}
.jr.flash-applied td{{animation:status-flash-applied 1.5s ease-out}}
.jr.flash-rejected td{{animation:status-flash-rejected 1.5s ease-out}}
.jr.flash-starred td{{animation:status-flash-starred 1.5s ease-out}}
.sort-indicator{{font-size:10px;color:#7bc4f0;margin-left:3px}}
th.sortable{{cursor:pointer;user-select:none}}
th.sortable:hover{{background:#4a4a6c}}
.skeleton-row td{{padding:10px 14px}}
.skeleton-bar{{background:linear-gradient(90deg,#eee 25%,#f5f5f5 50%,#eee 75%);background-size:200% 100%;animation:sk 1.5s infinite;height:14px;border-radius:3px}}
/* Kanban view */
#kanban{{display:none;padding:14px 14px;gap:10px;overflow-x:auto;min-height:calc(100vh - 200px)}}
body.kanban-mode #kanban{{display:flex}}
body.kanban-mode #table-wrap,body.kanban-mode #empty{{display:none!important}}
.kanban-col{{flex:0 0 280px;background:#f5f7fa;border-radius:8px;padding:10px;min-height:200px;border:1px solid #e0e4ea}}
.kanban-col h3{{font-size:13px;color:#1a1a2e;margin-bottom:10px;padding-bottom:6px;border-bottom:2px solid #d4dae3;font-weight:700;display:flex;justify-content:space-between;align-items:center}}
.kanban-col h3 .cnt{{background:#fff;color:#666;padding:1px 7px;border-radius:10px;font-size:11px;font-weight:600}}
.kanban-card{{background:#fff;border:1px solid #dcdfe5;border-radius:6px;padding:8px 10px;margin-bottom:6px;font-size:12px;cursor:grab;transition:transform .1s,box-shadow .1s}}
.kanban-card:hover{{box-shadow:0 2px 8px rgba(0,0,0,.1);transform:translateY(-1px)}}
.kanban-card.dragging{{opacity:.5;cursor:grabbing}}
.kanban-card .k-title{{font-weight:600;color:#0052cc;margin-bottom:4px;font-size:13px;line-height:1.3}}
.kanban-card .k-title a{{color:inherit;text-decoration:none}}
.kanban-card .k-title a:hover{{text-decoration:underline}}
.kanban-card .k-co{{color:#555;font-size:11px}}
.kanban-card .k-meta{{color:#888;font-size:10px;margin-top:4px;display:flex;gap:6px;flex-wrap:wrap}}
.kanban-card .k-badge{{display:inline-block;padding:1px 5px;background:#e8eaed;color:#555;border-radius:3px;font-size:9px}}
.kanban-col.drop-target{{background:#e3f2fd;border-color:#0066cc;border-style:dashed}}
.kanban-col[data-status="new"]{{background:#f8f9fb}}
.kanban-col[data-status="starred"]{{background:#fffbea}}
.kanban-col[data-status="applied"]{{background:#d4edda}}
.kanban-col[data-status="interviewing"]{{background:#fff3cd}}
.kanban-col[data-status="offer"]{{background:#cce5ff}}
.kanban-col[data-status="rejected"]{{background:#fbe0e0}}
body.dark .kanban-col{{background:#161b22;border-color:#30363d}}
body.dark .kanban-col h3{{color:#c9d1d9;border-color:#30363d}}
body.dark .kanban-col h3 .cnt{{background:#0d1117;color:#8b949e}}
body.dark .kanban-card{{background:#0d1117;border-color:#30363d}}
body.dark .kanban-card .k-title{{color:#58a6ff}}
body.dark .kanban-card .k-co,body.dark .kanban-card .k-meta{{color:#8b949e}}
body.dark .kanban-col[data-status="new"]{{background:#161b22}}
body.dark .kanban-col[data-status="starred"]{{background:#3a3000}}
body.dark .kanban-col[data-status="applied"]{{background:#0a3a18}}
body.dark .kanban-col[data-status="interviewing"]{{background:#3a2e00}}
body.dark .kanban-col[data-status="offer"]{{background:#0d2c4f}}
body.dark .kanban-col[data-status="rejected"]{{background:#3d1010}}
body.dark .skeleton-bar{{background:linear-gradient(90deg,#21262d 25%,#30363d 50%,#21262d 75%);background-size:200% 100%}}
@keyframes sk{{0%{{background-position:200% 0}}100%{{background-position:-200% 0}}}}
#todays-picks{{padding:14px 20px;background:linear-gradient(135deg,#fff8e1,#fff3cd);border-bottom:1px solid #e6c870;margin:0;display:none}}
#todays-picks h3{{font-size:14px;color:#5c3d11;margin-bottom:10px;display:flex;justify-content:space-between;align-items:center}}
#todays-picks h3 .pick-actions{{display:flex;gap:6px}}
#todays-picks .pick-list{{display:flex;flex-direction:column;gap:5px}}
#todays-picks .pick-item{{background:#fff;padding:6px 11px;border-radius:5px;border-left:3px solid #f0a000;display:flex;align-items:center;gap:10px;font-size:13px;cursor:pointer}}
#todays-picks .pick-item:hover{{background:#fffbe8}}
#todays-picks .pick-score{{font-weight:700;color:#155724;min-width:50px}}
#todays-picks .pick-title{{flex:1;color:#0052cc;text-decoration:none;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
#todays-picks .pick-co{{color:#666;font-size:12px;min-width:120px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
#todays-picks .pick-src{{color:#888;font-size:11px}}
#todays-picks .pick-apply{{background:#0066cc;color:#fff;border:none;padding:3px 9px;border-radius:4px;font-size:11px;cursor:pointer;white-space:nowrap}}
#todays-picks .pick-apply:hover{{background:#0052a3}}
body.dark #todays-picks{{background:linear-gradient(135deg,#332a00,#3a2e00);border-color:#5a4500}}
body.dark #todays-picks h3{{color:#ffd54f}}
body.dark #todays-picks .pick-item{{background:#1a1a1a;border-color:#f0a000}}
body.dark #todays-picks .pick-item:hover{{background:#2a2a2a}}
body.dark #todays-picks .pick-title{{color:#58a6ff}}
body.dark #todays-picks .pick-co,body.dark #todays-picks .pick-src{{color:#8b949e}}
#filter-status{{padding:7px 20px;background:#fff8d5;color:#5c4500;font-size:12px;font-weight:600;border-bottom:1px solid #e6cf6b;display:none}}
#bulk-bar{{padding:8px 20px;background:#0066cc;color:#fff;font-size:13px;display:flex;gap:10px;align-items:center;flex-wrap:wrap;position:sticky;top:50px;z-index:11}}
#bulk-bar .ctrl-btn{{background:rgba(255,255,255,0.18);color:#fff;border:1px solid rgba(255,255,255,0.3);padding:5px 11px;font-size:12px}}
#bulk-bar .ctrl-btn:hover{{background:rgba(255,255,255,0.3)}}
#bulk-count{{font-weight:700}}
.sel-cb{{margin-right:6px;cursor:pointer}}
.match-badge{{background:#e3f2fd;color:#0d4f8c;font-size:10px;font-weight:700;padding:2px 6px;border-radius:10px;margin-left:5px;letter-spacing:.3px}}
.match-badge.score-hi{{background:#d4edda;color:#155724}}
.match-badge.score-med{{background:#fff3cd;color:#5c3d11}}
.match-badge.score-lo{{background:#f5f5f5;color:#888}}
body.dark #filter-status{{background:#3a2e00;color:#ffd54f;border-color:#5a4500}}
#dashboard{{display:flex;gap:8px;flex-wrap:wrap;padding:10px 20px;background:#fff;border-bottom:1px solid #e0e4ea}}
.dash-card{{background:#f5f7fa;border:1px solid #d8dee5;border-radius:6px;padding:6px 10px;font-size:12px;color:#34495e;cursor:pointer;user-select:none}}
.dash-card:hover{{background:#e7edf3}}
.dash-card b{{font-size:15px;color:#0066cc;display:block;line-height:1.1}}
.dash-card.dash-A{{background:#d4edda;border-color:#9bdfa9}}
.dash-card.dash-A b{{color:#155724}}
.dash-card.dash-B{{background:#fff3cd;border-color:#e7c97a}}
.dash-card.dash-B b{{color:#5c3d11}}
.dash-card.dash-C{{background:#d0e8ff;border-color:#7eb4e6}}
.dash-card.dash-C b{{color:#1c3a5e}}
.dash-card.dash-D{{background:#e8e0ff;border-color:#b6a3e2}}
.dash-card.dash-D b{{color:#3d2196}}
.dash-card.dash-E{{background:#f5f5f5;border-color:#bbb}}
.dash-card.dash-E b{{color:#4a4a4a}}
.new-badge{{background:#dc3545;color:#fff;font-size:10px;font-weight:700;padding:1px 5px;border-radius:3px;margin-left:5px;animation:pulse 2s infinite}}
@keyframes pulse{{0%,100%{{opacity:1}}50%{{opacity:.6}}}}
.jr.expanded td{{background:#fffbe8!important}}
.jr-detail{{background:#fafafa;padding:12px 20px;border-bottom:1px solid #e8eaed}}
.jr-detail .jd-body{{font-size:13px;line-height:1.55;color:#333;max-height:280px;overflow-y:auto;background:#fff;padding:10px;border-radius:4px;border:1px solid #e0e4ea;white-space:pre-wrap}}
.jr-detail .jd-tags{{margin-top:6px;font-size:11px;color:#666}}
.jr-detail textarea{{width:100%;min-height:60px;font-size:13px;padding:6px;border:1px solid #ccc;border-radius:4px;margin-top:8px;font-family:inherit;resize:vertical}}
.jr-detail .save-status{{font-size:11px;color:#666;margin-top:4px}}
.jr-detail .all-revs{{margin-top:10px;padding:8px;background:#fffbe6;border:1px solid #e6d680;border-radius:4px;display:flex;flex-wrap:wrap;gap:5px}}
.jr-detail .all-revs .link-btn{{font-size:11px}}
body.dark .jr-detail .all-revs{{background:#332a00;border-color:#5a4500}}
.has-note-mark{{color:#e67e22;font-size:13px;margin-left:4px;cursor:help}}
.jr td{{cursor:pointer}}
.jr td.td-act{{cursor:default}}
.kbd-hint{{position:fixed;bottom:8px;left:8px;background:rgba(0,0,0,0.7);color:#fff;font-size:11px;padding:5px 9px;border-radius:4px;opacity:.5}}
.kbd-hint:hover{{opacity:.95}}
.jr.kb-focus{{outline:3px solid #0066cc;outline-offset:-3px}}
/* Dark mode */
body.dark{{background:#0d1117;color:#c9d1d9}}
body.dark #app-header{{background:#000}}
body.dark #controls{{background:#161b22;border-color:#30363d;box-shadow:0 2px 6px rgba(0,0,0,.4)}}
body.dark #dashboard{{background:#161b22;border-color:#30363d}}
body.dark .dash-card{{background:#21262d;border-color:#30363d;color:#c9d1d9}}
body.dark .dash-card:hover{{background:#30363d}}
body.dark .dash-card b{{color:#58a6ff}}
body.dark #search,body.dark select,body.dark textarea{{background:#0d1117;color:#c9d1d9;border-color:#30363d}}
body.dark table{{background:#0d1117}}
body.dark th{{background:#161b22;color:#c9d1d9}}
body.dark .jr{{border-color:#21262d}}
body.dark .jr:hover{{background:#161b22}}
body.dark .jr.starred{{background:#3a3000}}
body.dark .jr-detail{{background:#161b22;border-color:#30363d}}
body.dark .jr-detail .jd-body{{background:#0d1117;color:#c9d1d9;border-color:#30363d}}
body.dark .jt{{color:#58a6ff}}
body.dark .link-btn{{background:#0d1117;border-color:#30363d;color:#8b949e}}
body.dark .link-btn:hover{{background:#161b22;color:#58a6ff}}
body.dark .src-tag{{background:#21262d;color:#8b949e}}
body.dark .cb-lbl{{color:#c9d1d9}}
body.dark .tchip{{background:#21262d;border-color:#30363d;color:#c9d1d9}}
body.dark .tchip:hover{{background:#30363d}}
.pipe-chip{{background:linear-gradient(135deg,#cce5ff,#d4edda)!important;border-color:#5fc25f!important}}
.pipe-chip b{{font-size:12px!important;color:#155724!important}}
body.dark .pipe-chip{{background:linear-gradient(135deg,#0d2c4f,#0a3a18)!important;border-color:#1e5e35!important}}
body.dark .pipe-chip b{{color:#7ee08e!important}}
.load-more-row{{text-align:center;padding:12px;background:#f5f7fa;cursor:pointer;color:#0066cc;font-weight:600;font-size:13px;border-top:1px solid #e0e4ea}}
.load-more-row:hover{{background:#e7edf3}}
body.dark .load-more-row{{background:#161b22;color:#58a6ff;border-color:#30363d}}
body.dark .load-more-row:hover{{background:#21262d}}
.btn-scroll-top{{position:fixed;bottom:24px;right:24px;background:#0066cc;color:#fff;border:none;width:42px;height:42px;border-radius:50%;font-size:20px;cursor:pointer;opacity:0;transition:opacity .2s;z-index:998;box-shadow:0 2px 8px rgba(0,0,0,.2)}}
.btn-scroll-top.show{{opacity:.9}}
.btn-scroll-top:hover{{opacity:1}}
/* Responsive — mobile */
@media (max-width: 768px) {{
  #app-header{{padding:10px 12px;font-size:13px}}
  #controls{{padding:8px 12px;gap:6px;font-size:12px}}
  #search{{width:100%}}
  #dashboard{{padding:8px 12px;gap:5px;overflow-x:auto;flex-wrap:nowrap}}
  .dash-card{{flex-shrink:0}}
  th, td{{padding:6px 8px;font-size:12px}}
  .tier-hdr{{padding:7px 12px;font-size:12px}}
  .td-loc, .td-dt{{display:none}}
  .src-tag{{display:none}}
}}
.td-loc{{color:#555;min-width:120px}}
.td-sal{{color:#0a5c36;font-weight:600;white-space:nowrap}}
.td-dt{{color:#888;font-size:12px;white-space:nowrap}}
.td-act{{white-space:nowrap}}
.btn-star,.btn-hide,.btn-applied{{
  border:none;background:transparent;cursor:pointer;font-size:15px;padding:2px 4px;
  border-radius:3px;transition:background .1s;vertical-align:middle}}
.btn-star:hover{{background:#fff3b0}}
.btn-hide:hover{{background:#ffe0e0}}
.btn-applied:hover{{background:#d0f0d0}}
.btn-star.on{{color:#f0a000}}
.link-btn{{font-size:11px;color:#666;text-decoration:none;padding:2px 4px;
  border:1px solid #ddd;border-radius:3px;margin-left:2px}}
.link-btn:hover{{background:#f0f7ff;color:#0066cc;border-color:#99c;}}
.links-104-wrap{{margin:14px 20px;background:#fff;border-radius:8px;
  border:1px solid #e0e4ea;overflow:hidden}}
.links-104-wrap summary{{padding:10px 16px;cursor:pointer;font-weight:600;font-size:13px;
  background:#f8f9fb;border-bottom:1px solid #e0e4ea;color:#1a1a2e}}
.links-104-wrap ul{{padding:10px 18px 12px 36px;columns:3;column-gap:20px}}
.links-104-wrap li{{font-size:13px;margin-bottom:6px}}
.links-104-wrap a{{color:#0066cc;text-decoration:none}}
.links-104-wrap a:hover{{text-decoration:underline}}
#loading{{display:none;padding:40px;text-align:center;color:#888;font-size:15px}}
#empty{{display:none;padding:50px 40px;text-align:center;color:#666}}
body.dark #empty{{color:#9ab}}
#toast{{position:fixed;bottom:24px;right:24px;background:#333;color:#fff;
  padding:10px 18px;border-radius:6px;font-size:13px;opacity:0;
  transition:opacity .3s;pointer-events:none;z-index:999}}
</style>
</head>
<body>
<div id="app-header">
  <h1>🔍 Job Finder</h1>
  <span id="stats-bar">Loading…</span>
  <a href="/settings" style="color:#7bc4f0;text-decoration:none;font-size:13px">⚙️ Settings</a>
</div>

<div id="controls" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:10px 16px">
  <input type="text" id="search" placeholder="🔍 Search title, company, location…" oninput="applyFilter()"
         style="flex:1;min-width:240px;font-size:14px;padding:7px 10px">
  <button class="ctrl-btn strict-btn" id="strict-toggle" onclick="toggleStrictPanel()"
          title="Open strict filter settings" style="background:#eaf3ff;color:#1a4d80;border:1px solid #93c5fd;font-weight:600">
    🔒 Strict <span id="strict-badge" style="background:#1a4d80;color:#fff;border-radius:10px;padding:1px 7px;margin-left:3px;font-size:10px">6 ON</span>
  </button>
  <select id="status-filter" onchange="applyFilter()" style="font-size:13px;padding:6px">
    <option value="">All statuses</option>
    <option value="new">🆕 New</option>
    <option value="starred">⭐ Starred</option>
    <option value="applied">📤 Applied</option>
    <option value="interviewing">🎤 Interviewing</option>
    <option value="offer">🎯 Offer</option>
    <option value="rejected">❌ Rejected</option>
    <option value="hidden">🙈 Hidden</option>
  </select>
  <select id="sort-by" onchange="applyFilter()" style="font-size:13px;padding:6px">
    <option value="match_desc" selected>Sort: Match score</option>
    <option value="default">Tier + date</option>
    <option value="salary_desc">Salary: high → low</option>
    <option value="salary_asc">Salary: low → high</option>
    <option value="date_desc">Date: new → old</option>
    <option value="date_asc">Date: old → new</option>
    <option value="company">Company</option>
  </select>
  <button class="ctrl-btn" id="refresh-btn" onclick="fetchLatest()" title="Fetch latest jobs">🔄</button>
  <button class="ctrl-btn" id="more-btn" onclick="toggleMoreMenu()" title="More filters and actions"
          style="background:#eee;color:#555">⚙️ More</button>
</div>

<!-- More menu popover -->
<div id="more-menu" style="display:none;position:absolute;right:16px;top:100px;z-index:100;background:#fff;
     border:1px solid #ccc;border-radius:8px;box-shadow:0 4px 16px rgba(0,0,0,0.15);padding:14px 18px;min-width:340px">
  <div style="font-weight:600;margin-bottom:10px;color:#333;font-size:13px;display:flex;justify-content:space-between">
    <span>⚙️ More filters &amp; actions</span>
    <button onclick="document.getElementById('more-menu').style.display='none'"
            style="background:none;border:none;cursor:pointer;font-size:14px;color:#888">✕</button>
  </div>

  <div style="margin:8px 0;border-top:1px solid #eee;padding-top:8px;font-size:12px;color:#666;font-weight:600">Advanced filters</div>
  <div style="display:grid;grid-template-columns:auto 1fr;gap:5px 8px;font-size:12px;align-items:center">
    <label>Source:</label>
    <select id="source-filter" onchange="applyFilter()" style="font-size:12px;padding:4px">
      <option value="">所有 Sources</option>
      <option value="Greenhouse">Greenhouse</option>
      <option value="Lever">Lever</option>
      <option value="Ashby">Ashby</option>
      <option value="LinkedIn">LinkedIn</option>
      <option value="104">104</option>
      <option value="1111">1111</option>
      <option value="CakeResume">CakeResume</option>
      <option value="Yourator">Yourator</option>
      <option value="RemoteOK">RemoteOK</option>
      <option value="Remotive">Remotive</option>
      <option value="Himalayas">Himalayas</option>
      <option value="WeWorkRemotely">WWR</option>
      <option value="4DayWeek">4DayWeek</option>
      <option value="WorkingNomads">WorkingNomads</option>
      <option value="HN-WhoIsHiring">HN</option>
      <option value="MeetJobs">MeetJobs</option>
      <option value="Yes123">Yes123</option>
      <option value="Indeed-TW">Indeed TW</option>
      <option value="Indeed-Remote">Indeed Remote</option>
      <option value="Anthropic-Direct">Anthropic</option>
      <option value="Carousell">Carousell</option>
      <option value="KKBox">KKBox</option>
    </select>
    <label>Type:</label>
    <select id="work-type" onchange="applyFilter()" style="font-size:12px;padding:4px">
      <option value="">All work types</option>
      <option value="remote">🌐 Remote only</option>
      <option value="onsite">🏢 Onsite only</option>
      <option value="hybrid">🏠 Hybrid only</option>
    </select>
    <label>Date:</label>
    <select id="date-filter" onchange="applyFilter()" style="font-size:12px;padding:4px">
      <option value="">All dates</option>
      <option value="1">Last 1 day</option>
      <option value="3">Last 3 days</option>
      <option value="7">Last 7 days</option>
      <option value="14">Last 14 days</option>
      <option value="30">Last 30 days</option>
    </select>
    <label>Match ≥:</label>
    <input type="number" id="min-match" value="50" min="0" max="100" step="5"
           onchange="applyFilter()" style="width:60px;font-size:12px;padding:4px">
    <label>Preset:</label>
    <select id="filter-presets" onchange="loadFilterPreset(this.value)" style="font-size:12px;padding:4px">
      <option value="">📌 My filter presets...</option>
    </select>
  </div>

  <div style="margin:10px 0 6px;border-top:1px solid #eee;padding-top:8px;font-size:12px;color:#666;font-weight:600">Display</div>
  <div style="display:flex;flex-wrap:wrap;gap:8px;font-size:12px">
    <label class="cb-lbl"><input type="checkbox" id="cb-group" checked onchange="applyFilter()"> Collapse by company</label>
    <button class="ctrl-btn" onclick="saveFilterPreset()" style="background:#eee;color:#555;font-size:11px;padding:4px 9px">💾 Save filter</button>
    <button class="ctrl-btn" id="clear-filter-btn" onclick="clearAllFilters()" style="background:#eee;color:#555;font-size:11px;padding:4px 9px;display:none">🧹 Clear filters</button>
  </div>

  <div style="margin:10px 0 6px;border-top:1px solid #eee;padding-top:8px;font-size:12px;color:#666;font-weight:600">Actions</div>
  <div style="display:flex;flex-wrap:wrap;gap:6px;font-size:11px">
    <button class="ctrl-btn" id="show-hidden-btn" onclick="toggleShowHidden()" style="padding:5px 10px">👁 Show Hidden</button>
    <button class="ctrl-btn" id="reviews-btn" onclick="fetchReviews()" style="background:#fff3cd;color:#5c3d11;padding:5px 10px">📝 Fetch reviews</button>
    <button class="ctrl-btn" id="csv-btn" onclick="exportCSV()" style="background:#eee;color:#555;padding:5px 10px">📥 CSV</button>
    <button class="ctrl-btn" id="compact-btn" onclick="toggleCompact()" style="background:#eee;color:#555;padding:5px 10px">⬌ Compact</button>
    <button class="ctrl-btn" id="view-btn" onclick="toggleView()" style="background:#e8e0ff;color:#3d2196;padding:5px 10px">📋 Kanban</button>
    <button class="ctrl-btn" id="dark-btn" onclick="toggleDark()" style="padding:5px 10px">🌙 Dark</button>
    <button class="ctrl-btn" onclick="openFBGroups()" style="background:#e7f3ff;color:#1877f2;padding:5px 10px;border:1px solid #b1d4fa">📘 FB groups</button>
  </div>
</div>
<div id="quick-filters">
  <button class="qfilter" onclick="quickFilter('new')">🆕 NEW</button>
  <button class="qfilter" onclick="quickFilter('star')">⭐ Starred</button>
  <button class="qfilter" onclick="quickFilter('tier_a_high')">🥇 Tier A + ≥120w</button>
  <button class="qfilter" onclick="quickFilter('high_match')">🚀 High match</button>
  <button class="qfilter" onclick="quickFilter('remote_only')">🌐 Remote Only</button>
  <button class="qfilter" onclick="quickFilter('today')">📅 Added today</button>
  <button class="qfilter" onclick="quickFilter('pipeline')">📋 In pipeline</button>
</div>
<div id="strict-panel" style="display:none;position:absolute;z-index:100;background:#fff;border:1px solid #93c5fd;border-radius:8px;
     box-shadow:0 4px 16px rgba(0,0,0,0.15);padding:14px 18px;margin-left:20px;max-width:520px">
  <div style="font-weight:600;color:#1a4d80;margin-bottom:8px;font-size:13px">
    🔒 Strict filters (default on)
    <button onclick="document.getElementById('strict-panel').style.display='none'"
            style="float:right;background:none;border:none;cursor:pointer;font-size:14px;color:#888">✕</button>
  </div>
  <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px 16px;font-size:12px">
    <label class="cb-lbl"><input type="checkbox" id="cb-salary" checked onchange="applyFilter();updateStrictBadge()"> 💰 ≥100w/年</label>
    <label class="cb-lbl"><input type="checkbox" id="cb-tw" checked onchange="applyFilter();updateStrictBadge()"> 📍 Taiwan / TW remote</label>
    <label class="cb-lbl"><input type="checkbox" id="cb-no-senior" checked onchange="applyFilter();updateStrictBadge()"> 🚫 Staff / Lead / Mgr</label>
    <label class="cb-lbl"><input type="checkbox" id="cb-no-live" checked onchange="applyFilter();updateStrictBadge()"> ⚠ Live coding</label>
    <label class="cb-lbl"><input type="checkbox" id="cb-no-fit" checked onchange="applyFilter();updateStrictBadge()"> 🛑 No-fit companies</label>
    <label class="cb-lbl"><input type="checkbox" id="cb-known" checked onchange="applyFilter();updateStrictBadge()"> 🏆 Listed / foreign / known</label>
    <label class="cb-lbl" style="opacity:.7"><input type="checkbox" id="cb-foreign" onchange="applyFilter();updateStrictBadge()"> Foreign only (advanced)</label>
    <label class="cb-lbl" style="opacity:.7"><input type="checkbox" id="cb-no-sr" onchange="applyFilter();updateStrictBadge()"> Also exclude Senior/Sr.</label>
  </div>
  <div style="margin-top:8px;font-size:11px;color:#888">
    💡 Strict mode for broad search. Keep Senior roles if you want.
  </div>
</div>
<div id="filter-status"></div>
<div id="bulk-bar" style="display:none">
  <span id="bulk-count">0 selected</span>
  <button class="ctrl-btn" onclick="bulkAction('applied')">📤 Applied</button>
  <button class="ctrl-btn" onclick="bulkAction('rejected')">❌ Rejected</button>
  <button class="ctrl-btn" onclick="bulkAction('interviewing')">🎤 Interviewing</button>
  <button class="ctrl-btn" onclick="bulkAction('hidden')">🙈 Hide</button>
  <button class="ctrl-btn" onclick="bulkSnooze(7)">😴 Snooze 7d</button>
  <button class="ctrl-btn" onclick="bulkClear()">✖ Clear selection</button>
</div>

<div class="wrap">
  <div id="dashboard"></div>
  <div id="loading">⏳ Loading jobs…</div>
  <div id="empty">
    <div style="font-size:40px;margin-bottom:10px">🔍</div>
    <div style="font-weight:600;margin-bottom:6px">No jobs match the current filters</div>
    <div style="font-size:13px;color:#888;margin-bottom:12px">Try clearing filters or editing keywords in Settings</div>
    <button class="ctrl-btn" onclick="clearAllFilters()" style="background:#0066cc;color:#fff">🧹 Clear all filters</button>
  </div>
  <div id="table-wrap"></div>
  <div id="kanban"></div>
</div>

<div id="toast"></div>

<script>
const TIER_LABELS = [
  '🥇 Tier A — Foreign + TW-friendly / Remote',
  '🥈 Tier B — Taiwan local (cloud-native)',
  '🥉 Tier C — SWE / Backend (JD has K8s/CI-CD)',
  '🏗 Tier D — Solution Architect (customer-facing)',
  '🇸🇬 Tier E — Singapore / other onsite',
];
const TIER_COLORS = [
  {{bg:'#d4edda',fg:'#155724'}},
  {{bg:'#fff3cd',fg:'#5c3d11'}},
  {{bg:'#d0e8ff',fg:'#1c3a5e'}},
  {{bg:'#e8e0ff',fg:'#3d2196'}},
  {{bg:'#f5f5f5',fg:'#4a4a4a'}},
];

const TIER_B_LIST = [
  'kkbox','kkstream','kkcompany','fubon','cathay','taishin','esun',
  '玉山','國泰','富邦','台新','17live','17 media','playsee',
  'gogoro','睿能','hahow','cake','swag','lalamove',
  'appworks','pinkoi','dcard','shopline','jkos','街口','linepay',
  'line bank','carousell','旋轉拍賣',
];

// 知名公司白名單 (上市櫃 + 外商 + 知名 startup) — anything not matching is hidden by 只看知名 filter
const WELL_KNOWN_LIST = [
  // ─── TW Semiconductor (上市櫃) ───
  'tsmc','台積電','mediatek','聯發科','novatek','聯詠','phison','群聯',
  'umc','聯電','vis','世界先進','winbond','華邦','macronix','旺宏',
  'realtek','瑞昱','faraday','智原','etron','鈺創','elan','義隆',
  'guc','創意電子','sitronix','矽創','ememory','力旺','andes','晶心',
  'silicon motion','慧榮','himax','奇景','egis','神盾','pixart','原相',
  'sunplus','凌陽','richtek','立錡','aspeed','信驊','nuvoton','新唐',
  'sigurd','矽格','ardentec','京元電','wpi','大聯大','wt micro','文曄',
  'apacer','宇瞻','chenbro','勤誠','tongfu','same sky','晶睿','vivotek',
  'gemini','晶豪','金麗','南亞科','nanya','psmc','力晶','vanguard',
  'global unichip','創意','phycomp','國巨','yageo','holtek','盛群',
  // ─── TW EMS / PC / Server (上市櫃) ───
  'foxconn','鴻海','quanta','廣達','compal','仁寶','wistron','緯創',
  'wiwynn','緯穎','inventec','英業達','pegatron','和碩','asus','華碩',
  'acer','宏碁','msi','微星','gigabyte','技嘉','clevo','藍天',
  'mitac','神達','foxconn interconnect','鴻佰','hon hai precision','鴻準',
  'lite-on','光寶','delta electronics','台達','d-link','友訊','accton','智邦',
  'wnc','啟碁','chicony','群光','primax','致伸','gemtek','正文',
  'edimax','訊舟','asustek','華擎','asrock','華擎',
  // ─── TW Industrial / IoT / Camera (上市櫃) ───
  'moxa','四零四','advantech','研華','korenix','寶元','lanner','立端',
  'nexcom','新漢','axiomtek','艾訊','iei','威強電','adlink','凌華',
  'estun','嘉芸','iei integration','飛捷','firich','飛捷','poscom',
  'arbor','磐儀','dfi','友通','aaeon','研揚','vecow','立端',
  'innodisk','宜鼎','phison','transcend','創見','silicon power','廣穎',
  // ─── TW Display / Photonics (上市櫃) ───
  'auo','友達','innolux','群創','e ink','元太','radiant','瑞儀',
  'youngfast','洋華','tpk','宸鴻','epileds','晶元','everlight','億光',
  // ─── TW IC Service / Test / Materials ───
  'aspeed','信驊','chroma','致茂','mpi','旺矽','wmtest','漢磊',
  'tongtai','東元','aja','安國','tier1','東捷',
  // ─── TW Telecom (上市) ───
  'chunghwa telecom','中華電信','taiwan mobile','台灣大哥大','far eastone','遠傳',
  '神腦','senao','asia pacific telecom','亞太電信',
  // ─── TW Banks / Finance (上市櫃) ───
  '玉山銀','玉山金','esun bank','國泰世華','國泰金','cathay financial',
  '富邦金','富邦銀','fubon','中信銀','中國信託','ctbc','元大銀','元大金',
  'yuanta','凱基銀','凱基金','kgi','凱基證券','群益','群益期貨','永豐金',
  '第一金','第一銀','first bank','兆豐銀','mega bank','合庫','taipei fubon',
  'taishin','台新銀','台新金','華南金','華南銀','hua nan','中華開發','china dev',
  'cdf','dbs','dbs bank','standard chartered','渣打','citibank','花旗',
  'jpmorgan','摩根','goldman sachs','hsbc','滙豐','ubs','瑞銀',
  '康和','美好證券','凱基證','安泰銀','sumitomo','三井','sinopac',
  '上海銀行','聯邦銀','遠東銀','far eastern',
  // ─── TW Insurance ───
  '南山人壽','nan shan','新光人壽','新光金','新光金控','shin kong',
  '三商美邦','mercuries','富邦人壽','國泰人壽','台灣人壽','taiwan life',
  '中國人壽','china life','保誠人壽','pca life','prudential','chubb','安達',
  'aia','友邦','manulife','宏利','allianz','安聯','axa','安盛',
  '新光產物','tokio marine','東京海上','urc','聯合再保',
  // ─── TW IT Services (上市櫃) ───
  'systex','精誠','mitac dts','邁達特','zero one','零壹','datasystems','大同世界',
  'lingchun','凌群','sansan','三商電腦','syscom','三商','centific','偉康',
  'tradevan','關貿','etwarm','凌網','凱衛','digiwin','鼎新','farglory','遠雄',
  '宏遠國際','力新國際','newsoft','宏碁資訊','acer it','iisi','資拓宏宇',
  'compuware','資通電腦','syslogic','倍力','中菲','tatung okuma',
  '東捷資訊','intumit','智沃','數位無限','digital infinity','凌通','晶睿通訊',
  // ─── TW Internet / SaaS (上市櫃) ───
  '104','一零四','1111','人力銀行','myjob','meetjobs','cake resume','cakeresume',
  '91app','kkbox','kkstream','kkcompany','line taiwan','line bank','line pay',
  'gamania','遊戲橘子','dcard','pinkoi','carousell','旋轉拍賣','17live','17 media',
  'shopee','蝦皮','momo','富邦媒','東森購物','pchome','網家','games',
  'gogoro','睿能','wemo','goshare','dahmakan','foodpanda','空腹熊貓',
  'cresta','tomofun','furbo','aifian','mlytics','shopline','hahow','bsos',
  'lalamove','grab','sea ltd','garena','snowy','雪豹','ai labs','taiwan ai labs',
  'cymetrics','戴夫寇爾','solomon','所羅門','jet bridge','宜睿智慧','edenred',
  // ─── TW Big Tech / Other listed ───
  'asustek','htc','宏達電','via technologies','威盛','cyberlink','訊連',
  'gigamedia','和信超媒體','viewsonic','優派','synology','群暉','qnap','威聯通',
  'thunder','雷神','silverlit','銀星',
  // ─── TW Retail / Consumer (上市櫃, IT 部門) ───
  '統一超商','7-eleven','president chain','全聯','pxmart','燦坤','tk life',
  '全國電子','信義房屋','sinyi','永慶','yungching','momo','富邦媒體',
  '和泰汽車','hotai','toyota taiwan','裕隆','yulon','luxgen','納智捷',
  '統一企業','president enterprises','摩斯漢堡','mos','王品','wowprime','金石堂',
  'kingstone','寶雅','poya','大同','tatung','喬山','johnson health',
  // ─── TW Construction / Engineering (上市櫃, IT) ───
  'ctci','中鼎工程','ceci','中華工程','china steel','中鋼','t-power','台電',
  'cpc','中油','aerospace','漢翔','aidc','asia cement','亞泥',
  'kerry tj','嘉里大榮','tcc','台泥','taiwan cement',
  // ─── TW Healthcare (上市櫃, IT) ───
  'china medical','中國醫藥大學附設醫院','chang gung','長庚','tmu','北醫',
  'mackay','馬偕','tzu chi','慈濟','asia eye','大學眼科','tci','大江生醫',
  // ─── 美商 in TW ───
  'google','alphabet','microsoft','apple','amazon','meta','facebook','netflix',
  'aws','amazon web services','azure','gcp','oracle','salesforce','servicenow','sap',
  'ibm','intel','amd','nvidia','qualcomm','broadcom','marvell','arm',
  'cadence','synopsys','siemens eda','mentor graphics','kla','asml',
  'applied materials','lam research','onto innovation',
  'tesla','spacex','ford','gm','toyota','honda','bmw','mercedes',
  'cisco','juniper','f5','arista','akamai','cloudflare','fastly',
  'palo alto networks','fortinet','crowdstrike','zscaler','okta','splunk',
  'sentinelone','snyk','tenable','rapid7',
  'datadog','new relic','dynatrace','pagerduty','elastic','grafana','sumo logic',
  'hashicorp','gitlab','github','atlassian','jfrog','docker','red hat',
  'vmware','nutanix','citrix','f5 networks',
  'mongodb','elastic','snowflake','databricks','confluent','redis labs',
  'cockroach labs','planetscale','timescale','clickhouse','memgraph',
  'stripe','bbpos','adyen','block','square','paypal','visa','mastercard',
  'shopify','wix','squarespace','zendesk','intercom','freshworks','hubspot',
  'twilio','sendgrid','mailchimp','klaviyo','iterable','braze',
  'logitech','jabra','bose','sonos','sennheiser','beats','sony','samsung',
  'lg','panasonic','toshiba','hitachi','mitsubishi','fujitsu','nec','sharp',
  'hp','hp inc','dell','lenovo','hpe','ericsson','nokia','siemens','schneider',
  'asml','canon','epson','brother','ricoh','xerox','lexmark',
  'micron','western digital','seagate','sandisk','solidigm','pure storage','netapp',
  'nxp','infineon','st microelectronics','renesas','onsemi','microchip','analog devices',
  'roku','etched','waymo','ring','tomofun','hyve','td synnex','stellar cyber',
  'yahoo','verizon media','aol','spotify','airbnb','uber','lyft','doordash',
  'instacart','snap','pinterest','twitter','x','reddit','linkedin','tiktok',
  'discord','slack','zoom','dropbox','box','figma','notion','linear',
  'asana','monday','clickup','airtable','grammarly','duolingo',
  'openai','anthropic','mistral','cohere','hugging face','wandb','replicate',
  'modal','vercel','cloudflare','digitalocean','linode','vultr','hetzner',
  'roblox','epic games','unity','riot','blizzard','take-two','ea',
  'tencent','alibaba','baidu','byteDance','tiktok','mihoyo','netease',
  'panasonic','sharp','sony','konami','sega','nintendo',
  'pfizer','jnj','johnson','merck','roche','novartis','gsk','sanofi','astrazeneca',
  'abbott','medtronic','bd','baxter','boston scientific',
  'hsbc','citibank','jp morgan','morgan stanley','goldman sachs','bnp paribas',
  'deutsche bank','barclays','dws','lseg','dbs','ubs','wells fargo',
  'standard chartered','allianz','aig','metlife','aia','manulife','prudential',
  'aetna','cigna','humana','chubb','axa','sun life','great eastern',
  'tata consultancy','tcs','infosys','wipro','cognizant','accenture','capgemini',
  'hcl','hcltech','mphasis','tech mahindra','ltimindtree',
  'kyndryl','dxc','dxc technology','atos','fujitsu','ntt data','nec',
  'taiwan kingston','遠東金士頓','kingston','toshiba memory','kioxia',
  // ─── Other foreign in TW ───
  'wipro','tcs','hcl','accenture','deloitte','pwc','ey','ernst','kpmg',
  'mckinsey','bcg','bain','ibm consulting','at kearney','oliver wyman',
  'flextronics','flex','偉創力','jabil','sanmina','celestica','foxconn',
  'arrow electronics','avnet','安富利','wpg','wt microelectronics',
  'sgs','tuv','tüv','bureau veritas','intertek','dnv',
  'dhl','fedex','ups','維大利','大榮','嘉里','federal express',
  'maersk','msc','cma cgm','evergreen','長榮','yang ming','陽明海運',
  'wan hai','萬海','china airlines','華航','eva air','長榮航',
  // ─── 知名 TW 新創 (funded) ───
  'appier','沛星','91app','kkstream','kkcompany','dcard','pinkoi','tomofun',
  'aifian','mlytics','shopline','hahow','bsos','cake','cakeresume','swag',
  'yourator','meet','meetjobs','cresta','gmi cloud','xrex','maicoin',
  'cymetrics','戴夫寇爾','solomon','所羅門','taiwan ai labs','ailabs',
  'snowy','雪豹','playsee','17 live','17live','lalamove','sea group','garena',
  'aiotvision','dt42','viscovery','umbo cv','perfect corp','玩美移動',
  'kkday','tripresso','klook','gogoout','wemo','goshare','irentcar',
  'foodpanda','空腹熊貓','ubereats','line man','grab','foodland','iCHEF','icoke',
  'foodpanda','jkos','街口','plusone','藍新','newebpay','ecpay','綠界',
  '神腦國際','senao','遠東金士頓','遠傳','新光保全','sks','台灣新光保全',
];

const SOLUTION_ARCH_RE = /(solution[s]? architect|solution engineer|sales engineer|pre-?sales|解決方案|技術顧問)/i;

// 知名新創 / 有潛力 — funded scaleups (subset of WELL_KNOWN_LIST that are NOT 上市櫃)
const POTENTIAL_STARTUP_LIST = [
  'tomofun','furbo','aifian','mlytics','cresta','gmi cloud','bsos','cake','cakeresume',
  'yourator','meet.jobs','meetjobs','swag','snowy','雪豹','playsee','lalamove',
  'foodpanda','空腹熊貓','line man','grab','garena','sea ltd','sea group','sea limited',
  'kkday','klook','tripresso','wemo','goshare','irentcar','gogoout',
  'cymetrics','戴夫寇爾','solomon','所羅門','taiwan ai labs','ailabs','dt42','viscovery',
  'umbo cv','perfect corp','玩美移動','iCHEF','icoke','jkos','街口','newebpay','藍新',
  'ecpay','綠界','aiotvision','dcard','pinkoi','carousell','旋轉拍賣','hahow','shopline',
  'going cloud','stripe','bbpos','edenred','worldline','reap','tribe wear','xrex','maicoin',
  'channel talk','poxa energy','agora','botris','digital infinity','數位無限',
  'goto group','gotogroup','rakuten','樂天','17 media','17live','91app','kkbox','kkstream','kkcompany',
];

function isListedCompany(co) {{
  const c = (co || '').toLowerCase().trim();
  if (!c) return false;
  // 上市櫃 = in WELL_KNOWN_LIST but NOT in POTENTIAL_STARTUP_LIST
  if (POTENTIAL_STARTUP_LIST.some(x => c.includes(x))) return false;
  return WELL_KNOWN_LIST.some(x => c.includes(x));
}}

function isPotentialStartup(co) {{
  const c = (co || '').toLowerCase().trim();
  if (!c) return false;
  return POTENTIAL_STARTUP_LIST.some(x => c.includes(x));
}}

function isKnownCompany(co) {{
  // True if matches any of: 上市櫃 / 新創白名單 (外商 by is_foreign elsewhere)
  return isListedCompany(co) || isPotentialStartup(co);
}}

function isNoFitCompany(co) {{
  const c = (co || '').toLowerCase().trim();
  if (!c || !userKeywords.noFit) return false;
  return userKeywords.noFit.some(x => c.includes((x || '').toLowerCase()));
}}
const SWE_RE = /(software engineer|software developer|backend|systems engineer|tools engineer|developer experience|developer productivity|service engineer|後端工程師|系統工程師|軟體工程師)/i;

let allJobs = [];
let showHidden = false;
let pollInterval = null;
let expandedIds = new Set();
let collapsedCompanies = new Set();
let selectedIds = new Set();
let kbFocus = -1;
let userKeywords = {{titleKws: [], jdKws: [], resumeKws: [], noFit: [], skip: []}};   // populated from /api/settings
// Default: collapse Tier D (Solution Arch) + Tier E (SG onsite) — they're not main focus
let collapsedTiers = new Set(JSON.parse(localStorage.getItem('jobfinder_collapsed_tiers') || '[3, 4]'));
const FILTER_PRESETS_KEY = 'jobfinder_filter_presets';
const NEW_CUTOFF_DAYS = 2;
const LAST_SEEN_KEY = 'jobfinder_last_seen_at';
let LAST_SEEN_AT = localStorage.getItem(LAST_SEEN_KEY) || '';

function esc(s) {{
  const d = document.createElement('div');
  d.textContent = s || '';
  return d.innerHTML;
}}

function expYears(exp) {{
  if (!exp || /不拘|no req|n\\/a/i.test(exp)) return 0;
  const m = exp.match(/(\\d+)\\s*(yr|year|年)/i);
  return m ? parseInt(m[1]) : 0;
}}

function isHybrid(j) {{
  const loc = (j.location || '').toLowerCase();
  return /hybrid|混合|partial remote/.test(loc);
}}

function isOnsiteOnly(j) {{
  // Onsite = NOT remote AND NOT hybrid
  if (j.is_remote) return false;
  if (isHybrid(j)) return false;
  const loc = (j.location || '').toLowerCase();
  if (/\\bremote\\b|anywhere|worldwide|global/.test(loc)) return false;
  return true;
}}

function isSingaporeOnsite(j) {{
  const loc = (j.location || '').toLowerCase();
  return /singapore|新加坡/.test(loc) && !j.is_remote && !/taiwan|taipei|台/.test(loc);
}}

// Clearly-too-senior — defaults to ON, used by 排除高階 checkbox.
const TOO_SENIOR_RE = /(\bstaff\b|\blead\b|\bleader\b|\bprincipal\b|\bmanager\b|\bdirector\b|\bhead of\b|\bvp\b|\bvice president\b|\bchief\b|\bteam[- ]lead\b|\bgroup lead\b|主管|經理|總監|協理|副理)/i;
// Senior/Sr — separate, off by default (user might try these)
const SENIOR_RE = /(\bsr\.?\b|\bsenior\b|資深)/i;

function isTooSenior(j) {{
  return TOO_SENIOR_RE.test(j.title || '');
}}
function isSeniorRole(j) {{
  return SENIOR_RE.test(j.title || '');
}}

function isTaiwanFriendly(j) {{
  const loc = (j.location || '').toLowerCase();
  // ✅ Always-accept: Taiwan
  if (/taiwan|taipei|hsinchu|kaohsiung|台北|新竹|台中|台/.test(loc)) return true;

  // ── Reject patterns (geography restrictions) ───
  let rejected = false;
  // North America
  if (/\\bus\\b|\\busa\\b|united states|u\\.s\\.|north america|americas/.test(loc)) rejected = true;
  if (/canada|toronto|vancouver|montreal|ottawa|calgary|edmonton/.test(loc)) rejected = true;
  if (/mexico|brazil|argentina|colombia|chile|peru|latam|latin america/.test(loc)) rejected = true;
  // US cities (commonly seen in remote postings)
  if (/nyc|new york city|sf bay|san francisco|los angeles|\\bla\\b|chicago|boston|seattle|austin|denver|atlanta|miami|portland|philadelphia|dallas|houston|phoenix/.test(loc)) rejected = true;
  // UK / Ireland
  if (/\\buk\\b|united kingdom|britain|england|scotland|wales|\\bireland\\b|dublin|london|manchester|cardiff|edinburgh|glasgow|belfast|leeds|bristol/.test(loc)) rejected = true;
  // EU
  if (/emea|europe|\\beu\\b|eea/.test(loc)) rejected = true;
  if (/germany|berlin|munich|hamburg|france|paris|lyon|spain|madrid|barcelona|italy|rome|milan|netherlands|amsterdam|portugal|lisbon|switzerland|zurich|austria|vienna|belgium|brussels|sweden|stockholm|norway|oslo|finland|helsinki|denmark|copenhagen|poland|warsaw|czech|prague|romania|greece|athens|hungary|budapest/.test(loc)) rejected = true;
  // South Asia / Africa / Middle East
  if (/india|bangalore|delhi|mumbai|hyderabad|pune|chennai/.test(loc)) rejected = true;
  if (/pakistan|karachi|south africa|nigeria|kenya|egypt|israel|tel aviv|dubai|uae|saudi/.test(loc)) rejected = true;
  // Other Asia (non-Taiwan)
  if (/japan|tokyo|osaka|kyoto|korea|seoul|china|shenzhen|shanghai|beijing|hong kong|hk\\b/.test(loc)) rejected = true;
  if (/philippines|manila|vietnam|saigon|hcmc|indonesia|jakarta|thailand|bangkok|malaysia|kuala lumpur/.test(loc)) rejected = true;
  // Oceania
  if (/australia|sydney|melbourne|brisbane|perth|new zealand|auckland|wellington/.test(loc)) rejected = true;
  // Singapore — 完全排除 (user 去不了)
  if (/singapore|新加坡/.test(loc)) rejected = true;
  // US full state names
  if (/\\b(alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|district of columbia|d\\.c\\.)\\b/.test(loc)) rejected = true;
  // US 2-letter state codes — preceded by comma/dash/space, end of string or space
  if (/[\\s,\\-]+(al|ak|az|ar|ca|co|ct|de|fl|ga|hi|id|il|ia|ks|ky|la|me|md|ma|mi|mn|ms|mo|mt|ne|nv|nh|nj|nm|ny|nc|nd|oh|ok|or|pa|ri|sc|sd|tn|tx|ut|vt|va|wa|wv|wi|wy|dc)\\s*($|\\s|,|\\(|\\/)/i.test(loc)) rejected = true;
  // US time-zone tags (PST/MST/EST/CST) often = US-only
  if (/\\b(pst|mst|est|cst|edt|pdt|mdt|cdt|et\\b|pt\\b)\\b/i.test(loc)) rejected = true;
  // 5-digit US zip code anywhere
  if (/\\b\\d{{5}}\\b/.test(loc)) rejected = true;
  // United Arab Emirates / dubai (more variants)
  if (/united arab emirates|\\buae\\b|dubai|abu dhabi|qatar|riyadh|saudi arabia/.test(loc)) rejected = true;

  if (rejected) return false;

  // ── Now check accept signals (STRICT: 只接受台灣相關，否則勞健保問題) ───
  // APAC / Asia-Pacific = includes Taiwan
  if (/apac|asia[ -]?pacific/.test(loc)) return true;
  // Job 公司若在 TW (per resolver / fetch metadata) → also OK
  // Reject pure "global / worldwide / anywhere / remote" 沒提到台灣 (沒有勞健保)
  return false;
}}

function isTierBCompany(co) {{
  const c = (co || '').toLowerCase();
  return TIER_B_LIST.some(x => c.includes(x));
}}

function tierOf(j) {{
  // D: Solution Architect / Sales Engineer (separate consideration)
  if (SOLUTION_ARCH_RE.test(j.title)) return 3;
  // E: Singapore on-site without TW/remote
  if (isSingaporeOnsite(j)) return 4;
  // C: Generic SWE/Backend title (matched in fetch by JD keywords, e.g. SWE+K8s)
  if (SWE_RE.test(j.title) && !/devops|sre|platform|infrastructure|cloud engineer|kubernetes/i.test(j.title)) return 2;
  // A: Foreign (remote-from-TW OK)
  if (j.is_foreign) return 0;
  // B: Taiwan local (top cloud-native sorted to top within tier)
  return 1;
}}

function withinTierSort(a, b) {{
  // For Tier B, push top cloud-native companies to top
  const aTop = isTierBCompany(a.company) ? 0 : 1;
  const bTop = isTierBCompany(b.company) ? 0 : 1;
  if (aTop !== bTop) return aTop - bTop;
  // Within group, sort by last_seen DESC
  return (b.last_seen || '').localeCompare(a.last_seen || '');
}}

function matchScore(j) {{
  const hasResume = userKeywords.resumeKws && userKeywords.resumeKws.length > 0;
  if (!userKeywords.titleKws.length && !userKeywords.jdKws.length && !hasResume) return 0;
  const title = (j.title || '').toLowerCase();
  const body  = ((j.description || '') + ' ' + (j.tags || '') + ' ' +
                 (j.title || '') + ' ' + (j.company || '')).toLowerCase();
  // Title keyword hits (settings title_keywords) — 40%
  let titleHits = 0;
  for (const kw of userKeywords.titleKws) {{
    if (title.includes(kw.toLowerCase())) titleHits++;
  }}
  // JD keyword hits (settings jd_keywords) — 25%
  let jdHits = 0;
  for (const kw of userKeywords.jdKws) {{
    if (body.includes(kw.toLowerCase())) jdHits++;
  }}
  // Resume skill hits — 35% (highest weight if resume is loaded)
  let resumeHits = 0;
  if (hasResume) {{
    for (const kw of userKeywords.resumeKws) {{
      if (body.includes(kw)) resumeHits++;
    }}
  }}
  const titleScore  = Math.min(40, titleHits * 13);
  const jdScore     = Math.min(25, jdHits * 3);
  const resumeScore = hasResume ? Math.min(35, resumeHits * 4) : 0;
  // If no resume loaded, redistribute resume's weight to title (60% total)
  if (!hasResume) return Math.min(100, titleHits * 20) + jdScore;
  return Math.min(100, titleScore + jdScore + resumeScore);
}}

function resumeMatchCount(j) {{
  if (!userKeywords.resumeKws || !userKeywords.resumeKws.length) return 0;
  const body = ((j.description || '') + ' ' + (j.tags || '') + ' ' +
                (j.title || '')).toLowerCase();
  return userKeywords.resumeKws.filter(kw => body.includes(kw)).length;
}}

function matchBadge(j) {{
  const score = matchScore(j);
  if (!score) return '';
  const cls = score >= 70 ? 'score-hi' : (score >= 40 ? 'score-med' : 'score-lo');
  const resHits = resumeMatchCount(j);
  const resTag = resHits >= 3
    ? `<span class="match-badge score-hi" title="Resume 技術詞命中 ${{resHits}} 個 (K8s/AWS 等)">📄${{resHits}} 詞</span>`
    : '';
  return `<span class="match-badge ${{cls}}" title="Match 分數 ${{score}}/100 — 綜合 title (40%) + JD (25%) + resume (35%)">⚡${{score}}% Match</span>${{resTag}}`;
}}

function isNew(j) {{
  if (!j.first_seen) return false;
  if (!LAST_SEEN_AT) {{
    // First visit: compute days since first_seen
    const diff = (Date.now() - new Date(j.first_seen).getTime()) / 86400000;
    return diff < NEW_CUTOFF_DAYS;
  }}
  return j.first_seen > LAST_SEEN_AT;
}}

function isStale(j) {{
  // Job hasn't been re-seen in 30+ days = likely closed
  if (!j.last_seen) return false;
  const days = (Date.now() - new Date(j.last_seen).getTime()) / 86400000;
  return days > 30;
}}

function jdLangHint(j) {{
  // Detect required language from JD/title for English-first candidates
  const blob = ((j.title || '') + ' ' + (j.description || '')).toLowerCase();
  const hasJp = /(日語|日文|japanese|n[12]|jlpt)/.test(blob);
  const hasZh = /(中文|chinese|mandarin|繁中)/.test(blob);
  const tags = [];
  if (hasJp) tags.push('<span class="badge" style="background:#ffcccc;color:#a00" title="JD 提到日文要求">🇯🇵 JP</span>');
  if (hasZh && blob.length > 50) tags.push('<span class="badge" style="background:#fff3cd;color:#5c3d11" title="JD 提到中文要求">🇹🇼 ZH</span>');
  return tags.join('');
}}

function makeRow(j) {{
  const tr = document.createElement('tr');
  const klass = ['jr'];
  if (j.status === 'starred')      klass.push('starred');
  if (j.status === 'hidden')       klass.push('hidden-row');
  if (j.status === 'applied')      klass.push('applied-row');
  if (j.status === 'rejected')     klass.push('rejected-row');
  if (j.status === 'interviewing') klass.push('interview-row');
  if (j.status === 'offer')        klass.push('offer-row');
  if (j.reviews && j.reviews.has_live) klass.push('live-warn');
  tr.className = klass.join(' ');
  tr.dataset.id = j.id;

  // Remote 細分：在台 Remote (勞健保 OK) vs 一般 Remote (含全球)
  const locLow = (j.location || '').toLowerCase();
  const isTwRemote = j.is_remote && /(taiwan|taipei|hsinchu|kaohsiung|台北|新竹|台中|台灣|tw\b|台)/.test(locLow);
  const remoteBadge = isTwRemote
    ? '<span class="badge tw-remote" title="可在台灣 Remote — 享 TW 勞健保">🇹🇼 在台 Remote</span>'
    : (j.is_remote ? '<span class="badge remote" title="Remote (注意是否含台灣)">🌐 Remote</span>' : '');
  const foreignBadge = j.is_foreign ? '<span class="badge foreign">🌍 外商</span>' : '';
  // 公司分類 badge：上市櫃 / 知名新創 / 不知名
  let listedBadge = '';
  if (!j.is_foreign) {{
    if (isKnownCompany(j.company)) {{
      listedBadge = '<span class="badge listed" title="台灣上市櫃 / 大型知名公司">🏢 上市櫃/知名</span>';
    }} else {{
      listedBadge = '<span class="badge unknown" title="非上市櫃 / 不在知名公司白名單中 - 建議先查公司背景">🤷 其他</span>';
    }}
  }}
  const salHigh      = (j.salary_min_twd && j.salary_min_twd >= 1200000)
                    || (j.salary_max_twd && j.salary_max_twd >= 1200000);
  const salMid       = (j.salary_min_twd && j.salary_min_twd >= 1000000)
                    || (j.salary_max_twd && j.salary_max_twd >= 1000000);
  const salBadge     = salHigh ? '<span class="badge high-sal">💰 ≥120w</span>'
                              : (salMid ? '<span class="badge mid-sal">💰 ≥100w</span>' : '');
  const starClass    = j.status === 'starred' ? ' on' : '';

  // Review chips — render ONLY actual found URLs. Cap at 3 in row; full list
  // is shown in the expanded detail view + company detail page.
  const rev = j.reviews || {{links: [], has_live: false}};
  const liveWarn = rev.has_live
    ? '<span class="badge live-bad" title="找到的面試心得提到 live coding / whiteboard / leetcode — 注意!">⚠ Live coding</span>'
    : '';
  const allLinks = rev.links || [];
  const shownLinks = allLinks.slice(0, 3);
  const extraCount = allLinks.length - shownLinks.length;
  const reviewChips = shownLinks.map(l =>
    `<a href="${{esc(l.url)}}" target="_blank" class="link-btn rev-hit" title="${{esc(l.title || l.url)}}">${{esc(l.label)}}</a>`
  ).join('') + (extraCount > 0
    ? `<a href="/company/${{encodeURIComponent(j.company)}}" target="_blank" class="link-btn rev-more" title="再看 ${{extraCount}} 個心得連結">+${{extraCount}}</a>`
    : '');
  // Always show "Search 心得" dropdown button — opens manual search in browser
  // where Cloudflare/auth works (server can't scrape Dcard/Glassdoor directly).
  const searchChip = `<button class="link-btn rev-search" title="在你瀏覽器開心得搜尋" onclick="event.stopPropagation();showSearchMenu(event,'${{encodeURIComponent(j.company)}}')">🔍</button>`;

  // Status dropdown
  const statusOptions = ['new','starred','applied','rejected','interviewing','offer'];
  const statusSel = `<select class="status-sel status-${{j.status||'new'}}" onchange="setStatus('${{j.id}}', this.value)">
    ${{statusOptions.map(s => `<option value="${{s}}" ${{(j.status||'new')===s?'selected':''}}>${{s}}</option>`).join('')}}
  </select>`;

  const newBadge = isNew(j) ? '<span class="new-badge">NEW</span>' : '';
  const staleBadge = isStale(j) ? '<span class="badge" style="background:#e0e0e0;color:#666" title="此職缺 30+ 天未被重新爬到，可能已關閉">🕸 Stale</span>' : '';
  const langTags = jdLangHint(j);
  const noteMark = (j.note && j.note.trim()) ? `<span class="has-note-mark" title="有筆記">📝</span>` : '';
  const selChecked = selectedIds.has(j.id) ? 'checked' : '';
  const mBadge = matchBadge(j);

  // Highlight current search query in title
  const q = document.getElementById('search') ? document.getElementById('search').value.trim() : '';
  let titleHtml = esc(j.title);
  if (q && q.length >= 2) {{
    try {{
      const re = new RegExp(q.replace(/[-\\\\^$*+?.()|[\\]{{}}]/g, '\\\\$&'), 'gi');
      titleHtml = titleHtml.replace(re, m => `<mark class="hl">${{m}}</mark>`);
    }} catch(e) {{}}
  }}

  tr.innerHTML = `
    <td class="td-title">
      <input type="checkbox" class="sel-cb" ${{selChecked}} onclick="event.stopPropagation();toggleSelect('${{j.id}}', this.checked)">
      <a href="${{esc(j.url)}}" target="_blank" class="jt" onclick="event.stopPropagation()">${{titleHtml}}</a>
      <span class="src-tag">${{esc(j.source)}}</span>
      ${{mBadge}}
      ${{newBadge}}
      ${{staleBadge}}
      ${{foreignBadge}}
      ${{listedBadge}}
      ${{liveWarn}}
      ${{langTags}}
      ${{noteMark}}
    </td>
    <td><a href="/company/${{encodeURIComponent(j.company)}}" target="_blank" onclick="event.stopPropagation()" style="color:inherit;text-decoration:none;border-bottom:1px dotted #999">${{esc(j.company)}}</a></td>
    <td class="td-loc">${{esc(j.location)}}${{remoteBadge}}</td>
    <td class="td-sal">${{esc(j.salary || '面議')}}${{salBadge}}</td>
    <td class="td-dt">${{esc(j.first_seen)}}</td>
    <td class="td-act" onclick="event.stopPropagation()">
      <button class="btn-star${{starClass}}" title="Star (s)" onclick="toggleStar('${{j.id}}')">⭐</button>
      ${{statusSel}}
      ${{j.status === 'hidden'
          ? `<button class="btn-hide" title="取消隱藏" onclick="unhideJob('${{j.id}}')">👁</button>`
          : `<button class="btn-hide" title="Hide (h)" onclick="hideJob('${{j.id}}')">🙈</button>`
      }}
      ${{reviewChips}}
      ${{searchChip}}
    </td>`;
  tr.onclick = () => toggleExpand(j.id);
  return tr;
}}

function makeDetailRow(j) {{
  const tr = document.createElement('tr');
  tr.className = 'jr-detail-tr';
  tr.dataset.detailId = j.id;
  const tags = (j.tags ? (typeof j.tags === 'string' ? JSON.parse(j.tags || '[]') : j.tags) : []);
  const tagsLine = tags.length ? `<div class="jd-tags">Tags: ${{tags.map(esc).join(' · ')}}</div>` : '';
  const salLine = (j.salary_min_twd || j.salary_max_twd)
    ? `<div class="jd-tags">薪資 parsed: ${{(j.salary_min_twd||'?').toLocaleString()}}–${{(j.salary_max_twd||'?').toLocaleString()}} TWD/year</div>`
    : '';
  const desc = (j.description || '(沒有 description)').replace(/[<>]/g, c => ({{ '<':'&lt;','>':'&gt;' }})[c]);
  // Highlight key tech in JD
  const descHL = desc.replace(/\\b(kubernetes|k8s|docker|terraform|ansible|ci\\/cd|cicd|argocd|prometheus|grafana|jenkins|gitlab ci|github actions|aws|gcp|azure|sre|devops|platform|infrastructure|automation|sdn)\\b/gi,
    '<span class="jd-hl">$1</span>');
  const snoozeInfo = j.snoozed_until
    ? `<span class="dash-card" style="display:inline-block;font-size:11px">😴 Snooze 到 ${{esc(j.snoozed_until)}} · <a href="#" onclick="event.preventDefault();snoozeJob('${{j.id}}',0)" style="color:#0066cc">取消</a></span>`
    : '';
  // Show ALL review links in detail view (row only shows first 3)
  const allRevLinks = (j.reviews && j.reviews.links) || [];
  const allRevHtml = allRevLinks.length
    ? `<div class="all-revs">
        <div style="font-size:11px;color:#888;margin-bottom:4px">📝 面試心得 (${{allRevLinks.length}} 個來源):</div>
        ${{allRevLinks.map(l =>
          `<a href="${{esc(l.url)}}" target="_blank" class="link-btn rev-hit"
              title="${{esc(l.title || l.url)}}">${{esc(l.label)}}: ${{esc(l.title || '').slice(0,40)}}</a>`
        ).join('')}}
      </div>`
    : '';
  tr.innerHTML = `
    <td colspan="6" class="jr-detail">
      <div class="jd-body">${{descHL}}</div>
      ${{tagsLine}}
      ${{salLine}}
      ${{allRevHtml}}
      <div style="margin-top:8px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">
        <span style="font-size:11px;color:#888">Snooze:</span>
        <button class="ctrl-btn" onclick="snoozeJob('${{j.id}}',3)" style="background:#eef2f7;color:#34495e;font-size:11px;padding:3px 8px">3 天</button>
        <button class="ctrl-btn" onclick="snoozeJob('${{j.id}}',7)" style="background:#eef2f7;color:#34495e;font-size:11px;padding:3px 8px">7 天</button>
        <button class="ctrl-btn" onclick="snoozeJob('${{j.id}}',14)" style="background:#eef2f7;color:#34495e;font-size:11px;padding:3px 8px">14 天</button>
        ${{snoozeInfo}}
      </div>
      <textarea placeholder="個人筆記 / 面試進度 / 心得… (自動保存)" oninput="saveNote('${{j.id}}', this)">${{esc(j.note || '')}}</textarea>
      <div class="save-status" id="ns-${{j.id}}"></div>
      <div class="timeline" id="tl-${{j.id}}" style="margin-top:8px"></div>
    </td>`;
  // Async-load timeline after row inserted
  setTimeout(() => {{
    const el = document.getElementById(`tl-${{j.id}}`);
    if (el) showTimeline(j.id, el);
  }}, 50);
  return tr;
}}

function toggleExpand(id) {{
  if (expandedIds.has(id)) {{ expandedIds.delete(id); }}
  else                      {{ expandedIds.add(id); }}
  applyFilter();
}}

let noteTimers = {{}};
async function saveNote(id, textarea) {{
  const val = textarea.value;
  const status = document.getElementById('ns-' + id);
  if (status) status.textContent = '輸入中…';
  clearTimeout(noteTimers[id]);
  noteTimers[id] = setTimeout(async () => {{
    try {{
      await fetch(`/api/job/${{id}}/note`, {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{note: val}}),
      }});
      if (status) status.textContent = `已儲存 ${{new Date().toLocaleTimeString()}}`;
      const j = allJobs.find(x => x.id === id);
      if (j) j.note = val;
    }} catch(e) {{
      if (status) status.textContent = '儲存失敗: ' + e.message;
    }}
  }}, 500);
}}

function toggleStrictPanel() {{
  const p = document.getElementById('strict-panel');
  p.style.display = p.style.display === 'none' ? 'block' : 'none';
  // Close other popovers
  const m = document.getElementById('more-menu');
  if (m) m.style.display = 'none';
}}

function toggleMoreMenu() {{
  const m = document.getElementById('more-menu');
  m.style.display = m.style.display === 'none' ? 'block' : 'none';
  // Close other popovers
  const p = document.getElementById('strict-panel');
  if (p) p.style.display = 'none';
}}

// TW 找工作 FB 社團 (含外籍 friendly)
const FB_GROUPS = [
  {{name: 'Jobs in Taiwan for Foreign Talents', url: 'https://www.facebook.com/groups/jobsintaiwan/'}},
  {{name: 'Foreigners in Taiwan', url: 'https://www.facebook.com/groups/foreignersintaiwan/'}},
  {{name: 'Taipei Tech Jobs', url: 'https://www.facebook.com/groups/taipeitechjobs/'}},
  {{name: 'Taiwan Job Search', url: 'https://www.facebook.com/groups/taiwanjobsearch/'}},
  {{name: 'DevOps Taiwan', url: 'https://www.facebook.com/groups/devopstaiwan/'}},
  {{name: 'SRE Taiwan', url: 'https://www.facebook.com/groups/sretaiwan/'}},
  {{name: 'Cloud Native Taiwan', url: 'https://www.facebook.com/groups/cloudnative.tw/'}},
  {{name: 'Kubernetes Taiwan', url: 'https://www.facebook.com/groups/k8s.tw/'}},
  {{name: '台灣 PM 大社群', url: 'https://www.facebook.com/groups/taiwan.pm/'}},
  {{name: '新創職缺分享 Taiwan Startup Jobs', url: 'https://www.facebook.com/groups/taiwanstartupjobs/'}},
  {{name: 'Threads 求職標籤 #台灣求職', url: 'https://www.threads.net/search?q=%E5%8F%B0%E7%81%A3%E6%B1%82%E8%81%B7'}},
  {{name: 'Threads DevOps 招募', url: 'https://www.threads.net/search?q=devops%20%E6%8B%9B%E5%8B%9F'}},
];
function openFBGroups() {{
  const m = document.getElementById('more-menu');
  if (m) m.style.display = 'none';
  // Show modal with group buttons
  let html = '<div style="position:fixed;inset:0;background:rgba(0,0,0,0.5);z-index:1000;display:flex;align-items:center;justify-content:center" onclick="this.remove()">';
  html += '<div style="background:#fff;border-radius:10px;padding:24px;max-width:600px;width:90%;max-height:80vh;overflow:auto" onclick="event.stopPropagation()">';
  html += '<h3 style="margin:0 0 14px;color:#1877f2">📘 FB 社團 / Threads — 隱藏職缺 + 內推</h3>';
  html += '<p style="font-size:12px;color:#666;margin:0 0 14px">這些社團常有 104/LinkedIn 上看不到的職缺、內推機會、薪資情報。點開後在瀏覽器中搜尋 keyword (DevOps/SRE/招募 hiring) 自己過濾。</p>';
  for (const g of FB_GROUPS) {{
    html += `<a href="${{g.url}}" target="_blank" style="display:block;padding:10px 14px;margin:5px 0;background:#f5f7fb;border-radius:6px;text-decoration:none;color:#1877f2;border:1px solid #d0d7de">🔗 ${{g.name}}</a>`;
  }}
  html += '<div style="margin-top:14px;font-size:11px;color:#888;text-align:center">💡 提示：FB 社團需登入後才能看內容。Threads 不需要</div>';
  html += '<button onclick="this.parentElement.parentElement.remove()" style="margin-top:14px;width:100%;padding:10px;background:#eee;border:none;border-radius:6px;cursor:pointer">關閉</button>';
  html += '</div></div>';
  const div = document.createElement('div');
  div.innerHTML = html;
  document.body.appendChild(div.firstChild);
}}

// Close popovers on outside click
document.addEventListener('click', function(e) {{
  const target = e.target;
  const p = document.getElementById('strict-panel');
  const m = document.getElementById('more-menu');
  const sBtn = document.getElementById('strict-toggle');
  const mBtn = document.getElementById('more-btn');
  if (p && p.style.display === 'block' && !p.contains(target) && target !== sBtn && !sBtn.contains(target)) {{
    p.style.display = 'none';
  }}
  if (m && m.style.display === 'block' && !m.contains(target) && target !== mBtn && !mBtn.contains(target)) {{
    m.style.display = 'none';
  }}
}});

function updateStrictBadge() {{
  const ids = ['cb-salary','cb-tw','cb-no-senior','cb-no-live','cb-no-fit','cb-known','cb-foreign','cb-no-sr'];
  const n = ids.filter(id => {{
    const el = document.getElementById(id);
    return el && el.checked;
  }}).length;
  const b = document.getElementById('strict-badge');
  if (b) b.textContent = `${{n}} ON`;
  // Visual cue: if all 6 main filters off, badge turns gray
  const btn = document.getElementById('strict-toggle');
  if (btn) {{
    if (n >= 6) {{
      btn.style.background = '#eaf3ff';
      btn.style.borderColor = '#93c5fd';
      btn.style.color = '#1a4d80';
    }} else if (n >= 3) {{
      btn.style.background = '#fff8d5';
      btn.style.borderColor = '#e6cf6b';
      btn.style.color = '#7c5b00';
    }} else {{
      btn.style.background = '#fee';
      btn.style.borderColor = '#d99';
      btn.style.color = '#a00';
    }}
  }}
}}

function applyFilter() {{
  const q       = document.getElementById('search').value.toLowerCase();
  const src     = document.getElementById('source-filter').value;
  const dateF   = document.getElementById('date-filter').value;
  const onlySal = document.getElementById('cb-salary').checked;
  const workType = document.getElementById('work-type') ? document.getElementById('work-type').value : '';
  const onlyFor = document.getElementById('cb-foreign').checked;
  const onlyTW  = document.getElementById('cb-tw') ? document.getElementById('cb-tw').checked : false;
  const noSenior = document.getElementById('cb-no-senior') ? document.getElementById('cb-no-senior').checked : false;
  const noSr     = document.getElementById('cb-no-sr') ? document.getElementById('cb-no-sr').checked : false;
  const noFit    = document.getElementById('cb-no-fit') ? document.getElementById('cb-no-fit').checked : false;
  const onlyKnown = document.getElementById('cb-known') ? document.getElementById('cb-known').checked : false;
  const minMatch = parseInt(document.getElementById('min-match') ? document.getElementById('min-match').value : 0) || 0;

  const noLive  = document.getElementById('cb-no-live').checked;
  const sf      = document.getElementById('status-filter').value;

  const filtered = allJobs.filter(j => {{
    // "Only Hidden" mode overrides the default hide-exclusion
    if (sf === 'hidden') {{
      if (j.status !== 'hidden') return false;
    }} else {{
      if (!showHidden && j.status === 'hidden') return false;
      if (sf && (j.status || 'new') !== sf) return false;
    }}
    if (src && j.source !== src) return false;
    if (workType === 'remote' && !j.is_remote && !/\\bremote\\b|anywhere|worldwide|global/.test((j.location||'').toLowerCase())) return false;
    if (workType === 'onsite' && !isOnsiteOnly(j)) return false;
    if (workType === 'hybrid' && !isHybrid(j)) return false;
    if (onlyFor && !j.is_foreign) return false;
    if (onlyTW  && !isTaiwanFriendly(j)) return false;
    if (noSenior && isTooSenior(j)) return false;
    if (noSr && isSeniorRole(j)) return false;
    if (noFit && isNoFitCompany(j.company)) return false;
    // 只看知名/上市櫃/外商：external (is_foreign) OR matches whitelist
    if (onlyKnown && !j.is_foreign && !isKnownCompany(j.company)) return false;
    if (minMatch > 0 && matchScore(j) < minMatch) return false;
    if (noLive && j.reviews && j.reviews.has_live) return false;
    if (onlySal) {{
      // Pass if known min OR max ≥100w (lowered from 120w; user-target).
      const known = (j.salary_min_twd || j.salary_max_twd);
      if (known) {{
        const ok = (j.salary_min_twd && j.salary_min_twd >= 1000000)
                || (j.salary_max_twd && j.salary_max_twd >= 1000000);
        if (!ok) return false;
      }}
    }}
    // Pipeline magic: show only applied/interviewing/offer
    if (q === '__pipeline__') {{
      if (!['applied','interviewing','offer'].includes(j.status)) return false;
    }} else if (q && !(j.title + ' ' + j.company + ' ' + j.location + ' ' + (j.note||'')).toLowerCase().includes(q)) {{
      return false;
    }}
    // Date filter: only show jobs first_seen within N days
    if (dateF && j.first_seen) {{
      const days = (Date.now() - new Date(j.first_seen).getTime()) / 86400000;
      if (days > parseInt(dateF)) return false;
    }}
    // Tag chips: AND-match — each active chip's regex must hit title or desc
    if (activeTags.length) {{
      const hay = ((j.title || '') + ' ' + (j.description || '') +
                   ' ' + (j.tags || '')).toLowerCase();
      if (!activeTags.every(pat => new RegExp(pat, 'i').test(hay))) return false;
    }}
    return true;
  }});

  // Filter-status banner: count active filters + show "Clear all" button
  const activeCount = [
    q, src, dateF, sf, onlySal, workType, onlyFor, onlyTW, noLive, noSenior, noSr,
    noFit, onlyKnown, (minMatch > 0 ? 'min' : ''), ...activeTags,
  ].filter(x => x).length;
  const fs = document.getElementById('filter-status');
  const clearBtn = document.getElementById('clear-filter-btn');
  if (activeCount > 0) {{
    fs.style.display = 'block';
    fs.textContent = `${{activeCount}} filters active · showing ${{filtered.length}} / ${{allJobs.length}} jobs`;
    clearBtn.style.display = 'inline-block';
  }} else {{
    fs.style.display = 'none';
    clearBtn.style.display = 'none';
  }}

  renderJobs(filtered);
}}

function updateTagChipCounts() {{
  // Compute count of jobs matching each chip's regex (among non-hidden)
  const haystacks = allJobs.filter(j => j.status !== 'hidden').map(j =>
    ((j.title || '') + ' ' + (j.description || '') + ' ' + (j.tags || '')).toLowerCase()
  );
  document.querySelectorAll('.tchip').forEach(b => {{
    const pat = b.dataset.tag;
    let n = 0;
    try {{
      const re = new RegExp(pat, 'i');
      for (const h of haystacks) if (re.test(h)) n++;
    }} catch(e) {{}}
    const span = b.querySelector('.tchip-n');
    if (span) span.textContent = n > 0 ? `(${{n}})` : '';
  }});
}}

function renderTodaysPicks() {{
  const el = document.getElementById('todays-picks');
  if (!el) return;
  // Unapplied = not hidden/applied/rejected; not solution arch (Tier D)
  // PLUS apply all the strict filters: TW-friendly, ≥100w, non-senior, no live coding, known company, no-fit company
  const unapplied = allJobs.filter(j => {{
    if (['hidden','applied','rejected'].includes(j.status)) return false;
    if (SOLUTION_ARCH_RE.test(j.title || '')) return false;
    if (!isTaiwanFriendly(j)) return false;
    if (isTooSenior(j)) return false;
    if (j.reviews && j.reviews.has_live) return false;
    if (isNoFitCompany(j.company)) return false;
    if (!j.is_foreign && !isKnownCompany(j.company)) return false;
    // Salary: if parsed, require ≥100w
    const known = (j.salary_min_twd || j.salary_max_twd);
    if (known) {{
      const ok = (j.salary_min_twd && j.salary_min_twd >= 1000000)
              || (j.salary_max_twd && j.salary_max_twd >= 1000000);
      if (!ok) return false;
    }}
    return true;
  }});
  // Sort by match score desc
  const ranked = unapplied
    .map(j => ({{j, score: matchScore(j)}}))
    .filter(x => x.score >= 40)
    .sort((a, b) => b.score - a.score)
    .slice(0, 10);
  if (!ranked.length) {{
    el.style.display = 'none';
    return;
  }}
  el.style.display = 'block';
  el.innerHTML = `
    <h3>🎯 Today's Picks <span style="font-size:11px;color:#888;font-weight:400">- Top 10 未投高分 jobs</span>
      <div class="pick-actions">
        <button class="ctrl-btn" onclick="openAllPicks()" style="background:#0066cc;color:#fff;font-size:11px;padding:5px 11px">⤴ 全部開新分頁 (10)</button>
        <button class="ctrl-btn" onclick="document.getElementById('todays-picks').style.display='none'" style="background:#eee;color:#555;font-size:11px;padding:5px 9px">✕</button>
      </div>
    </h3>
    <div class="pick-list">
      ${{ranked.map(x => {{
        const remote = x.j.is_remote ? '🌐' : '';
        const foreign = x.j.is_foreign ? '🌍' : '';
        return `<div class="pick-item" onclick="window.open('${{esc(x.j.url)}}', '_blank')">
          <span class="pick-score">⚡${{x.score}}%</span>
          <a class="pick-title" href="${{esc(x.j.url)}}" target="_blank" onclick="event.stopPropagation()">${{esc(x.j.title)}}</a>
          <span class="pick-co">${{esc(x.j.company)}}</span>
          <span class="pick-src">${{foreign}}${{remote}} ${{esc(x.j.source)}}</span>
          <button class="pick-apply" onclick="event.stopPropagation();setStatus('${{x.j.id}}','applied');this.textContent='✓ Applied'">📤 Applied</button>
        </div>`;
      }}).join('')}}
    </div>
    <div style="margin-top:8px;font-size:11px;color:#888;">💡 提示：點 row 中央開原 job 頁、右邊按鈕直接標 applied、左上批次開 10 個</div>`;
  // Remember dismissed state
  if (localStorage.getItem('jobfinder_picks_dismissed_at') === new Date().toDateString()) {{
    el.style.display = 'none';
  }}
}}

// ── Search menu (one-click "search 心得 in browser") ───────────
function showSearchMenu(e, companyEncoded) {{
  e.stopPropagation();
  // Remove existing menu
  const existing = document.getElementById('search-menu');
  if (existing) existing.remove();
  const company = decodeURIComponent(companyEncoded);
  const co_enc = encodeURIComponent(company);
  const co_face = encodeURIComponent(company + ' 面試');
  const co_review = encodeURIComponent(company + ' 面試 心得');
  const co_eng = encodeURIComponent(company + ' interview review');
  const menu = document.createElement('div');
  menu.id = 'search-menu';
  menu.innerHTML = `
    <div class="sm-title">🔍 在瀏覽器搜「${{company.slice(0, 30)}}」</div>
    <a href="https://www.dcard.tw/search?query=${{co_face}}&forum=work" target="_blank">📱 Dcard 工作板</a>
    <a href="https://www.dcard.tw/search/posts?query=${{co_face}}" target="_blank">📱 Dcard 全站</a>
    <a href="https://www.ptt.cc/bbs/Soft_Job/search?q=${{co_enc}}" target="_blank">📜 PTT Soft_Job</a>
    <a href="https://www.ptt.cc/bbs/Tech_Job/search?q=${{co_enc}}" target="_blank">📜 PTT Tech_Job</a>
    <a href="https://www.glassdoor.com/Search/results.htm?keyword=${{co_enc}}" target="_blank">🏢 Glassdoor</a>
    <a href="https://www.levels.fyi/companies?searchText=${{co_enc}}" target="_blank">💰 Levels.fyi 薪資</a>
    <a href="https://www.google.com/search?q=${{co_review}}" target="_blank">🔍 Google 中文</a>
    <a href="https://www.google.com/search?q=${{co_eng}}" target="_blank">🔍 Google 英文</a>
    <a href="https://medium.com/search?q=${{co_face}}" target="_blank">✍️ Medium</a>
    <a href="https://vocus.cc/search/${{co_face}}" target="_blank">📝 方格子 vocus</a>
    <a href="https://www.linkedin.com/search/results/all/?keywords=${{co_enc}}" target="_blank">💼 LinkedIn 公司頁</a>
    <a href="https://www.youtube.com/results?search_query=${{co_review}}" target="_blank">📺 YouTube</a>
  `;
  document.body.appendChild(menu);
  // Position near click
  const rect = e.target.getBoundingClientRect();
  menu.style.left = Math.max(8, rect.left - 150) + 'px';
  menu.style.top = (rect.bottom + 6) + 'px';
  // Close on outside click
  setTimeout(() => {{
    document.addEventListener('click', function close(ev) {{
      if (!menu.contains(ev.target)) {{
        menu.remove();
        document.removeEventListener('click', close);
      }}
    }});
  }}, 0);
}}

function openAllPicks() {{
  const links = Array.from(document.querySelectorAll('#todays-picks .pick-title'));
  if (!confirm(`要開 ${{links.length}} 個分頁嗎？`)) return;
  links.forEach((a, i) => setTimeout(() => window.open(a.href, '_blank'), i * 200));
}}

function renderDashboard(jobs) {{
  const dash = document.getElementById('dashboard');
  const tiers = [0,0,0,0,0];
  let nApplied=0, nInterv=0, nOffer=0, nRejected=0, nStarred=0, nHidden=0, nNew=0;
  // Across ALL jobs (not just filtered) for accurate response-rate stats
  allJobs.forEach(j => {{
    if (j.status === 'applied') nApplied++;
    else if (j.status === 'interviewing') nInterv++;
    else if (j.status === 'offer') nOffer++;
    else if (j.status === 'rejected') nRejected++;
    else if (j.status === 'starred') nStarred++;
    else if (j.status === 'hidden') nHidden++;
  }});
  // Filter-set counts (tier breakdown of currently-visible jobs)
  jobs.forEach(j => {{
    tiers[tierOf(j)]++;
    if (isNew(j)) nNew++;
  }});
  // Pipeline math: applied means "submitted", interview = got call, offer = got offer
  const submitted = nApplied + nInterv + nOffer + nRejected;
  const responseRate = submitted > 0
    ? Math.round(100 * (nInterv + nOffer + nRejected) / submitted)
    : 0;
  const interviewRate = submitted > 0
    ? Math.round(100 * (nInterv + nOffer) / submitted) : 0;
  const offerRate = submitted > 0
    ? Math.round(100 * nOffer / submitted) : 0;

  const cards = [
    {{lbl: 'Tier A 外商', n: tiers[0], cls: 'dash-A'}},
    {{lbl: 'Tier B 台灣', n: tiers[1], cls: 'dash-B'}},
    {{lbl: 'Tier C SWE+Infra', n: tiers[2], cls: 'dash-C'}},
    {{lbl: 'Tier D Solution Arch', n: tiers[3], cls: 'dash-D'}},
    {{lbl: 'Tier E SG onsite', n: tiers[4], cls: 'dash-E'}},
    {{lbl: '⭐ Starred', n: nStarred, cls: ''}},
    {{lbl: '🆕 NEW (本期)', n: nNew, cls: ''}},
    {{lbl: '📤 Applied', n: nApplied, cls: ''}},
    {{lbl: '🎤 Interviewing', n: nInterv, cls: ''}},
    {{lbl: '🎯 Offer', n: nOffer, cls: ''}},
    {{lbl: '❌ Rejected', n: nRejected, cls: ''}},
    {{lbl: '🙈 Hidden', n: nHidden, cls: ''}},
  ];
  let html = cards.map(c =>
    `<div class="dash-card ${{c.cls}}"><b>${{c.n}}</b>${{c.lbl}}</div>`
  ).join('');
  // Apply funnel chip — only show if there's pipeline data
  if (submitted > 0) {{
    html += `<div class="dash-card pipe-chip" title="已投 ${{submitted}} 個 · 有回應 ${{nInterv+nOffer+nRejected}} (${{responseRate}}%) · 進面試 ${{nInterv+nOffer}} (${{interviewRate}}%) · 拿到 offer ${{nOffer}} (${{offerRate}}%)">
      <b>${{responseRate}}%/${{interviewRate}}%/${{offerRate}}%</b>回覆/面試/offer 率
    </div>`;
  }}
  // Per-source count chips — color-coded by health (green=plenty, yellow=few, red=zero)
  const srcCounts = {{}};
  allJobs.forEach(j => {{
    srcCounts[j.source] = (srcCounts[j.source] || 0) + 1;
  }});
  Object.entries(srcCounts).sort((a,b) => b[1]-a[1]).forEach(([s, n]) => {{
    let cls = 'dash-card';
    let title = `${{n}} jobs from ${{s}} (點選只看)`;
    if (n === 0) {{ cls += ''; title += ' — ⚠ 抓到 0 個，可能 API 失效'; }}
    else if (n < 5) {{ title += ' — 抓到較少，注意 API'; }}
    html += `<div class="${{cls}}" title="${{title}}"
                  style="cursor:pointer${{n<5?';opacity:.65':''}}"
                  onclick="document.getElementById('source-filter').value='${{s}}';applyFilter()">
      <b>${{n}}</b>${{s}}
    </div>`;
  }});
  dash.innerHTML = html;
}}

function applySort(jobs, mode) {{
  switch (mode) {{
    case 'match_desc': return jobs.sort((a,b) => matchScore(b) - matchScore(a));
    case 'salary_desc': return jobs.sort((a,b) =>
      (b.salary_max_twd || b.salary_min_twd || 0) -
      (a.salary_max_twd || a.salary_min_twd || 0));
    case 'salary_asc': return jobs.sort((a,b) =>
      (a.salary_min_twd || a.salary_max_twd || 1e12) -
      (b.salary_min_twd || b.salary_max_twd || 1e12));
    case 'date_desc': return jobs.sort((a,b) =>
      (b.first_seen||'').localeCompare(a.first_seen||''));
    case 'date_asc': return jobs.sort((a,b) =>
      (a.first_seen||'').localeCompare(b.first_seen||''));
    case 'company': return jobs.sort((a,b) =>
      (a.company||'').localeCompare(b.company||''));
    default: return jobs;
  }}
}}

function toggleSelect(id, checked) {{
  if (checked) selectedIds.add(id);
  else         selectedIds.delete(id);
  const n = selectedIds.size;
  document.getElementById('bulk-bar').style.display = n > 0 ? 'flex' : 'none';
  document.getElementById('bulk-count').textContent = `${{n}} selected`;
}}

function bulkClear() {{
  selectedIds.clear();
  document.querySelectorAll('.sel-cb').forEach(c => c.checked = false);
  document.getElementById('bulk-bar').style.display = 'none';
}}

async function bulkAction(status) {{
  const ids = Array.from(selectedIds);
  if (!ids.length) return;
  if (!confirm(`對 ${{ids.length}} 個 jobs 設為「${{status}}」？`)) return;
  for (const id of ids) {{
    try {{
      await fetch(`/api/job/${{id}}/status`, {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{status}}),
      }});
      const j = allJobs.find(x => x.id === id);
      if (j) j.status = status;
    }} catch(e) {{}}
  }}
  bulkClear();
  applyFilter();
  showToast(`✅ 已設 ${{ids.length}} 個為 ${{status}}`);
}}

async function bulkSnooze(days) {{
  const ids = Array.from(selectedIds);
  if (!ids.length) return;
  if (!confirm(`對 ${{ids.length}} 個 jobs snooze ${{days}} 天？`)) return;
  for (const id of ids) {{
    try {{
      await fetch(`/api/job/${{id}}/snooze`, {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{days}}),
      }});
      const j = allJobs.find(x => x.id === id);
      if (j) j.status = 'hidden';
    }} catch(e) {{}}
  }}
  bulkClear();
  applyFilter();
  showToast(`✅ ${{ids.length}} 個 snoozed ${{days}} 天`);
}}

async function loadUserKeywords() {{
  try {{
    const r = await fetch('/api/settings');
    const s = await r.json();
    userKeywords.titleKws = s.title_keywords || [];
    userKeywords.jdKws    = s.jd_keywords || [];
    userKeywords.noFit    = (s.no_fit_companies || []).map(x => (x || '').toLowerCase());
    userKeywords.skip     = (s.skip_companies   || []).map(x => (x || '').toLowerCase());
    // Tokenize resume → extract tech terms for match scoring
    const resume = (s.resume_text || '').toLowerCase();
    const VOCAB = [
      'kubernetes','k8s','docker','containerd','helm','istio','linkerd','consul',
      'terraform','ansible','pulumi','cloudformation','puppet','chef','saltstack',
      'aws','gcp','azure','ec2','eks','gke','aks','lambda','s3','iam','vpc','rds',
      'ci/cd','jenkins','github actions','gitlab ci','argocd','flux','tekton',
      'circleci','spinnaker','prometheus','grafana','datadog','splunk','elk',
      'opentelemetry','observability','python','golang','rust','java','typescript',
      'bash','shell','sql','postgresql','mysql','redis','mongodb','elasticsearch',
      'kafka','rabbitmq','git','linux','networking','nginx','envoy',
      'sre','devops','platform','infrastructure','automation','reliability',
      'monitoring','sla','slo','sli','cloud native','microservices','serverless',
      'iac','gitops','react','vue','angular','node.js','django','flask',
    ];
    userKeywords.resumeKws = VOCAB.filter(v => resume.includes(v));
  }} catch(e) {{}}
}}

// ── Filter presets ────────────────────────────────────────────
function _readFilterPresets() {{
  try {{
    return JSON.parse(localStorage.getItem(FILTER_PRESETS_KEY) || '{{}}');
  }} catch(e) {{ return {{}}; }}
}}
function _writeFilterPresets(obj) {{
  localStorage.setItem(FILTER_PRESETS_KEY, JSON.stringify(obj));
}}

function refreshFilterPresetDropdown() {{
  const sel = document.getElementById('filter-presets');
  if (!sel) return;
  const presets = _readFilterPresets();
  const names = Object.keys(presets).sort();
  sel.innerHTML = `<option value="">📌 Filter Presets...</option>`
    + names.map(n => `<option value="${{n}}">▶ ${{n}}</option>`).join('')
    + names.map(n => `<option value="__DEL__${{n}}">🗑 刪除 "${{n}}"</option>`).join('');
}}

function saveFilterPreset() {{
  const name = prompt('Preset 名稱：(例如「外商Tier A 高薪」)');
  if (!name) return;
  const preset = {{
    q: document.getElementById('search').value,
    src: document.getElementById('source-filter').value,
    dateF: document.getElementById('date-filter').value,
    sf: document.getElementById('status-filter').value,
    sortBy: document.getElementById('sort-by').value,
    onlySal: document.getElementById('cb-salary').checked,
    workType: document.getElementById('work-type') ? document.getElementById('work-type').value : '',
    onlyFor: document.getElementById('cb-foreign').checked,
    noLive: document.getElementById('cb-no-live').checked,
    group: document.getElementById('cb-group').checked,
    activeTags: activeTags.slice(),
  }};
  const all = _readFilterPresets();
  all[name] = preset;
  _writeFilterPresets(all);
  refreshFilterPresetDropdown();
  showToast(`✅ 已存 preset「${{name}}」`);
}}

function loadFilterPreset(name) {{
  if (!name) return;
  if (name.startsWith('__DEL__')) {{
    const real = name.replace('__DEL__', '');
    const all = _readFilterPresets();
    delete all[real];
    _writeFilterPresets(all);
    refreshFilterPresetDropdown();
    showToast(`已刪除「${{real}}」`);
    return;
  }}
  const p = (_readFilterPresets())[name];
  if (!p) return;
  document.getElementById('search').value        = p.q || '';
  document.getElementById('source-filter').value = p.src || '';
  document.getElementById('date-filter').value   = p.dateF || '';
  document.getElementById('status-filter').value = p.sf || '';
  document.getElementById('sort-by').value       = p.sortBy || 'default';
  document.getElementById('cb-salary').checked   = !!p.onlySal;
  if (document.getElementById('work-type')) document.getElementById('work-type').value = p.workType || '';
  document.getElementById('cb-foreign').checked  = !!p.onlyFor;
  document.getElementById('cb-no-live').checked  = !!p.noLive;
  document.getElementById('cb-group').checked    = !!p.group;
  document.querySelectorAll('.tchip').forEach(b => {{
    b.classList.toggle('on', (p.activeTags || []).includes(b.dataset.tag));
  }});
  activeTags = (p.activeTags || []).slice();
  applyFilter();
  showToast(`✅ 已套用「${{name}}」`);
}}

// ── Per-job timeline ───────────────────────────────────────────
async function showTimeline(jobId, container) {{
  try {{
    const r = await fetch(`/api/job/${{jobId}}/history`);
    const events = await r.json();
    if (!events.length) {{
      container.innerHTML = '<div style="color:#888;font-size:11px">尚無狀態變更紀錄</div>';
      return;
    }}
    container.innerHTML = '<div style="font-size:11px;color:#888;margin-bottom:4px">🕒 狀態變更紀錄:</div>'
      + events.map(e =>
        `<div style="font-size:12px;color:#444">→ <b>${{e.status}}</b> <span style="color:#888">at ${{e.changed_at}}</span></div>`
      ).join('');
  }} catch(e) {{}}
}}

function renderJobs(jobs) {{
  renderDashboard(jobs);
  const wrap = document.getElementById('table-wrap');
  document.getElementById('empty').style.display = jobs.length ? 'none' : 'block';
  if (!jobs.length) {{ wrap.innerHTML = ''; return; }}
  setTimeout(bindHeaderSorts, 0);

  const sortMode = document.getElementById('sort-by').value;
  const grpMode  = document.getElementById('cb-group').checked;

  if (sortMode !== 'default') {{
    // Flat sort, no tier grouping
    const sorted = applySort(jobs.slice(), sortMode);
    wrap.innerHTML = `<table>
      <thead><tr>
        <th class="sortable" data-sort="company">職缺</th>
        <th class="sortable" data-sort="company">公司</th>
        <th>地點</th>
        <th class="sortable" data-sort="salary">薪水<span class="sort-indicator">↕</span></th>
        <th class="sortable" data-sort="date">首見<span class="sort-indicator">↕</span></th>
        <th>動作 / 心得</th>
      </tr></thead>
      <tbody id="tbody-flat"></tbody></table>`;
    const tbody = document.getElementById('tbody-flat');
    renderRows(sorted, tbody, grpMode);
    return;
  }}

  // Default: group by tier
  const tiers = [[], [], [], [], []];
  jobs.forEach(j => tiers[tierOf(j)].push(j));

  let html = '';
  tiers.forEach((tier, ti) => {{
    if (!tier.length) return;
    const c = TIER_COLORS[ti];
    const isCol = collapsedTiers.has(ti);
    html += `<div class="tier-hdr" style="background:${{c.bg}};color:${{c.fg}};cursor:pointer" onclick="toggleTier(${{ti}})">
      ${{isCol?'▶':'▼'}} ${{TIER_LABELS[ti]}} &nbsp;(${{tier.length}})
    </div>`;
    if (!isCol) {{
      html += `<table>
      <thead><tr>
        <th class="sortable" data-sort="company">職缺</th>
        <th class="sortable" data-sort="company">公司</th>
        <th>地點</th>
        <th class="sortable" data-sort="salary">薪水<span class="sort-indicator">↕</span></th>
        <th class="sortable" data-sort="date">首見<span class="sort-indicator">↕</span></th>
        <th>動作 / 心得</th>
      </tr></thead>
      <tbody id="tbody-${{ti}}"></tbody>
      </table>`;
    }}
  }});
  wrap.innerHTML = html;

  tiers.forEach((tier, ti) => {{
    if (!tier.length || collapsedTiers.has(ti)) return;
    const tbody = document.getElementById(`tbody-${{ti}}`);
    if (ti === 1) {{
      tier.sort(withinTierSort);
    }} else {{
      tier.sort((a,b) => (b.last_seen||'').localeCompare(a.last_seen||''));
    }}
    renderRows(tier, tbody, grpMode);
  }});
}}

function toggleTier(ti) {{
  if (collapsedTiers.has(ti)) collapsedTiers.delete(ti);
  else                        collapsedTiers.add(ti);
  localStorage.setItem('jobfinder_collapsed_tiers',
    JSON.stringify(Array.from(collapsedTiers)));
  applyFilter();
}}

const RENDER_CAP = 150;
const pageState = {{}};   // tbody-id → current renderedCount

function renderRows(jobs, tbody, group) {{
  pageState[tbody.id] = pageState[tbody.id] || RENDER_CAP;
  const cap = pageState[tbody.id];
  if (group) {{
    // Group by company
    const groups = {{}};
    jobs.forEach(j => {{
      const k = j.company || '(unknown)';
      (groups[k] = groups[k] || []).push(j);
    }});
    const sortedCos = Object.keys(groups).sort();
    let rendered = 0;
    for (const co of sortedCos) {{
      if (rendered >= cap) break;
      const list = groups[co];
      if (list.length === 1) {{
        tbody.appendChild(makeRow(list[0]));
        if (expandedIds.has(list[0].id)) tbody.appendChild(makeDetailRow(list[0]));
        rendered++;
      }} else {{
        const tr = document.createElement('tr');
        tr.className = 'jr group-hdr';
        tr.style.cursor = 'pointer';
        const isCol = collapsedCompanies.has(co);
        tr.innerHTML = `<td colspan="6" style="padding:6px 12px;background:#eef2f7;font-weight:600">
          ${{isCol?'▶':'▼'}} ${{esc(co)}} <span style="color:#888;font-size:11px">(${{list.length}} 個職缺)</span>
        </td>`;
        tr.onclick = () => {{
          if (collapsedCompanies.has(co)) collapsedCompanies.delete(co);
          else                            collapsedCompanies.add(co);
          applyFilter();
        }};
        tbody.appendChild(tr);
        rendered++;
        if (!isCol) {{
          for (const j of list) {{
            if (rendered >= cap) break;
            tbody.appendChild(makeRow(j));
            if (expandedIds.has(j.id)) tbody.appendChild(makeDetailRow(j));
            rendered++;
          }}
        }}
      }}
    }}
    // Add "Load more" if truncated
    const totalRows = jobs.length;
    if (rendered < totalRows) addLoadMore(tbody, totalRows - rendered);
  }} else {{
    const slice = jobs.slice(0, cap);
    slice.forEach(j => {{
      tbody.appendChild(makeRow(j));
      if (expandedIds.has(j.id)) tbody.appendChild(makeDetailRow(j));
    }});
    if (jobs.length > cap) addLoadMore(tbody, jobs.length - cap);
  }}
}}

function addLoadMore(tbody, remaining) {{
  const tr = document.createElement('tr');
  tr.className = 'load-more-row';
  tr.innerHTML = `<td colspan="6">⬇ 載入更多 (還有 ${{remaining}} 個) · 點擊或按 End</td>`;
  tr.onclick = () => {{
    pageState[tbody.id] = (pageState[tbody.id] || RENDER_CAP) + RENDER_CAP;
    applyFilter();
  }};
  tbody.appendChild(tr);
}}

function showSkeleton() {{
  const wrap = document.getElementById('table-wrap');
  let html = '<table><tbody>';
  for (let i = 0; i < 8; i++) {{
    html += `<tr class="skeleton-row">
      <td><div class="skeleton-bar" style="width:60%"></div></td>
      <td><div class="skeleton-bar" style="width:40%"></div></td>
      <td><div class="skeleton-bar" style="width:50%"></div></td>
      <td><div class="skeleton-bar" style="width:30%"></div></td>
      <td><div class="skeleton-bar" style="width:25%"></div></td>
      <td><div class="skeleton-bar" style="width:35%"></div></td>
    </tr>`;
  }}
  html += '</tbody></table>';
  wrap.innerHTML = html;
}}

async function loadJobs() {{
  document.getElementById('loading').style.display = 'none';
  showSkeleton();
  try {{
    const res = await fetch('/api/jobs?include_hidden=1');
    allJobs = await res.json();
    updateStats();
    updateTagChipCounts();
    applyFilter();
  }} catch(e) {{
    showToast('Failed to load jobs: ' + e.message);
  }} finally {{
    document.getElementById('loading').style.display = 'none';
  }}
}}

function updateStats() {{
  const vis  = allJobs.filter(j => j.status !== 'hidden').length;
  const star = allJobs.filter(j => j.status === 'starred').length;
  const hidn = allJobs.filter(j => j.status === 'hidden').length;
  document.getElementById('stats-bar').textContent =
    `${{vis}} visible · ${{star}} starred · ${{hidn}} hidden`;
}}

function toggleShowHidden() {{
  showHidden = !showHidden;
  const btn = document.getElementById('show-hidden-btn');
  btn.classList.toggle('active', showHidden);
  btn.textContent = showHidden ? '👁 Hide Hidden' : 'Show Hidden';
  loadJobs();
}}

async function patchStatus(id, status) {{
  await fetch(`/api/job/${{id}}/status`, {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{status}}),
  }});
  const j = allJobs.find(x => x.id === id);
  if (j) j.status = status;
  // Visual flash for feedback
  if (status === 'applied' || status === 'rejected' || status === 'starred') {{
    flashRow(id, status);
  }}
  updateStats();
  applyFilter();
}}

async function toggleStar(id) {{
  const j = allJobs.find(x => x.id === id);
  await patchStatus(id, j && j.status === 'starred' ? 'new' : 'starred');
}}

async function hideJob(id) {{
  await patchStatus(id, 'hidden');
  showToast('已隱藏。用 status filter「🙈 只看 Hidden」找回。');
}}

async function unhideJob(id) {{
  await patchStatus(id, 'new');
  showToast('已取消隱藏。');
}}

async function markApplied(id) {{
  await patchStatus(id, 'applied');
  showToast('Marked as applied!');
}}

async function setStatus(id, status) {{
  await patchStatus(id, status);
  showToast(`Status: ${{status}}`);
}}

let activeTags = [];   // list of regex patterns from chips
function toggleTag(btn) {{
  btn.classList.toggle('on');
  activeTags = Array.from(document.querySelectorAll('.tchip.on'))
                    .map(b => b.dataset.tag);
  applyFilter();
}}

async function fetchReviews() {{
  const btn = document.getElementById('reviews-btn');
  btn.disabled = true; btn.textContent = '⏳ 抓中...';
  try {{
    const res = await fetch('/api/reviews/refresh', {{
      method: 'POST',
      headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify({{only_missing: true}}),
    }});
    const d = await res.json();
    if (d.status === 'already_running') {{
      showToast('已經在抓了…');
    }} else {{
      showToast('開始抓心得（背景）...');
    }}
  }} catch(e) {{
    showToast('錯誤: ' + e.message);
    btn.disabled = false; btn.textContent = '📝 抓心得';
    return;
  }}
  // Poll progress every 2s
  const poll = setInterval(async () => {{
    try {{
      const r = await fetch('/api/reviews/refresh');
      const s = await r.json();
      const stats = document.getElementById('stats-bar');
      if (s.running) {{
        const pct = s.total ? Math.round(100 * s.done / s.total) : 0;
        btn.textContent = `📝 ${{s.done}}/${{s.total}} (${{pct}}%)`;
        if (stats) stats.textContent = `📝 抓心得中... ${{s.done}}/${{s.total}}`;
      }} else {{
        clearInterval(poll);
        btn.disabled = false; btn.textContent = '📝 抓心得';
        showToast(`✅ 完成 · ${{s.with_links}} 家有心得`);
        loadJobs();
      }}
    }} catch(e) {{}}
  }}, 2000);
}}

async function fetchLatest() {{
  const btn = document.getElementById('refresh-btn');
  btn.textContent = '⏳ Fetching…';
  btn.disabled = true;

  try {{
    const res = await fetch('/api/refresh', {{method: 'POST'}});
    const data = await res.json();
    if (data.status === 'already_running') {{
      showToast('Fetch already in progress…');
    }} else {{
      showToast('Fetching in background…');
    }}
  }} catch(e) {{
    showToast('Error: ' + e.message);
    btn.textContent = '🔄 Fetch Latest';
    btn.disabled = false;
    return;
  }}

  // Poll until done
  pollInterval = setInterval(async () => {{
    try {{
      const r = await fetch('/api/refresh');
      const s = await r.json();
      if (!s.running) {{
        clearInterval(pollInterval);
        btn.textContent = '🔄 Fetch Latest';
        btn.disabled = false;
        showToast(`Done! ${{s.last_found}} new jobs matched.`);
        loadJobs();
      }}
    }} catch(e) {{ /* ignore poll errors */ }}
  }}, 2500);
}}

function showToast(msg) {{
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.style.opacity = 1;
  setTimeout(() => t.style.opacity = 0, 3500);
}}

function clearAllFilters() {{
  document.getElementById('search').value = '';
  document.getElementById('source-filter').value = '';
  document.getElementById('date-filter').value = '';
  document.getElementById('status-filter').value = '';
  document.getElementById('sort-by').value = 'match_desc';
  if (document.getElementById('min-match')) document.getElementById('min-match').value = 0;
  if (document.getElementById('work-type')) document.getElementById('work-type').value = '';
  ['cb-salary','cb-foreign','cb-tw','cb-no-live','cb-no-senior','cb-no-sr','cb-no-fit','cb-known','cb-group'].forEach(id => {{
    const el = document.getElementById(id);
    if (el) el.checked = false;
  }});
  document.querySelectorAll('.tchip.on').forEach(b => b.classList.remove('on'));
  activeTags = [];
  applyFilter();
  showToast('已清除所有 filter');
}}

function exportCSV() {{
  const q       = document.getElementById('search').value.toLowerCase();
  const src     = document.getElementById('source-filter').value;
  // Use the same filter logic by re-applying briefly — but it's already applied to DOM.
  // For CSV, grab from allJobs with same predicate as applyFilter (keep simple: re-filter).
  const dateF   = document.getElementById('date-filter').value;
  const onlySal = document.getElementById('cb-salary').checked;
  const workType = document.getElementById('work-type') ? document.getElementById('work-type').value : '';
  const onlyFor = document.getElementById('cb-foreign').checked;
  const onlyTW  = document.getElementById('cb-tw') ? document.getElementById('cb-tw').checked : false;
  const noSenior = document.getElementById('cb-no-senior') ? document.getElementById('cb-no-senior').checked : false;
  const noSr     = document.getElementById('cb-no-sr') ? document.getElementById('cb-no-sr').checked : false;
  const noFit    = document.getElementById('cb-no-fit') ? document.getElementById('cb-no-fit').checked : false;
  const onlyKnown = document.getElementById('cb-known') ? document.getElementById('cb-known').checked : false;
  const minMatch = parseInt(document.getElementById('min-match') ? document.getElementById('min-match').value : 0) || 0;
  const noLive  = document.getElementById('cb-no-live').checked;
  const sf      = document.getElementById('status-filter').value;
  const rows = allJobs.filter(j => {{
    if (sf === 'hidden') {{ if (j.status !== 'hidden') return false; }}
    else {{
      if (!showHidden && j.status === 'hidden') return false;
      if (sf && (j.status || 'new') !== sf) return false;
    }}
    if (src && j.source !== src) return false;
    if (workType === 'remote' && !j.is_remote && !/\\bremote\\b|anywhere|worldwide|global/.test((j.location||'').toLowerCase())) return false;
    if (workType === 'onsite' && !isOnsiteOnly(j)) return false;
    if (workType === 'hybrid' && !isHybrid(j)) return false;
    if (onlyFor && !j.is_foreign) return false;
    if (onlyTW  && !isTaiwanFriendly(j)) return false;
    if (noSenior && isTooSenior(j)) return false;
    if (noSr && isSeniorRole(j)) return false;
    if (noFit && isNoFitCompany(j.company)) return false;
    if (onlyKnown && !j.is_foreign && !isKnownCompany(j.company)) return false;
    if (minMatch > 0 && matchScore(j) < minMatch) return false;
    if (noLive && j.reviews && j.reviews.has_live) return false;
    if (onlySal) {{
      const known = (j.salary_min_twd || j.salary_max_twd);
      if (known && !((j.salary_min_twd && j.salary_min_twd >= 1000000) ||
                     (j.salary_max_twd && j.salary_max_twd >= 1000000))) return false;
    }}
    if (q && !(j.title + ' ' + j.company + ' ' + j.location + ' ' + (j.note||'')).toLowerCase().includes(q)) return false;
    if (dateF && j.first_seen) {{
      const days = (Date.now() - new Date(j.first_seen).getTime()) / 86400000;
      if (days > parseInt(dateF)) return false;
    }}
    if (activeTags.length) {{
      const hay = ((j.title || '') + ' ' + (j.description || '') + ' ' + (j.tags || '')).toLowerCase();
      if (!activeTags.every(pat => new RegExp(pat, 'i').test(hay))) return false;
    }}
    return true;
  }});
  const header = ['Tier','Source','Title','Company','Location','Salary','Min TWD','Max TWD','Status','First Seen','URL','Note','Live Coding'];
  const cells = rows.map(j => [
    'ABCDE'[tierOf(j)] || '?',
    j.source, j.title, j.company, j.location, j.salary,
    j.salary_min_twd || '', j.salary_max_twd || '',
    j.status || 'new', j.first_seen, j.url, j.note || '',
    (j.reviews && j.reviews.has_live) ? 'YES' : '',
  ]);
  const csv = [header, ...cells].map(row =>
    row.map(c => {{
      const s = String(c ?? '').replace(/"/g, '""');
      return /[",\\n]/.test(s) ? `"${{s}}"` : s;
    }}).join(',')
  ).join('\\n');
  const blob = new Blob(["\\uFEFF" + csv], {{type: 'text/csv;charset=utf-8'}});
  const url  = URL.createObjectURL(blob);
  const a    = document.createElement('a');
  const ts   = new Date().toISOString().slice(0, 10);
  a.href = url; a.download = `jobs_${{ts}}.csv`; a.click();
  URL.revokeObjectURL(url);
  showToast(`已匯出 ${{rows.length}} 個 jobs`);
}}

async function snoozeJob(id, days) {{
  await fetch(`/api/job/${{id}}/snooze`, {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{days: days}}),
  }});
  const j = allJobs.find(x => x.id === id);
  if (j) {{
    j.status = days > 0 ? 'hidden' : 'new';
    j.snoozed_until = days > 0
      ? new Date(Date.now() + days * 86400000).toISOString().slice(0, 10)
      : null;
  }}
  applyFilter();
  showToast(days > 0 ? `Snooze ${{days}} 天 — 到 ${{j.snoozed_until}} 自動回來` : '已取消 snooze');
}}

// ── Quick filter presets (one-click common combos) ────────────
function quickFilter(kind) {{
  // Toggle: if same preset already active, clear it
  const btn = event ? event.currentTarget : null;
  const wasOn = btn && btn.classList.contains('on');
  // Reset shared state
  document.getElementById('search').value = '';
  document.getElementById('source-filter').value = '';
  document.getElementById('date-filter').value = '';
  document.getElementById('status-filter').value = '';
  document.getElementById('sort-by').value = 'default';
  ['cb-salary','cb-foreign','cb-no-live','cb-group'].forEach(id =>
    document.getElementById(id).checked = false);
  if (document.getElementById('work-type')) document.getElementById('work-type').value = '';
  document.querySelectorAll('.tchip.on').forEach(b => b.classList.remove('on'));
  activeTags = [];
  document.querySelectorAll('.qfilter.on').forEach(b => b.classList.remove('on'));
  if (wasOn) {{ applyFilter(); return; }}   // toggle off
  if (btn) btn.classList.add('on');

  switch (kind) {{
    case 'new':
      document.getElementById('date-filter').value = '3';
      document.getElementById('sort-by').value = 'date_desc';
      break;
    case 'star':
      document.getElementById('status-filter').value = 'starred';
      break;
    case 'tier_a_high':
      document.getElementById('cb-foreign').checked = true;
      document.getElementById('cb-salary').checked = true;
      document.getElementById('sort-by').value = 'salary_desc';
      break;
    case 'high_match':
      document.getElementById('sort-by').value = 'match_desc';
      break;
    case 'remote_only':
      if (document.getElementById('work-type')) document.getElementById('work-type').value = 'remote';
      break;
    case 'today':
      document.getElementById('date-filter').value = '1';
      break;
    case 'pipeline':
      // Show only applied + interviewing + offer
      // (handled by special-case in applyFilter — set search to a magic token)
      document.getElementById('search').value = '__pipeline__';
      break;
  }}
  applyFilter();
}}

// ── Kanban view (drag-and-drop pipeline) ──────────────────────
const KANBAN_COLS = [
  {{key: 'new',          label: '🆕 New', desc: '未動作'}},
  {{key: 'starred',      label: '⭐ Starred', desc: '想關注'}},
  {{key: 'applied',      label: '📤 Applied', desc: '已投'}},
  {{key: 'interviewing', label: '🎤 Interviewing', desc: '面試中'}},
  {{key: 'offer',        label: '🎯 Offer', desc: 'Offer'}},
  {{key: 'rejected',     label: '❌ Rejected', desc: '被拒'}},
];

function toggleView() {{
  const kanban = document.body.classList.toggle('kanban-mode');
  const btn = document.getElementById('view-btn');
  btn.textContent = kanban ? '📊 Table' : '📋 Kanban';
  localStorage.setItem('jobfinder_view', kanban ? 'kanban' : 'table');
  if (kanban) renderKanban();
}}
if (localStorage.getItem('jobfinder_view') === 'kanban') {{
  setTimeout(() => {{
    document.body.classList.add('kanban-mode');
    const b = document.getElementById('view-btn');
    if (b) b.textContent = '📊 Table';
  }}, 0);
}}

function renderKanban() {{
  const kb = document.getElementById('kanban');
  if (!kb) return;
  // Build column scaffolding
  kb.innerHTML = KANBAN_COLS.map(c =>
    `<div class="kanban-col" data-status="${{c.key}}"
          ondragover="onKDragOver(event)"
          ondragleave="onKDragLeave(event)"
          ondrop="onKDrop(event,'${{c.key}}')">
      <h3>${{c.label}}<span class="cnt" id="kcnt-${{c.key}}">0</span></h3>
      <div class="kanban-list" id="klist-${{c.key}}"></div>
    </div>`
  ).join('');
  // Group jobs by status (only those passing current filter)
  const visible = applyFilterCore();
  const grouped = {{}};
  visible.forEach(j => {{
    const k = ['new','starred','applied','interviewing','offer','rejected'].includes(j.status) ? j.status : 'new';
    (grouped[k] = grouped[k] || []).push(j);
  }});
  KANBAN_COLS.forEach(c => {{
    const list = grouped[c.key] || [];
    document.getElementById('kcnt-' + c.key).textContent = list.length;
    const el = document.getElementById('klist-' + c.key);
    // Cap render to 50 per column for perf
    el.innerHTML = list.slice(0, 50).map(j => kanbanCard(j)).join('')
      + (list.length > 50 ? `<div style="text-align:center;color:#888;font-size:11px;padding:5px">+${{list.length - 50}} more...</div>` : '');
  }});
}}

function kanbanCard(j) {{
  const sal = (j.salary_min_twd && j.salary_min_twd >= 1000000) ||
              (j.salary_max_twd && j.salary_max_twd >= 1000000)
              ? '<span class="k-badge" style="background:#d4f5d8;color:#155724">💰</span>' : '';
  const liveWarn = j.reviews && j.reviews.has_live
    ? '<span class="k-badge" style="background:#ffd7d7;color:#a00">⚠</span>' : '';
  const remote = j.is_remote
    ? '<span class="k-badge" style="background:#cce5ff;color:#004085">🌐</span>' : '';
  return `<div class="kanban-card" draggable="true"
              ondragstart="onKDragStart(event,'${{j.id}}')"
              ondragend="onKDragEnd(event)">
    <div class="k-title"><a href="${{esc(j.url)}}" target="_blank">${{esc(j.title)}}</a></div>
    <div class="k-co">${{esc(j.company)}}</div>
    <div class="k-meta">
      ${{remote}}${{sal}}${{liveWarn}}
      <span>${{esc(j.source)}}</span>
      ${{j.first_seen ? `<span>${{esc(j.first_seen)}}</span>` : ''}}
    </div>
  </div>`;
}}

let _draggedId = null;
function onKDragStart(e, id) {{
  _draggedId = id;
  e.currentTarget.classList.add('dragging');
  e.dataTransfer.effectAllowed = 'move';
}}
function onKDragEnd(e) {{
  e.currentTarget.classList.remove('dragging');
  document.querySelectorAll('.kanban-col.drop-target').forEach(c => c.classList.remove('drop-target'));
}}
function onKDragOver(e) {{
  e.preventDefault();
  e.currentTarget.classList.add('drop-target');
}}
function onKDragLeave(e) {{
  e.currentTarget.classList.remove('drop-target');
}}
async function onKDrop(e, targetStatus) {{
  e.preventDefault();
  e.currentTarget.classList.remove('drop-target');
  if (!_draggedId) return;
  await patchStatus(_draggedId, targetStatus);
  _draggedId = null;
  renderKanban();
}}

// Reuse the filter predicate from applyFilter without re-rendering
function applyFilterCore() {{
  const q       = document.getElementById('search').value.toLowerCase();
  const src     = document.getElementById('source-filter').value;
  const dateF   = document.getElementById('date-filter').value;
  const onlySal = document.getElementById('cb-salary').checked;
  const workType = document.getElementById('work-type') ? document.getElementById('work-type').value : '';
  const onlyFor = document.getElementById('cb-foreign').checked;
  const onlyTW  = document.getElementById('cb-tw') ? document.getElementById('cb-tw').checked : false;
  const noSenior = document.getElementById('cb-no-senior') ? document.getElementById('cb-no-senior').checked : false;
  const noSr     = document.getElementById('cb-no-sr') ? document.getElementById('cb-no-sr').checked : false;
  const noFit    = document.getElementById('cb-no-fit') ? document.getElementById('cb-no-fit').checked : false;
  const onlyKnown = document.getElementById('cb-known') ? document.getElementById('cb-known').checked : false;
  const minMatch = parseInt(document.getElementById('min-match') ? document.getElementById('min-match').value : 0) || 0;
  const noLive  = document.getElementById('cb-no-live').checked;
  const sf      = document.getElementById('status-filter').value;
  return allJobs.filter(j => {{
    if (sf === 'hidden') {{ if (j.status !== 'hidden') return false; }}
    else {{
      if (!showHidden && j.status === 'hidden') return false;
      if (sf && (j.status || 'new') !== sf) return false;
    }}
    if (src && j.source !== src) return false;
    if (workType === 'remote' && !j.is_remote && !/\\bremote\\b|anywhere|worldwide|global/.test((j.location||'').toLowerCase())) return false;
    if (workType === 'onsite' && !isOnsiteOnly(j)) return false;
    if (workType === 'hybrid' && !isHybrid(j)) return false;
    if (onlyFor && !j.is_foreign) return false;
    if (onlyTW  && !isTaiwanFriendly(j)) return false;
    if (noSenior && isTooSenior(j)) return false;
    if (noSr && isSeniorRole(j)) return false;
    if (noFit && isNoFitCompany(j.company)) return false;
    if (onlyKnown && !j.is_foreign && !isKnownCompany(j.company)) return false;
    if (minMatch > 0 && matchScore(j) < minMatch) return false;
    if (noLive && j.reviews && j.reviews.has_live) return false;
    if (onlySal) {{
      const known = (j.salary_min_twd || j.salary_max_twd);
      if (known && !((j.salary_min_twd && j.salary_min_twd >= 1000000) || (j.salary_max_twd && j.salary_max_twd >= 1000000))) return false;
    }}
    if (q === '__pipeline__') {{
      if (!['applied','interviewing','offer'].includes(j.status)) return false;
    }} else if (q && !(j.title + ' ' + j.company + ' ' + j.location + ' ' + (j.note||'')).toLowerCase().includes(q)) {{
      return false;
    }}
    if (dateF && j.first_seen) {{
      const days = (Date.now() - new Date(j.first_seen).getTime()) / 86400000;
      if (days > parseInt(dateF)) return false;
    }}
    if (activeTags.length) {{
      const hay = ((j.title || '') + ' ' + (j.description || '') + ' ' + (j.tags || '')).toLowerCase();
      if (!activeTags.every(pat => new RegExp(pat, 'i').test(hay))) return false;
    }}
    return true;
  }});
}}

function toggleCompact() {{
  document.body.classList.toggle('compact');
  const on = document.body.classList.contains('compact');
  localStorage.setItem('jobfinder_compact', on ? '1' : '0');
  document.getElementById('compact-btn').textContent = on ? '⬌ Compact ✓' : '⬌ Compact';
}}
// Restore compact preference
if (localStorage.getItem('jobfinder_compact') === '1') {{
  document.body.classList.add('compact');
  setTimeout(() => {{
    const b = document.getElementById('compact-btn'); if (b) b.textContent = '⬌ Compact ✓';
  }}, 0);
}}

function flashRow(id, kind) {{
  const tr = document.querySelector(`tr.jr[data-id="${{id}}"]`);
  if (!tr) return;
  tr.classList.add(`flash-${{kind}}`);
  setTimeout(() => tr.classList.remove(`flash-${{kind}}`), 1600);
}}

// Click-sortable column headers
function bindHeaderSorts() {{
  document.querySelectorAll('th.sortable').forEach(th => {{
    if (th.dataset.bound) return;
    th.dataset.bound = '1';
    th.onclick = () => {{
      const key = th.dataset.sort;
      const curr = document.getElementById('sort-by').value;
      // Toggle direction
      const newSort = curr === key + '_desc' ? key + '_asc' : key + '_desc';
      document.getElementById('sort-by').value = newSort;
      applyFilter();
    }};
  }});
}}

function toggleDark() {{
  document.body.classList.toggle('dark');
  const on = document.body.classList.contains('dark');
  localStorage.setItem('jobfinder_dark', on ? '1' : '0');
  document.getElementById('dark-btn').textContent = on ? '☀️' : '🌙';
}}

// Restore dark mode on load
if (localStorage.getItem('jobfinder_dark') === '1') {{
  document.body.classList.add('dark');
  setTimeout(() => {{
    const b = document.getElementById('dark-btn'); if (b) b.textContent = '☀️';
  }}, 0);
}}

// Keyboard shortcuts
document.addEventListener('keydown', (e) => {{
  // Ignore when typing in inputs
  const t = e.target.tagName;
  if (t === 'INPUT' || t === 'TEXTAREA' || t === 'SELECT') return;
  const rows = Array.from(document.querySelectorAll('tr.jr:not(.group-hdr)'));
  if (!rows.length) return;
  const cur = (kbFocus >= 0 && kbFocus < rows.length) ? rows[kbFocus] : null;
  const curId = cur ? cur.dataset.id : null;
  let handled = true;
  switch (e.key) {{
    case '/':
      document.getElementById('search').focus();
      document.getElementById('search').select();
      e.preventDefault();
      return;
    case 'j':
      kbFocus = Math.min(rows.length - 1, kbFocus + 1);
      break;
    case 'k':
      kbFocus = Math.max(0, kbFocus - 1);
      break;
    case 'Enter':
    case ' ':
      if (curId) toggleExpand(curId);
      break;
    case 's':
      if (curId) toggleStar(curId);
      break;
    case 'h':
      if (curId) hideJob(curId);
      break;
    case 'a':
      if (curId) setStatus(curId, 'applied');
      break;
    case 'r':
      if (curId) setStatus(curId, 'rejected');
      break;
    case 'i':
      if (curId) setStatus(curId, 'interviewing');
      break;
    case 'o':
      if (curId) setStatus(curId, 'offer');
      break;
    case '?':
      showToast('快捷鍵: / 搜尋 · j/k 上下 · Enter/Space 展開 · s star · h hide · a applied · r rejected · i interview · o offer');
      break;
    default:
      handled = false;
  }}
  if (handled) {{
    e.preventDefault();
    rows.forEach(r => r.classList.remove('kb-focus'));
    if (rows[kbFocus]) {{
      rows[kbFocus].classList.add('kb-focus');
      rows[kbFocus].scrollIntoView({{block: 'nearest'}});
    }}
  }}
}});

// Stamp LAST_SEEN_AT after loadJobs paints, so future visits compare against now.
const _origLoadJobs = loadJobs;
loadJobs = async function() {{
  await _origLoadJobs();
  // After 8 sec on the page, mark "seen"
  setTimeout(() => {{
    LAST_SEEN_AT = new Date().toISOString().slice(0, 10);
    localStorage.setItem(LAST_SEEN_KEY, LAST_SEEN_AT);
  }}, 8000);
}};

// Reset render-page state when filter changes
const _origApplyFilter = applyFilter;
applyFilter = function() {{
  Object.keys(pageState).forEach(k => {{ if (pageState[k] === RENDER_CAP) delete pageState[k]; }});
  _origApplyFilter();
}};

// Load user keywords for match-score computation
loadUserKeywords();
refreshFilterPresetDropdown();

// On load, check if reviews fetch is running and resume polling
(async () => {{
  try {{
    const r = await fetch('/api/reviews/refresh');
    const s = await r.json();
    if (s.running) fetchReviews();   // re-attach polling
  }} catch(e) {{}}
}})();

// ── URL hash state: filters survive reload/share ──────────────
function saveFiltersToURL() {{
  const params = new URLSearchParams();
  const q = document.getElementById('search').value;
  if (q) params.set('q', q);
  const src = document.getElementById('source-filter').value;
  if (src) params.set('src', src);
  const dateF = document.getElementById('date-filter').value;
  if (dateF) params.set('date', dateF);
  const sf = document.getElementById('status-filter').value;
  if (sf) params.set('status', sf);
  const sortBy = document.getElementById('sort-by').value;
  if (sortBy && sortBy !== 'default') params.set('sort', sortBy);
  ['cb-salary','cb-foreign','cb-tw','cb-no-live','cb-no-senior','cb-no-sr','cb-group'].forEach(id => {{
    const el = document.getElementById(id);
    if (el && el.checked) params.set(id, '1');
  }});
  const wt = document.getElementById('work-type');
  if (wt && wt.value) params.set('wt', wt.value);
  if (activeTags.length) params.set('tags', activeTags.join('|'));
  const hash = params.toString();
  if (hash !== location.hash.slice(1)) {{
    history.replaceState(null, '', hash ? '#' + hash : location.pathname);
  }}
}}

function restoreFiltersFromURL() {{
  if (!location.hash) return;
  const params = new URLSearchParams(location.hash.slice(1));
  if (params.has('q')) document.getElementById('search').value = params.get('q');
  if (params.has('src')) document.getElementById('source-filter').value = params.get('src');
  if (params.has('date')) document.getElementById('date-filter').value = params.get('date');
  if (params.has('status')) document.getElementById('status-filter').value = params.get('status');
  if (params.has('sort')) document.getElementById('sort-by').value = params.get('sort');
  ['cb-salary','cb-foreign','cb-tw','cb-no-live','cb-no-senior','cb-no-sr','cb-group'].forEach(id => {{
    const el = document.getElementById(id);
    if (el && params.has(id)) el.checked = params.get(id) === '1';
  }});
  if (params.has('wt') && document.getElementById('work-type')) {{
    document.getElementById('work-type').value = params.get('wt');
  }}
  if (params.has('tags')) {{
    activeTags = params.get('tags').split('|').filter(Boolean);
    document.querySelectorAll('.tchip').forEach(b => {{
      b.classList.toggle('on', activeTags.includes(b.dataset.tag));
    }});
  }}
}}

// Wrap applyFilter to save URL state + refresh kanban if active
const _origApplyFilterURL = applyFilter;
applyFilter = function() {{
  _origApplyFilterURL();
  saveFiltersToURL();
  if (document.body.classList.contains('kanban-mode')) renderKanban();
}};

// Restore from URL before first paint
restoreFiltersFromURL();

// Scroll-to-top button
const scrollBtn = document.createElement('button');
scrollBtn.className = 'btn-scroll-top';
scrollBtn.textContent = '↑';
scrollBtn.title = '回頂';
scrollBtn.onclick = () => window.scrollTo({{top: 0, behavior: 'smooth'}});
document.body.appendChild(scrollBtn);
window.addEventListener('scroll', () => {{
  scrollBtn.classList.toggle('show', window.scrollY > 300);
}});

loadJobs();
// Initialize strict-mode badge count from current checkbox state
setTimeout(updateStrictBadge, 100);
</script>
<div class="kbd-hint">按 <b>?</b> 看快捷鍵</div>
</body>
</html>"""


# ═══════════════════════════════════════════════════════════════
# COMPANY DETAIL PAGE
# ═══════════════════════════════════════════════════════════════

def build_company_page(company):
    con = sqlite3.connect(DB_PATH); con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT * FROM jobs WHERE LOWER(company) = LOWER(?) ORDER BY first_seen DESC",
        (company,)).fetchall()
    rev_row = con.execute(
        "SELECT links, has_live FROM reviews WHERE company = ?", (company.lower(),)
    ).fetchone()
    con.close()
    jobs = [dict(r) for r in rows]
    if not jobs:
        return f"""<!DOCTYPE html><html><head><meta charset="UTF-8">
        <title>{html_lib.escape(company)} — Not Found</title></head>
        <body style="font-family:-apple-system,sans-serif;padding:40px;text-align:center">
        <h2>找不到「{html_lib.escape(company)}」</h2>
        <a href="/">← 回主頁</a></body></html>"""

    rev_links = []
    has_live = False
    if rev_row:
        try:
            rev_links = json.loads(rev_row["links"] or "[]")
            has_live = bool(rev_row["has_live"])
        except Exception:
            pass

    # Stats
    salaries = [(j.get("salary_min_twd"), j.get("salary_max_twd")) for j in jobs
                if j.get("salary_min_twd") or j.get("salary_max_twd")]
    avg_min = sum(s[0] or 0 for s in salaries) // max(len([s for s in salaries if s[0]]), 1) if salaries else 0
    avg_max = sum(s[1] or 0 for s in salaries) // max(len([s for s in salaries if s[1]]), 1) if salaries else 0
    sources = list({j["source"] for j in jobs})
    locations = list({j["location"] for j in jobs if j["location"]})
    is_foreign = any(j.get("is_foreign") for j in jobs)
    is_remote = any(j.get("is_remote") for j in jobs)
    statuses = {}
    for j in jobs:
        s = j.get("status") or "new"
        statuses[s] = statuses.get(s, 0) + 1

    def fmt_money(v):
        return f"{v//10000}萬" if v >= 10000 else str(v) if v else "—"

    rev_chips = "".join(
        f'<a href="{html_lib.escape(l["url"])}" target="_blank" class="rev">'
        f'<b>{html_lib.escape(l["label"])}</b> {html_lib.escape(l.get("title",""))[:60]}</a>'
        for l in rev_links
    ) if rev_links else '<div class="empty">尚未找到任何心得連結（背景 fetch 跑完會多）</div>'

    job_cards = "".join(
        f"""<div class="jc">
          <a class="jt" href="{html_lib.escape(j['url'])}" target="_blank">{html_lib.escape(j['title'])}</a>
          <div class="meta">
            <span class="src">{html_lib.escape(j['source'])}</span>
            <span>📍 {html_lib.escape(j['location'] or '?')}</span>
            <span>💰 {html_lib.escape(j['salary'] or '面議')}</span>
            <span>📅 {html_lib.escape(j['first_seen'] or '?')}</span>
            <span>📋 {html_lib.escape(j.get('status') or 'new')}</span>
          </div>
          {('<div class="note">📝 ' + html_lib.escape(j.get('note') or '') + '</div>') if j.get('note') else ''}
        </div>"""
        for j in jobs
    )

    live_warn_block = ('<div class="warn">⚠ 心得提到 live coding / whiteboard / leetcode</div>'
                       if has_live else '')

    return f"""<!DOCTYPE html><html lang="en"><head>
<meta charset="UTF-8"><title>{html_lib.escape(company)} — Job Finder</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:-apple-system,"PingFang TC",sans-serif;background:#f0f2f5;color:#222;padding:0 0 60px}}
header{{background:#1a1a2e;color:#fff;padding:14px 24px;display:flex;align-items:center;gap:16px}}
header h1{{font-size:18px;font-weight:700;flex:1}}
header a{{color:#7bc4f0;text-decoration:none;font-size:13px}}
.container{{max-width:1000px;margin:20px auto;padding:0 20px}}
.card{{background:#fff;border-radius:8px;padding:20px;margin-bottom:18px;box-shadow:0 2px 6px rgba(0,0,0,.06)}}
.card h2{{font-size:14px;color:#1a1a2e;margin-bottom:12px;padding-bottom:8px;border-bottom:2px solid #e0e4ea}}
.stat-grid{{display:flex;gap:12px;flex-wrap:wrap}}
.stat{{flex:1;min-width:140px;background:#f8f9fb;padding:10px 14px;border-radius:6px;border:1px solid #e0e4ea}}
.stat b{{display:block;font-size:18px;color:#0066cc;line-height:1.1}}
.stat span{{font-size:12px;color:#555}}
.jc{{padding:11px 14px;border:1px solid #e0e4ea;border-radius:6px;margin-bottom:8px;background:#fafbfc}}
.jc .jt{{font-weight:700;color:#0052cc;text-decoration:none;font-size:14px}}
.jc .jt:hover{{text-decoration:underline}}
.jc .meta{{font-size:12px;color:#666;margin-top:6px;display:flex;gap:12px;flex-wrap:wrap}}
.jc .src{{background:#e8eaed;padding:1px 6px;border-radius:3px;font-size:11px}}
.jc .note{{font-size:12px;background:#fff8d5;padding:5px 8px;border-radius:4px;margin-top:5px;color:#5c4500}}
.rev{{display:block;padding:7px 10px;background:#fffbe6;border:1px solid #d4b800;border-radius:5px;margin-bottom:5px;text-decoration:none;color:#5c4500;font-size:13px}}
.rev:hover{{background:#fff3b0}}
.rev b{{color:#0052cc;margin-right:8px}}
.warn{{padding:8px 12px;background:#ffd7d7;color:#a00;border-radius:5px;font-weight:600;margin-bottom:10px}}
.empty{{color:#888;font-size:13px;font-style:italic}}
</style></head>
<body>
<header>
  <h1>🏢 {html_lib.escape(company)}</h1>
  <a href="/">← 回主頁</a>
</header>
<div class="container">
  {live_warn_block}
  <div class="card">
    <h2>📊 公司簡況</h2>
    <div class="stat-grid">
      <div class="stat"><b>{len(jobs)}</b><span>職缺數</span></div>
      <div class="stat"><b>{fmt_money(avg_min)} – {fmt_money(avg_max)}</b><span>平均薪資 (TWD)</span></div>
      <div class="stat"><b>{'外商' if is_foreign else '本土'}</b><span>類型</span></div>
      <div class="stat"><b>{'是' if is_remote else '否'}</b><span>有 Remote</span></div>
      <div class="stat"><b>{len(sources)}</b><span>來源 ({html_lib.escape(', '.join(sources[:4]))})</span></div>
      <div class="stat"><b>{len(locations)}</b><span>地點 ({html_lib.escape(', '.join(locations[:3]))})</span></div>
    </div>
  </div>
  <div class="card">
    <h2>📝 面試心得 ({len(rev_links)} 個來源)</h2>
    {rev_chips}
  </div>
  <div class="card">
    <h2>📋 所有職缺 ({len(jobs)})</h2>
    {job_cards}
  </div>
</div>
</body></html>"""


# ═══════════════════════════════════════════════════════════════
# SETTINGS PAGE (admin / customization UI)
# ═══════════════════════════════════════════════════════════════

def build_settings_page():
    s = _S.get_all()
    presets_options = "".join(
        f'<option value="{k}" {"selected" if s.get("preset_name") == k else ""}>'
        f'{html_lib.escape(v["name"])} — {html_lib.escape(v["description"])}</option>'
        for k, v in PRESETS.items()
    )
    def lst(key):
        v = s.get(key) or []
        return html_lib.escape("\n".join(v))
    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="UTF-8"><title>Settings — Job Finder</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:-apple-system,"PingFang TC",sans-serif;background:#f0f2f5;color:#222;padding:0 0 60px;line-height:1.5}}
header{{background:#1a1a2e;color:#fff;padding:14px 24px;display:flex;align-items:center;gap:16px}}
header h1{{font-size:17px;font-weight:700;flex:1}}
header a{{color:#7bc4f0;text-decoration:none;font-size:13px}}
header a:hover{{text-decoration:underline}}
.container{{max-width:1000px;margin:20px auto;padding:0 20px}}
.card{{background:#fff;border-radius:8px;padding:20px;margin-bottom:18px;box-shadow:0 2px 6px rgba(0,0,0,.06)}}
.card h2{{font-size:14px;color:#1a1a2e;margin-bottom:12px;padding-bottom:8px;border-bottom:2px solid #e0e4ea}}
.row{{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:12px}}
.field{{flex:1;min-width:280px}}
label{{display:block;font-size:12px;color:#555;font-weight:600;margin-bottom:5px}}
label .hint{{color:#999;font-weight:400;font-size:11px}}
textarea,input[type=text],input[type=number],select{{width:100%;border:1px solid #ccc;border-radius:5px;padding:7px 9px;font-size:13px;font-family:inherit}}
textarea{{min-height:80px;font-family:ui-monospace,Menlo,monospace;font-size:12px;resize:vertical}}
textarea.tall{{min-height:140px}}
input:focus,textarea:focus,select:focus{{border-color:#0066cc;outline:none}}
.btn{{background:#0066cc;color:#fff;border:none;border-radius:5px;padding:9px 18px;font-size:13px;font-weight:600;cursor:pointer}}
.btn:hover{{background:#0052a3}}
.btn-2nd{{background:#eee;color:#555}}
.btn-2nd:hover{{background:#ddd}}
.btn-danger{{background:#dc3545;color:#fff}}
.btn-danger:hover{{background:#b02a37}}
.actions{{display:flex;gap:10px;flex-wrap:wrap;align-items:center}}
.preset-box{{display:flex;gap:10px;align-items:center;flex-wrap:wrap}}
.preset-box select{{flex:1;min-width:280px}}
.help{{font-size:11px;color:#888;margin-top:4px}}
#toast{{position:fixed;bottom:24px;right:24px;background:#333;color:#fff;padding:10px 18px;border-radius:6px;font-size:13px;opacity:0;transition:opacity .3s;pointer-events:none;z-index:999}}
.checkbox-grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:6px}}
.checkbox-grid label{{display:flex;align-items:center;gap:5px;font-weight:400;font-size:13px;color:#333}}
.checkbox-grid input{{width:auto}}
</style></head>
<body>
<header>
  <h1>⚙️ Settings — Job profile</h1>
  <a href="/">← Back</a>
</header>

<div class="container">
  <div class="card">
    <h2>🎯 Profile Preset</h2>
    <div class="preset-box">
      <select id="preset">{presets_options}</select>
      <button class="btn" onclick="applyPreset()">Apply preset (overwrites keywords below)</button>
    </div>
    <div class="help">You can edit manually after applying a preset. Saved to <code>data/settings.json</code>.</div>
  </div>

  <div class="card">
    <h2>🔑 Title keywords</h2>
    <div class="row">
      <div class="field">
        <label>Strong title match — one per line <span class="hint">include job on title hit</span></label>
        <textarea id="title_keywords" class="tall">{lst('title_keywords')}</textarea>
      </div>
      <div class="field">
        <label>Soft trigger titles — one per line <span class="hint">title hit + ≥2 JD keywords</span></label>
        <textarea id="software_hidden_trigger" class="tall">{lst('software_hidden_trigger')}</textarea>
      </div>
    </div>
  </div>

  <div class="card">
    <h2>📝 JD body keywords</h2>
    <label>One per line <span class="hint">technical terms in the JD for soft-trigger matching</span></label>
    <textarea id="jd_keywords" class="tall">{lst('jd_keywords')}</textarea>
  </div>

  <div class="card">
    <h2>🏗 Solution architect (Tier D)</h2>
    <label>One per line <span class="hint">these titles go to Tier D</span></label>
    <textarea id="solution_architect_keywords">{lst('solution_architect_keywords')}</textarea>
  </div>

  <div class="card">
    <h2>🏢 Company lists</h2>
    <div class="row">
      <div class="field">
        <label>Applied — one per line <span class="hint">hidden from results</span></label>
        <textarea id="applied_companies">{lst('applied_companies')}</textarea>
      </div>
      <div class="field">
        <label>Closed — one per line</label>
        <textarea id="closed_companies">{lst('closed_companies')}</textarea>
      </div>
    </div>
    <div class="row">
      <div class="field">
        <label>No fit — one per line <span class="hint">no suitable roles</span></label>
        <textarea id="no_fit_companies">{lst('no_fit_companies')}</textarea>
      </div>
      <div class="field">
        <label>Skip — one per line <span class="hint">live-coding / no juniors / gambling, etc.</span></label>
        <textarea id="skip_companies" class="tall">{lst('skip_companies')}</textarea>
      </div>
    </div>
    <div class="row">
      <div class="field">
        <label>Tier B boost list — one per line <span class="hint">sorted to top of Tier B</span></label>
        <textarea id="tier_b_companies">{lst('tier_b_companies')}</textarea>
      </div>
    </div>
  </div>

  <div class="card">
    <h2>💰 Salary &amp; experience</h2>
    <div class="row">
      <div class="field">
        <label>Target annual salary (TWD)</label>
        <input type="number" id="target_annual_twd" value="{s.get('target_annual_twd') or 1000000}">
      </div>
      <div class="field">
        <label>Max years of experience</label>
        <input type="number" id="max_experience_years" value="{s.get('max_experience_years') or 4}">
      </div>
    </div>
  </div>

  <div class="card">
    <h2>📄 Resume / CV (match score)</h2>
    <label>Paste your full resume <span class="hint">keywords are matched against each job</span></label>
    <textarea id="resume_text" class="tall" style="min-height:200px" placeholder="Paste resume text, e.g.:

Ben Lin · DevOps Engineer · Taiwan
6 months experience as Site Reliability Engineer intern at XX...
Skills: Kubernetes, Docker, Terraform, AWS, GCP, Prometheus, Grafana, Python, Bash, GitHub Actions, ArgoCD, Helm, Istio...
Education: NTU Computer Science...
Projects: deployed K8s cluster on AWS EKS, wrote IaC with Terraform, ...">{html_lib.escape(s.get('resume_text') or '')}</textarea>
    <div class="help">PDF: copy all text from your reader and paste here. Tech terms (K8s, AWS, Terraform, …) are matched against JDs.</div>
    <div class="help" id="resume-stats" style="margin-top:6px;color:#0066cc;font-weight:600"></div>
  </div>

  <div class="card">
    <h2>⏰ Auto-fetch (background)</h2>
    <div class="row">
      <div class="field">
        <label>Auto-fetch jobs every N hours <span class="hint">0 = off</span></label>
        <input type="number" id="auto_fetch_hours" value="{s.get('auto_fetch_hours') or 0}" min="0" max="48">
      </div>
      <div class="field">
        <label>Auto-fetch reviews every N hours <span class="hint">0 = off</span></label>
        <input type="number" id="auto_reviews_hours" value="{s.get('auto_reviews_hours') or 0}" min="0" max="168">
      </div>
    </div>
    <div class="help">Suggested: jobs every 6–12h, reviews every 24–72h. Runs on the server while the browser is closed.</div>
  </div>

  <div class="card">
    <h2>📍 Accept / reject locations</h2>
    <div class="row">
      <div class="field">
        <label>Accept — one per line <span class="hint">e.g. taiwan, taipei, singapore, remote, worldwide, apac</span></label>
        <textarea id="accept_locations">{lst('accept_locations')}</textarea>
      </div>
      <div class="field">
        <label>Reject — one per line <span class="hint">e.g. united states, india, japan</span></label>
        <textarea id="reject_locations" class="tall">{lst('reject_locations')}</textarea>
      </div>
    </div>
  </div>

  <div class="card">
    <h2>🔍 Search keywords (per source)</h2>
    <div class="row">
      <div class="field">
        <label>104.com.tw</label>
        <textarea id="search_keywords_104">{lst('search_keywords_104')}</textarea>
      </div>
      <div class="field">
        <label>1111.com.tw</label>
        <textarea id="search_keywords_1111">{lst('search_keywords_1111')}</textarea>
      </div>
    </div>
    <div class="row">
      <div class="field">
        <label>CakeResume</label>
        <textarea id="search_keywords_cakeresume">{lst('search_keywords_cakeresume')}</textarea>
      </div>
      <div class="field">
        <label>Yourator</label>
        <textarea id="search_keywords_yourator">{lst('search_keywords_yourator')}</textarea>
      </div>
    </div>
    <div class="row">
      <div class="field">
        <label>LinkedIn (TW + SG search)</label>
        <textarea id="search_keywords_linkedin">{lst('search_keywords_linkedin')}</textarea>
      </div>
    </div>
  </div>

  <div class="card">
    <h2>⚠ Live-coding detection regex</h2>
    <label>RegExp pattern <span class="hint">matched in review text → warning badge</span></label>
    <input type="text" id="live_coding_pattern" value="{html_lib.escape(s.get('live_coding_pattern') or '')}">
  </div>

  <div class="card">
    <h2>📡 Enabled sources</h2>
    <div class="checkbox-grid" id="source-cbs"></div>
  </div>

  <div class="card">
    <div class="actions">
      <button class="btn" onclick="saveSettings()">💾 Save all settings</button>
      <button class="btn btn-2nd" onclick="location.reload()">↺ Discard unsaved</button>
      <a href="/" class="btn btn-2nd" style="text-decoration:none">← Back</a>
    </div>
  </div>
</div>

<div id="toast"></div>
<script>
const ALL_SOURCES = {json.dumps(_S.DEFAULT_ENABLED_SOURCES)};
const enabled = {json.dumps(s.get('enabled_sources') or _S.DEFAULT_ENABLED_SOURCES)};
const cbGrid = document.getElementById('source-cbs');
ALL_SOURCES.forEach(src => {{
  const checked = enabled.includes(src) ? 'checked' : '';
  cbGrid.insertAdjacentHTML('beforeend',
    `<label><input type="checkbox" data-src="${{src}}" ${{checked}}> ${{src}}</label>`);
}});

function getList(id) {{
  return document.getElementById(id).value.split('\\n')
    .map(s => s.trim()).filter(Boolean);
}}

async function saveSettings() {{
  const payload = {{
    title_keywords:              getList('title_keywords'),
    software_hidden_trigger:     getList('software_hidden_trigger'),
    jd_keywords:                 getList('jd_keywords'),
    solution_architect_keywords: getList('solution_architect_keywords'),
    applied_companies:           getList('applied_companies'),
    closed_companies:            getList('closed_companies'),
    no_fit_companies:            getList('no_fit_companies'),
    skip_companies:              getList('skip_companies'),
    tier_b_companies:            getList('tier_b_companies'),
    accept_locations:            getList('accept_locations'),
    reject_locations:            getList('reject_locations'),
    search_keywords_104:         getList('search_keywords_104'),
    search_keywords_1111:        getList('search_keywords_1111'),
    search_keywords_cakeresume:  getList('search_keywords_cakeresume'),
    search_keywords_yourator:    getList('search_keywords_yourator'),
    search_keywords_linkedin:    getList('search_keywords_linkedin'),
    target_annual_twd:           parseInt(document.getElementById('target_annual_twd').value) || 1000000,
    max_experience_years:        parseInt(document.getElementById('max_experience_years').value) || 4,
    live_coding_pattern:         document.getElementById('live_coding_pattern').value,
    enabled_sources:             Array.from(document.querySelectorAll('#source-cbs input:checked')).map(c => c.dataset.src),
    auto_fetch_hours:            parseInt(document.getElementById('auto_fetch_hours').value) || 0,
    auto_reviews_hours:          parseInt(document.getElementById('auto_reviews_hours').value) || 0,
    resume_text:                 document.getElementById('resume_text').value,
  }};
  const res = await fetch('/api/settings', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify(payload),
  }});
  const j = await res.json();
  if (j.ok) showToast('✅ Saved. Use Fetch Latest with new settings.');
  else      showToast('❌ ' + (j.error || 'save failed'));
}}

async function applyPreset() {{
  const p = document.getElementById('preset').value;
  if (!confirm(`Apply preset "${{p}}"? This overwrites all keyword lists.`)) return;
  const res = await fetch('/api/preset', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{preset: p}}),
  }});
  const j = await res.json();
  if (j.ok) {{
    showToast('✅ Applied. Reloading...');
    setTimeout(() => location.reload(), 800);
  }} else showToast('❌ ' + (j.error || 'failed'));
}}

function showToast(m) {{
  const t = document.getElementById('toast');
  t.textContent = m;
  t.style.opacity = 1;
  setTimeout(() => t.style.opacity = 0, 3000);
}}

// ── Resume keyword detection (live preview in settings) ────────
// Big tech-term vocabulary — matches against pasted resume to show coverage.
const RESUME_VOCAB = [
  'kubernetes','k8s','docker','containerd','helm','istio','linkerd','consul',
  'terraform','ansible','pulumi','cloudformation','puppet','chef','saltstack',
  'aws','gcp','azure','ec2','eks','gke','aks','lambda','s3','iam','vpc','rds','dynamodb',
  'ci/cd','jenkins','github actions','gitlab ci','argocd','flux','tekton','buildkite',
  'circleci','spinnaker','concourse','drone',
  'prometheus','grafana','datadog','splunk','newrelic','elk','fluentd','loki',
  'opentelemetry','jaeger','honeycomb','observability',
  'python','golang','rust','java','typescript','javascript','bash','shell','sql','nosql',
  'postgresql','mysql','redis','mongodb','elasticsearch','kafka','rabbitmq',
  'git','linux','unix','networking','tcp','dns','tls','load balancer','nginx','envoy',
  'sre','devops','platform','infrastructure','automation','reliability',
  'monitoring','alerting','incident response','on-call','sla','slo','sli',
  'cloud native','microservices','serverless','iac','gitops',
  'react','vue','angular','next.js','node.js','django','flask','fastapi','spring',
  'machine learning','ml','pytorch','tensorflow','llm',
];

function detectResumeSkills(text) {{
  const lc = text.toLowerCase();
  const hits = RESUME_VOCAB.filter(v => lc.includes(v));
  return hits;
}}

const resumeTa = document.getElementById('resume_text');
const resumeStats = document.getElementById('resume-stats');
function updateResumeStats() {{
  if (!resumeTa || !resumeStats) return;
  const text = resumeTa.value || '';
  if (!text.trim()) {{
    resumeStats.textContent = '尚未貼 resume — match 分數使用 settings keyword';
    return;
  }}
  const skills = detectResumeSkills(text);
  const chars = text.length;
  resumeStats.innerHTML = `✅ 已偵測 <b>${{skills.length}}</b> 個技術詞 (${{chars}} 字)：
    ${{skills.slice(0, 30).map(s => `<span style="background:#cce5ff;color:#004085;padding:1px 6px;border-radius:10px;margin:1px 2px;display:inline-block;font-size:11px">${{s}}</span>`).join('')}}
    ${{skills.length > 30 ? `<span style="color:#888">... +${{skills.length - 30}}</span>` : ''}}`;
}}
if (resumeTa) {{
  resumeTa.addEventListener('input', updateResumeStats);
  updateResumeStats();
}}
</script>
</body></html>"""


# ═══════════════════════════════════════════════════════════════
# WEB SERVER
# ═══════════════════════════════════════════════════════════════

_refresh_state = {"running": False, "last_run": "never", "last_run_ts": 0, "last_found": 0}
_reviews_state = {"running": False, "total": 0, "done": 0, "with_links": 0, "last_run_ts": 0}
_HTML_PAGE     = None   # built once on first serve()


def _scheduler_loop():
    """Background daemon. Every 60s, check if auto-fetch / auto-reviews are
    overdue per settings.json. Runs them if so, in the same background thread
    (so one stays active at a time)."""
    while True:
        try:
            now = time.time()
            s = _S.get_all()
            jh = int(s.get("auto_fetch_hours") or 0)
            rh = int(s.get("auto_reviews_hours") or 0)
            if jh > 0 and not _refresh_state["running"]:
                last = _refresh_state.get("last_run_ts", 0)
                if now - last >= jh * 3600:
                    print(f"[scheduler] auto-fetch triggered (every {jh}h)")
                    _do_refresh()
            if rh > 0 and not _reviews_state["running"]:
                last = _reviews_state.get("last_run_ts", 0)
                if now - last >= rh * 3600:
                    print(f"[scheduler] auto-reviews triggered (every {rh}h)")
                    _do_reviews_refresh(only_missing=True)
        except Exception as e:
            print(f"[scheduler error] {e}")
        time.sleep(60)


def _do_reviews_refresh(only_missing=True):
    """Background worker: refresh interview reviews for all companies."""
    _reviews_state["running"] = True
    _reviews_state["done"] = 0
    try:
        con = sqlite3.connect(DB_PATH)
        companies = [r[0] for r in con.execute(
            "SELECT DISTINCT company FROM jobs "
            "WHERE company IS NOT NULL AND company != ''"
        ).fetchall()]
        con.close()
        _reviews_state["total"] = len(companies)
        # Use the same parallel infrastructure
        init_reviews_db()
        from concurrent.futures import ThreadPoolExecutor, as_completed
        todo = []
        seen = set()
        for c in companies:
            cl = c.strip().lower()
            if cl in seen: continue
            seen.add(cl)
            if only_missing and get_reviews(c): continue
            todo.append(c)
        _reviews_state["total"] = len(todo)
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {pool.submit(fetch_reviews, c): c for c in todo}
            for fut in as_completed(futures):
                _reviews_state["done"] += 1
        con = sqlite3.connect(DB_PATH)
        _reviews_state["with_links"] = con.execute(
            "SELECT COUNT(*) FROM reviews WHERE links != '[]' AND links IS NOT NULL"
        ).fetchone()[0]
        con.close()
        _reviews_state["last_run_ts"] = int(time.time())
    finally:
        _reviews_state["running"] = False


def _do_refresh():
    _refresh_state["running"] = True
    try:
        found = run_search()
        _refresh_state["last_found"] = len(found)
        _refresh_state["last_run"]   = datetime.now().strftime("%Y-%m-%d %H:%M")
        _refresh_state["last_run_ts"] = int(time.time())
    except Exception as e:
        print(f"[refresh error] {e}")
    finally:
        _refresh_state["running"] = False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # suppress access log

    def _send(self, code, ctype, body):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", len(body))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, data):
        self._send(code, "application/json; charset=utf-8", json.dumps(data))

    def do_GET(self):
        parsed = urlparse(self.path)
        path   = parsed.path
        qs     = parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            self._send(200, "text/html; charset=utf-8", _HTML_PAGE)

        elif path == "/settings":
            self._send(200, "text/html; charset=utf-8", build_settings_page())

        elif path.startswith("/company/"):
            from urllib.parse import unquote
            company = unquote(path[len("/company/"):])
            self._send(200, "text/html; charset=utf-8",
                       build_company_page(company))

        elif path == "/api/settings":
            self._json(200, _S.get_all())

        elif path == "/api/presets":
            # Return preset list with metadata only (not full keyword lists)
            self._json(200, {k: {"name": v["name"], "description": v["description"]}
                              for k, v in PRESETS.items()})

        elif path == "/api/jobs":
            include_hidden = qs.get("include_hidden", ["0"])[0] == "1"
            jobs = load_jobs(include_hidden)
            self._json(200, jobs)

        elif path == "/api/refresh":
            self._json(200, _refresh_state)

        elif path == "/api/reviews/refresh":
            self._json(200, _reviews_state)

        elif path == "/api/stats":
            self._json(200, db_stats())

        elif path.startswith("/api/job/") and path.endswith("/history"):
            parts  = path.strip("/").split("/")
            job_id = parts[2] if len(parts) == 4 else None
            if job_id:
                con = sqlite3.connect(DB_PATH); con.row_factory = sqlite3.Row
                rows = con.execute(
                    "SELECT status,changed_at FROM status_history WHERE job_id=? "
                    "ORDER BY id DESC LIMIT 20", (job_id,)
                ).fetchall()
                con.close()
                self._json(200, [dict(r) for r in rows])
            else:
                self._json(400, {"error": "invalid"})

        else:
            self._send(404, "text/plain", b"Not Found")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body   = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(body)
        except Exception:
            data = {}

        if self.path == "/api/refresh":
            if _refresh_state["running"]:
                self._json(202, {"status": "already_running"})
            else:
                threading.Thread(target=_do_refresh, daemon=True).start()
                self._json(202, {"status": "started"})

        elif self.path == "/api/reviews/refresh":
            if _reviews_state["running"]:
                self._json(202, {"status": "already_running"})
            else:
                only_missing = bool(data.get("only_missing", True))
                threading.Thread(target=_do_reviews_refresh,
                                 kwargs={"only_missing": only_missing},
                                 daemon=True).start()
                self._json(202, {"status": "started"})

        elif self.path.startswith("/api/job/") and self.path.endswith("/status"):
            parts  = self.path.strip("/").split("/")   # ["api","job",ID,"status"]
            job_id = parts[2] if len(parts) == 4 else None
            status = data.get("status", "new")
            if job_id and status in ("new", "starred", "hidden", "applied",
                                      "rejected", "interviewing", "offer"):
                set_job_status(job_id, status)
                self._json(200, {"ok": True})
            else:
                self._json(400, {"error": "invalid"})

        elif self.path.startswith("/api/job/") and self.path.endswith("/note"):
            parts  = self.path.strip("/").split("/")   # ["api","job",ID,"note"]
            job_id = parts[2] if len(parts) == 4 else None
            note   = data.get("note", "")[:2000]
            if job_id is not None:
                con = sqlite3.connect(DB_PATH)
                con.execute("UPDATE jobs SET note=? WHERE id=?", (note, job_id))
                con.commit(); con.close()
                self._json(200, {"ok": True})
            else:
                self._json(400, {"error": "invalid"})

        elif self.path == "/api/settings":
            try:
                _S.update(data)
                _apply_settings()
                self._json(200, {"ok": True, "settings": _S.get_all()})
            except Exception as e:
                self._json(400, {"error": str(e)})

        elif self.path == "/api/preset":
            preset = data.get("preset", "")
            try:
                _S.apply_preset(preset)
                _apply_settings()
                self._json(200, {"ok": True, "settings": _S.get_all()})
            except Exception as e:
                self._json(400, {"error": str(e)})

        elif self.path.startswith("/api/job/") and self.path.endswith("/snooze"):
            parts  = self.path.strip("/").split("/")
            job_id = parts[2] if len(parts) == 4 else None
            days   = int(data.get("days", 7))
            if job_id is not None:
                until = (datetime.now()
                         .replace(hour=0, minute=0, second=0, microsecond=0)
                         + (timedelta(days=days) if days > 0 else timedelta(0)))
                con = sqlite3.connect(DB_PATH)
                if days > 0:
                    con.execute(
                        "UPDATE jobs SET status='hidden', snoozed_until=? WHERE id=?",
                        (until.strftime("%Y-%m-%d"), job_id))
                else:
                    # un-snooze
                    con.execute(
                        "UPDATE jobs SET status='new', snoozed_until=NULL WHERE id=?",
                        (job_id,))
                con.commit(); con.close()
                self._json(200, {"ok": True, "until": until.strftime("%Y-%m-%d") if days > 0 else None})
            else:
                self._json(400, {"error": "invalid"})

        else:
            self._send(404, "text/plain", b"Not Found")


def serve(port=8080):
    global _HTML_PAGE
    init_db()      # ensure migrations run even on --serve-only
    init_reviews_db()
    _HTML_PAGE = build_html_page()
    threading.Thread(target=_scheduler_loop, daemon=True).start()
    print(f"🌐  http://localhost:{port}  (Ctrl+C to stop)")
    try:
        import webbrowser
        webbrowser.open(f"http://localhost:{port}")
    except Exception:
        pass
    # ThreadingHTTPServer: each request gets its own thread → no head-of-line blocking
    ThreadingHTTPServer(("", port), Handler).serve_forever()


# ═══════════════════════════════════════════════════════════════
# ENTRY POINT
# ═══════════════════════════════════════════════════════════════

_apply_settings()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--serve",      action="store_true", help="search in bg + serve")
    ap.add_argument("--serve-only", action="store_true", help="skip search, just serve")
    ap.add_argument("--port",       type=int, default=8080)
    args = ap.parse_args()

    if args.serve:
        # Start server immediately; search runs in background so UI is usable at once
        threading.Thread(target=_do_refresh, daemon=True).start()
        serve(args.port)
    elif args.serve_only:
        serve(args.port)
    else:
        run_search()
