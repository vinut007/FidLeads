"""Department classification (ported from `department_classify.py`).

Ordered keyword rules over the primary title across 32 departments, plus
the education-context correction. Pure regex — no model. The embedding
nearest-neighbour fallback lives in `scoring.py` (labelled O*NET canon).
"""
from __future__ import annotations

import re

DEPARTMENTS = [
    "IT", "Engineering", "Finance", "Accounting", "Human Resources (HR)",
    "Sales", "Marketing", "Operations", "Administration", "Legal",
    "Customer Service", "Business Development", "Data & Analytics",
    "Research & Development (R&D)", "Product Management", "Project Management",
    "Manufacturing", "Supply Chain", "Procurement", "Logistics",
    "Quality Assurance (QA)", "Compliance", "Risk Management", "Security",
    "Consulting", "Design", "Public Relations (PR)", "Healthcare",
    "Education", "Business Intelligence (BI)", "Technical Operations", "Agriculture",
]

RULES = [
    ("Accounting", r"\b(tax|payroll|accounting|accountant|auditor|audit|bookkeep\w*|fiscal|ledger)\b"),
    ("Finance", r"\b(financ\w*|treasury|investment|investor|angel|credit|banking|banker|loan|mortgage|equity|wealth)\b"),
    ("Legal", r"\b(legal|judicial|law|attorney|lawyer|paralegal|litigation|contract)\b"),
    ("Human Resources (HR)", r"\b(hr|human resources?|personnel|recruit\w*|talent|labor relations|labour relations|compensation|benefits)\b"),
    ("Public Relations (PR)", r"\b(public relations|pr|press|media relations|communications?)\b"),
    ("Marketing", r"\b(marketing|brand\w*|seo|social media|advertis\w*|campaign|growth|trade marketing|media)\b"),
    ("Sales", r"\b(sales?|commercial|account executive|territory)\b"),
    ("Business Development", r"\b(business development|partnership\w*|channel)\b"),
    ("Customer Service", r"\b(customer service|customer support|call cent\w*|service desk|customer success|client support|host|hostess)\b"),
    ("Design", r"\b(design\w*|ux|ui|creative|art director|graphic)\b"),
    ("Quality Assurance (QA)", r"\b(quality|qa|qc|validation|test\w*)\b"),
    ("Compliance", r"\b(compliance|regulatory|kyc|aml|governance)\b"),
    ("Risk Management", r"\b(risk|fraud)\b"),
    ("Security", r"\b(security|cyber\w*|infosec|loss prevention|surveillance|safety)\b"),
    ("Business Intelligence (BI)", r"\b(business intelligence|bi|reporting|dashboard|data warehouse)\b"),
    ("Agriculture", r"\b(agricultur\w*|agronom\w*|agribusiness|farm\w*|crop\w*|livestock|horticultur\w*|poultry|dairy|aquaculture|forestry|irrigation|harvest\w*|phytotechn\w*|soil\w*|seed\w*)\b"),
    ("Data & Analytics", r"\b(data|analytics?|analysis|statistic\w*|machine learning|big data|quantitative|ai)\b"),
    ("Research & Development (R&D)", r"\b(research\w*|scientist\w*|laboratory|lab|chemist|clinical research|r&d|innovation)\b"),
    ("Healthcare", r"\b(health\w*|nurse|doctor|physician|physiotherap\w*|medical|pharmac\w*|dentist|surgeon|veterinar\w*|anesthesiolog\w*|anaesthesiolog\w*|anesthetist|anaesthetist|radiolog\w*|psycholog\w*|psychiatr\w*|therapist|paramedic|midwife|dietitian|nutritionist|caregiver|orderly)\b"),
    ("Education", r"\b(educat\w*|teacher|professor|tutor|trainer|kindergarten|lecturer|instructor|academic|pedagog\w*)\b"),
    ("Logistics", r"\b(logistics?|transport\w*|warehouse|distribution|fleet|shipping|delivery|import|export)\b"),
    ("Supply Chain", r"\b(supply chain|inventory|demand plan\w*|materials?)\b"),
    ("Procurement", r"\b(procurement|purchas\w*|buyer|sourcing|bidding|tender|licit\w*)\b"),
    ("Manufacturing", r"\b(manufactur\w*|production|pcp|pcm|plant|cnc|assembly|fabrication|machine operator)\b"),
    ("Product Management", r"\b(product manager|product owner|product analyst|head of product|product lead)\b"),
    ("Project Management", r"\b(project|program manager|pmo|scrum|delivery manager)\b"),
    ("IT", r"\b(it|software|developer|programmer|web|angular|android|ios|devops|cloud|database|sysadmin|systems?|network|infrastructure|infra|sap|erp|functional|help desk|technical support)\b"),
    ("Engineering", r"\b(engineer\w*|architect\w*|mechanical|electrical|civil|industrial|chemical|structural|process|automation|maintenance|electrician|mechanic|plumber|welder|carpenter|machinist)\b"),
    ("Operations", r"\b(operations?|operational|branch)\b"),
    ("Administration", r"\b(administrat\w*|office manager|secretary|receptionist|front desk|data entry|civil servant|public sector|public service)\b"),
    ("Consulting", r"\b(consult\w*|advis\w*|strategy)\b"),
]
GENERIC = re.compile(r"\b(analyst|manager|specialist|officer|coordinator|director|consultant|technician|assistant|lead|supervisor|associate|intern)\b")


def rule_dept(title):
    t = title.lower()
    if re.search(r"\b(civil servant|public sector|public service)\b", t):
        return "Administration"
    if "business analyst" in t:
        return "Business Development"
    if "animal trainer" in t:
        return "Education"
    if "communication engineer" in t:
        return "Engineering"
    if "architect" in t and "designer" not in t:
        if re.search(r"\b(software|technical|solutions?|application|cloud|data|security|enterprise|network|system|integration|java|python|web)\b", t):
            return "IT"
        return "Engineering"
    if re.search(r"\b(salesforce|redhat|red hat|linux|windows|server|cloud)\b.*\b(administrator|admin)\b", t):
        return "IT"
    if "software engineer" in t:
        return "IT"
    if "qa engineer" in t or "test engineer" in t:
        return "Quality Assurance (QA)"
    for dept, pat in RULES:
        if re.search(pat, t):
            return dept
    if re.search(r"\btechnical assist(?:ant|ent)\b", t):
        return "Technical Operations"
    if GENERIC.search(t):
        if re.search(r"\b(director|manager|supervisor)\b", t):
            return "Operations"
        return "Data & Analytics"
    return None


EDU_CONTEXT_RE = re.compile(r"\b(?:basic education|education|school|pedagog\w*)\b", re.IGNORECASE)


def apply_context(dept, position):
    if dept == "Technical Operations" and EDU_CONTEXT_RE.search(str(position)):
        return "Education"
    return dept
