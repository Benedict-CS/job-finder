"""Configuration for job finder"""

# ── Greenhouse API slugs ────────────────────────────────────────
# All confirmed working as of 2026-05-14. Prioritized for DevOps/SRE/Platform
# relevance + APAC presence + remote-friendly.
GREENHOUSE_COMPANIES = {
    # Tier 1 — strong DevOps/Platform/SRE presence
    "Datadog": "datadog",
    "Databricks": "databricks",
    "Cribl": "cribl",
    "Grafana Labs": "grafanalabs",
    "Coreweave": "coreweave",
    "MongoDB": "mongodb",
    "Elastic": "elastic",
    "Cockroach Labs": "cockroachlabs",
    "Temporal": "temporal",
    "PingCAP": "pingcap",
    "Fastly": "fastly",
    "Twilio": "twilio",
    "CircleCI": "circleci",
    "LaunchDarkly": "launchdarkly",
    "Postman": "postman",
    "Rubrik": "rubrik",
    "Tanium": "tanium",
    "Beyond Identity": "beyondidentity",
    "Huntress": "huntress",
    # Tier 2 — large eng orgs, often have SRE/Platform teams
    "Figma": "figma",
    "Discord": "discord",
    "Reddit": "reddit",
    "Airbnb": "airbnb",
    "Asana": "asana",
    "Intercom": "intercom",
    "HubSpot": "hubspot",
    "Klaviyo": "klaviyo",
    "Affirm": "affirm",
    "Lyft": "lyft",
    "Samsara": "samsara",
    "Peloton": "peloton",
    "Toast": "toast",
    "Squarespace": "squarespace",
    "Brave": "brave",
    "Plotly": "plotly",
    "Khan Academy": "khanacademy",
    "Duolingo": "duolingo",
    "Maven": "maven",
    "Roku": "roku",
    "Ripple": "ripple",
    "Algolia": "algolia",
    "Airtable": "airtable",
    "Gusto": "gusto",
    "FanDuel": "fanduel",
    "Verkada": "verkada",
    "Waymo": "waymo",
    "Doctolib": "doctolib",
    "Doximity": "doximity",
    "Pendo": "pendo",
    "Anaplan": "anaplan",
    "Apollo": "apollo",
    "AppLovin": "applovin",
    "Attentive": "attentive",
    "Axon": "axon",
    "BetterHelp": "betterhelp",
    "Betterment": "betterment",
    "Celonis": "celonis",
    "Checkr": "checkr",
    "ClassPass": "classpass",
    "Movable Ink": "movableink",
    "Allbirds": "allbirds",
    "Alpaca": "alpaca",
    "Cloudbeds": "cloudbeds",
    "Datacamp": "datacamp",
    "Dialpad": "dialpad",
    "Five9": "five9",
    "Flexport": "flexport",
    "Glossier": "glossier",
    "Handshake": "handshake",
    "Instabase": "instabase",
    "Instawork": "instawork",
    "KnowBe4": "knowbe4",
    "StockX": "stockx",
    "Pleo": "pleo",
    "Monzo": "monzo",
    "Cabify": "cabify",
    "Chime": "chime",
    "Earnest": "earnest",
    "Junglescout": "junglescout",
    "RocketReach": "rocketreach",
    "SendCloud": "sendcloud",
    "Yieldmo": "yieldmo",
    "Yotpo": "yotpo",
    "Crossbeam": "crossbeam",
    "Forter": "forter",
    "Inflection AI": "inflectionai",
    "Coalition": "coalition",
    "Everlaw": "everlaw",
    # APAC offices
    "Reolink": "reolink",
    "Dropbox": "dropbox",
    "OKX": "okx",
    "Mercari": "mercari",
    "Canonical": "canonical",
    "Cresta": "cresta",
    "Netlify": "netlify",
    "Acquia": "acquia",
    "Applied Intuition": "appliedintuition",
    # Taiwan
    "Dcard": "dcard",
}

# ── SmartRecruiters API tenants ─────────────────────────────────
# Only Bosch confirmed active with APAC DevOps presence.
SMARTRECRUITERS_COMPANIES = {
    "Bosch": "BoschGroup",
}

# ── Lever API slugs ─────────────────────────────────────────────
# Lever is largely deprecated for our targets — most companies migrated.
# Only kept ones with active boards and DevOps relevance.
LEVER_COMPANIES = {
    "Palantir": "palantir",
    "Netflix": "netflix",
    "Plivo": "plivo",
}

# ── Ashby API slugs ─────────────────────────────────────────────
# Ashby is the new-hotness ATS for AI/cloud startups — many have remote roles.
ASHBY_COMPANIES = {
    "OpenAI": "openai",
    "Mistral": "mistral",
    "Notion": "notion",
    "Cursor": "cursor",
    "Perplexity": "perplexity",
    "Replit": "replit",
    "Modal": "modal",
    "Railway": "railway",
    "Supabase": "supabase",
    "Linear": "linear",
}

