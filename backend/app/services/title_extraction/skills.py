import re

from app.services.title_extraction.rules import EMAIL_RE, HANDLE_RE, URL_RE

SKILL_ALIASES = {
    # programming / markup
    "python", "pyhon", "phyton", "pyton", "java", "javascript", "javascrpt",
    "javasript", "js", "typescript", "ts", "c++", "c#", ".net", "asp.net",
    "vb.net", "php", "ruby", "go", "golang", "rust", "swift", "kotlin", "scala",
    "matlab", "perl", "dart", "sql", "plsql", "t-sql", "tsql", "nosql", "bash",
    "shell", "shell scripting", "powershell", "vba", "groovy", "objective-c",
    "cobol", "fortran", "julia", "elixir", "haskell", "lua", "assembly",
    "solidity", "html", "html5", "css", "css3", "sass", "scss", "xml", "json",
    "yaml", "markdown",
    # frontend
    "react", "react.js", "reactjs", "next.js", "nextjs", "angular", "angularjs",
    "vue", "vue.js", "vuejs", "svelte", "jquery", "bootstrap", "tailwind",
    "tailwindcss", "material ui", "redux", "mobx", "webpack", "babel", "vite",
    "npm", "yarn", "graphql", "apollo", "rest", "restful", "rest api", "ajax",
    "three.js", "d3.js", "chart.js", "wordpress", "drupal", "joomla", "magento",
    "shopify", "woocommerce", "elementor", "webflow",
    # backend / frameworks
    "node", "node.js", "nodejs", "express", "express.js", "nestjs", "django",
    "flask", "fastapi", "spring", "spring boot", "springboot", "hibernate",
    "jpa", "laravel", "symfony", "codeigniter", "rails", "ruby on rails",
    "asp.net core", ".net core", "entity framework", "microservices", "grpc",
    "soap", "kafka", "rabbitmq", "redis", "memcached", "celery", "nginx",
    "apache", "iis", "tomcat", "wildfly", "jboss", "websockets",
    # databases
    "mysql", "postgresql", "postgres", "postgress", "oracle", "sql server",
    "mssql", "mongodb", "mongo", "cassandra", "dynamodb", "firebase",
    "elasticsearch", "snowflake", "bigquery", "redshift", "sqlite", "mariadb",
    "neo4j", "hbase", "hive", "teradata", "db2", "supabase", "prisma",
    # cloud / devops
    "aws", "amazon web services", "azure", "gcp", "google cloud",
    "google cloud platform", "docker", "kubernetes", "kubernets", "k8s",
    "terraform", "ansible", "jenkins", "gitlab ci", "github actions",
    "circleci", "travis ci", "ci/cd", "cicd", "devops", "devsecops", "linux",
    "ubuntu", "centos", "unix", "windows server", "git", "github", "gitlab",
    "bitbucket", "svn", "jira", "confluence", "servicenow", "prometheus",
    "grafana", "datadog", "splunk", "elk", "cloudformation", "openshift",
    "helm", "vagrant", "virtualbox", "vmware", "citrix", "active directory",
    "office 365", "microsoft 365",
    # data / ml / ai
    "machine learning", "deep learning", "data analysis", "data analytics",
    "data science", "data mining", "data visualization", "data engineering",
    "data modeling", "data warehouse", "big data", "nlp",
    "natural language processing", "computer vision", "tensorflow", "pytorch",
    "keras", "scikit-learn", "sklearn", "pandas", "numpy", "scipy",
    "matplotlib", "seaborn", "plotly", "tableau", "power bi", "powerbi",
    "looker", "qlik", "qlikview", "sas", "spss", "stata", "excel",
    "advanced excel", "microsoft excel", "excell", "pivot tables", "vlookup",
    "macros", "a/b testing", "ab testing", "statistics", "statistical analysis",
    "spark", "pyspark", "hadoop", "hdfs", "mapreduce", "airflow", "dbt", "etl",
    "elt", "mlops", "llm", "gpt", "generative ai", "prompt engineering",
    "langchain", "huggingface", "openai", "databricks", "dataiku", "alteryx",
    "knime", "rapidminer", "jupyter", "rstudio",
    # mobile / game
    "android", "ios", "flutter", "react native", "xamarin", "ionic", "swiftui",
    "jetpack compose", "unity", "unreal engine", "cordova",
    # design
    "photoshop", "adobe photoshop", "illustrator", "adobe illustrator",
    "indesign", "figma", "sketch", "adobe xd", "after effects", "premiere pro",
    "lightroom", "canva", "coreldraw", "autocad", "solidworks", "catia", "creo",
    "inventor", "revit", "sketchup", "archicad", "3ds max", "blender", "maya",
    "cinema 4d", "zbrush", "ui design", "ux design", "ux/ui", "user research",
    "wireframing", "prototyping", "motion graphics", "video editing",
    "photography", "graphic design", "typography", "branding",
    # office / business tools
    "microsoft office", "ms office", "word", "powerpoint", "outlook",
    "google workspace", "google sheets", "google analytics", "google ads",
    "adwords", "seo", "sem", "social media marketing", "email marketing",
    "content marketing", "digital marketing", "copywriting", "content writing",
    "crm", "salesforce", "hubspot", "zoho", "sap", "erp", "oracle erp",
    "netsuite", "quickbooks", "xero", "tally", "sage", "myob", "payroll",
    "bookkeeping", "accounting", "financial modeling", "valuation", "budgeting",
    "forecasting", "auditing", "tax preparation", "tax", "ifrs", "gaap",
    "reconciliation", "accounts payable", "accounts receivable", "procurement",
    "supply chain management", "inventory management", "logistics",
    "project management", "agile", "scrum", "kanban", "waterfall", "pmp",
    "six sigma", "lean", "kaizen", "5s", "iso 9001", "quality assurance",
    "quality control", "osha", "haccp",
    # soft skills
    "communication", "communications", "comunication", "communcation",
    "communicaton", "good communication", "verbal communication",
    "written communication", "teamwork", "team work", "team player",
    "collaboration", "leadership", "problem solving", "problem-solving",
    "critical thinking", "analytical skills", "analytical thinking",
    "time management", "organization", "organizational skills",
    "attention to detail", "adaptability", "flexibility", "creativity",
    "innovation", "negotiation", "decision making", "conflict resolution",
    "customer service", "interpersonal skills", "presentation skills",
    "presentations", "public speaking", "multitasking", "stress management",
    "emotional intelligence", "active listening", "coaching", "mentoring",
    "training", "teaching", "research", "reporting", "documentation",
    "stakeholder management", "business analysis", "requirements gathering",
    "data entry", "typing", "10-key", "scheduling", "event planning",
    "office administration",
    # healthcare
    "patient care", "cpr", "first aid", "bls", "acls", "phlebotomy", "ehr",
    "emr", "epic", "cerner", "icd-10", "cpt", "medical coding", "medical billing",
    "medical terminology", "hipaa", "infection control",
    "medication administration", "vital signs", "caregiving", "nursing",
    "clinical research", "gcp", "gmp",
    # engineering / manufacturing
    "plc", "scada", "hmi", "cad", "cam", "cnc", "machining", "welding",
    "soldering", "3d printing", "lean manufacturing", "maintenance",
    "preventive maintenance", "hydraulics", "pneumatics", "electrical wiring",
    "blueprint reading", "schematics", "ansys", "abaqus", "comsol", "labview",
    "simulink", "bim", "hse", "iso 14001",
    # education
    "curriculum development", "lesson planning", "classroom management",
    "tutoring", "assessment", "e-learning", "lms", "moodle", "blackboard",
    "canvas lms",
    # legal / finance / risk
    "contract negotiation", "contract management", "compliance", "gdpr", "aml",
    "kyc", "risk management", "corporate law", "litigation",
    "intellectual property", "paralegal", "legal research", "due diligence",
    "financial analysis", "investment analysis", "portfolio management",
    "credit analysis", "underwriting", "insurance", "internal audit", "sox",
}

