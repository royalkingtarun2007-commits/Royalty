"""
outreach_tool.py - Automated Lead-Router Cold Outreach & Prospect Pipeline for ROYALTY.

Integrates Tarun's `lead-router` sales funnel (`sales/prospect-list.csv`, templates,
Cal.com + Demo links) with live real-time website stack inspection, personalized
Gmail composition/sending, strict 2-minute (120s) gap pacing, and CSV progress tracking.
"""

from __future__ import annotations

import csv
import datetime
import json
import os
import re
import shutil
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
DEFAULT_INTERVAL_SEC = 120  # Strict 2-minute cooldown between composed/sent emails

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PLACEHOLDER_RE = re.compile(r"\[[A-Za-z0-9 _/-]{2,}\]")

_LOCK = threading.Lock()
_CSV_LOCK = threading.Lock()
_STOP_EV = threading.Event()
_RUNNER_THREAD: threading.Thread | None = None

_CAMPAIGN_STATE = {
    "running": False,
    "mode": "send",
    "stage": "cold",
    "interval_sec": DEFAULT_INTERVAL_SEC,
    "target_count": 0,
    "processed_count": 0,
    "sent_count": 0,
    "failed_count": 0,
    "current_company": "",
    "started_at": "",
    "next_send_at": 0.0,
    "last_result": "",
    "error": "",
}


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
    if not os.path.isfile(STATE_FILE):
        return {"history": [], "updated_at": ""}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data.setdefault("history", [])
            return data
    except Exception:
        pass
    return {"history": [], "updated_at": ""}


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

    # Extract public non-junk business emails
    emails = []
    for raw_e in EMAIL_RE.findall(html or ""):
        el = raw_e.lower()
        if any(b in el for b in ("example.com", "sentry.io", "wixpress", ".png", ".jpg", ".svg", "noreply", "no-reply", "privacy@")):
            continue
        if el not in [x.lower() for x in emails]:
            emails.append(raw_e)

    return {
        "form_type": form_type,
        "booking_widget": booking,
        "has_hubspot": has_hubspot,
        "contact_path": contact_path,
        "emails": emails[:4],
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


def compose_outreach_email(row: dict, stage: str = "auto", inspect_live: bool = True) -> dict:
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

        body = (
            f"{greet}\n\n"
            f"{obs_p}\n\n"
            f"{pitch_p}\n\n"
            f"Here is a quick ~1-minute walkthrough: {VIDEO_URL}\n\n"
            f"Open to a 15-minute call this week? {CAL_URL}\n\n"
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

    return {
        "status": "ok",
        "company": company,
        "row_index": row.get("_row_index"),
        "to": to_email,
        "stage": st,
        "subject": subject,
        "body": body,
        "live_signals": site_sig,
    }


_IGNORE_COMPANY_FILTERS = {
    "all", "all prospects", "prospect-list.csv", "prospects", "batch 1", "batch-1",
    "everyone", "any", "none", "*", "csv", "all agencies",
}


def _select_candidates(stage: str = "cold", company_filter: str = "", limit: int = 10) -> list[dict]:
    rows, _ = load_prospects()
    st = (stage or "cold").strip().lower()
    filt = (company_filter or "").strip().lower()
    if filt in _IGNORE_COMPANY_FILTERS:
        filt = ""
    selected = []
    for r in rows:
        if not r["_has_email"] or r.get("reply"):
            continue
        if filt and filt not in r.get("company", "").lower():
            continue
        sent_d = r.get("date_sent", "")
        nxt = (r.get("next_step") or "").lower()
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
    cap = max(1, min(50, int(limit or 10)))
    return selected[:cap]


# ---------------- Single Send & Campaign Loop (2-min gap) ----------------
def _dispatch_one_row(row: dict, stage: str = "cold", mode: str = "send", inspect_live: bool = True) -> dict:
    comp = compose_outreach_email(row, stage=stage, inspect_live=inspect_live)
    if comp.get("status") != "ok":
        return comp
    if not comp["to"]:
        return {"status": "error", "error": f"No direct email for {row.get('company')}."}

    md = (mode or "send").strip().lower()
    if md == "draft":
        res = gmail_tool.create_draft(comp["to"], comp["subject"], comp["body"])
    else:
        res = gmail_tool.send_mail(comp["to"], comp["subject"], comp["body"])

    status = res.get("status")
    today_iso = datetime.date.today().isoformat()
    sig = comp["live_signals"]
    note_add = ""
    if sig.get("live_checked") and sig.get("contact_path"):
        note_add = f"Verified live ({sig['form_type']} on {sig['contact_path']})"

    if status in ("sent", "draft_saved"):
        eff_st = comp["stage"]
        if status == "sent":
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


def _campaign_loop(queue_rows: list[dict], stage: str, mode: str, interval_sec: int, inspect_live: bool):
    try:
        total = len(queue_rows)
        for i, row in enumerate(queue_rows):
            if _STOP_EV.is_set():
                break
            comp_name = row.get("company", "")
            with _LOCK:
                _CAMPAIGN_STATE["current_company"] = comp_name
                _CAMPAIGN_STATE["next_send_at"] = 0.0

            res = _dispatch_one_row(row, stage=stage, mode=mode, inspect_live=inspect_live)
            ok = res.get("status") in ("sent", "draft_saved")
            with _LOCK:
                _CAMPAIGN_STATE["processed_count"] += 1
                if ok:
                    _CAMPAIGN_STATE["sent_count"] += 1
                    _CAMPAIGN_STATE["last_result"] = f"{res['status'].upper()}: {comp_name} ({res.get('to')})"
                else:
                    _CAMPAIGN_STATE["failed_count"] += 1
                    _CAMPAIGN_STATE["error"] = res.get("error", "Send failed")
                    _CAMPAIGN_STATE["last_result"] = f"ERR: {comp_name} — {res.get('error', '')[:120]}"

            # Stop immediately on Gmail auth failure instead of repeating every 2 mins
            err_l = (res.get("error") or "").lower()
            if not ok and any(k in err_l for k in ("credentials.json", "oauth", "invalid_grant", "token")):
                break

            if i < total - 1 and not _STOP_EV.is_set():
                wait_until = time.time() + interval_sec
                with _LOCK:
                    _CAMPAIGN_STATE["next_send_at"] = wait_until
                while not _STOP_EV.is_set() and time.time() < wait_until:
                    time.sleep(min(0.5, max(0.05, wait_until - time.time())))
    finally:
        with _LOCK:
            _CAMPAIGN_STATE["running"] = False
            _CAMPAIGN_STATE["current_company"] = ""
            _CAMPAIGN_STATE["next_send_at"] = 0.0


def start_outreach(
    stage: str = "cold",
    mode: str = "send",
    limit: int = 10,
    interval_sec: int = DEFAULT_INTERVAL_SEC,
    company_filter: str = "",
    inspect_live: bool = True,
) -> dict:
    """Start the background automated outreach sequence with a strict 2-minute (120s) pacing gap."""
    global _RUNNER_THREAD
    if not os.path.isfile(PROSPECT_CSV):
        return {"status": "error", "error": f"Prospect CSV not found: {PROSPECT_CSV}"}

    with _LOCK:
        if _CAMPAIGN_STATE["running"] and _RUNNER_THREAD and _RUNNER_THREAD.is_alive():
            return {"status": "error", "error": "Outreach campaign is already running."}

    md = "draft" if str(mode or "").strip().lower() == "draft" else "send"
    gap = max(1, int(interval_sec or DEFAULT_INTERVAL_SEC))
    queue_rows = _select_candidates(stage=stage, company_filter=company_filter, limit=limit)
    if not queue_rows:
        return {"status": "error", "error": f"No eligible prospects with email found for stage '{stage}'."}

    _STOP_EV.clear()
    with _LOCK:
        _CAMPAIGN_STATE.update({
            "running": True,
            "mode": md,
            "stage": stage,
            "interval_sec": gap,
            "target_count": len(queue_rows),
            "processed_count": 0,
            "sent_count": 0,
            "failed_count": 0,
            "current_company": queue_rows[0].get("company", ""),
            "started_at": datetime.datetime.now().strftime("%H:%M:%S"),
            "next_send_at": 0.0,
            "last_result": f"Started {len(queue_rows)} {md}(s) with {gap}s gap...",
            "error": "",
        })

    _RUNNER_THREAD = threading.Thread(
        target=_campaign_loop,
        args=(queue_rows, stage, md, gap, bool(inspect_live)),
        daemon=True,
        name="royalty-outreach-runner",
    )
    _RUNNER_THREAD.start()
    return {
        "status": "started",
        "mode": md,
        "stage": stage,
        "queued": len(queue_rows),
        "interval_sec": gap,
        "first_prospect": queue_rows[0].get("company"),
        "companies": [r.get("company") for r in queue_rows],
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
    unsent_email = [r for r in with_email if not r.get("date_sent") and not r.get("reply")]
    due_followups = [r for r in with_email if r["_due_followup"]]
    linkedin_only = [r for r in rows if not r["_has_email"]]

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
        },
        "campaign": camp,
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
    limit: int = 5,
    interval_sec: int = DEFAULT_INTERVAL_SEC,
    reply_note: str = "",
    **_,
) -> dict:
    """Manage lead-router prospect-list.csv outreach: status, preview, start (2m paced), send_one, stop, enrich, mark_reply."""
    act = (action or "status").strip().lower()
    if act == "status":
        st = get_outreach_status()
        # Return compact summary + top pending names to keep LLM context lean
        return {
            "status": "ok",
            "summary": st["summary"],
            "campaign": st["campaign"],
            "next_pending": [p["company"] for p in st["prospects"] if p["has_email"] and not p["date_sent"]][:8],
            "recent_history": st["history"][:6],
        }
    if act == "preview":
        if company:
            rows, _ = load_prospects()
            hit = next((r for r in rows if company.strip().lower() in r.get("company", "").lower()), None)
            if not hit:
                return {"status": "error", "error": f"Prospect '{company}' not found in CSV."}
            return compose_outreach_email(hit, stage=stage, inspect_live=True)
        cands = _select_candidates(stage=stage, limit=min(3, int(limit or 3)))
        return {
            "status": "ok",
            "count": len(cands),
            "previews": [compose_outreach_email(r, stage=stage, inspect_live=True) for r in cands],
        }
    if act in ("start", "run", "auto", "send_all", "send_batch"):
        return start_outreach(stage=stage, mode=mode, limit=limit, interval_sec=interval_sec, company_filter=company)
    if act == "send":
        clean_comp = (company or "").strip().lower()
        if clean_comp and clean_comp not in _IGNORE_COMPANY_FILTERS:
            act = "send_one"
        else:
            return start_outreach(stage=stage, mode=mode, limit=limit, interval_sec=interval_sec, company_filter="")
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
        return _dispatch_one_row(hit, stage=stage, mode=mode, inspect_live=True)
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
            "description": "Manage lead-router prospect-list.csv Gmail outreach with live site checks & 2-min gap pacing.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["status", "preview", "start", "stop", "send_one", "enrich", "mark_reply"]},
                    "company": {"type": "string", "description": "Optional agency name filter"},
                    "stage": {"type": "string", "enum": ["cold", "followup1", "breakup", "due", "auto"]},
                    "mode": {"type": "string", "enum": ["send", "draft"]},
                    "limit": {"type": "integer", "description": "Max prospects to process (default 5)"},
                    "interval_sec": {"type": "integer", "description": "Seconds gap between sends (default 120)"},
                    "reply_note": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    }
]

REGISTRY = {"prospect_outreach": prospect_outreach}
