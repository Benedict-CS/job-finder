"""Runtime settings loader.

Reads `data/settings.json` (per-user, gitignored) and merges with defaults
from `config.py`. Other modules access settings via `get_setting('key')`
or by reading the module-level globals (which we mutate at load time).
"""
import json
from pathlib import Path
import config as _defaults
from presets import PRESETS

_SETTINGS_FILE = Path(__file__).parent / "data" / "settings.json"

# Keys that are user-configurable through /settings UI. Everything else
# (Greenhouse/Lever/Ashby company dicts, source endpoints) stays in config.py.
EDITABLE_KEYS = [
    "title_keywords",
    "software_hidden_trigger",
    "jd_keywords",
    "solution_architect_keywords",
    "applied_companies",
    "closed_companies",
    "no_fit_companies",
    "skip_companies",
    "tier_b_companies",
    "target_annual_twd",
    "max_experience_years",
    "accept_locations",
    "reject_locations",
    "search_keywords_104",
    "search_keywords_1111",
    "search_keywords_cakeresume",
    "search_keywords_yourator",
    "search_keywords_linkedin",
    "live_coding_pattern",
    "enabled_sources",
    "preset_name",
    "auto_fetch_hours",
    "auto_reviews_hours",
    "resume_text",
]

DEFAULT_ENABLED_SOURCES = [
    "Greenhouse", "Lever", "Ashby", "CakeResume", "Yourator", "1111", "104",
    "RemoteOK", "Remotive", "Himalayas", "WeWorkRemotely", "4DayWeek",
    "WorkingNomads", "HN-WhoIsHiring", "LinkedIn", "MeetJobs",
]

# In-memory copy — mutated at load() and returned by get_all()
_current = {}


def _config_default(key):
    """Read default for `key` from config.py module (uppercase var)."""
    name = key.upper()
    return getattr(_defaults, name, None)


def _migration_seed():
    """Initial settings.json content — copies current config.py values
    so first run preserves existing behaviour."""
    return {
        "preset_name": "devops_sre",
        "title_keywords":             _defaults.TITLE_KEYWORDS,
        "software_hidden_trigger":    _defaults.SOFTWARE_HIDDEN_TRIGGER,
        "jd_keywords":                _defaults.JD_KEYWORDS,
        "solution_architect_keywords":_defaults.SOLUTION_ARCHITECT_KEYWORDS,
        "applied_companies":          _defaults.APPLIED_COMPANIES,
        "closed_companies":           _defaults.CLOSED_COMPANIES,
        "no_fit_companies":           getattr(_defaults, "NO_FIT_COMPANIES", []),
        "skip_companies":             _defaults.SKIP_COMPANIES,
        "tier_b_companies":           getattr(_defaults, "TIER_B_COMPANIES", []),
        "target_annual_twd":          getattr(_defaults, "TARGET_ANNUAL_TWD", 1_050_000),
        "max_experience_years":       _defaults.MAX_EXPERIENCE_YEARS,
        "accept_locations":           _defaults.ACCEPT_LOCATIONS,
        "reject_locations":           _defaults.REJECT_LOCATIONS,
        "search_keywords_104":        _defaults.SEARCH_KEYWORDS_104,
        "search_keywords_1111":       [],   # filled from job_finder.KEYWORDS_1111 if present
        "search_keywords_cakeresume": [],
        "search_keywords_yourator":   [],
        "search_keywords_linkedin":   [],
        "live_coding_pattern":        getattr(_defaults, "LIVE_CODING_PATTERN", ""),
        "enabled_sources":            DEFAULT_ENABLED_SOURCES,
        "auto_fetch_hours":           0,    # 0 = disabled, else fetch every N hours
        "auto_reviews_hours":         0,    # 0 = disabled, else refresh reviews every N hours
        "resume_text":                "",   # paste resume text → boosts match scoring
    }


def load():
    """Read settings.json (create if missing) and populate _current."""
    global _current
    _SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not _SETTINGS_FILE.exists():
        _current = _migration_seed()
        save(_current)
    else:
        try:
            with open(_SETTINGS_FILE, "r", encoding="utf-8") as f:
                _current = json.load(f)
        except Exception as e:
            print(f"[settings] failed to read settings.json: {e}; using defaults")
            _current = _migration_seed()
    # Fill any missing keys with seed defaults — keeps things forward-compat
    seed = _migration_seed()
    for k, v in seed.items():
        _current.setdefault(k, v)
    return _current


def save(data=None):
    """Persist _current (or `data`) to settings.json."""
    global _current
    if data is not None:
        _current = data
    _SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(_SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(_current, f, ensure_ascii=False, indent=2)


def get(key, default=None):
    return _current.get(key, default if default is not None else _config_default(key))


def get_all():
    return dict(_current)


def update(updates: dict):
    """Apply partial updates and save."""
    global _current
    for k, v in updates.items():
        if k in EDITABLE_KEYS:
            _current[k] = v
    save()
    return _current


def apply_preset(preset_name):
    """Overwrite keyword lists from a preset bundle."""
    global _current
    p = PRESETS.get(preset_name)
    if not p:
        raise ValueError(f"unknown preset: {preset_name}")
    for k, v in p.items():
        if k in ("name", "description"):
            continue
        _current[k] = list(v) if isinstance(v, list) else v
    _current["preset_name"] = preset_name
    save()
    return _current


# Bootstrap immediately so other modules can `import settings` and use values.
load()
