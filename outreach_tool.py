"""
outreach_tool.py - Automated Lead-Router Cold Outreach & Prospect Pipeline for ROYALTY.

Integrates Tarun's `lead-router` sales funnel (`sales/prospect-list.csv`, templates,
Cal.com + Demo links) with live real-time website stack inspection, personalized
Gmail composition/sending, strict 2-minute (120s) gap pacing, and CSV progress tracking.
"""

from __future__ import annotations

import csv
import datetime
import html as _html_mod
import json
import os
import random
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse

import requests

import env_loader  # noqa: F401
import gmail_tool
import research_tool

HERE = os.path.dirname(os.path.abspath(__file__))
LEAD_ROUTER_DIR = os.environ.get("LEAD_ROUTER_DIR", "").strip() or r"c:\Users\royal\OneDrive\Desktop\lead-router"
PROSPECT_CSV = os.path.join(LEAD_ROUTER_DIR, "sales", "prospect-list.csv")
STATE_FILE = os.path.join(HERE, "outreach_state.json")
ACTION_LOG = os.path.join(HERE, "actions.jsonl")

VIDEO_URL = "https://youtu.be/-O68dprZqyY"
CAL_URL = "https://cal.com/tarun-nani/15min"
DEFAULT_INTERVAL_SEC = 120  # Strict 2-minute minimum cooldown between composed/sent emails
MAX_DAILY_SENDS = 20

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PLACEHOLDER_RE = re.compile(r"\[[A-Za-z0-9 _/-]{2,}\]")
_BAD_EMAIL_PREFIXES = (
    "noreply", "no-reply", "donotreply", "do-not-reply", "mailer-daemon", "postmaster",
    "privacy", "legal", "abuse", "gdpr", "dmca", "support@", "careers@", "jobs@",
    "jane@", "john@", "doe@", "demo@", "test@", "user@", "example@", "yourname@", "name@", "sample@", "fake@",
)
_BAD_EMAIL_DOMAINS = (
    "example.com", "example.org", "example.net", "agency.com", "company.com", "domain.com",
    "yoursite.com", "website.com", "sentry.io", "wixpress.com", "squarespace.com",
    "wordpress.org", "w3.org", "schema.org", "cloudflare.com", "googletagmanager.com", "google.com",
    "webflow.io", "wixsite.com", "elementor.com",
)
_SKIP_SCOUT_DOMAINS = {
    "linkedin.com", "facebook.com", "instagram.com", "twitter.com", "x.com", "youtube.com",
    "youtu.be", "tiktok.com", "pinterest.com", "reddit.com", "github.com", "medium.com",
    "wikipedia.org", "clutch.co", "g2.com", "goodfirms.co", "designrush.com", "sortlist.com",
    "upwork.com", "fiverr.com", "toptal.com", "yelp.com", "glassdoor.com", "indeed.com",
    "webflow.com", "hubspot.com", "wordpress.org", "wordpress.com", "wix.com", "shopify.com",
    "calendly.com", "cal.com", "typeform.com", "tally.so", "semrush.com", "ahrefs.com",
}

_LOCK = threading.Lock()
_DISPATCH_LOCK = threading.Lock()
_CSV_LOCK = threading.Lock()
_STOP_EV = threading.Event()
_RUNNER_THREAD: threading.Thread | None = None
_SCOUT_LOCK = threading.Lock()
_SCOUT_RUNNING = False
_MX_CACHE: dict[str, tuple[float, bool]] = {}

_CAMPAIGN_STATE = {
    "running": False,
    "mode": "send",
    "stage": "cold",
    "interval_sec": DEFAULT_INTERVAL_SEC,
    "target_count": 0,
    "processed_count": 0,
    "sent_count": 0,
    "skipped_count": 0,
    "failed_count": 0,
    "current_company": "",
    "next_company": "",
    "next_email": "",
    "started_at": "",
    "next_send_at": 0.0,
    "last_result": "",
    "error": "",
}
_SCHEDULER_STARTED = False


