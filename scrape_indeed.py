"""Indeed scraper via headless chromium. Works for tw.indeed.com and www.indeed.com."""
import re, hashlib, subprocess, tempfile, urllib.parse, datetime

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36")

def _chromium_dump(url, profile_dir):
    cmd = ["/snap/bin/chromium", "--headless=new", "--no-sandbox", "--disable-gpu",
           "--disable-dev-shm-usage", f"--user-data-dir={profile_dir}",
           "--virtual-time-budget=20000", f"--user-agent={UA}", "--dump-dom", url]
    return subprocess.run(cmd, capture_output=True, timeout=60).stdout.decode("utf-8", "replace")

def fetch_indeed_via_chromium(keyword, location="taiwan", remote=False, host="tw.indeed.com"):
    profile = tempfile.mkdtemp(prefix="chprofile_indeed_")
    _chromium_dump(f"https://{host}/", profile)  # warm cookies
    qs = {"q": keyword, "l": location}
    if remote: qs["sc"] = "0kf:attr(DSQF7);"
    html = _chromium_dump(f"https://{host}/jobs?" + urllib.parse.urlencode(qs), profile)
    jobs, today = [], datetime.date.today().isoformat()
    for jk in dict.fromkeys(re.findall(r'data-jk="([a-f0-9]{16})"', html)):
        i = html.find(f'data-jk="{jk}"')
        block = html[max(0, i-2500): i+3500]
        t = re.search(r'<span[^>]*id="jobTitle-[^"]*"[^>]*>([^<]+)</span>', block)
        c = re.search(r'data-testid="company-name"[^>]*>([^<]+)<', block)
        loc = re.search(r'data-testid="text-location"[^>]*>([^<]+)<', block)
        title = (t.group(1) if t else "").replace("&amp;", "&").strip()
        loc_txt = (loc.group(1) if loc else "").strip()
        jobs.append({"id": hashlib.md5(f"indeed:{jk}".encode()).hexdigest()[:16],
            "source": "indeed", "title": title, "company": (c.group(1).strip() if c else ""),
            "location": loc_txt, "salary": "", "experience": "",
            "is_foreign": host == "www.indeed.com", "is_remote": "remote" in loc_txt.lower() or remote,
            "url": f"https://{host}/viewjob?jk={jk}", "description": "", "tags": [], "date": today})
    return jobs
