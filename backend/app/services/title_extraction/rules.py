"""Rule-based job-title extraction (ported from `full_rules_run.py`).

Extracts only literal title spans found in the source text (first title,
URL/email/handle stripping, prefix cleanup, strict span validation,
generic employee-title rejection). C-suite abbreviations are expanded
(`COO` -> `Chief Operating Officer`). Keywords also match across `_`
separators (`software_developer`) and common misspellings (`devoloper`).
Everything here is pure regex/stdlib — no pandas, no model, no I/O.
"""
from __future__ import annotations

import re

KEYWORDS = [
    "analyst", "analysist", "analysis", "analytics", "developer", "engineer",
    "manager", "administrator", "inspector", "support", "designer", "consultant",
    "programmer", "technician", "coordinator", "supervisor", "accountant",
    "scientist", "researcher", "architect", "clerk", "officer", "investor",
    "specialist", "professor", "teacher", "trainer", "physician", "doctor",
    "nurse", "veterinarian", "lawyer", "attorney", "controller", "auditor",
    "recruiter", "chemist", "biologist", "economist", "statistician",
    "vice",
    "president",
    "physiotherapist", "director", "advisor", "adviser",
    "assistant", "assistent", "representative", "executive", "agent", "receptionist",
    "secretary", "bookkeeper", "paralegal", "planner", "buyer", "scheduler",
    "dispatcher", "leader", "operator", "worker", "driver", "guard",
    "electrician", "mechanic", "plumber", "welder", "carpenter", "painter",
    "mason", "foreman", "machinist", "assembler", "fabricator", "technologist",
    "testing", "tester",
    "sharpener", "pointer", "appointor", "host", "hostess", "cook", "chef",
    "waiter", "waitress", "barista", "cashier", "cleaner", "janitor",
    "housekeeper", "steward", "attendant", "picker", "packer", "stocker",
    "anesthesiologist", "anaesthesiologist", "anesthetist", "anaesthetist",
    "radiologist", "pathologist", "pediatrician", "paediatrician",
    "gynecologist", "gynaecologist", "obstetrician", "cardiologist",
    "oncologist", "neurologist", "psychiatrist", "pharmacist", "dentist",
    "surgeon", "therapist", "psychologist", "counselor", "counsellor",
    "paramedic", "midwife", "dietitian", "nutritionist", "caregiver", "orderly",
    "anchor", "presenter", "producer", "editor", "copywriter", "journalist",
    "reporter", "writer", "translator", "interpreter", "photographer",
    "videographer", "animator", "artist", "actor", "musician",
    "facilitator", "apprentice", "intern", "trainee", "volunteer", "employee",
    "servant", "tutor", "lecturer", "instructor", "educator", "librarian",
    "farmer", "gardener", "pilot", "priest", "vet",
    # common misspellings in the source data (detection only: the returned
    # title stays the literal span, uncorrected)
    "devoloper", "developper", "develper", "programer",
    "maneger", "engeneer", "enginner", "adminstrator", "administator",
    "desingner", "desiner", "techician", "coordinater",
    "superviser", "accountent", "acountant", "recruter", "asistant",
    "anlayst", "consaltant", "specalist",
    "expert",
    "minister",
    "anthropologist",
    "documentalist",
]