try:
    from app.services.title_extraction.lexicon import ESCO_ALIASES

    SKILL_ALIASES.update(ESCO_ALIASES)
except ImportError:
    pass

TOKEN_RE = re.compile(r"[a-z0-9.+#]+(?:[-/][a-z0-9.+#]+)*")
SKILL_SPLIT_RE = re.compile(
    r"\s*[|\u2022\u00b7;\u0964\u0965\u3002\u06d4\uff5c\uff1b\uff0c]\s*"
    r"|\s*[,\uff0c\u3001]\s*"
    r"|\s*&\s*"
    r"|\s+/\s+"
    r"|\s+[-\u2013\u2014]\s+"
    r"|[.!?]\s+"
    r"|\n|\t",
    re.IGNORECASE,
)
LABEL_RE = re.compile(
    r"^(?:(?:technical\s+)?(?:skills?|technologies|tools|tech stack|expertise|stack)"
    r"(?:\s+in)?"
    r"|proficient in|experienced in|experience in|knowledge of|skilled in"
    r"|skilled at|expert in|expertise in|hands[- ]on(?: experience)?"
    r"|passionate about|interested in|focused on|focus on"
    r"|strong (?:knowledge|background|experience)"
    r"|under development in"
    r"|graduated in|degree in|studying)\b\s*(?:[:\-]\s*|\s+)",
    re.IGNORECASE,
)
EX_RE = re.compile(r"^(?:ex|former|retired)[-.\s]+", re.IGNORECASE)
AT_RE = re.compile(r"\s+(?:at|@)\s+.*$", re.IGNORECASE)
EDU_START_RE = re.compile(
    r"^(?:graduated|graduate|graduating|student|bachelor|master|mba|bba|bca"
    r"|mca|b\.?tech|m\.?tech|b\.?e|m\.?e|b\.?sc|m\.?sc|b\.?com|m\.?com"
    r"|ph\.?d|doctorate|postgraduate|undergraduate|diploma|degree|pursuing"
    r"|studying|major)\b",
    re.IGNORECASE,
)
TRAILING_DESC = {"expert", "enthusiast", "addict", "lover", "ninja", "guru",
                 "passionate", "advocate", "evangelist", "professional"}