# ── Remote-first job boards (free public APIs) ──────────────────
# All return foreign / fully-remote roles — perfect for the "stay in TW
# 2 yrs after grad" plan.
REMOTIVE_CATEGORIES = ["devops", "software-dev", "sysadmin"]
HIMALAYAS_CATEGORIES = ["devops-and-sysadmin", "software-development"]

# ── 104.com.tw search keywords ──────────────────────────────────
# Used to generate direct search links + drive cloudscraper-based fetch.
SEARCH_KEYWORDS_104 = [
    "DevOps", "SRE", "Platform Engineer", "Cloud Engineer",
    "Kubernetes", "CI/CD", "維運工程師", "雲端工程師",
    "Infrastructure Engineer", "Site Reliability",
]

# ── Already applied — hide from results ────────────────────────
# Updated 2026-05-14 from user's full applied list
APPLIED_COMPANIES = [
    "realtek", "瑞昱",
    "garmin", "台灣國際航電",
    "trend micro", "趨勢科技",
    "mediatek", "聯發科",
    "supermicro", "美超微",
    "fortinet",
    "delta electronics", "台達電",
    "moxa",
    "ruckus",
    "canonical",
    "zealogics",
    "gmi cloud", "gmi-cloud",
    "motorola solutions", "motorola",
    "dell",
    "hpe",
]

# ── Closed/rejected — hide from results ────────────────────────
CLOSED_COMPANIES = [
    "aws", "amazon web",
    "lenovo", "聯想",
    "ericsson", "愛立信",
    "micron",
]

# ── Confirmed no-fit Taiwan offices (from user) — hide ─────────
NO_FIT_COMPANIES = [
    "appier", "palo alto networks", "akamai", "arista networks",
    "tomtom", "nvidia", "輝達",
]

# ── Never show these ────────────────────────────────────────────
SKIP_COMPANIES = [
    # No DevOps roles / confirmed no match
    "microsoft", "微軟", "intel", "英特爾", "amd", "ibm", "dell", "戴爾",
    "hewlett packard", "hp ", "cisco", "思科", "qualcomm", "高通",
    "broadcom", "博通", "arm ", "yahoo", "雅虎", "canon", "shopee",
    "foodpanda", "binance", "asml", "applied materials", "kla ",
    "nxp semi", "infineon", "st micro", "western digital", "wd ",
    "vmware", "red hat", "hpe", "siemens", "nokia", "logitech", "羅技",
    "rakuten", "樂天", "synopsys", "cadence", "cloudflare", "akamai",
    "f5 networks", "mozilla", "marvell", "netgear", "網件", "arista",
    "pure storage", "keysight", "teradyne", "viewsonic",
    "ubiquiti", "appier", "silicon motion", "tomtom", "grindr",
    "piccollage", "shopback", "zebra technologies", "suse", "nordic semi",
    "silicon labs", "sifive", "maxlinear", "sonicwall", "commscope",
    "virtuozzo", "plume", "ringcentral", "agora", "oracle", "a10 networks",
    "mixerbox", "coupang", "gitlab", "automattic", "uber", "nutanix",
    "worldquant", "seagate", "netapp", "solidigm", "sandvine", "palo alto",
    "crowdstrike", "splunk", "zscaler", "juniper networks", "sap ",
    "servicenow", "dynatrace", "stripe", "crypto.com", "grab ",
    "jfrog", "shopify", "salesforce", "pagerduty",
    "new relic", "workday", "agoda", "booking.com", "vercel",
    # Gambling
    "鈦坦", "titansoft", "opennet",
    # Live coding confirmed
    "bytedance", "字節跳動", "tiktok",
    "goto group", "gotogroup",      # gave up, live coding
    # Already rejected/too senior
    "barco", "巴可", "lilee", "理立系統",
    # Not DevOps
    "netgear", "網件",
]

# ── Role keywords (title match → definitely DevOps/Infra) ──────
TITLE_KEYWORDS = [
    "devops", "devsecops", "sre", "site reliability", "platform engineer",
    "cloud engineer", "infrastructure engineer", "infra engineer",
    "cloud infrastructure", "kubernetes", "k8s", "ci/cd", "cicd", "gitops",
    "deployment engineer", "build engineer", "release engineer",
    "tooling engineer", "production engineer", "reliability engineer",
    "platform reliability", "infrastructure as code",
    "維運工程師", "運維工程師", "雲端工程師", "基礎架構工程師",
    "容器工程師", "系統可靠性", "平台工程師",
]