MORE_COMMON_JOB_TITLE_KEYWORDS = [
    # Corporate and leadership
    "chair", "chairperson", "chairman", "chairwoman",
    "founder", "co-founder", "cofounder", "proprietor",
    "principal", "patron", "trustee", "treasurer",
    "governor", "commissioner", "chancellor",
    "provost", "dean", "presiding officer",

    # Technology and IT
    "coder", "webmaster", "sysadmin", "devops",
    "sre", "sdet", "dba", "integrator",
    "implementer", "maintainer", "configurator",
    "customizer", "validator", "troubleshooter",
    "debugger", "administrator", "technologist",

    # Business and operations
    "entrepreneur", "franchisee", "dealer",
    "distributor", "reseller", "vendor",
    "wholesaler", "retailer", "importer", "exporter",
    "broker", "underwriter", "actuary", "appraiser",
    "assessor", "evaluator", "estimator",
    "negotiator", "mediator", "arbitrator",
    "facilitator", "moderator", "ombudsman",

    # Finance and insurance
    "bookkeeper", "paymaster", "treasurer",
    "controller", "custodian", "trustee",
    "actuary", "underwriter", "adjuster",
    "appraiser", "valuator", "broker",
    "stockbroker", "dealer", "trader",
    "mortgagee", "lender", "collector",

    # Human resources and staffing
    "headhunter", "interviewer", "assessor",
    "onboarder", "staffer", "timekeeper",
    "paymaster", "jobseeker", "headhunter",

    # Engineering and technical trades
    "toolmaker", "patternmaker", "mouldmaker",
    "moldmaker", "millwright", "machinist",
    "blacksmith", "locksmith", "glazier",
    "plasterer", "roofer", "tiler", "plasterman",
    "stonemason", "bricklayer", "ironworker",
    "pipefitter", "boilermaker", "rigger",
    "scaffolder", "steelworker", "foundryman",
    "upholsterer", "gunsmith", "watchmaker",
    "jeweler", "jeweller", "horologist",

    # Logistics and transportation
    "forwarder", "freightliner", "shipbroker",
    "stevedore", "dockworker", "longshoreman",
    "seafarer", "mariner", "helmsman",
    "navigator", "chauffeur", "motorman",
    "conductor", "signalman", "dispatcher",
    "courier", "messenger", "postman", "postwoman",

    # Healthcare
    "internist", "geriatrician", "neonatologist",
    "rheumatologist", "hematologist", "haematologist",
    "oncologist", "neurologist", "psychoanalyst",
    "orthodontist", "periodontist", "endodontist",
    "prosthodontist", "podiatrist", "audiometrist",
    "optician", "pathologist", "cytologist",
    "histologist", "embalmer", "mortician",
    "phlebotomist", "radiotherapist", "dosimetrist",

    # Science and academics
    "statistician", "demographer", "criminologist",
    "anthropologist", "archaeologist", "archeologist",
    "paleontologist", "palaeontologist",
    "oceanographer", "hydrologist", "seismologist",
    "volcanologist", "mineralogist", "petrologist",
    "ornithologist", "entomologist", "mycologist",
    "ichthyologist", "herpetologist", "bacteriologist",
    "virologist", "parasitologist", "pharmacologist",

    # Media and creative
    "screenwriter", "playwright", "lyricist",
    "songwriter", "columnist", "essayist",
    "copyeditor", "proofreader", "ghostwriter",
    "scriptwriter", "storyteller", "cartoonist",
    "caricaturist", "calligrapher", "typographer",
    "cinematographer", "choreographer",
    "voiceover artist", "dubber", "stuntman",
    "stuntwoman", "puppeteer", "magician",

    # Hospitality and services
    "sommelier", "mixologist", "confectioner",
    "pastrycook", "pastrychef", "fishmonger",
    "greengrocer", "baker", "butcher",
    "launderer", "drycleaner", "valet",
    "bellhop", "bellboy", "doorman",
    "groundskeeper", "caretaker", "custodian",
    "lawnkeeper", "poolkeeper", "lifeguard",

    # Agriculture and outdoor work
    "rancher", "herdsman", "shepherd",
    "dairyman", "dairymaid", "beekeeper",
    "apiarist", "vintner", "winemaker",
    "viticulturist", "sericulturist",
    "aquaculturist", "fisherman", "fisherwoman",
    "gamekeeper", "forester", "arborist",

    # Public service and law
    "bailiff", "coroner", "sheriff",
    "constable", "detective", "marshal",
    "peacekeeper", "firefighter", "firewarden",
    "ombudsman", "legislator", "parliamentarian",
    "alderman", "councillor", "councilor",

    # Other occupations
    "auctioneer", "appraiser", "realtor",
    "auctioneer", "undertaker", "mortician",
    "genealogist", "genealogist", "cartographer",
    "taxidermist", "prospector", "lapidary",
    "gemcutter", "horologist", "saddler",
    "cobbler", "shoemaker", "tailor",
    "seamster", "seamstress", "milliner",
    "furrier", "dyer", "weaver",
    "spinner", "embroiderer", "potter",
    "ceramicist", "glassblower", "woodworker",
    # ---- second batch (MORE_COMMON_JOB_TITLE_KEYWORDS additions) ----
    "accountant", "actuary", "agronomist", "anthropologist",
    "biologist", "chemist", "economist", "geologist", "historian",
    "mathematician", "physicist", "statistician", "zoologist",
    "sociologist", "psychologist", "psychiatrist", "pathologist",
    "radiologist", "cardiologist", "neurologist", "oncologist",
    "pediatrician", "gynecologist", "anesthesiologist", "dermatologist",
    "orthodontist", "optometrist", "optician", "veterinarian", "midwife",
    "paramedic", "dietitian", "nutritionist", "physiotherapist",
    "chiropractor", "phlebotomist", "sonographer", "technologist",
    "cartographer", "archivist", "curator", "librarian", "documentalist",
    "diplomat", "politician", "minister", "magistrate", "judge",
    "prosecutor", "notary", "paralegal", "mediator", "arbitrator",
    "appraiser", "valuer", "underwriter", "actuary", "trader", "dealer",
    "economist", "financier", "banker", "teller", "cashier", "broker",
    "realtor", "surveyor", "valuer", "insurer", "adjuster", "assessor",
    "estimator", "inspector", "examiner", "investigator", "detective",
    "security officer", "firefighter", "policeman", "policewoman",
    "soldier", "sailor", "commander", "sergeant", "captain", "lieutenant",
    "colonel", "general", "missionary", "clergyman", "pastor", "priest",
    "theologian", "coach", "mentor", "tutor", "proctor", "examiner",
    "dean", "registrar", "superintendent", "principal", "provost",
    "chancellor", "rector", "curator", "designer", "illustrator", "artist",
    "sculptor", "painter", "composer", "musician", "singer", "dancer",
    "choreographer", "actor", "actress", "director", "screenwriter",
    "playwright", "animator", "architect", "stylist", "model",
    "broadcaster", "commentator", "columnist", "blogger", "publisher",
    "proofreader", "typesetter", "copyeditor", "lexicographer",
    "speechwriter", "ghostwriter", "curator", "auctioneer", "conservator",
    "restorer", "navigator", "aviator", "airman", "seafarer", "mariner",
    "fisherman", "rancher", "agriculturist", "horticulturist", "arborist",
    "forester", "logger", "miner", "driller", "blaster", "miller",
    "butcher", "baker", "confectioner", "brewer", "distiller", "sommelier",
    "waiter", "waitress", "housekeeper", "concierge", "porter", "bellhop",
    "usher", "groundskeeper", "landscaper", "caretaker", "repairer",
    "installer", "fabricator", "machinist", "millwright", "toolmaker",
    "blacksmith", "locksmith", "upholsterer", "roofer", "tiler", "glazier",
    "plasterer", "bricklayer", "mason", "paver", "rigger", "fitter",
    "assembler", "packager", "packer", "picker", "stockkeeper",
    "storekeeper", "shopkeeper", "salesperson", "salesman", "saleswoman",
    "telemarketer", "merchandiser", "promoter", "fundraiser", "lobbyist",
    "advocate", "spokesperson", "ambassador", "ombudsman", "commissioner",
    "trustee", "chairperson", "chairman", "chairwoman", "board member",
    "fellow", "scholar", "postdoctoral researcher", "postdoc",
    "research fellow", "resident", "registrar", "intern", "consultant",
]