LEADING_DESC = {"expert", "experienced", "professional"}
ROLE_TOKENS = {
    "developer", "engineer", "manager", "analyst", "designer", "designers",
    "consultant", "specialist", "director", "officer", "coordinator",
    "supervisor", "architect", "administrator", "admin", "technician",
    "assistant", "lead", "leader", "intern", "trainee", "founder", "cofounder",
    "owner", "investor", "advisor", "adviser", "executive", "recruiter",
    "accountant", "auditor", "nurse", "teacher", "professor", "lecturer",
    "instructor", "trainer", "therapist", "lawyer", "attorney", "doctor",
    "physician", "driver", "operator", "agent", "representative", "clerk",
    "secretary", "receptionist", "bartender", "barista", "waiter", "waitress",
    "chef", "cook", "cleaner", "guard", "cashier", "photographer", "artist",
    "musician", "engineers", "developers", "managers", "analysts",
}


def _tokens(text):
    return [t.rstrip(".") for t in TOKEN_RE.findall(text.lower()) if t.rstrip(".")]


SINGLE = set()
PHRASES = set()
for _alias in SKILL_ALIASES:
    _toks = _tokens(_alias)
    if not _toks:
        continue
    if len(_toks) == 1:
        SINGLE.add(_toks[0])
    else:
        PHRASES.add(" ".join(_toks))
MAX_PHRASE = max((len(p.split()) for p in PHRASES), default=1)
SKILL_PHRASE_RE = re.compile(
    r"(?<![A-Za-z0-9])("
    + "|".join(re.escape(a) for a in sorted(SKILL_ALIASES, key=len, reverse=True))
    + r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)


def _norm(text):
    return re.sub(r"\s+", " ", str(text)).strip().lower()


def _clean(seg):
    seg = URL_RE.sub(" ", seg)
    seg = EMAIL_RE.sub(" ", seg)
    seg = HANDLE_RE.sub(" ", seg)
    seg = re.sub(r"\s+", " ", seg).strip(" \t-|:,;.()[]{}<>\"'\u2022\u00b7")
    seg = LABEL_RE.sub("", seg)
    seg = EX_RE.sub("", seg)
    seg = AT_RE.sub("", seg)
    seg = seg.strip(" \t-|:,;.()[]{}<>\"'\u2022\u00b7")
    words = seg.split()
    while len(words) > 1 and words[0].strip(".,;:").lower() in LEADING_DESC:
        words.pop(0)
    while len(words) > 1 and words[-1].strip(".,;:").lower() in TRAILING_DESC:
        words.pop()
    return " ".join(words)


def _has_skill(seg):
    toks = _tokens(seg)
    for i in range(len(toks)):
        if toks[i] in SINGLE:
            return True
        for n in range(2, MAX_PHRASE + 1):
            if i + n <= len(toks) and " ".join(toks[i:i + n]) in PHRASES:
                return True
    return False


def _is_exact_skill(seg):
    toks = _tokens(seg)
    if not toks:
        return False
    if len(toks) == 1:
        return toks[0] in SINGLE
    return " ".join(toks) in PHRASES


def _scan_raw(raw):
    found = []
    seen = set()
    for m in SKILL_PHRASE_RE.finditer(raw):
        seg = _clean(m.group(0))
        if not seg or len(seg) < 2:
            continue
        key = seg.lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(seg)
    return found


def extract_skills(raw, primary_title=""):
    raw = str(raw or "")
    if not raw.strip():
        return ""
    segments = [s for s in SKILL_SPLIT_RE.split(raw) if s and s.strip()]

    title_seg = None
    t = _norm(primary_title)
    if t:
        for i, seg in enumerate(segments):
            if t in _norm(seg):
                title_seg = i
                break
    elif segments and not _is_exact_skill(_clean(segments[0])):
        title_seg = 0

    found = []
    seen = set()
    for i, seg in enumerate(segments):
        if i == title_seg:
            continue
        seg = _clean(seg)
        if not seg or len(seg) < 2 or len(seg) > 45:
            continue
        if EDU_START_RE.match(seg):
            continue
        toks = _tokens(seg)
        if not toks or len(toks) > 5:
            continue
        if any(tok in ROLE_TOKENS for tok in toks):
            continue
        if not _has_skill(seg):
            continue
        key = seg.lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(seg)
    if not found and len(segments) == 1:
        found = _scan_raw(raw)
    return ", ".join(found)