# ── Loose-mode trigger titles ───────────────────────────────────
# Generic engineering titles that COULD be DevOps if the JD mentions
# enough infra keywords. When title matches one of these, JD must contain
# ≥2 JD_KEYWORDS to qualify (keeps false positives manageable).
SOFTWARE_HIDDEN_TRIGGER = [
    "software engineer", "software developer", "backend engineer",
    "backend developer", "systems engineer", "tools engineer",
    "infrastructure software", "platform developer", "developer experience",
    "developer productivity", "service engineer",
    "後端工程師", "系統工程師", "軟體工程師",
    "it engineer", "it specialist", "system administrator", "sysadmin",
    "資訊工程師", "系統管理員",
]

# ── Keywords in JD body that indicate DevOps/Infra work ────────
JD_KEYWORDS = [
    # Core orchestration / containers
    "kubernetes", "k8s", "docker", "containerd", "openshift",
    # CI/CD pipelines
    "ci/cd", "pipeline", "jenkins", "gitlab ci", "github actions",
    "argocd", "argo cd", "fluxcd", "flux cd", "spinnaker", "tekton",
    "buildkite", "drone ci", "concourse", "circleci", "teamcity",
    # IaC + config mgmt
    "terraform", "ansible", "pulumi", "cloudformation", "puppet", "chef",
    "saltstack", "packer", "vagrant", "kustomize", "helm",
    # Service mesh + networking
    "istio", "linkerd", "consul", "envoy", "service mesh",
    # Observability
    "prometheus", "grafana", "datadog", "splunk", "elk", "fluentd", "loki",
    "opentelemetry", "jaeger", "newrelic", "honeycomb",
    # Cloud
    "aws", "gcp", "azure", "ec2", "eks", "gke", "aks", "lambda",
    "cloud run", "cloudfront",
    # Reliability + practices
    "site reliability", "observability", "gitops", "infrastructure as code",
    "deployment automation", "blue/green", "canary deployment",
    "service level objective", "slo", "sli", "incident response",
    "on-call", "oncall", "runbook",
    # Secrets / config
    "vault", "hashicorp",
    # Storage / data infra (often part of platform work)
    "kafka", "spanner", "bigtable",
    # Chinese
    "維運", "自動化部署", "容器化", "監控", "告警", "雲原生",
]

# ── Max experience years to include ─────────────────────────────
MAX_EXPERIENCE_YEARS = 4

# ── Salary target (used by UI filter only — not for filtering at fetch time) ─
# Lowered to 105w on 2026-05-14 per user — best is 120w but 105w acceptable.
TARGET_ANNUAL_TWD = 1_050_000

# ── Solution Architect role keywords (Tier D — separate block) ─
SOLUTION_ARCHITECT_KEYWORDS = [
    "solution architect", "solutions architect", "solution engineer",
    "sales engineer", "pre-sales", "presales",
    "解決方案架構師", "解決方案工程師", "技術顧問",
]

# ── Top TW local cloud-native companies (Tier B promotion) ─────
TIER_B_COMPANIES = [
    "kkbox", "kkstream", "kkcompany", "fubon", "cathay", "taishin",
    "esun", "玉山", "國泰", "富邦", "台新",
    "17live", "17 media", "17 直播", "playsee",
    "gogoro", "睿能", "hahow", "cake", "cakeresume",
    "swag", "雪豹", "snowy", "lalamove",
    "appworks", "之初", "pinkoi",
    "dcard", "shopline", "iqiyi", "愛奇藝",
    "jkos", "街口", "linepay", "line bank",
    "carousell", "旋轉拍賣",
]

# ── Live-coding red flag — auto-tag warning ────────────────────
LIVE_CODING_PATTERN = (
    r"(live[ -]?cod\w*|whiteboard|白板題?|leetcode|現場\s?cod\w*|"
    r"現場寫|coding\s?test|程式測驗|手寫程式)"
)

# ── Locations to accept for non-104 jobs ────────────────────────
ACCEPT_LOCATIONS = [
    "taiwan", "taipei", "hsinchu", "taichung",
    "singapore",
    "remote",
    "worldwide", "global",
    "apac", "asia",
    "",
]

# ── Locations to reject (specific countries not Taiwan/APAC) ────
REJECT_LOCATIONS = [
    "united states", "- us", ", us", " us,", "usa", "u.s.",
    "canada", "mexico", "brazil", "argentina",
    "united kingdom", " uk,", "- uk", "germany", "france", "netherlands",
    "poland", "romania", "ukraine", "czech", "spain", "italy",
    "ireland", "sweden", "finland", "denmark", "norway", "austria",
    "belgium", "portugal", "switzerland", "hungary", "bulgaria",
    "india", "australia", "new zealand",
    "japan", "korea",
]