MEDICAL_JOB_TITLE_KEYWORDS = [
    "physician", "doctor", "surgeon", "nurse", "dentist", "pharmacist",
    "veterinarian", "anesthesiologist", "anaesthesiologist", "anesthetist",
    "anaesthetist", "radiologist", "pathologist", "pediatrician",
    "paediatrician", "gynecologist", "gynaecologist", "obstetrician",
    "cardiologist", "oncologist", "neurologist", "psychiatrist",
    "dermatologist", "ophthalmologist", "optometrist", "orthopedist",
    "orthopaedist", "urologist", "nephrologist", "endocrinologist",
    "gastroenterologist", "pulmonologist", "rheumatologist", "hematologist",
    "haematologist", "immunologist", "geriatrician", "radiotherapist",
    "medical oncologist", "neuropathologist", "microbiologist", "virologist",
    "epidemiologist", "toxicologist", "histopathologist", "cytopathologist",
    "hematopathologist", "forensic pathologist", "general practitioner",
    "family physician", "internist", "intensivist", "hospitalist",
    "neonatologist", "perinatologist", "reproductive endocrinologist",
    "pain specialist", "palliative care physician", "emergency physician",
    "medical officer", "chief medical officer", "clinical officer",
    "resident physician", "medical resident", "medical intern",
    "house officer", "fellow", "registrar", "medical superintendent",
    "medical director", "nursing officer", "registered nurse", "staff nurse",
    "nurse practitioner", "nurse anesthetist", "nurse anaesthetist",
    "nurse educator", "nurse manager", "nursing supervisor", "midwife",
    "paramedic", "physician assistant", "medical assistant", "dental surgeon",
    "orthodontist", "periodontist", "endodontist", "prosthodontist",
    "oral surgeon", "oral pathologist", "dental hygienist",
    "dental technician", "dental therapist", "clinical pharmacist",
    "hospital pharmacist", "pharmacy technician", "clinical psychologist",
    "counselling psychologist", "psychotherapist", "therapist",
    "physiotherapist", "occupational therapist", "speech therapist",
    "speech language pathologist", "respiratory therapist", "radiographer",
    "radiologic technologist", "sonographer", "ultrasonographer",
    "medical technologist", "laboratory technologist",
    "medical laboratory scientist", "medical laboratory technician",
    "phlebotomist", "cytotechnologist", "histotechnologist",
    "biomedical scientist", "clinical scientist", "clinical researcher",
    "clinical research associate", "clinical research coordinator",
    "clinical data manager", "medical researcher", "medical scientist",
    "healthcare administrator", "hospital administrator",
    "health information manager", "medical records officer", "medical coder",
    "medical transcriptionist", "dietitian", "nutritionist", "audiologist",
    "optician", "orthotist", "prosthetist", "chiropractor", "podiatrist",
    "chiropractic physician", "athletic trainer", "acupuncturist",
    "homeopath", "ayurvedic doctor", "ayurvedic physician", "naturopath",
    "unani physician", "siddha physician", "health inspector", "sanitarian",
    "infection control practitioner", "occupational health physician",
    "public health physician", "public health specialist",
    "medical representative",
]

