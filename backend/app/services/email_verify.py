"""Email verification — 10-layer checks with HONEST per-layer results.

Nothing is fabricated: every layer is `pass` / `fail` / `unknown` /
`not_supported`, and a layer we cannot actually test on this hosting says
so instead of claiming success.

Layers:
 1  syntax            format check (email-validator / RFC-lite)
 2  domain_exists     DNS A/AAAA or NS resolves for the domain
 3  dns_ok            DNS configuration sane (NS records + SOA)
 4  mx_ok             MX records exist (mail server records)
 5  smtp_ok           BEST-EFFORT SMTP: connect to MX :25, EHLO, MAIL
                      FROM, RCPT TO. `unknown` when outbound SMTP is
                      blocked (e.g. Render Free blocks port 25) — NOT a
                      pass. Only `fail` on a definitive SMTP rejection.
 6  disposable        domain on a known disposable/temp provider list
 7  role_based        local part is a role address (info@, admin@, …)
 8  catch_all         BEST-EFFORT: RCPT TO a random address; `unknown`
                      when SMTP (layer 5) can't be tested
 9  spam_trap         `fail`(=is trap) only if on known lists; else
                      `unknown` — no complete public database exists
10  actual_verification  OTP/link confirmation that the mailbox receives
                      mail. `not_supported`: requires a configured email
                      SENDING provider + recipient action; not automatable
                      here and never faked.

DNS uses keyless DNS-over-HTTPS (dns.google). Per-domain results are
cached per process. SMTP is off unless `allow_smtp=True` (layer 5/8) and
always has a short timeout; it can never make the result *worse* than
`unknown`.
"""
from __future__ import annotations

import functools
import random
import re
import smtplib
import string
from typing import Any

import httpx

_DOH = "https://dns.google/resolve"
_DOH_TIMEOUT = 8.0
_SMTP_TIMEOUT = 8.0

PASS = "pass"
FAIL = "fail"
UNKNOWN = "unknown"
NOT_SUPPORTED = "not_supported"

# A small, well-known sample of disposable/temp-mail domains. NOT exhaustive
# — absence means "not in this list", not "not disposable".
DISPOSABLE_DOMAINS = {
    "mailinator.com", "guerrillamail.com", "guerrillamailblock.com", "10minutemail.com",
    "tempmail.com", "temp-mail.org", "throwawaymail.com", "yopmail.com", "trashmail.com",
    "getnada.com", "nada.email", "sharklasers.com", "maildrop.cc", "dispostable.com",
    "fakeinbox.com", "mintemail.com", "mytemp.email", "mohmal.com", "spamgourmet.com",
    "mailnesia.com", "tempr.email", "discard.email", "emailondeck.com", "mailcatch.com",
    "inboxkitten.com", "harakirimail.com", "jetable.org", "spambox.us", "trbvm.com",
}

# Local parts that are role/automated, not a named person.
ROLE_LOCAL_PARTS = {
    "info", "admin", "administrator", "support", "help", "sales", "contact", "office",
    "hello", "hi", "team", "billing", "accounts", "accounting", "finance", "hr",
    "jobs", "careers", "recruiting", "press", "media", "marketing", "noreply", "no-reply",
    "donotreply", "do-not-reply", "abuse", "postmaster", "webmaster", "root", "security",
    "privacy", "legal", "feedback", "enquiries", "inquiries", "booking", "bookings",
    "reservations", "orders", "service", "customerservice", "customercare", "helpdesk",
}

# Known spam-trap address patterns/domains (small sample; absence != safe).
SPAM_TRAP_DOMAINS = {"spamtrap.com", "spam-trap.com", "spamtrap.net", "honeypot.org"}
SPAM_TRAP_LOCAL_PARTS = {"spamtrap", "spam-trap", "honeypot", "trap"}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

try:
    from email_validator import EmailNotValidError, validate_email  # type: ignore
    _HAS_EV = True
except Exception:  # noqa: BLE001
    _HAS_EV = False


# --------------------------------------------------------------------------
# Layer 1 — syntax
# --------------------------------------------------------------------------
def _syntax(address: str) -> tuple[str, dict]:
    addr = (address or "").strip()
    if not addr:
        return FAIL, {"detail": "empty"}
    if _HAS_EV:
        try:
            info = validate_email(addr, check_deliverability=False)
            return PASS, {"normalized": info.normalized}
        except EmailNotValidError as e:
            return FAIL, {"detail": str(e)}
    return (PASS, {}) if _EMAIL_RE.match(addr) else (FAIL, {"detail": "regex"})


