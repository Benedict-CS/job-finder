"""Role presets — pre-configured keyword bundles for different job roles.

Each preset overrides keyword lists in settings.json when applied.
Add new presets here to expand role coverage.
"""

PRESETS = {
    "devops_sre": {
        "name": "🔧 DevOps / SRE / Platform / Cloud",
        "description": "Container orchestration, CI/CD, infrastructure automation",
        "title_keywords": [
            "devops", "devsecops", "sre", "site reliability", "platform engineer",
            "cloud engineer", "infrastructure engineer", "infra engineer",
            "cloud infrastructure", "kubernetes", "k8s", "ci/cd", "cicd", "gitops",
            "deployment engineer", "build engineer", "release engineer",
            "tooling engineer", "production engineer", "reliability engineer",
            "platform reliability", "infrastructure as code",
            "維運工程師", "運維工程師", "雲端工程師", "基礎架構工程師",
            "容器工程師", "系統可靠性", "平台工程師",
        ],
        "software_hidden_trigger": [
            "software engineer", "software developer", "backend engineer",
            "backend developer", "systems engineer", "tools engineer",
            "infrastructure software", "platform developer", "developer experience",
            "developer productivity", "service engineer",
            "後端工程師", "系統工程師", "軟體工程師",
            "it engineer", "it specialist", "system administrator", "sysadmin",
            "資訊工程師", "系統管理員",
        ],
        "jd_keywords": [
            "kubernetes", "k8s", "docker", "containerd", "openshift",
            "ci/cd", "pipeline", "jenkins", "gitlab ci", "github actions",
            "argocd", "argo cd", "fluxcd", "flux cd", "spinnaker", "tekton",
            "buildkite", "drone ci", "concourse", "circleci", "teamcity",
            "terraform", "ansible", "pulumi", "cloudformation", "puppet", "chef",
            "saltstack", "packer", "vagrant", "kustomize", "helm",
            "istio", "linkerd", "consul", "envoy", "service mesh",
            "prometheus", "grafana", "datadog", "splunk", "elk", "fluentd", "loki",
            "opentelemetry", "jaeger", "newrelic", "honeycomb",
            "aws", "gcp", "azure", "ec2", "eks", "gke", "aks", "lambda",
            "cloud run", "cloudfront",
            "site reliability", "observability", "gitops", "infrastructure as code",
            "deployment automation", "blue/green", "canary deployment",
            "service level objective", "slo", "sli", "incident response",
            "on-call", "oncall", "runbook",
            "vault", "hashicorp", "kafka", "spanner", "bigtable",
            "維運", "自動化部署", "容器化", "監控", "告警", "雲原生",
        ],
        "solution_architect_keywords": [
            "solution architect", "solutions architect", "solution engineer",
            "sales engineer", "pre-sales", "presales",
            "解決方案架構師", "解決方案工程師", "技術顧問",
        ],
        "search_keywords_104": [
            "DevOps", "SRE", "維運工程師", "雲端工程師",
            "Platform Engineer", "Cloud Engineer", "Infrastructure Engineer",
            "Site Reliability", "Kubernetes", "容器工程師",
            "Solution Architect", "解決方案架構師",
        ],
        "search_keywords_1111": [
            "DevOps", "SRE", "Platform Engineer", "Cloud Engineer", "Kubernetes",
            "維運工程師", "雲端工程師", "Site Reliability", "容器工程師",
        ],
        "search_keywords_cakeresume": [
            "DevOps", "SRE", "維運工程師", "雲端工程師",
            "Platform Engineer", "Cloud Engineer", "Infrastructure Engineer",
            "Kubernetes", "Site Reliability",
        ],
        "search_keywords_yourator": [
            "DevOps", "SRE", "Platform Engineer", "Cloud Engineer",
            "Infrastructure Engineer", "Kubernetes", "Site Reliability",
            "維運", "雲端工程師",
        ],
        "search_keywords_linkedin": [
            "DevOps", "SRE", "Site Reliability Engineer",
            "Platform Engineer", "Cloud Engineer", "Infrastructure Engineer",
            "Kubernetes", "維運工程師", "GitOps", "CI/CD engineer",
            "容器工程師", "雲端工程師",
        ],
        "remoteok_kws": ["devops", "sre", "platform", "infrastructure",
                         "kubernetes", "k8s", "cloud", "site reliability",
                         "ci/cd", "docker"],
        "remotive_search_kws": ["sre", "platform engineer", "kubernetes",
                                 "site reliability"],
        "him_devops_cats": [
            "devops", "devops-and-sysadmin", "site-reliability-engineer",
            "site-reliability", "platform-engineer", "platform-engineering",
            "infrastructure", "cloud-engineer", "cloud-engineering",
            "kubernetes", "sysadmin", "systems-administrator", "backend-engineer",
        ],
        "him_title_kws": ["devops", "sre", "site reliability", "platform",
                          "kubernetes", "cloud engineer", "infra"],
    },

    "storage_engineer": {
        "name": "💾 Storage Engineer / Distributed Systems",
        "description": "Filesystems, distributed storage, databases, NAS/SAN",
        "title_keywords": [
            "storage engineer", "storage developer", "distributed systems",
            "database engineer", "filesystem engineer", "san engineer",
            "nas engineer", "object storage", "block storage",
            "儲存工程師", "分散式系統", "資料庫工程師",
        ],
        "software_hidden_trigger": [
            "software engineer", "software developer", "backend engineer",
            "systems engineer", "後端工程師", "系統工程師", "軟體工程師",
        ],
        "jd_keywords": [
            "ceph", "minio", "s3", "gcs", "swift", "rook", "longhorn",
            "zfs", "btrfs", "xfs", "ext4", "lvm", "raid",
            "lustre", "gluster", "beegfs", "weka", "vast", "pure storage",
            "iscsi", "nfs", "smb", "cifs",
            "kafka", "pulsar", "rabbitmq", "spanner", "cockroachdb",
            "cassandra", "scylla", "tidb", "yugabyte", "vitess",
            "postgresql", "mysql", "rocksdb", "leveldb", "foundationdb",
            "etcd", "consul", "zookeeper", "raft", "paxos",
            "distributed", "replication", "sharding", "consensus",
            "high availability", "fault tolerance",
            "儲存", "資料庫", "分散式",
        ],
        "solution_architect_keywords": [
            "storage architect", "data architect", "database architect",
            "solution architect", "解決方案架構師",
        ],
        "search_keywords_104": [
            "Storage Engineer", "儲存工程師", "Database Engineer",
            "資料庫工程師", "Distributed Systems", "分散式系統",
        ],
        "search_keywords_1111": [
            "Storage Engineer", "儲存工程師", "Database",
            "資料庫工程師", "分散式系統",
        ],
        "search_keywords_cakeresume": [
            "Storage", "Distributed Systems", "Database Engineer",
            "資料庫工程師", "儲存工程師",
        ],
        "search_keywords_yourator": [
            "Storage", "Database", "資料庫工程師", "Distributed",
        ],
        "search_keywords_linkedin": [
            "Storage Engineer", "Database Engineer", "Distributed Systems",
            "Filesystem", "Database SRE",
        ],
        "remoteok_kws": ["storage", "database", "distributed", "filesystem"],
        "remotive_search_kws": ["storage", "database", "distributed systems"],
        "him_devops_cats": ["software-development", "backend-engineer"],
        "him_title_kws": ["storage", "database", "distributed"],
    },

    "frontend": {
        "name": "🎨 Frontend / Web Developer",
        "description": "React, Vue, TypeScript, browser engineering",
        "title_keywords": [
            "frontend", "front-end", "front end", "web developer",
            "ui engineer", "react developer", "vue developer", "angular developer",
            "fullstack", "full-stack", "full stack",
            "前端工程師", "網頁工程師", "全端工程師",
        ],
        "software_hidden_trigger": [
            "software engineer", "software developer", "web engineer",
            "軟體工程師",
        ],
        "jd_keywords": [
            "react", "vue", "angular", "svelte", "next.js", "nextjs", "nuxt",
            "typescript", "javascript", "tailwind", "css", "sass", "less",
            "webpack", "vite", "rollup", "esbuild", "turbopack",
            "redux", "mobx", "zustand", "jotai", "recoil",
            "graphql", "apollo", "trpc", "rest api",
            "node.js", "nodejs", "deno", "bun",
            "前端", "網頁", "react", "vue",
        ],
        "solution_architect_keywords": ["solution architect", "解決方案架構師"],
        "search_keywords_104": [
            "Frontend Engineer", "前端工程師", "React Developer",
            "Vue Developer", "Web Developer", "網頁工程師",
        ],
        "search_keywords_1111": [
            "Frontend", "前端工程師", "React", "Vue", "網頁工程師",
        ],
        "search_keywords_cakeresume": [
            "Frontend", "React", "Vue", "前端工程師",
        ],
        "search_keywords_yourator": [
            "Frontend", "React", "Vue", "前端工程師",
        ],
        "search_keywords_linkedin": [
            "Frontend Engineer", "React Engineer", "Vue Engineer",
            "Web Developer", "Fullstack Engineer",
        ],
        "remoteok_kws": ["frontend", "react", "vue", "javascript", "typescript"],
        "remotive_search_kws": ["frontend", "react", "vue"],
        "him_devops_cats": ["software-development", "frontend-development"],
        "him_title_kws": ["frontend", "react", "vue", "web"],
    },

    "ml_ai": {
        "name": "🤖 ML / AI Engineer",
        "description": "Machine learning, deep learning, MLOps",
        "title_keywords": [
            "machine learning engineer", "ml engineer", "ai engineer",
            "deep learning engineer", "ml researcher", "ai researcher",
            "data scientist", "applied scientist", "research engineer",
            "mlops engineer", "ml platform", "ml infrastructure",
            "機器學習工程師", "人工智慧工程師", "資料科學家",
        ],
        "software_hidden_trigger": [
            "software engineer", "backend engineer", "research engineer",
            "後端工程師", "軟體工程師",
        ],
        "jd_keywords": [
            "pytorch", "tensorflow", "jax", "keras", "scikit-learn",
            "transformers", "huggingface", "llama", "gpt", "llm",
            "diffusion", "stable diffusion", "neural network", "deep learning",
            "embedding", "rag", "vector database", "pinecone", "weaviate", "qdrant",
            "milvus", "chroma", "faiss",
            "mlflow", "kubeflow", "ray", "wandb", "sagemaker",
            "cuda", "gpu", "triton", "vllm", "tensorrt",
            "python", "numpy", "pandas", "scipy",
            "機器學習", "深度學習", "神經網路",
        ],
        "solution_architect_keywords": [
            "ai architect", "ml architect", "solution architect", "解決方案架構師",
        ],
        "search_keywords_104": [
            "Machine Learning Engineer", "ML Engineer", "AI Engineer",
            "機器學習工程師", "人工智慧工程師", "MLOps",
        ],
        "search_keywords_1111": [
            "Machine Learning", "ML Engineer", "AI Engineer",
            "機器學習工程師",
        ],
        "search_keywords_cakeresume": [
            "Machine Learning", "ML Engineer", "AI Engineer", "MLOps",
        ],
        "search_keywords_yourator": [
            "Machine Learning", "AI", "ML", "Data Scientist",
        ],
        "search_keywords_linkedin": [
            "Machine Learning Engineer", "ML Engineer", "AI Engineer",
            "Deep Learning Engineer", "MLOps Engineer",
        ],
        "remoteok_kws": ["machine learning", "ml", "ai", "deep learning",
                         "data science", "mlops"],
        "remotive_search_kws": ["machine learning", "ml engineer", "ai"],
        "him_devops_cats": ["software-development", "data-science"],
        "him_title_kws": ["machine learning", "ml engineer", "ai", "data scientist"],
    },

    "backend": {
        "name": "⚙️ Backend Engineer",
        "description": "Server-side APIs, microservices, databases",
        "title_keywords": [
            "backend engineer", "back-end engineer", "back end engineer",
            "server engineer", "api engineer", "microservices engineer",
            "後端工程師", "伺服器工程師",
        ],
        "software_hidden_trigger": [
            "software engineer", "software developer", "service engineer",
            "後端工程師", "軟體工程師",
        ],
        "jd_keywords": [
            "go", "golang", "java", "kotlin", "scala", "rust", "python", "node.js",
            "ruby", "rails", "spring", "spring boot", "django", "flask", "fastapi",
            "express", "nestjs", "gin", "echo", "fiber",
            "postgresql", "mysql", "mongodb", "redis", "elasticsearch",
            "kafka", "rabbitmq", "grpc", "rest", "graphql",
            "microservices", "monolith", "soa", "api gateway",
            "docker", "kubernetes",
            "後端", "微服務",
        ],
        "solution_architect_keywords": ["solution architect", "解決方案架構師"],
        "search_keywords_104": [
            "Backend Engineer", "後端工程師", "Server Engineer",
            "API Engineer", "Microservices",
        ],
        "search_keywords_1111": [
            "Backend", "後端工程師", "API", "Server",
        ],
        "search_keywords_cakeresume": [
            "Backend", "Server", "後端工程師", "API",
        ],
        "search_keywords_yourator": [
            "Backend", "Server", "後端工程師",
        ],
        "search_keywords_linkedin": [
            "Backend Engineer", "Server Engineer", "API Engineer",
        ],
        "remoteok_kws": ["backend", "server", "api", "go", "rust", "python"],
        "remotive_search_kws": ["backend", "server", "api"],
        "him_devops_cats": ["software-development", "backend-engineer"],
        "him_title_kws": ["backend", "server", "api"],
    },

    "custom": {
        "name": "✏️ Custom",
        "description": "Start from scratch — fill in all keywords yourself",
        "title_keywords": [],
        "software_hidden_trigger": [],
        "jd_keywords": [],
        "solution_architect_keywords": [],
        "search_keywords_104": [],
        "search_keywords_1111": [],
        "search_keywords_cakeresume": [],
        "search_keywords_yourator": [],
        "search_keywords_linkedin": [],
        "remoteok_kws": [],
        "remotive_search_kws": [],
        "him_devops_cats": [],
        "him_title_kws": [],
    },
}