TECH = {
    "angular", "angularjs", "react", "reactjs", "vue", "vuejs", "node", "nodejs",
    "node.js", "javascript", "js", "typescript", "ts", "java", ".net", "dotnet",
    "asp.net", "php", "python", "django", "flask", "laravel", "spring", "springboot",
    "nestjs", "nextjs", "next.js", "ionic", "c", "c++", "c#", "sql", "mysql",
    "postgresql", "mongodb", "oracle", "azure", "aws", "gcp", "docker", "kubernetes",
    "jenkins", "git", "html", "css", "sass", "bootstrap", "jquery", "redux",
    "graphql", "rest", "api", "firebase", "flutter", "flutterflow", "figma",
    "blazor", "mvc", "hibernate", "j2ee", "j2se", "wordpress", "sharepoint",
    "android", "ios", "kotlin", "swift", "solidity", "react-native", "reactnative",
    "dart", "native", "jetpack", "compose",
}
ROLE_PREFIX = {
    "software", "full", "fullstack", "full-stack", "frontend", "front-end",
    "backend", "back-end", "web", "mobile", "ui", "ux", "qa", "senior", "junior",
    "lead", "principal", "technical", "product", "project", "program", "business",
    "systems", "system", "network", "solutions", "application", "applications",
    "platform", "devops", "site", "reliability", "machine", "data", "cloud",
    "embedded", "firmware", "hardware", "test", "automation", "sales", "marketing",
    "finance", "financial", "hr", "operations", "customer", "research", "quality",
    "plant", "production", "maintenance", "supply", "logistics", "procurement",
    "risk", "compliance", "audit", "tax", "legal", "medical", "clinical",
}
COMPOUND_ROLES = {
    "entrepreneur", "founder", "co-founder", "owner", "songwriter", "illustrator",
    "dj", "model", "strategist", "creator", "coach", "mentor", "composer",
    "arranger", "singer", "curator", "gallerist", "performer", "freelancer",
}
ABBREV = {
    "CEO": "Chief Executive Officer",
    "COO": "Chief Operating Officer",
    "CFO": "Chief Financial Officer",
    "CTO": "Chief Technology Officer",
    "CIO": "Chief Information Officer",
    "CMO": "Chief Marketing Officer",
    "CHRO": "Chief Human Resources Officer",
    "CRO": "Chief Revenue Officer",
    "CPO": "Chief Product Officer",
    "CDO": "Chief Data Officer",
    "CAO": "Chief Administrative Officer",
    "CISO": "Chief Information Security Officer",
    "CNO": "Chief Nursing Officer",
}
KEYWORDS += [a.lower() for a in ABBREV]
KEYWORDS += [k.lower() for k in MORE_COMMON_JOB_TITLE_KEYWORDS]
KEYWORDS += [k.lower() for k in MEDICAL_JOB_TITLE_KEYWORDS]
# de-duplicate while preserving order (first occurrence wins)
KEYWORDS = list(dict.fromkeys(k.strip().lower() for k in KEYWORDS if k and k.strip()))
ABBREV_RE = re.compile(r"\b(" + "|".join(sorted(ABBREV, key=len, reverse=True)) + r")s?\b",
                       re.IGNORECASE)