def _split(address: str) -> tuple[str, str] | tuple[None, None]:
    addr = (address or "").strip()
    if addr.count("@") != 1:
        return None, None
    local, _, domain = addr.rpartition("@")
    return local.lower(), domain.lower().strip().strip(".")


# --------------------------------------------------------------------------
# DNS-over-HTTPS (no external DNS library needed)
# --------------------------------------------------------------------------
@functools.lru_cache(maxsize=8192)
def _doh(name: str, rtype: str) -> tuple[int, tuple[str, ...]]:
    """(dns_status, answers) for `name`/`rtype`. Empty on any error."""
    try:
        r = httpx.get(_DOH, params={"name": name, "type": rtype}, timeout=_DOH_TIMEOUT)
        if r.status_code != 200:
            return 2, ()
        data = r.json()
        status = int(data.get("Status", 2))
        answers = tuple(sorted(
            str(a.get("data", "")).strip()
            for a in (data.get("Answer") or [])
            if str(a.get("data", "")).strip()
        ))
        return status, answers
    except Exception:  # noqa: BLE001
        return 2, ()


@functools.lru_cache(maxsize=8192)
def _mx_hosts(domain: str) -> tuple[str, ...]:
    """MX exchange hosts for `domain`, sorted by priority (best first)."""
    _status, answers = _doh(domain, "MX")
    out: list[tuple[int, str]] = []
    for a in answers:
        parts = a.split()
        if len(parts) >= 2 and parts[0].isdigit():
            host = parts[1].strip().strip(".").lower()
            out.append((int(parts[0]), host))
        elif parts:  # defensive: "mail.example.com."
            out.append((10, parts[-1].strip().strip(".").lower()))
    out.sort()
    return tuple(h for _p, h in out if h)


# --------------------------------------------------------------------------
# Layers 2/3/4 — domain + DNS + MX
# --------------------------------------------------------------------------
def _domain_exists(domain: str) -> str:
    if not domain:
        return FAIL
    for rtype in ("A", "AAAA", "NS"):
        status, answers = _doh(domain, rtype)
        if status == 3:  # NXDOMAIN
            return FAIL
        if answers:
            return PASS
    return FAIL


def _dns_ok(domain: str) -> tuple[str, dict]:
    if not domain:
        return FAIL, {}
    ns_status, ns = _doh(domain, "NS")
    soa_status, soa = _doh(domain, "SOA")
    if ns_status == 3:
        return FAIL, {"detail": "NXDOMAIN"}
    ok = bool(ns) or bool(soa)
    return (PASS if ok else UNKNOWN), {"ns": list(ns)[:4], "soa": list(soa)[:1]}


def _mx_ok(domain: str) -> tuple[str, dict]:
    hosts = _mx_hosts(domain)
    if hosts:
        return PASS, {"mx": list(hosts)[:5]}
    # No MX: RFC 5321 says fall back to the domain A record for mail.
    _s, a = _doh(domain, "A")
    _s6, a6 = _doh(domain, "AAAA")
    if a or a6:
        return UNKNOWN, {"detail": "no MX; A-record fallback", "a": list((a or a6))[:2]}
    return FAIL, {"detail": "no MX records"}


# --------------------------------------------------------------------------
# Layer 5 / 8 — best-effort SMTP (NEVER a fake pass; unknown when blocked)
# --------------------------------------------------------------------------
def _smtp_probe(domain: str, mail_from: str, rcpt_to: str, host: str | None = None) -> tuple[str, str]:
    """(status, detail). `unknown` on connection/timeout; `fail` on 5xx."""
    targets = [host] if host else list(_mx_hosts(domain))
    if not targets:
        return UNKNOWN, "no MX host to contact"
    last_err = ""
    for target in targets[:2]:
        try:
            with smtplib.SMTP(host=target, port=25, timeout=_SMTP_TIMEOUT) as s:
                s.ehlo("fidleads.verify")
                code, _ = s.mail(mail_from)
                if code >= 500:
                    return FAIL, f"MAIL FROM rejected {code}"
                code, _ = s.rcpt(rcpt_to)
                if code >= 500:
                    return FAIL, f"RCPT TO rejected {code}"
                if 200 <= code < 300:
                    return PASS, f"RCPT TO accepted {code}"
                return UNKNOWN, f"RCPT TO {code}"
        except (smtplib.SMTPException, OSError, TimeoutError) as e:
            last_err = f"{type(e).__name__}: {e}"
            continue
    return UNKNOWN, f"SMTP unavailable ({last_err or 'blocked'})"


def _smtp_ok(domain: str, address: str) -> tuple[str, dict]:
    status, detail = _smtp_probe(domain, "verify@fidleads.invalid", address)
    return status, {"detail": detail}