def _log_action(event: str, data: dict):
    entry = {
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
        "tool": "outreach",
        "event": event,
        "data": data,
    }
    try:
        with open(ACTION_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _load_state() -> dict:
    default_sched = {
        "enabled": False,
        "time_hhmm": "10:00",
        "count": 10,
        "stage": "cold",
        "inbox_safe": True,
        "interval_sec": DEFAULT_INTERVAL_SEC,
        "skip_sundays": False,
        "armed_date": "",
        "last_triggered_date": "",
        "last_status": "",
    }
    if not os.path.isfile(STATE_FILE):
        return {
            "history": [], "sent_index": {}, "daily_sends": {},
            "daily_discovered": {}, "schedule": dict(default_sched), "updated_at": "",
        }
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data.setdefault("history", [])
            data.setdefault("sent_index", {})
            data.setdefault("daily_sends", {})
            data.setdefault("daily_discovered", {})
            sched = data.get("schedule") if isinstance(data.get("schedule"), dict) else {}
            data["schedule"] = {**default_sched, **sched}
            return data
    except Exception:
        pass
    return {
        "history": [], "sent_index": {}, "daily_sends": {},
        "daily_discovered": {}, "schedule": dict(default_sched), "updated_at": "",
    }


def _norm_company(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def _root_domain(url_or_email: str) -> str:
    s = (url_or_email or "").strip().lower()
    if not s:
        return ""
    if "@" in s and not s.startswith(("http://", "https://")):
        host = s.split("@", 1)[1].split("/", 1)[0]
    else:
        if not s.startswith(("http://", "https://")):
            s = "https://" + s
        host = (urllib.parse.urlsplit(s).hostname or "").lower()
    host = host.removeprefix("www.")
    parts = [p for p in host.split(".") if p]
    if len(parts) >= 3 and parts[-1] in ("uk", "au", "in", "nz", "za") and parts[-2] in ("co", "com", "org", "net"):
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return host


def verify_domain_mx(domain_or_email: str) -> bool:
    """Verify via live DNS MX/A lookup that the domain can receive real email (avoids spam bounces)."""
    dom = _root_domain(domain_or_email)
    if not dom or "." not in dom:
        return False
    now = time.time()
    cached = _MX_CACHE.get(dom)
    if cached and (now - cached[0]) < 3600:
        return cached[1]
    ok = False
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        p = subprocess.run(
            ["nslookup", "-type=MX", dom],
            capture_output=True, text=True, timeout=4, creationflags=flags,
        )
        out = (p.stdout or "").lower()
        if "mail exchanger" in out or "mx preference" in out:
            ok = True
    except Exception:
        pass
    if not ok:
        try:
            socket.getaddrinfo(dom, 25, type=socket.SOCK_STREAM)
            ok = True
        except Exception:
            try:
                socket.getaddrinfo(dom, 443, type=socket.SOCK_STREAM)
                ok = True
            except Exception:
                ok = False
    _MX_CACHE[dom] = (now, ok)
    return ok


def audit_deliverability(subject: str, body: str, to_email: str = "", check_mx: bool = False) -> dict:
    """Score email against anti-spam heuristics (links, length, caps, spam words, MX record)."""
    warnings = []
    score = 100
    subj = (subject or "").strip()
    txt = (body or "").strip()
    words = len(txt.split())
    links = len(re.findall(r"https?://\S+", txt))

    if links > 2:
        score -= 22
        warnings.append(f"Too many links ({links}) triggers spam filters; keep <= 2.")
    elif links == 2:
        score -= 8
        warnings.append("2 links in Cold #1; single-link Inbox-Safe mode reduces Promotions/Spam risk.")
    if words > 140:
        score -= 10
        warnings.append(f"Body is {words} words; keep <= 130 words for primary inbox.")
    if subj.isupper() or sum(1 for c in subj if c.isupper()) > max(6, len(subj) * 0.45):
        score -= 15
        warnings.append("Excessive uppercase in subject.")
    if "<html" in txt.lower() or "<a " in txt.lower():
        score -= 15
        warnings.append("Raw HTML detected; plain text places better in Gmail.")
    spam_hits = [
        w for w in ("free!", "100% free", "act now", "click here", "guaranteed", "urgent!", "$$$", "buy now")
        if w in txt.lower() or w in subj.lower()
    ]
    if spam_hits:
        score -= 25
        warnings.append(f"Spam trigger phrasing detected: {', '.join(spam_hits)}")

    mx_ok = None
    if check_mx and to_email:
        mx_ok = verify_domain_mx(to_email)
        if not mx_ok:
            score -= 40
            warnings.append(f"No live MX/DNS record found for recipient '{to_email}' (bounce risk).")

    score = max(0, min(100, score))
    verdict = "Primary-Safe" if score >= 85 else ("Moderate" if score >= 65 else "Spam Risk")
    return {"score": score, "verdict": verdict, "warnings": warnings, "words": words, "links": links, "mx_ok": mx_ok}


def _save_state(data: dict):
    data["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, STATE_FILE)


# ---------------- CSV Management ----------------
_DEFAULT_FIELDS = [
    "company", "contact_name", "role", "email_or_linkedin",
    "website", "personal_note", "date_sent", "reply", "next_step",
]


def _extract_email(val: str) -> str:
    s = (val or "").strip()
    m = EMAIL_RE.search(s)
    return m.group(0) if m else ""


_LAST_CSV_ERROR = ""


def load_prospects() -> tuple[list[dict], list[str]]:
    """Read prospect-list.csv with normalized helper fields."""
    global _LAST_CSV_ERROR
    if not os.path.isfile(PROSPECT_CSV):
        _LAST_CSV_ERROR = f"CSV not found at {PROSPECT_CSV}"
        return [], list(_DEFAULT_FIELDS)
    try:
        with _CSV_LOCK:
            with open(PROSPECT_CSV, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                fieldnames = list(reader.fieldnames or _DEFAULT_FIELDS)
                raw_rows = list(reader)
        _LAST_CSV_ERROR = ""
    except OSError as exc:
        _LAST_CSV_ERROR = str(exc)
        return [], list(_DEFAULT_FIELDS)

    today = datetime.date.today()
    out = []
    for idx, r in enumerate(raw_rows, start=1):
        row = {k: (r.get(k) or "").strip() for k in fieldnames}
        email = _extract_email(row.get("email_or_linkedin", ""))
        sent_str = row.get("date_sent", "")
        due_followup = False
        if sent_str and not row.get("reply"):
            try:
                ds = datetime.date.fromisoformat(sent_str[:10])
                due_followup = (today - ds).days >= 3
            except ValueError:
                pass
        row["_row_index"] = idx
        row["_email"] = email
        row["_has_email"] = bool(email)
        row["_due_followup"] = due_followup
        out.append(row)
    return out, fieldnames


def _save_prospects(rows: list[dict], fieldnames: list[str]):
    """Atomically write prospect-list.csv with .bak backup."""
    os.makedirs(os.path.dirname(PROSPECT_CSV), exist_ok=True)
    with _CSV_LOCK:
        if os.path.isfile(PROSPECT_CSV):
            try:
                shutil.copy2(PROSPECT_CSV, PROSPECT_CSV + ".bak")
            except Exception:
                pass
        tmp = PROSPECT_CSV + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in rows:
                writer.writerow({k: r.get(k, "") for k in fieldnames})
        os.replace(tmp, PROSPECT_CSV)


def _update_prospect_row(row_index: int, updates: dict, append_note: str = ""):
    rows, fieldnames = load_prospects()
    changed = False
    for r in rows:
        if r["_row_index"] == row_index:
            for k, v in updates.items():
                if k in fieldnames:
                    r[k] = str(v or "").strip()
            if append_note:
                cur_n = r.get("personal_note", "")
                if append_note.lower() not in cur_n.lower():
                    r["personal_note"] = f"{cur_n} | {append_note}".strip(" |")
            changed = True
            break
    if changed:
        _save_prospects(rows, fieldnames)
    return changed


# ---------------- Real-Time Website Stack Inspector ----------------
def _fetch_html_fast(url: str, timeout: float = 5.0) -> tuple[str, str]:
    ok, _ = research_tool._is_safe_public_url(url)
    if not ok:
        return "", url
    try:
        r = requests.get(
            url,
            headers=research_tool.HEADERS,
            timeout=timeout,
            allow_redirects=True,
        )
        if r.status_code >= 400:
            return "", str(r.url or url)
        ctype = (r.headers.get("content-type") or "").lower()
        if "html" not in ctype and "text" not in ctype:
            return "", str(r.url or url)
        return r.text[:220000], str(r.url or url)
    except Exception:
        return "", url


def _detect_signals_from_html(html: str) -> dict:
    low = (html or "").lower()
    form_type = ""
    if any(k in low for k in ("hsforms.net", "hbspt.forms", "hubspot.com/hs-fs", "hs-form")):
        form_type = "HubSpot form"
    elif any(k in low for k in ("w-form", "data-wf-domain", "webflow.com")):
        form_type = "Webflow form"
    elif any(k in low for k in ("gform_wrapper", "gravityforms")):
        form_type = "Gravity Forms"
    elif "wpcf7" in low:
        form_type = "Contact Form 7"
    elif "typeform.com" in low:
        form_type = "Typeform"
    elif "tally.so" in low:
        form_type = "Tally form"

    booking = ""
    if "calendly.com" in low:
        booking = "Calendly"
    elif "cal.com/" in low or "app.cal.com" in low:
        booking = "Cal.com"

    has_hubspot = "hubspot" in low or "hs-scripts" in low or "hsforms" in low
    has_form_tag = "<form" in low

    # Discover contact page link path if present
    contact_path = ""
    for m in re.finditer(r'href=["\']([^"\']+)["\']', html or "", re.IGNORECASE):
        href = m.group(1).strip()
        hl = href.lower().split("#")[0].split("?")[0]
        if any(seg in hl for seg in ("/contact-us", "/contact", "/get-in-touch", "/work-with-us", "/start-a-project")):
            parsed = urllib.parse.urlsplit(href)
            p = parsed.path or href
            if p.startswith("/") and len(p) <= 36:
                contact_path = p
                break

    # Extract page / company title cleanly (unescape HTML entities like &amp;)
    title = ""
    m_og = re.search(r'<meta[^>]+property=["\']og:site_name["\'][^>]+content=["\']([^"\']{2,60})["\']', html or "", re.I)
    if m_og:
        title = _html_mod.unescape(m_og.group(1)).strip()
    else:
        m_tt = re.search(r"<title[^>]*>([^<]{2,90})</title>", html or "", re.I)
        if m_tt:
            title = _html_mod.unescape(re.split(r"\s+[|\-–—:]\s+", m_tt.group(1).strip())[0]).strip()

    # Extract public non-junk business emails
    emails = []
    for raw_e in EMAIL_RE.findall(html or ""):
        el = raw_e.lower()
        if any(el.startswith(p) or p in el for p in _BAD_EMAIL_PREFIXES) or any(d in el for d in _BAD_EMAIL_DOMAINS):
            continue
        if any(ext in el for ext in (".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif", ".css", ".js")):
            continue
        if el not in [x.lower() for x in emails]:
            emails.append(raw_e)

    return {
        "form_type": form_type,
        "has_form": bool(form_type or has_form_tag),
        "booking_widget": booking,
        "has_hubspot": has_hubspot,
        "contact_path": contact_path,
        "site_title": title,
        "emails": emails[:6],
    }


def inspect_prospect_site(website: str, personal_note: str = "") -> dict:
    """Inspect a prospect's live site + contact page in real time to verify form/booking/CRM signals."""
    base = (website or "").strip().rstrip("/")
    note_l = (personal_note or "").lower()

    info = {
        "live_checked": False,
        "form_type": "",
        "booking_widget": "",
        "has_hubspot": "hubspot" in note_l,
        "contact_path": "",
        "found_emails": [],
    }

    if base:
        if not base.startswith(("http://", "https://")):
            base = "https://" + base
        home_html, final_home = _fetch_html_fast(base, timeout=4.5)
        if home_html:
            info["live_checked"] = True
            sig = _detect_signals_from_html(home_html)
            info["form_type"] = sig["form_type"]
            info["booking_widget"] = sig["booking_widget"]
            info["has_hubspot"] = info["has_hubspot"] or sig["has_hubspot"]
            info["contact_path"] = sig["contact_path"]
            info["found_emails"] = list(sig["emails"])

            # Check live contact page too for richer form/email detection
            c_path = sig["contact_path"]
            if not c_path:
                m_note_path = re.search(r"(/[a-z0-9_-]{3,24}/?)", personal_note or "")
                c_path = m_note_path.group(1) if m_note_path else "/contact"
            parsed_home = urllib.parse.urlsplit(final_home or base)
            c_url = f"{parsed_home.scheme}://{parsed_home.netloc}{c_path}"
            c_html, c_final = _fetch_html_fast(c_url, timeout=4.5)
            if c_html:
                c_sig = _detect_signals_from_html(c_html)
                if not info["contact_path"]:
                    info["contact_path"] = urllib.parse.urlsplit(c_final).path or c_path
                if c_sig["form_type"]:
                    info["form_type"] = c_sig["form_type"]
                if c_sig["booking_widget"]:
                    info["booking_widget"] = c_sig["booking_widget"]
                info["has_hubspot"] = info["has_hubspot"] or c_sig["has_hubspot"]
                for em in c_sig["emails"]:
                    if em.lower() not in [x.lower() for x in info["found_emails"]]:
                        info["found_emails"].append(em)

    # Merge any verified fallback hints from prospect-list.csv personal_note cleanly
    if not info["form_type"]:
        if "gravity forms" in note_l and "hubspot" in note_l:
            info["form_type"] = "Gravity Forms + HubSpot form"
        elif "hubspot" in note_l and "webflow" in note_l:
            info["form_type"] = "Webflow + HubSpot form"
        elif "hubspot" in note_l:
            info["form_type"] = "HubSpot form"
        elif "webflow" in note_l:
            info["form_type"] = "Webflow form"
        elif "gravity forms" in note_l:
            info["form_type"] = "Gravity Forms"
        elif "contact form 7" in note_l:
            info["form_type"] = "Contact Form 7 form"
        else:
            info["form_type"] = "inquiry form"

    if not info["booking_widget"]:
        if "booking: calendly" in note_l or "calendly" in note_l:
            info["booking_widget"] = "Calendly"
        elif "booking: cal.com" in note_l or "cal.com" in note_l:
            info["booking_widget"] = "Cal.com"

    if not info["contact_path"]:
        m_p = re.search(r"(/[a-z0-9_-]{3,24}/?)", personal_note or "")
        info["contact_path"] = m_p.group(1) if m_p else "/contact"

    return info


# ---------------- Tailored Email Composer ----------------
def _greeting_name(contact_name: str, company: str) -> str:
    raw = re.sub(r"\s+", " ", (contact_name or "").strip())
    if not raw or "team" in raw.lower() or "leadership" in raw.lower():
        return f"Hi {company} team,"
    if "/" in raw:
        parts = [p.strip().split()[0] for p in raw.split("/") if p.strip()]
        if len(parts) >= 2:
            return f"Hi {parts[0]} and {parts[1]},"
        if parts:
            return f"Hi {parts[0]},"
    first = raw.split()[0].strip(",")
    return f"Hi {first},"


def _niche_plural(personal_note: str) -> str:
    low = (personal_note or "").lower()
    if "software dev" in low:
        return "software studios"
    if "pr & digital" in low:
        return "agencies"
    if "staffing" in low:
        return "staffing firms"
    if "web design" in low or "branding" in low:
        return "studios"
    return "agencies"


def compose_outreach_email(row: dict, stage: str = "auto", inspect_live: bool = True, inbox_safe: bool = False) -> dict:
    """Compose a live-verified, personalized outreach email strictly matching Tarun's templates."""
    company = (row.get("company") or "").strip() or "your team"
    contact = (row.get("contact_name") or "").strip()
    website = (row.get("website") or "").strip()
    note = (row.get("personal_note") or "").strip()
    to_email = _extract_email(row.get("email_or_linkedin", ""))

    st = (stage or "auto").strip().lower()
    if st == "auto":
        if not row.get("date_sent"):
            st = "cold"
        elif "follow-up #2 sent" in (row.get("next_step") or "").lower():
            st = "breakup"
        else:
            st = "followup1"

    site_sig = (
        inspect_prospect_site(website, note)
        if inspect_live
        else inspect_prospect_site("", note)
    )

    greet = _greeting_name(contact, company)
    form_type = site_sig["form_type"] or "inquiry form"
    cpath = site_sig["contact_path"] or "/contact"
    booking = site_sig["booking_widget"]
    crm_label = "HubSpot" if site_sig["has_hubspot"] else "your CRM"
    niche = _niche_plural(note)

    if st == "cold":
        if booking:
            subject = f"Quick idea for {company}'s lead routing"
            obs_p = (
                f"I noticed {company} uses a {form_type} alongside {booking} for inbound inquiries. "
                "When leads arrive across forms, bookings, and email, manual CRM handoffs and duplicate contacts easily slow replies down."
            )
            pitch_p = (
                f"I built a lead-routing system that catches every inquiry, protects {crm_label} from duplicates, "
                "scores and assigns it to the right rep in seconds, alerts Slack with a 5-minute Claim timer, "
                "and drafts the first reply—with retries so leads aren't lost."
            )
        else:
            subject = f"Quick idea for {company}'s inquiry form"
            if form_type == "inquiry form":
                intake_phrase = f"your {cpath} form"
            else:
                intake_phrase = f"a {form_type} on {cpath}"
            obs_p = (
                f"I noticed {company} takes new inquiries through {intake_phrase} with no instant booking link. "
                f"Most {niche} take hours to reply to form leads, and the first responder usually wins the deal."
            )
            pitch_p = (
                f"I built a lead-routing system that catches every inquiry, protects {crm_label} from duplicates, "
                "scores and assigns it to the right rep in seconds, alerts Slack with a Claim button, "
                "and drafts the first reply—with retries so leads aren't lost."
            )

        if inbox_safe:
            # Single-link Primary Inbox protection: send clean walkthrough or permission ask without 2 cold URLs
            cta_block = (
                f"Here is a quick ~1-minute walkthrough: {VIDEO_URL}\n\n"
                "Open to a 15-minute call this week if this looks useful?"
            )
        else:
            cta_block = (
                f"Here is a quick ~1-minute walkthrough: {VIDEO_URL}\n\n"
                f"Open to a 15-minute call this week? {CAL_URL}"
            )

        body = (
            f"{greet}\n\n"
            f"{obs_p}\n\n"
            f"{pitch_p}\n\n"
            f"{cta_block}\n\n"
            "Best,\nTarun Nani"
        )
    elif st == "followup1":
        subject = f"Re: Quick idea for {company}'s inquiry form"
        body = (
            f"{greet}\n\n"
            "Sharing one quick detail from the setup: high-intent leads trigger a Slack Claim alert within seconds, "
            "and any unclaimed lead escalates to a manager automatically after 5 minutes.\n\n"
            "Happy to run 5 of your anonymized sample inquiries through the demo so you can see the exact scoring "
            f"and routing table for {company}. Want me to send that over, or grab a 15-minute slot here: {CAL_URL}\n\n"
            "Best,\nTarun Nani"
        )
    elif st == "breakup":
        subject = f"Closing the loop — {company} lead routing"
        body = (
            f"{greet}\n\n"
            "I won't clutter your inbox further. If speeding up inbound lead replies or cleaning up CRM duplicates "
            f"becomes a priority this quarter, feel free to reply here anytime or grab a time at {CAL_URL}.\n\n"
            "Best,\nTarun Nani"
        )
    else:
        return {"status": "error", "error": f"Unknown stage '{stage}'"}

    if _PLACEHOLDER_RE.search(subject) or _PLACEHOLDER_RE.search(body):
        return {"status": "error", "error": "Unresolved placeholder detected in composed email."}

    deliv = audit_deliverability(subject, body, to_email, check_mx=False)
    return {
        "status": "ok",
        "company": company,
        "row_index": row.get("_row_index"),
        "to": to_email,
        "stage": st,
        "subject": subject,
        "body": body,
        "live_signals": site_sig,
        "deliverability": deliv,
    }


_IGNORE_COMPANY_FILTERS = {
    "all", "all prospects", "prospect-list.csv", "prospects", "batch 1", "batch-1",
    "everyone", "any", "none", "*", "csv", "all agencies",
}


def _dedup_keys_for(company: str, email: str, website: str = "") -> list[str]:
    keys = []
    if email:
        keys.append(f"em:{email.strip().lower()}")
        edom = _root_domain(email)
        if edom:
            keys.append(f"dom:{edom}")
    wdom = _root_domain(website)
    if wdom:
        keys.append(f"dom:{wdom}")
    cname = _norm_company(company)
    if cname:
        keys.append(f"cmp:{cname}")
    return list(dict.fromkeys(keys))


def _has_already_sent(company: str, email: str, website: str, stage: str, csv_row: dict | None = None) -> tuple[bool, str]:
    """Strict guarantee: never send the same stage (especially cold #1) twice to the same company, domain, or email."""
    st = (stage or "cold").strip().lower()
    if csv_row:
        sent_d = (csv_row.get("date_sent") or "").strip()
        nxt = (csv_row.get("next_step") or "").lower()
        if st == "cold" and sent_d:
            return True, f"Already sent cold outreach on {sent_d}"
        if st == "followup1" and "follow-up #2 sent" in nxt:
            return True, "Follow-up #2 already sent"
        if st == "breakup" and "closed loop" in nxt:
            return True, "Breakup email already sent"

    keys = _dedup_keys_for(company, email, website)
    st_data = _load_state()
    sidx = st_data.get("sent_index") or {}
    for k in keys:
        rec = sidx.get(k)
        if rec and st in (rec.get("stages") or []):
            return True, f"Duplicate blocked ({k}, last sent {rec.get('last_sent', '')})"

    # Also cross-check all CSV rows by domain/company so duplicate rows never bypass dedup
    all_rows, _ = load_prospects()
    key_set = set(keys)
    for r in all_rows:
        if r.get("date_sent"):
            rkeys = set(_dedup_keys_for(r.get("company", ""), r.get("_email", ""), r.get("website", "")))
            if st == "cold" and (key_set & rkeys):
                return True, f"Company/domain already emailed in CSV ({r.get('company')} on {r.get('date_sent')})"
    return False, ""


def _record_sent_index(company: str, email: str, website: str, stage: str, increment_daily: bool = True):
    today_iso = datetime.date.today().isoformat()
    keys = _dedup_keys_for(company, email, website)
    with _LOCK:
        st_data = _load_state()
        sidx = st_data.setdefault("sent_index", {})
        for k in keys:
            rec = sidx.setdefault(k, {"stages": [], "company": company, "email": email, "last_sent": today_iso})
            if stage not in rec["stages"]:
                rec["stages"].append(stage)
            rec["last_sent"] = today_iso
        if increment_daily:
            daily = st_data.setdefault("daily_sends", {})
            daily[today_iso] = int(daily.get(today_iso, 0)) + 1
        _save_state(st_data)


def _select_candidates(stage: str = "cold", company_filter: str = "", limit: int | None = 10) -> list[dict]:
    rows, _ = load_prospects()
    st = (stage or "cold").strip().lower()
    filt = (company_filter or "").strip().lower()
    if filt in _IGNORE_COMPANY_FILTERS:
        filt = ""
    seen_domains = set()
    selected = []
    for r in rows:
        if not r["_has_email"] or r.get("reply"):
            continue
        if filt and filt not in r.get("company", "").lower():
            continue
        dom = _root_domain(r.get("website", "") or r.get("_email", ""))
        if dom and dom in seen_domains:
            continue
        sent_d = r.get("date_sent", "")
        nxt = (r.get("next_step") or "").lower()
        if nxt.startswith("skipped:") or "already in gmail sent" in nxt:
            continue
        eff_st = "followup1" if st == "due" else st
        dup, _ = _has_already_sent(r.get("company", ""), r.get("_email", ""), r.get("website", ""), eff_st, csv_row=r)
        if dup:
            continue
        if st == "cold" and not sent_d:
            selected.append(r)
        elif st == "followup1" and sent_d and "follow-up #2 sent" not in nxt and "closed loop" not in nxt:
            selected.append(r)
        elif st == "due" and r["_due_followup"] and "closed loop" not in nxt:
            selected.append(r)
        elif st == "breakup" and sent_d and "follow-up #2 sent" in nxt:
            selected.append(r)
        elif st == "any":
            selected.append(r)
        else:
            continue
        if dom:
            seen_domains.add(dom)
    if limit is None:
        return selected
    cap = max(1, min(50, int(limit or 10)))
    return selected[:cap]


# ---------------- Single Send & Campaign Loop (2-min gap) ----------------
def _dispatch_one_row(
    row: dict,
    stage: str = "cold",
    mode: str = "send",
    inspect_live: bool = True,
    inbox_safe: bool = False,
    check_mx: bool = True,
) -> dict:
    md = (mode or "send").strip().lower()
    comp = compose_outreach_email(row, stage=stage, inspect_live=inspect_live, inbox_safe=inbox_safe)
    if comp.get("status") != "ok":
        return comp
    if not comp["to"]:
        return {"status": "error", "error": f"No direct email for {row.get('company')}."}

    eff_st = comp["stage"]
    with _DISPATCH_LOCK:
        if md == "send":
            dup, why = _has_already_sent(comp["company"], comp["to"], row.get("website", ""), eff_st, csv_row=row)
            if dup:
                return {"status": "skipped_duplicate", "company": comp["company"], "to": comp["to"], "stage": eff_st, "error": why}

            today_iso = datetime.date.today().isoformat()
            sent_today = int((_load_state().get("daily_sends") or {}).get(today_iso, 0))
            if sent_today >= MAX_DAILY_SENDS:
                return {"status": "rate_capped", "error": f"Reached daily anti-spam cap ({MAX_DAILY_SENDS}/day) to protect inbox reputation."}

            if check_mx and not verify_domain_mx(comp["to"]):
                _update_prospect_row(row["_row_index"], {"next_step": "Skipped: invalid MX / bounce risk"})
                return {"status": "skipped_bounce_risk", "company": comp["company"], "to": comp["to"], "error": f"Domain for {comp['to']} failed MX DNS check (avoiding spam bounce)."}

            # Cross-check live Gmail Sent folder when OAuth token is present to guarantee 1-send limit
            if os.path.exists(gmail_tool.TOKEN_FILE):
                try:
                    existing_mail = gmail_tool.search_mails(f"in:sent to:{comp['to']}", max_results=1)
                    if existing_mail.get("status") == "ok" and existing_mail.get("count", 0) > 0:
                        _record_sent_index(comp["company"], comp["to"], row.get("website", ""), eff_st, increment_daily=False)
                        if not row.get("date_sent"):
                            _update_prospect_row(row["_row_index"], {"date_sent": today_iso, "next_step": "Already in Gmail Sent"})
                        return {"status": "skipped_duplicate", "company": comp["company"], "to": comp["to"], "error": f"Gmail Sent already has a message to {comp['to']}"}
                except Exception:
                    pass

            res = gmail_tool.send_mail(comp["to"], comp["subject"], comp["body"])
        else:
            res = gmail_tool.create_draft(comp["to"], comp["subject"], comp["body"])

        status = res.get("status")
        today_iso = datetime.date.today().isoformat()
        sig = comp["live_signals"]
        note_add = ""
        if sig.get("live_checked") and sig.get("contact_path"):
            note_add = f"Verified live ({sig['form_type']} on {sig['contact_path']})"

        if status in ("sent", "draft_saved"):
            if status == "sent":
                _record_sent_index(comp["company"], comp["to"], row.get("website", ""), eff_st)
                if eff_st == "cold":
                    due = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
                    upd = {"date_sent": today_iso, "next_step": f"Follow-up #2 due {due}"}
                elif eff_st == "followup1":
                    due = (datetime.date.today() + datetime.timedelta(days=4)).isoformat()
                    upd = {"date_sent": today_iso, "next_step": f"Follow-up #2 sent ({today_iso}); Breakup due {due}"}
                else:
                    upd = {"date_sent": today_iso, "next_step": f"Closed loop ({today_iso})"}
                _update_prospect_row(row["_row_index"], upd, append_note=note_add)
            else:
                _update_prospect_row(row["_row_index"], {"next_step": f"Draft staged ({today_iso})"}, append_note=note_add)

            with _LOCK:
                st_data = _load_state()
                hist = st_data.setdefault("history", [])
                hist.insert(0, {
                    "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "company": comp["company"],
                    "to": comp["to"],
                    "stage": eff_st,
                    "mode": md,
                    "status": status,
                    "subject": comp["subject"],
                    "live_checked": bool(sig.get("live_checked")),
                })
                st_data["history"] = hist[:120]
                _save_state(st_data)
            _log_action(f"outreach_{status}", {"company": comp["company"], "to": comp["to"], "stage": eff_st})

    return {**res, "company": comp["company"], "to": comp["to"], "stage": comp["stage"], "subject": comp["subject"]}


def _campaign_loop(queue_rows: list[dict], target_sends: int, stage: str, mode: str, interval_sec: int, inspect_live: bool, inbox_safe: bool, check_mx: bool):
    try:
        sent_ok = 0
        total_pool = len(queue_rows)
        for i, row in enumerate(queue_rows):
            if _STOP_EV.is_set() or sent_ok >= target_sends:
                break
            comp_name = row.get("company", "")
            with _LOCK:
                _CAMPAIGN_STATE["current_company"] = comp_name
                _CAMPAIGN_STATE["next_send_at"] = 0.0
                _CAMPAIGN_STATE["next_company"] = ""
                _CAMPAIGN_STATE["next_email"] = ""

            res = _dispatch_one_row(row, stage=stage, mode=mode, inspect_live=inspect_live, inbox_safe=inbox_safe, check_mx=check_mx)
            st_val = res.get("status")
            ok = st_val in ("sent", "draft_saved")
            if ok:
                sent_ok += 1

            # Find next eligible company in pool for countdown display
            nxt_row = queue_rows[i + 1] if (i + 1 < total_pool and sent_ok < target_sends) else None
            with _LOCK:
                _CAMPAIGN_STATE["processed_count"] += 1
                if ok:
                    _CAMPAIGN_STATE["sent_count"] = sent_ok
                    _CAMPAIGN_STATE["last_result"] = f"{st_val.upper()} ({sent_ok}/{target_sends}): {comp_name} ({res.get('to')})"
                elif st_val and st_val.startswith("skipped"):
                    _CAMPAIGN_STATE["skipped_count"] += 1
                    _CAMPAIGN_STATE["last_result"] = f"SKIPPED ({comp_name}): {res.get('error', '')[:100]}"
                else:
                    _CAMPAIGN_STATE["failed_count"] += 1
                    _CAMPAIGN_STATE["error"] = res.get("error", "Send failed")
                    _CAMPAIGN_STATE["last_result"] = f"ERR: {comp_name} — {res.get('error', '')[:120]}"

            err_l = (res.get("error") or "").lower()
            if (not ok and any(k in err_l for k in ("credentials.json", "oauth", "invalid_grant", "token"))) or st_val == "rate_capped":
                break

            if ok and sent_ok < target_sends and i < total_pool - 1 and not _STOP_EV.is_set():
                # Strict minimum >= 120s gap + human-like 8-35s jitter when in standard 2m mode to avoid spam fingerprinting
                jitter = random.randint(8, 35) if interval_sec >= 120 else 0
                wait_until = time.time() + interval_sec + jitter
                with _LOCK:
                    _CAMPAIGN_STATE["next_send_at"] = wait_until
                    _CAMPAIGN_STATE["next_company"] = (nxt_row or {}).get("company", "")
                    _CAMPAIGN_STATE["next_email"] = (nxt_row or {}).get("_email", "")
                while not _STOP_EV.is_set() and time.time() < wait_until:
                    time.sleep(min(0.5, max(0.05, wait_until - time.time())))
    finally:
        with _LOCK:
            _CAMPAIGN_STATE["running"] = False
            _CAMPAIGN_STATE["current_company"] = ""
            _CAMPAIGN_STATE["next_company"] = ""
            _CAMPAIGN_STATE["next_email"] = ""
            _CAMPAIGN_STATE["next_send_at"] = 0.0
            if not _STOP_EV.is_set() and _CAMPAIGN_STATE["sent_count"] > 0:
                _CAMPAIGN_STATE["last_result"] = f"Completed: sent {_CAMPAIGN_STATE['sent_count']}/{_CAMPAIGN_STATE['target_count']} email(s)."


def start_outreach(
    stage: str = "cold",
    mode: str = "send",
    limit: int = 10,
    interval_sec: int = DEFAULT_INTERVAL_SEC,
    company_filter: str = "",
    inspect_live: bool = True,
    inbox_safe: bool = False,
    check_mx: bool = True,
) -> dict:
    """Start the background automated outreach sequence with strict single-send dedup & >=2-min jittered pacing."""
    global _RUNNER_THREAD
    if not os.path.isfile(PROSPECT_CSV):
        return {"status": "error", "error": f"Prospect CSV not found: {PROSPECT_CSV}"}

    with _LOCK:
        if _CAMPAIGN_STATE["running"] and _RUNNER_THREAD and _RUNNER_THREAD.is_alive():
            return {"status": "error", "error": "Outreach campaign is already running."}

    md = "draft" if str(mode or "").strip().lower() == "draft" else "send"
    gap = max(1, int(interval_sec or DEFAULT_INTERVAL_SEC))
    want = max(1, min(MAX_DAILY_SENDS if md == "send" else 50, int(limit or 10)))
    all_candidates = _select_candidates(stage=stage, company_filter=company_filter, limit=None)
    if not all_candidates:
        return {"status": "error", "error": f"No eligible unsent prospects with email found for stage '{stage}'. Click 'Find 10 New Leads' first."}

    target_sends = min(want, len(all_candidates))
    _STOP_EV.clear()
    with _LOCK:
        _CAMPAIGN_STATE.update({
            "running": True,
            "mode": md,
            "stage": stage,
            "interval_sec": gap,
            "target_count": target_sends,
            "processed_count": 0,
            "sent_count": 0,
            "skipped_count": 0,
            "failed_count": 0,
            "current_company": all_candidates[0].get("company", ""),
            "next_company": all_candidates[0].get("company", ""),
            "next_email": all_candidates[0].get("_email", ""),
            "started_at": datetime.datetime.now().strftime("%H:%M:%S"),
            "next_send_at": 0.0,
            "last_result": f"Starting {target_sends} {md}(s) with {gap}s+ gap...",
            "error": "",
        })

    _RUNNER_THREAD = threading.Thread(
        target=_campaign_loop,
        args=(all_candidates, target_sends, stage, md, gap, bool(inspect_live), bool(inbox_safe), bool(check_mx)),
        daemon=True,
        name="royalty-outreach-runner",
    )
    _RUNNER_THREAD.start()
    return {
        "status": "started",
        "mode": md,
        "stage": stage,
        "queued": target_sends,
        "pool": len(all_candidates),
        "interval_sec": gap,
        "first_prospect": all_candidates[0].get("company"),
        "companies": [r.get("company") for r in all_candidates[:target_sends]],
    }


def stop_outreach() -> dict:
    _STOP_EV.set()
    with _LOCK:
        was_running = _CAMPAIGN_STATE["running"]
        _CAMPAIGN_STATE["next_send_at"] = 0.0
        if was_running:
            _CAMPAIGN_STATE["last_result"] = "Stopped by user command."
    return {"status": "ok", "stopped": True, "was_running": was_running}


def enrich_missing_emails(limit: int = 8) -> dict:
    """Scan LinkedIn-only prospects' company websites for public contact emails and save them cleanly."""
    rows, fieldnames = load_prospects()
    targets = [r for r in rows if not r["_has_email"] and r.get("website")][:max(1, min(20, int(limit or 8)))]
    if not targets:
        return {"status": "ok", "updated": 0, "message": "All prospects already have an email or lack a website."}

    found = []
    for r in targets:
        sig = inspect_prospect_site(r.get("website", ""), r.get("personal_note", ""))
        ems = sig.get("found_emails") or []
        if ems:
            r["email_or_linkedin"] = ems[0]
            if sig.get("contact_path"):
                note_add = f"Email enriched live from {sig['contact_path']}"
                cur_n = r.get("personal_note", "")
                if note_add.lower() not in cur_n.lower():
                    r["personal_note"] = f"{cur_n} | {note_add}".strip(" |")
            r["next_step"] = "Send cold email #1"
            found.append({"company": r.get("company"), "email": ems[0]})
    if found:
        _save_prospects(rows, fieldnames)
    return {"status": "ok", "checked": len(targets), "updated": len(found), "found": found}


_SCOUT_QUERIES = [
    '"Webflow agency" "contact" email',
    '"HubSpot partner agency" "contact us"',
    '"B2B marketing agency" "contact-us" "hello@" OR "info@"',
    '"software development studio" "contact" "hello@"',
    '"Shopify agency" "start a project" OR "contact us"',
    '"UI UX design agency" "contact" "hello@"',
    '"digital marketing agency" "contact" "newbiz@" OR "hello@"',
    '"SaaS marketing agency" "contact-us"',
    '"branding studio" "contact" "hello@"',
    '"B2B lead generation agency" "contact"',
    '"AI automation agency" "contact" "hello@"',
    '"WordPress agency" "contact-us" "info@"',
]


def _pick_best_company_email(emails: list[str], dom: str, require_domain_match: bool = True) -> str:
    if not emails:
        return ""
    same_dom = [e for e in emails if _root_domain(e) == dom]
    if require_domain_match and not same_dom:
        return ""
    pool = same_dom or emails
    pref_order = ("hello@", "contact@", "newbiz@", "info@", "sales@", "hi@", "team@")
    for pref in pref_order:
        hit = next((e for e in pool if e.lower().startswith(pref)), None)
        if hit:
            return hit
    return pool[0]


def _verify_candidate_company(url: str) -> dict | None:
    """Verify a discovered URL is a real B2B/agency company with live inquiry form need & valid MX email."""
    dom = _root_domain(url)
    if not dom or dom in _SKIP_SCOUT_DOMAINS or dom in _BAD_EMAIL_DOMAINS or "." not in dom:
        return None
    base = f"https://{dom}"
    home_html, final_url = _fetch_html_fast(base, timeout=4.5)
    if not home_html or len(home_html) < 500:
        return None

    sig_home = _detect_signals_from_html(home_html)
    raw_title = (sig_home.get("site_title") or "").strip()
    if not raw_title or len(raw_title) > 38 or " & " in raw_title or " for " in raw_title.lower():
        company = dom.split(".")[0].replace("-", " ").title()
    else:
        company = raw_title
    if any(bad in company.lower() for bad in ("top 10", "best agencies", "directory", "clutch", "upwork", "linkedin", "just a moment", "attention required")):
        return None

    cpath = sig_home.get("contact_path") or "/contact"
    c_url = f"https://{dom}{cpath}"
    c_html, _ = _fetch_html_fast(c_url, timeout=4.5)
    if not c_html and cpath != "/contact-us":
        c_html, c_final = _fetch_html_fast(f"https://{dom}/contact-us", timeout=4.0)
        if c_html:
            cpath = "/contact-us"

    sig_c = _detect_signals_from_html(c_html) if c_html else {}
    all_emails = list(sig_home.get("emails") or []) + list(sig_c.get("emails") or [])
    email = _pick_best_company_email(all_emails, dom, require_domain_match=True)
    if not email:
        return None

    form_type = sig_c.get("form_type") or sig_home.get("form_type") or ""
    has_form = bool(sig_c.get("has_form") or sig_home.get("has_form"))
    booking = sig_c.get("booking_widget") or sig_home.get("booking_widget") or ""
    has_hubspot = bool(sig_c.get("has_hubspot") or sig_home.get("has_hubspot"))

    # Require genuine Lead-Router "in need" signal: active web form OR explicit HubSpot stack
    if not (has_form or form_type or has_hubspot):
        return None
    # Verify real deliverable MX DNS before saving so sends won't bounce into spam
    if not verify_domain_mx(email):
        return None

    stack_label = form_type or ("HubSpot form" if has_hubspot else "inquiry form")
    need_parts = [f"Verified live {datetime.date.today().isoformat()}", f"{stack_label} on {cpath}"]
    if booking:
        need_parts.append(f"Booking: {booking}")
    else:
        need_parts.append("No instant booking widget found")
    need_parts.append("MX verified")

    return {
        "company": company,
        "contact_name": "Leadership Team",
        "role": "Founder / Decision Maker",
        "email_or_linkedin": email,
        "website": base,
        "personal_note": " | ".join(need_parts),
        "date_sent": "",
        "reply": "",
        "next_step": "Send cold email #1",
        "priority": 0 if not booking else 1,
    }


def discover_daily_leads(target_count: int = 10, niches: str = "", custom_query: str = "") -> dict:
    """Search across the internet, verify real companies + live contact forms + MX records, and add up to target_count daily leads."""
    from concurrent.futures import ThreadPoolExecutor

    want = max(1, min(20, int(target_count or 10)))
    rows, fieldnames = load_prospects()
    known_domains = {_root_domain(r.get("website", "") or r.get("_email", "")) for r in rows}
    known_companies = {_norm_company(r.get("company", "")) for r in rows}
    st_data = _load_state()
    for k in (st_data.get("sent_index") or {}):
        if k.startswith("dom:"):
            known_domains.add(k[4:])
        elif k.startswith("cmp:"):
            known_companies.add(k[4:])

    queries = []
    if (custom_query or "").strip():
        queries.append(custom_query.strip())
    if (niches or "").strip():
        for n in re.split(r"[,;]", niches):
            if n.strip():
                queries.append(f'"{n.strip()}" agency "contact" "hello@"')
    day_off = datetime.date.today().toordinal() % len(_SCOUT_QUERIES)
    queries.extend(_SCOUT_QUERIES[day_off:] + _SCOUT_QUERIES[:day_off])

    candidate_urls = []
    seen_cand_dom = set(known_domains)
    for q in queries[:6]:
        try:
            res = research_tool.web_research(q, num_results=10, deep=False)
            for item in res.get("results") or []:
                u = (item.get("url") or "").strip()
                dom = _root_domain(u)
                if dom and dom not in seen_cand_dom and dom not in _SKIP_SCOUT_DOMAINS:
                    seen_cand_dom.add(dom)
                    candidate_urls.append(u)
            if len(candidate_urls) >= want * 4:
                break
        except Exception:
            continue

    verified = []
    if candidate_urls:
        with ThreadPoolExecutor(max_workers=5) as ex:
            for rec in ex.map(_verify_candidate_company, candidate_urls[:40]):
                if not rec:
                    continue
                if _norm_company(rec["company"]) in known_companies:
                    continue
                known_companies.add(_norm_company(rec["company"]))
                verified.append(rec)

    verified.sort(key=lambda x: x.get("priority", 1))
    picked = verified[:want]
    if picked:
        for r in picked:
            r.pop("priority", None)
            rows.append(r)
        _save_prospects(rows, fieldnames)
        today_iso = datetime.date.today().isoformat()
        with _LOCK:
            sd = _load_state()
            dd = sd.setdefault("daily_discovered", {})
            dd[today_iso] = int(dd.get(today_iso, 0)) + len(picked)
            _save_state(sd)
        _log_action("outreach_discover", {"added": len(picked), "companies": [x["company"] for x in picked]})

    return {
        "status": "ok",
        "added": len(picked),
        "checked_candidates": len(candidate_urls),
        "leads": [{"company": p["company"], "email": p["email_or_linkedin"], "website": p["website"], "note": p["personal_note"]} for p in picked],
    }


def auto_discover_daily_if_needed(target_count: int = 10):
    """Run once per calendar day in background to keep fresh verified leads queued (never sends mails automatically)."""
    global _SCOUT_RUNNING
    today_iso = datetime.date.today().isoformat()
    already = int((_load_state().get("daily_discovered") or {}).get(today_iso, 0))
    if already >= target_count:
        return {"status": "ok", "already_done": already}
    with _SCOUT_LOCK:
        if _SCOUT_RUNNING:
            return {"status": "running"}
        _SCOUT_RUNNING = True

    def _bg():
        global _SCOUT_RUNNING
        try:
            discover_daily_leads(target_count=max(1, target_count - already))
        except Exception:
            pass
        finally:
            _SCOUT_RUNNING = False

    threading.Thread(target=_bg, daemon=True, name="royalty-daily-lead-scout").start()
    return {"status": "started"}


def mark_reply(company: str, reply_note: str = "Replied") -> dict:
    q = (company or "").strip().lower()
    if not q:
        return {"status": "error", "error": "company is required"}
    rows, _ = load_prospects()
    hit = next((r for r in rows if q in r.get("company", "").lower()), None)
    if not hit:
        return {"status": "error", "error": f"No prospect matched '{company}'"}
    ok = _update_prospect_row(hit["_row_index"], {"reply": reply_note or "Replied", "next_step": "Handle reply"})
    return {"status": "ok" if ok else "error", "company": hit.get("company"), "reply": reply_note}


def sync_gmail_sent(max_check: int = 20) -> dict:
    """Check pending CSV emails against Gmail Sent so previously contacted firms are marked without consuming daily quota."""
    if not os.path.exists(gmail_tool.TOKEN_FILE):
        return {"status": "ok", "synced": 0, "reason": "Gmail OAuth token not connected yet"}
    rows, fieldnames = load_prospects()
    res = gmail_tool.search_mails("in:sent", max_results=min(20, max(10, int(max_check or 20))))
    if res.get("status") != "ok":
        return {"status": "error", "error": res.get("error", "Gmail Sent read failed")}
    today_iso = datetime.date.today().isoformat()
    sent_blobs = []
    for m in res.get("messages") or []:
        blob = " ".join([m.get("subject", ""), m.get("snippet", ""), m.get("body_excerpt", "")]).lower()
        sent_blobs.append(blob)
    marked = []
    changed = False
    for r in rows:
        if r.get("date_sent") or not r["_has_email"]:
            continue
        em = r["_email"].lower()
        comp_l = r.get("company", "").lower()
        hit = any((comp_l and len(comp_l) >= 4 and comp_l in b) or (em in b) for b in sent_blobs)
        if hit:
            r["date_sent"] = today_iso
            r["next_step"] = "Already in Gmail Sent"
            _record_sent_index(r.get("company", ""), em, r.get("website", ""), "cold", increment_daily=False)
            marked.append(r.get("company"))
            changed = True
    if changed:
        _save_prospects(rows, fieldnames)
    return {"status": "ok", "synced": len(marked), "companies": marked}


def get_schedule() -> dict:
    return dict(_load_state().get("schedule") or {})


def set_schedule(
    enabled: bool = True,
    time_hhmm: str = "10:00",
    count: int = 10,
    stage: str = "cold",
    inbox_safe: bool = True,
    skip_sundays: bool = False,
) -> dict:
    """Save persistent daily auto-send schedule (e.g. 10:00 AM for 10 or 20 emails with 2m gap)."""
    raw_t = (time_hhmm or "10:00").strip()
    m = re.match(r"^(\d{1,2}):(\d{2})$", raw_t)
    if not m:
        return {"status": "error", "error": "Time must be in HH:MM 24-hour format (e.g. 09:30 or 14:00)."}
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return {"status": "error", "error": "Invalid hour or minute."}
    hhmm = f"{hh:02d}:{mm:02d}"
    cnt = max(1, min(MAX_DAILY_SENDS, int(count or 10)))
    st_val = stage if stage in ("cold", "followup1", "due", "breakup") else "cold"

    now = datetime.datetime.now()
    sched_dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    armed_date = now.date().isoformat() if now <= sched_dt else (now.date() + datetime.timedelta(days=1)).isoformat()

    with _LOCK:
        sd = _load_state()
        sd["schedule"] = {
            **sd.get("schedule", {}),
            "enabled": bool(enabled),
            "time_hhmm": hhmm,
            "count": cnt,
            "stage": st_val,
            "inbox_safe": bool(inbox_safe),
            "interval_sec": DEFAULT_INTERVAL_SEC,
            "skip_sundays": bool(skip_sundays),
            "armed_date": armed_date,
            "last_status": f"{'Scheduled daily at ' + hhmm if enabled else 'Schedule paused'} ({cnt} emails, 2m gap)",
        }
        _save_state(sd)
    _log_action("outreach_schedule", {"enabled": bool(enabled), "time": hhmm, "count": cnt, "armed_date": armed_date})
    return {"status": "ok", "schedule": sd["schedule"]}


def _scheduler_tick(now: datetime.datetime | None = None) -> dict | None:
    """Check if persistent scheduled outreach should launch now (runs in tray daemon)."""
    dt = now or datetime.datetime.now()
    sd = _load_state()
    sc = sd.get("schedule") or {}
    if not sc.get("enabled"):
        return None
    if sc.get("skip_sundays") and dt.weekday() == 6:
        return None
    today_iso = dt.date().isoformat()
    if sc.get("last_triggered_date") == today_iso:
        return None
    armed = sc.get("armed_date") or today_iso
    if today_iso < armed:
        return None
    if dt.strftime("%H:%M") < (sc.get("time_hhmm") or "10:00"):
        return None
    with _LOCK:
        if _CAMPAIGN_STATE["running"]:
            return None
        sd2 = _load_state()
        sd2["schedule"]["last_triggered_date"] = today_iso
        sd2["schedule"]["last_status"] = f"Triggered daily run on {today_iso} at {dt.strftime('%H:%M')}"
        _save_state(sd2)

    cnt = max(1, min(MAX_DAILY_SENDS, int(sc.get("count") or 10)))
    # Top up discovered leads first if unsent pool is below target count
    try:
        cur_cands = _select_candidates(stage=sc.get("stage", "cold"), limit=None)
        if len(cur_cands) < cnt:
            discover_daily_leads(target_count=10)
    except Exception:
        pass
    return start_outreach(
        stage=sc.get("stage", "cold"),
        mode="send",
        limit=cnt,
        interval_sec=DEFAULT_INTERVAL_SEC,
        inbox_safe=bool(sc.get("inbox_safe", True)),
    )


def start_scheduler_thread():
    global _SCHEDULER_STARTED
    if _SCHEDULER_STARTED:
        return
    _SCHEDULER_STARTED = True

    def _loop():
        while True:
            try:
                _scheduler_tick()
            except Exception:
                pass
            time.sleep(20)

    threading.Thread(target=_loop, daemon=True, name="royalty-outreach-scheduler").start()


def get_outreach_status() -> dict:
    rows, _ = load_prospects()
    st_data = _load_state()
    with _LOCK:
        camp = dict(_CAMPAIGN_STATE)
        if camp["running"] and camp["next_send_at"] > time.time():
            camp["next_send_in_s"] = max(0, int(round(camp["next_send_at"] - time.time())))
        else:
            camp["next_send_in_s"] = 0

    with_email = [r for r in rows if r["_has_email"]]
    sent_rows = [r for r in rows if r.get("date_sent")]
    unsent_email = [
        r for r in with_email
        if not r.get("date_sent")
        and not r.get("reply")
        and not (r.get("next_step") or "").lower().startswith(("skipped:", "already in gmail sent"))
    ]
    due_followups = [r for r in with_email if r["_due_followup"]]
    linkedin_only = [r for r in rows if not r["_has_email"]]

    today_iso = datetime.date.today().isoformat()
    daily_sent = int((st_data.get("daily_sends") or {}).get(today_iso, 0))
    daily_disc = int((st_data.get("daily_discovered") or {}).get(today_iso, 0))

    return {
        "status": "ok",
        "csv_path": PROSPECT_CSV,
        "csv_exists": os.path.isfile(PROSPECT_CSV),
        "csv_error": _LAST_CSV_ERROR,
        "summary": {
            "total": len(rows),
            "with_email": len(with_email),
            "linkedin_only": len(linkedin_only),
            "unsent_with_email": len(unsent_email),
            "sent_total": len(sent_rows),
            "due_followups": len(due_followups),
            "replied": sum(1 for r in rows if r.get("reply")),
            "daily_sends_today": daily_sent,
            "daily_cap": MAX_DAILY_SENDS,
            "daily_discovered_today": daily_disc,
        },
        "campaign": camp,
        "schedule": st_data.get("schedule") or {},
        "history": (st_data.get("history") or [])[:25],
        "prospects": [
            {
                "row_index": r["_row_index"],
                "company": r.get("company", ""),
                "contact_name": r.get("contact_name", ""),
                "role": r.get("role", ""),
                "email": r["_email"],
                "email_or_linkedin": r.get("email_or_linkedin", ""),
                "website": r.get("website", ""),
                "personal_note": r.get("personal_note", ""),
                "date_sent": r.get("date_sent", ""),
                "reply": r.get("reply", ""),
                "next_step": r.get("next_step", ""),
                "has_email": r["_has_email"],
                "due_followup": r["_due_followup"],
            }
            for r in rows
        ],
    }


def prospect_outreach(
    action: str = "status",
    company: str = "",
    stage: str = "cold",
    mode: str = "send",
    limit: int = 10,
    interval_sec: int = DEFAULT_INTERVAL_SEC,
    reply_note: str = "",
    niches: str = "",
    inbox_safe: bool = False,
    schedule_time: str = "",
    schedule_enabled: bool = True,
    **_,
) -> dict:
    """Manage lead-router prospect-list.csv Gmail outreach: status, preview, discover, schedule, start (2m paced), send_one, stop, sync_sent, enrich, mark_reply."""
    act = (action or "status").strip().lower()
    if act == "status":
        st = get_outreach_status()
        # Return compact summary + top pending names to keep LLM context lean
        return {
            "status": "ok",
            "summary": st["summary"],
            "campaign": st["campaign"],
            "schedule": st["schedule"],
            "next_pending": [p["company"] for p in st["prospects"] if p["has_email"] and not p["date_sent"] and not p["next_step"].lower().startswith("skipped:")][:8],
            "recent_history": st["history"][:6],
        }
    if act == "schedule":
        return set_schedule(
            enabled=bool(schedule_enabled),
            time_hhmm=schedule_time or "10:00",
            count=limit or 10,
            stage=stage or "cold",
            inbox_safe=bool(inbox_safe),
        )
    if act == "sync_sent":
        return sync_gmail_sent(max_check=20)
    if act in ("discover", "find_leads", "scout", "search_leads"):
        return discover_daily_leads(target_count=limit or 10, niches=niches, custom_query=company)
    if act == "preview":
        if company:
            rows, _ = load_prospects()
            hit = next((r for r in rows if company.strip().lower() in r.get("company", "").lower()), None)
            if not hit:
                return {"status": "error", "error": f"Prospect '{company}' not found in CSV."}
            return compose_outreach_email(hit, stage=stage, inspect_live=True, inbox_safe=bool(inbox_safe))
        cands = _select_candidates(stage=stage, limit=min(3, int(limit or 3)))
        return {
            "status": "ok",
            "count": len(cands),
            "previews": [compose_outreach_email(r, stage=stage, inspect_live=True, inbox_safe=bool(inbox_safe)) for r in cands],
        }
    if act in ("start", "run", "auto", "send_all", "send_batch"):
        return start_outreach(stage=stage, mode=mode, limit=limit, interval_sec=interval_sec, company_filter=company, inbox_safe=bool(inbox_safe))
    if act == "send":
        clean_comp = (company or "").strip().lower()
        if clean_comp and clean_comp not in _IGNORE_COMPANY_FILTERS:
            act = "send_one"
        else:
            return start_outreach(stage=stage, mode=mode, limit=limit, interval_sec=interval_sec, company_filter="", inbox_safe=bool(inbox_safe))
    if act in ("stop", "pause"):
        return stop_outreach()
    if act == "send_one":
        if not company:
            cands = _select_candidates(stage=stage, limit=1)
            if not cands:
                return {"status": "error", "error": "No pending prospect with email found."}
            hit = cands[0]
        else:
            rows, _ = load_prospects()
            hit = next((r for r in rows if company.strip().lower() in r.get("company", "").lower()), None)
            if not hit:
                return {"status": "error", "error": f"Prospect '{company}' not found in CSV."}
        return _dispatch_one_row(hit, stage=stage, mode=mode, inspect_live=True, inbox_safe=bool(inbox_safe))
    if act == "enrich":
        return enrich_missing_emails(limit=limit)
    if act == "mark_reply":
        return mark_reply(company=company, reply_note=reply_note or "Replied")
    return {"status": "error", "error": f"Unknown prospect_outreach action '{act}'"}


TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "prospect_outreach",
            "description": "Discover daily B2B leads, schedule daily auto-send time, sync Gmail sent & send emails once per firm with 2m gap.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["status", "discover", "schedule", "sync_sent", "preview", "start", "stop", "send_one", "enrich", "mark_reply"]},
                    "company": {"type": "string", "description": "Optional agency name filter or custom search"},
                    "stage": {"type": "string", "enum": ["cold", "followup1", "breakup", "due", "auto"]},
                    "mode": {"type": "string", "enum": ["send", "draft"]},
                    "limit": {"type": "integer", "description": "Emails per run (e.g. 10 or 20)"},
                    "interval_sec": {"type": "integer", "description": "Seconds gap between sends (default 120)"},
                    "inbox_safe": {"type": "boolean", "description": "Single-link mode to avoid spam/promotions"},
                    "schedule_time": {"type": "string", "description": "Daily HH:MM 24h time for action=schedule (e.g. '10:00')"},
                    "schedule_enabled": {"type": "boolean", "description": "Enable/pause daily schedule"},
                    "reply_note": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    }
]

REGISTRY = {"prospect_outreach": prospect_outreach}