TRAILING = r"(?:QA|QC|Sr\.?|Jr\.?|II|III|IV|Lead)"
GENERIC_BARE = {
    "analyst", "developer", "engineer", "manager", "consultant", "administrator",
    "inspector", "support", "specialist", "officer", "programmer",
    "coordinator", "supervisor", "intern", "trainee", "apprentice", "employee",
    "assistant", "worker", "operator", "representative", "agent", "driver", "guard",
}
# title mappings: maps developmental phrases to canonical titles
TITLE_MAPPINGS = {
    "software development": "software developer",
    "web development": "web developer",
}
REJECT_TITLES_RE = re.compile(
    r"^(?:employees?|public service employees?|field service employees?)$",
    re.IGNORECASE,
)
# "ex-developer" / "ex developer" titles are rejected outright; the rest of
# the row is still checked for other titles.
EX_LEAD_RE = re.compile(r"^ex[\s-]", re.IGNORECASE)
# standalone reject words, anywhere in the extracted title
# ("Software Expert" -> rejected, "hiring manager" already stripped to
# "manager" by JUNK_LEAD before this check runs)
NOISE_WORD_RE = re.compile(
    r"\b(?:hiring|looking|applied|employees?)\b", re.IGNORECASE,
)
# Leading junk stripped before keyword matching: hiring-ad words, management
# speak, degree prefixes and separator lead-ins.
#   "hiring & manager"                       -> "manager"
#   "lead.manager"                           -> "manager"
#   "1st degree teacher"                     -> "teacher"
#   "hiring department profetionsal manager" -> "manager"
JUNK_LEAD = (
    "hiring", "looking", "applied", "apply", "management",
    "department", "dept", "degree",
    "professional", "profetionsal", "profesional",
    "dynamic", "results", "driven", "seeking", "searching",
    # job-seeker / label lead-ins:
    #   "working as java developer"   -> "java developer"
    #   "finding java developer"      -> "java developer"
    #   "find any jobs python dev"    -> "python developer"
    #   "retirement: java developer"  -> "java developer"
    "work", "working", "finding", "find", "any", "jobs",
    "retirement", "retired",
)
# honorifics only count with their period, so "MS SQL developer" survives:
#   "dr. data engineer" -> "data engineer"
HONORIFIC_RE = re.compile(r"^(?:dr|mr|mrs|ms|prof|sir|rev|hon)\.\s*", re.IGNORECASE)
# "job" needs its colon so real titles like "Job Coach" survive:
#   "job : as python developer" -> "python developer"
JOB_LEAD_RE = re.compile(r"^jobs?\b\s*[:.]\s*", re.IGNORECASE)
# "lead"/"leads" only count as junk behind a separator, so the real titles
# "lead developer" and "Lead Manager" survive while "lead.manager" -> "manager"
JUNK_LEAD_SEP = ("lead", "leads")
JUNK_LEAD_RE = re.compile(
    r"^(?:(?:" + "|".join(JUNK_LEAD) + r")\b\s*(?:[.&/]|&)?\s*"
    r"|(?:leads?)\b\s*(?:[.&/]|&)\s*"
    r"(?:(?:of|and|for|the|to|in)\s+)*)+",
    re.IGNORECASE,
)
# "_" is a word character, so \b does not fire inside software_developer.
# Use lookarounds that treat "_" as a boundary instead.
KW_RE = re.compile(
    r"(?<![A-Za-z0-9])(" + "|".join(sorted(KEYWORDS, key=len, reverse=True))
    + r")(?:es|s)?(?![A-Za-z0-9])",
    re.IGNORECASE,
)
SPLIT_RE = re.compile(
    r"\s*\|\|?\s*|\s*@\s*|\s+at\s+|\s+sirketinde\s+|\s+\u015firketinde\s+"
    r"|\s+[-\u2013\u2014]\s+|\s*[\u2022\u00b7]\s*"
    # "#" splits everywhere except right after c/f (the only real "#"
    # languages), so "c#" stays whole but "DBA#Business" splits:
    #   "#python developer" -> python developer, "c# developer" -> c# developer
    #   "DBA#Business Manager" -> DBA | Business Manager
    r"|(?<![cfCF])#"
    # "\" is a separator too: "sql\sql developer" -> sql | sql developer
    # (first piece has no keyword -> skipped, "sql developer" wins)
    r"|\\+"
    r"|\s*[,;*]\s*"
    r"|\s*[\u0964\u0965\u3002\u06d4\uff5c\uff1b\uff0c]\s*"
    r"|\s+as an?\s+|\s+by training\s+",
    re.IGNORECASE,
)
PREFIX_RE = re.compile(
    r"^(?:your\s+)?(?:desired\s+position|position|applied\s+position|role)"
    r"(?:\s*[:\-]\s*|\s+as\s+(?:an?\s+)?|\s+at\s+)",
    re.IGNORECASE,
)
EMPLOY_RE = re.compile(r"^(employed|employee)\s+", re.IGNORECASE)
ASPIRING_RE = re.compile(r"^aspiring(?:\s+to\s+(?:be|become))?(?:\s+(?:a|an))?\s+", re.IGNORECASE)
FLUFF_RE = re.compile(r"^(?:former|retired|seeking|looking for|experienced|passionate)\s+", re.IGNORECASE)
# Pronouns ("he is a developer") are rejected, but all-caps "HE" is the Higher
# Education acronym ("FE/HE Sport Lecturer"), so he/she/they/we/our only count
# as pronouns when followed by a lowercase word. The rest have no acronym
# conflict and stay case-insensitive.
BAD_START_RE = re.compile(
    r"^(?i:i|i'm|my|about|a|an|the|looking|seeking|passionate|dedicated|dynamic|highly)\s"
    r"|^(?-i:he|she|they|we|our)\s+[a-z]"
)
BAD_MID_RE = re.compile(r"\b(?:am|is|are|was|were)\b", re.IGNORECASE)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
URL_RE = re.compile(
    r"(?:https?://\S+|www\.\S+"
    r"|\b(?:linkedin\.com|github\.com|gitlab\.com|twitter\.com|x\.com|facebook\.com"
    r"|instagram\.com|tiktok\.com|youtube\.com|youtu\.be|t\.me|wa\.me|bit\.ly"
    r"|medium\.com|behance\.net|dribbble\.com|stackoverflow\.com|kaggle\.com)/\S*"
    r"|\b[A-Za-z0-9\-]+\.(?:com|org|io|co|me|ai|dev|info|biz|ly|app|site|online|xyz)\b(?:/\S*)?)",
    re.IGNORECASE)