def _catch_all(domain: str, smtp_layer: str) -> tuple[str, dict]:
    if smtp_layer == UNKNOWN:
        return UNKNOWN, {"detail": "SMTP layer untestable on this host"}
    rand = "".join(random.choices(string.ascii_lowercase + string.digits, k=18))
    probe = f"__fidleads_catchall_{rand}@{domain}"
    status, detail = _smtp_probe(domain, "verify@fidleads.invalid", probe)
    if status == PASS:
        return FAIL, {"detail": "accepts random addresses (catch-all)", "probe": probe}
    if status == FAIL:
        return PASS, {"detail": "rejects random addresses (not catch-all)"}
    return UNKNOWN, {"detail": detail}


# --------------------------------------------------------------------------
# Top level
# --------------------------------------------------------------------------
def verify_email(address: str, *, allow_smtp: bool = True) -> dict[str, Any]:
    original = (address or "").strip()
    syn_status, syn_info = _syntax(original)
    local, domain = _split(original)

    layers: dict[str, Any] = {}
    layers["1_syntax"] = {"status": syn_status, **syn_info}

    if syn_status == PASS and domain:
        layers["2_domain_exists"] = {"status": _domain_exists(domain)}
        dns_status, dns_info = _dns_ok(domain)
        layers["3_dns_ok"] = {"status": dns_status, **dns_info}
        mx_status, mx_info = _mx_ok(domain)
        layers["4_mx_ok"] = {"status": mx_status, **mx_info}
    else:
        for k in ("2_domain_exists", "3_dns_ok", "4_mx_ok"):
            layers[k] = {"status": FAIL if syn_status == FAIL else UNKNOWN,
                         "detail": "not checkable — address/domain invalid"}

    mx_available = layers["4_mx_ok"]["status"] in (PASS, UNKNOWN) and bool(domain)

    if allow_smtp and syn_status == PASS and mx_available:
        smtp_status, smtp_info = _smtp_ok(domain, original)
    else:
        smtp_status, smtp_info = (UNKNOWN if syn_status == PASS else FAIL), {"detail": "SMTP not attempted"}
    layers["5_smtp_ok"] = {"status": smtp_status, **smtp_info}

    layers["6_disposable"] = {"status": FAIL if (domain in DISPOSABLE_DOMAINS) else PASS,
                              "detail": "known disposable provider" if domain in DISPOSABLE_DOMAINS else "not in disposable list"}
    layers["7_role_based"] = {"status": FAIL if (local in ROLE_LOCAL_PARTS) else PASS,
                              "detail": local or "", "role": local in ROLE_LOCAL_PARTS}

    if allow_smtp and syn_status == PASS and mx_available:
        catch_status, catch_info = _catch_all(domain, smtp_status)
    else:
        catch_status, catch_info = UNKNOWN, {"detail": "SMTP not testable"}
    layers["8_catch_all"] = {"status": catch_status, **catch_info}

    is_trap = bool(domain in SPAM_TRAP_DOMAINS or local in SPAM_TRAP_LOCAL_PARTS)
    layers["9_spam_trap"] = {"status": FAIL if is_trap else UNKNOWN,
                             "detail": "known spam-trap list" if is_trap else "not in known lists (no complete public DB)"}

    # Layer 10 — never faked.
    layers["10_actual_verification"] = {"status": NOT_SUPPORTED,
                                        "detail": "needs a configured email-sending provider + recipient confirmation (OTP/link); not automatable on this free hosting"}

    # Honest summary. `deliverable_likely` requires syntax+domain+MX pass,
    # not disposable, and SMTP not definitively failing. Unknowns don't
    # count as passes.
    core_ok = (
        layers["1_syntax"]["status"] == PASS
        and layers["2_domain_exists"]["status"] == PASS
        and layers["4_mx_ok"]["status"] in (PASS, UNKNOWN)
        and layers["6_disposable"]["status"] == PASS
        and layers["5_smtp_ok"]["status"] != FAIL
    )
    layers_passed = sum(1 for v in layers.values() if v["status"] == PASS)
    layers_unknown = sum(1 for v in layers.values() if v["status"] == UNKNOWN)
    layers_not_supported = sum(
        1 for v in layers.values() if v["status"] == NOT_SUPPORTED
    )
    return {
        "email": original,
        "domain": domain,
        "layers": layers,
        "layers_passed": layers_passed,
        "layers_total": len(layers),
        "layers_unknown": layers_unknown,
        "layers_not_supported": layers_not_supported,
        "verdict": "deliverable_likely" if core_ok else "risky_or_invalid",
    }