HANDLE_RE = re.compile(r"(?<![A-Za-z0-9._%+\-])@[A-Za-z0-9_.]{2,}")


LEADING_EXP_RE = re.compile(
    r"^(?:(?:over|more than|about)\s+)?\d{1,2}\s*(?:[-\u2013]\s*\d{1,2})?\s*\+?\s*"
    r"(?:years?|yrs?)\.?\s*(?:of\s+)?"
    r"(?:experience|experienced|experiance|experence|expirience)?\s*"
    r"(?:in|of|with|on)?\s*",
    re.IGNORECASE)
# leading filler words (SEO/marketing noise)
NOISE_LEAD_RE = re.compile(r"^(?:(?:your|you|trusted|ze|from|since)\s+)+", re.IGNORECASE)
# admin job title prefixes (strip before extraction)
ADMIN_PREFIX_RE = re.compile(
    r"^(?:last\s+position\s+held:?|last\s+activity:?|since\s+\d{4}[-/]?\s?|Ltd'?s?|Corp'?s?|Inc'?s?)\s+",
    re.IGNORECASE,
)
# leading dates / periods: "09/2022", "From 09/2022", "2015-2019"
DATE_LEAD_RE = re.compile(
    r"^(?:from\s+|since\s+)?(?:\d{1,2}\s*[/\-.]\s*\d{2,4}|\d{4}\s*[/\-.]\s*\d{1,2}"
    r"|\d{4}\s*[-\u2013]\s*\d{4}|\d{1,2}\s*[-\u2013]\s*\d{4})\s*",
    re.IGNORECASE)
# "4x " counts and leading Certified/Licensed qualifiers
COUNT_CERT_RE = re.compile(
    r"^(?:\d+\s*x\s+|certified\s+|certificated\s+|licensed\s+)+", re.IGNORECASE)
# leading regional qualifiers: "Zonal Marketing Manager" -> "Marketing Manager"
REGION_LEAD_RE = re.compile(
    r"^(?:zonal|regional|territor(?:y|ial)|global|national|international)\s+",
    re.IGNORECASE)
ORDINAL_RE = re.compile(r"^\d+(?:st|nd|rd|th)\b", re.IGNORECASE)
UNEMPLOYED_RE = re.compile(r"^unemployed\b", re.IGNORECASE)


def expand_abbrevs(title):
    return ABBREV_RE.sub(lambda m: ABBREV[m.group(1).upper()], title)


def strip_leading_junk(title):
    t = title
    while True:
        # non-Latin leading junk (CJK numerals, Devanagari om, Cyrillic…):
        # Python's \w counts these as word chars, so the [\W_] strip misses
        # them ("〡Architect" -> "Architect"). Latin accents are kept.
        n = re.sub(r"^[^\u0020-\u024F]+", "", t)
        # keep a leading ".net"; other leading symbols are junk
        n = LEADING_EXP_RE.sub("", re.sub(r"^(?!\.net\b)[\W_]+", "", n))
        n = NOISE_LEAD_RE.sub("", n)
        n = ADMIN_PREFIX_RE.sub("", n)
        n = DATE_LEAD_RE.sub("", n)
        n = COUNT_CERT_RE.sub("", n)
        n = REGION_LEAD_RE.sub("", n)
        # leading codes/numbers are rejected, except "2d", "3d", "4d"
        # ("2d designer" -> "2d designer", "400 devoloper" -> "devoloper").
        # if the code eats the WHOLE title ("1stBarista", "2CodeChef"),
        # return "" so the caller falls back to the split version.
        m = re.match(r"^(\d+[A-Za-z]*)[\s,;:/]*", n)
        if m and m.group(1).lower() not in ("2d", "3d", "4d"):
            n = n[m.end():]
        # honorific lead: "dr. data engineer at Microsoft" -> "data engineer"
        # (period required so "MS SQL developer" survives)
        n = HONORIFIC_RE.sub("", n)
        # "Hiring & Manager" -> "Manager", "lead.manager" -> "manager",
        # "1st degree teacher" -> "teacher" (number rule already ate "1st")
        n = JUNK_LEAD_RE.sub("", n)
        # "job : as python developer" -> "python developer"; the colon/period
        # requirement keeps real titles like "Job Coach" intact
        n = JOB_LEAD_RE.sub("", n)
        # leading connectives/prepositions dropped:
        # "and developer" -> "developer", "for QA Analyst" -> "QA Analyst",
        # "as an Architect" -> "Architect", "in Sales Manager" -> "Sales Manager"
        n = re.sub(r"^(?:and|as|in|for|a|an|the)[\s,;:]+", "", n, flags=re.IGNORECASE)
        # "Ze Owner Senior Software Developer" -> "Senior Software Developer"
        words = n.split()
        if (len(words) >= 2
                and words[0].lower().strip(".,;:") in COMPOUND_ROLES
                and words[1].lower().strip(".,;:") in ROLE_PREFIX):
            n = " ".join(words[1:])
        if n == t:
            break
        t = n
    if t and t != title and t[0].islower():
        t = t[0].upper() + t[1:]
    return t


def split_camel(title):
    out = []
    for i, ch in enumerate(title):
        if i > 0 and ch.isupper() and title[i - 1].islower():
            m = re.match(r"[A-Z][a-z]*", title[i:])
            w = m.group(0).lower() if m else ""
            if w in KEYWORDS or w in ROLE_PREFIX or w in TECH:
                out.append(" ")
        out.append(ch)
    return "".join(out)


def cleanup(title):
    title = re.sub(r"\s+", " ", title).strip(" -|:,;")
    title = PREFIX_RE.sub("", title)
    title = EMPLOY_RE.sub("", title)
    title = ASPIRING_RE.sub("", title)
    title = FLUFF_RE.sub("", title)
    # "ex-developer" is rejected in extract() (EX_LEAD_RE), not stripped here
    m = re.match(r"^(.*)\s*&\s*([^&]*)$", title)
    if m:
        left, right = m.group(1), m.group(2)
        lw = [w.lower().strip(".,;:") for w in left.split()]
        if lw and all(w in TECH or w in {"and", "&"} for w in lw):
            title = right
    m = re.match(r"^(.*),\s*([^,]*)$", title)
    if m:
        left, right = m.group(1), m.group(2)
        lw = [w.lower().strip(".,;:") for w in left.split()]
        if lw and all(w in TECH or w in {"and", "&"} for w in lw):
            title = right
    words = title.split()
    if len(words) >= 3 and words[0].lower() in TECH and words[1].lower() in ROLE_PREFIX:
        title = " ".join(words[1:])
    title = split_camel(title)
    title = title.strip(" -|:,;")
    if title and title[0].islower():
        title = title[0].upper() + title[1:]
    return title


def is_bare(title):
    t = title.lower()
    return t in GENERIC_BARE or (t.endswith("s") and t[:-1] in GENERIC_BARE)


def is_valid(title):
    if len(title) < 2 or len(title) > 80:
        return False
    if len(title.split()) > 8:
        return False
    if BAD_START_RE.match(title):
        return False
    if BAD_MID_RE.search(title):
        return False
    return True


def find_span(title, raw):
    parts = [re.escape(w) for w in title.split()]
    if not parts:
        return None
    # [_\s]* so "software developer" is still found in a raw "software_developer"
    m = re.search(r"[_\s]*".join(parts), raw, re.IGNORECASE)
    if not m:
        return None
    return re.sub(r"[_\s]+", " ", m.group(0))


def extract(row):
    raw = row
    row = EMAIL_RE.sub(" ", row)
    # drop only the "@", keep the word: "@java developer" -> "java developer"
    # ("@infro" is later skipped as a keyword-less segment anyway)
    row = HANDLE_RE.sub(lambda m: m.group(0)[1:], row)
    row = URL_RE.sub(" ", row)
    row = split_camel(row)
    # apply title mappings as early fallback
    raw_lower = raw.lower()
    if raw_lower in TITLE_MAPPINGS:
        return [TITLE_MAPPINGS[raw_lower]]
    if not row.strip(" -|:,;."):
        return []
    segs = [s.strip() for s in SPLIT_RE.split(row) if s and s.strip()]
    # "/" splits like ",", EXCEPT the left piece is an acronym (single lowercase
    # letter or 2-6 caps/digits) with no keyword: it rejoins so the compound
    # stays whole. Real words on the left still split:
    #   "z/OS developer"    -> z/OS developer   ("z" is a letter, rejoins)
    #   "UI/UX Designer"    -> UI/UX Designer   ("UI" is caps, rejoins)
    #   "FE/HE Sport Lecturer" -> FE/HE Sport Lecturer
    #   "sales / java developer" -> java developer  ("sales" is a word: splits)
    #   "Fashion Designer/Cobbler" -> Fashion Designer (left has a keyword)
    #   "Manager/admin"     -> Manager          (left has a keyword)
    ACRONYM_RE = re.compile(r"[a-z]|[A-Z0-9]{2,6}")
    slashed = []
    for s in segs:
        parts = s.split("/")
        if len(parts) == 1:
            slashed.append(s)
            continue
        cur = parts[0]
        for p in parts[1:]:
            left = cur.strip()
            if (
                not KW_RE.search(cur)
                and re.match(r"[A-Za-z]", p.strip())
                and ACRONYM_RE.fullmatch(left)
            ):
                cur = cur + "/" + p
            else:
                slashed.append(cur)
                cur = p
        slashed.append(cur)
    segs = [s for s in slashed if s and s.strip()]
    cands = []
    for seg in segs:
        ms = list(KW_RE.finditer(seg))
        if not ms:
            continue
        end = ms[0].end()
        for m_next in ms[1:]:
            gap = seg[end:m_next.start()].lower()
            # "&" directly after the first keyword breaks like "and":
            # "director & java developer" -> "director" (matching the "and"
            # version); "Civil Engineer Partner & Director" keeps the whole
            # title because "Partner" sits between keyword and "&".
            if re.search(r"[.:;!?\u0964\u0965\u3002\u06d4]", gap) or re.search(
                    r"\b(?:in|on|and|or|as|by|with|for|to|from|off)\b", gap) \
                    or re.match(r"\s*&", gap):
                break
            end = m_next.end()
        rest = seg[end:]
        m2 = re.match(r"\s*\([^)]*\)", rest)
        if m2 and KW_RE.search(m2.group(0)):
            end += m2.end()
        else:
            m3 = re.match(r"\s*(" + TRAILING + r"(?:\s+" + TRAILING + r")*)", rest, re.IGNORECASE)
            if m3:
                end += m3.end()
        m4 = re.match(r"\s*&\s*([A-Za-z][A-Za-z\-'.]*(?:\s+[A-Za-z][A-Za-z\-'.]*){0,2})", seg[end:])
        if m4:
            wl = re.findall(r"[a-z]+", m4.group(1).lower())
            stop = {"of", "in", "on", "and", "or", "as", "by", "with", "for", "to", "from", "off"}
            if wl and len(wl) <= 3 and not (set(wl) & stop) and any(w in COMPOUND_ROLES for w in wl):
                end += m4.end()
        title = seg[:end]
        if title.count("(") > title.count(")") and seg[end:end + 1] == ")":
            title += ")"
        # reject the text before "&"/"and" when it holds no keyword:
        #   "German travel guide & customer advisor" -> "customer advisor"
        #   "German travel guide and customer advisor" -> "customer advisor"
        # a prefix WITH a keyword is kept: "Civil Engineer Partner & Director"
        while True:
            mp = re.search(r"\s+(?:and|&)\s+", title, re.IGNORECASE)
            if mp and mp.start() > 0 and not KW_RE.search(title[:mp.start()]):
                title = title[mp.end():].strip()
            else:
                break
        title = cleanup(title)
        checked = strip_leading_junk(title)
        if (len(checked) < 2 or not is_valid(checked)
                or REJECT_TITLES_RE.match(checked) or UNEMPLOYED_RE.match(checked)
                or EX_LEAD_RE.match(checked) or NOISE_WORD_RE.search(checked)):
            continue
        span = find_span(title, raw)
        if span:
            cand = strip_leading_junk(expand_abbrevs(span)) or checked
            if not (EX_LEAD_RE.match(cand) or NOISE_WORD_RE.search(cand)
                    or REJECT_TITLES_RE.match(cand) or UNEMPLOYED_RE.match(cand)):
                cands.append(cand)
    out = []
    for c in cands:
        if c.lower() not in [o.lower() for o in out]:
            out.append(c)
    # only one title per row: the first candidate in segment order
    # ("java developer | frontend developer" -> "java developer")
    return out[:1]
