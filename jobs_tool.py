"""
jobs_tool.py - Autonomous Job Hunter, HR/LinkedIn Email Finder, Tailored PDF Resume Builder & Auto-Mail Apply.

Strict honesty & safety rules:
  - Never fabricate HR/recruiter email addresses. Only return emails actually observed on public web pages
    or public search results, always with source URLs.
  - Tailored resumes use strictly real facts, skills, projects, links, and education from memory.json.
  - Supports both Gmail Draft and direct Gmail Send with tailored PDF resume attachment.
"""
import os
import re
import json
import time
import shutil
import datetime
import tempfile
import subprocess
from urllib.parse import urlparse

import memory_tool
import research_tool
import router
import gmail_tool

HERE = os.path.dirname(os.path.abspath(__file__))
JOBS_STATE_FILE = os.path.join(HERE, "jobs_state.json")
RESUMES_DIR = os.path.join(HERE, "resumes")
SETTINGS_FILE = os.path.join(HERE, "settings.json")

EMAIL_EXTRACT_RE = re.compile(r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{2,120}\.[A-Za-z]{2,16}\b")
LINKEDIN_IN_RE = re.compile(r"https?://(?:[a-z]+\.)?linkedin\.com/in/[A-Za-z0-9_-]+/?", re.IGNORECASE)

IGNORED_EMAIL_DOMAINS = {
    "example.com", "example.org", "sentry.io", "wixpress.com", "schema.org",
    "w3.org", "creativecommons.org", "googleapis.com", "gstatic.com",
    "cloudflare.com", "remotive.com", "remoteok.com", "indeed.com", "linkedin.com",
}
IGNORED_EMAIL_PREFIXES = ("noreply@", "no-reply@", "donotreply@", "do-not-reply@", "mailer-daemon@", "postmaster@")
IGNORED_EMAIL_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".woff", ".woff2")

JOB_BOARD_DOMAINS = {
    "remotive.com", "remoteok.com", "linkedin.com", "indeed.com", "glassdoor.com",
    "naukri.com", "internshala.com", "wellfound.com", "angel.co", "greenhouse.io",
    "lever.co", "workday.com", "smartrecruiters.com", "ycombinator.com",
}

HR_KEYWORDS = ("hr", "talent", "recruit", "career", "careers", "jobs", "hiring", "people", "team", "founder", "cto", "hello")


def _fetch_url_text(url: str, max_chars: int = 5000) -> str:
    """Safely fetch cleaned visible text from a public URL using research_tool."""
    try:
        res = research_tool._fetch_page_text(url, max_chars=max_chars)
        if isinstance(res, dict) and res.get("status") == "ok":
            return (res.get("text") or "").strip()
    except Exception:
        pass
    return ""


def _load_jobs_state():
    if not os.path.exists(JOBS_STATE_FILE):
        return {"last_jobs": [], "applications": [], "updated_at": ""}
    try:
        with open(JOBS_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data.setdefault("last_jobs", [])
            data.setdefault("applications", [])
            return data
    except Exception:
        pass
    return {"last_jobs": [], "applications": [], "updated_at": ""}


def _save_jobs_state(data):
    data["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    tmp = JOBS_STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, JOBS_STATE_FILE)


def _should_confirm_mail():
    try:
        if os.path.exists(SETTINGS_FILE):
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                return bool(json.load(f).get("confirm_before_send_mail", False))
    except Exception:
        pass
    return False


def _slug(text, max_len=36):
    s = re.sub(r"[^A-Za-z0-9]+", "_", (text or "").strip()).strip("_")
    return (s[:max_len] or "General").strip("_")


def extract_emails_from_text(text, company_hint=""):
    """Extract and rank likely real contact/HR emails from text, dropping assets/noreply addresses."""
    if not text:
        return []
    comp_tokens = [t.lower() for t in re.split(r"[^a-zA-Z0-9]+", company_hint or "") if len(t) >= 3]
    seen = set()
    found = []
    for raw in EMAIL_EXTRACT_RE.findall(text):
        em = raw.strip(".,;:<>()[]{}\"'").lower()
        if em in seen or len(em) > 100:
            continue
        if em.startswith(IGNORED_EMAIL_PREFIXES) or em.endswith(IGNORED_EMAIL_SUFFIXES):
            continue
        dom = em.split("@", 1)[1]
        if dom in IGNORED_EMAIL_DOMAINS or any(dom.endswith("." + d) for d in IGNORED_EMAIL_DOMAINS):
            continue
        if re.match(r"^\d+x\d+@", em):
            continue
        seen.add(em)
        local = em.split("@", 1)[0]
        score = 0
        kind = "company_contact"
        if any(k in local for k in ("hr", "talent", "recruit", "hiring")):
            score += 45
            kind = "hr_recruiter"
        elif any(k in local for k in ("career", "careers", "jobs", "people")):
            score += 36
            kind = "careers_inbox"
        elif any(k in local for k in ("founder", "ceo", "cto", "hello", "contact", "info")):
            score += 20
        if any(tok in dom for tok in comp_tokens):
            score += 30
        found.append({"email": em, "kind": kind, "score": score})
    found.sort(key=lambda x: (-x["score"], x["email"]))
    return found


def _resolve_job(company="", role="", job_url="", job_index=None):
    st = _load_jobs_state()
    jobs = st.get("last_jobs") or []
    job = None
    if job_index is not None:
        try:
            idx = int(job_index) - 1
            if 0 <= idx < len(jobs):
                job = jobs[idx]
        except Exception:
            pass
    if job is None and (company or role or job_url):
        c_low = (company or "").strip().lower()
        u_low = (job_url or "").strip().lower()
        for j in jobs:
            if u_low and (j.get("url") or "").lower() == u_low:
                job = j
                break
            if c_low and c_low in (j.get("company") or "").lower():
                job = j
                break
    return st, job, (
        (company or (job or {}).get("company") or "").strip(),
        (role or (job or {}).get("title") or "").strip(),
        (job_url or (job or {}).get("url") or "").strip(),
    )


def search_and_save_jobs(query="", location="", remote_only=False, max_results=6, **_):
    """Search for matching jobs using user's profile/skills and store numbered list in jobs_state.json."""
    max_results = max(1, min(int(max_results or 6), 12))
    res = research_tool.search_jobs(query=query, location=location, remote_only=remote_only, max_results=max_results)
    if res.get("status") != "ok":
        return res
    st = _load_jobs_state()
    prev_by_url = {j.get("url"): j for j in (st.get("last_jobs") or []) if j.get("url")}
    saved_jobs = []
    for idx, j in enumerate(res.get("jobs") or [], 1):
        prev = prev_by_url.get(j.get("url"), {})
        item = {
            "index": idx,
            "title": j.get("title") or "",
            "company": j.get("company") or "",
            "location": j.get("location") or "",
            "url": j.get("url") or "",
            "source": j.get("source") or "",
            "published": j.get("published") or "",
            "summary": j.get("summary") or "",
            "matched_skills": j.get("matched_skills") or [],
            "match_reasons": j.get("match_reasons") or [],
            "discovered_emails": prev.get("discovered_emails") or [],
            "linkedin_leads": prev.get("linkedin_leads") or [],
            "resume_path": prev.get("resume_path") or "",
            "application_status": prev.get("application_status") or "",
        }
        saved_jobs.append(item)
    st["last_jobs"] = saved_jobs
    st["last_query"] = query or ""
    _save_jobs_state(st)
    return {
        "status": "ok",
        "count": len(saved_jobs),
        "jobs": saved_jobs,
        "profile_skills_used": res.get("profile_skills_used", []),
        "note": "Jobs saved by index (1..N). Say 'find HR email for job 1' or 'apply to job 1'.",
    }


def find_hr_emails(company="", role="", job_url="", job_index=None, **_):
    """Search company job pages, career/contact pages, and public web/LinkedIn results for real HR/recruiter emails."""
    st, job, (company, role, job_url) = _resolve_job(company, role, job_url, job_index)
    if not company and not job_url:
        return {"status": "error", "error": "Provide a company name, job_url, or saved job_index (e.g., 1)."}

    emails_by_addr = {}
    linkedin_leads = {}
    checked_sources = []

    def _absorb(text, src_url):
        if not text:
            return
        for item in extract_emails_from_text(text, company_hint=company):
            addr = item["email"]
            prev = emails_by_addr.get(addr)
            if not prev or item["score"] > prev["score"]:
                emails_by_addr[addr] = {**item, "source_url": src_url}
        for li in LINKEDIN_IN_RE.findall(text):
            linkedin_leads[li.rstrip("/")] = {"url": li.rstrip("/"), "source_url": src_url}

    # 1. Inspect the job listing URL itself + company careers/contact subpages if on company domain
    if job_url and research_tool._is_safe_public_url(job_url):
        page_txt = _fetch_url_text(job_url, max_chars=5000)
        if page_txt:
            checked_sources.append(job_url)
            _absorb(page_txt, job_url)
        host = (urlparse(job_url).hostname or "").lower().lstrip("www.")
        is_board = any(host == bd or host.endswith("." + bd) for bd in JOB_BOARD_DOMAINS)
        if host and not is_board:
            scheme = urlparse(job_url).scheme or "https"
            for sub in ("/careers", "/contact", "/about"):
                sub_url = f"{scheme}://{urlparse(job_url).netloc}{sub}"
                if research_tool._is_safe_public_url(sub_url):
                    sub_txt = _fetch_url_text(sub_url, max_chars=3000)
                    if sub_txt:
                        checked_sources.append(sub_url)
                        _absorb(sub_txt, sub_url)

    # 2. Public web + LinkedIn recruiter/HR email research
    queries = []
    if company:
        queries.append(f'"{company}" ("hr@" OR "careers@" OR "talent@" OR "jobs@" OR "recruiter") email')
        queries.append(f'site:linkedin.com/in "{company}" ("HR" OR "Recruiter" OR "Talent Acquisition")')
    elif role:
        queries.append(f'"{role}" hiring email recruiter')

    for q in queries[:2]:
        wr = research_tool.web_research(q, max_results=4, fetch_pages=True)
        for r in wr.get("results") or []:
            u = r.get("url") or ""
            checked_sources.append(u)
            blob = " ".join(filter(None, [r.get("title"), r.get("snippet"), r.get("page_excerpt"), u]))
            _absorb(blob, u)
            if "linkedin.com/in/" in u.lower():
                linkedin_leads[u.split("?")[0].rstrip("/")] = {
                    "url": u.split("?")[0].rstrip("/"),
                    "title": (r.get("title") or "")[:120],
                    "snippet": (r.get("snippet") or "")[:180],
                }

    ranked_emails = sorted(emails_by_addr.values(), key=lambda x: (-x["score"], x["email"]))[:8]
    leads_list = list(linkedin_leads.values())[:6]

    if job is not None:
        job["discovered_emails"] = ranked_emails
        job["linkedin_leads"] = leads_list
        _save_jobs_state(st)

    return {
        "status": "ok",
        "company": company,
        "role": role,
        "job_url": job_url,
        "emails_found": ranked_emails,
        "linkedin_leads": leads_list,
        "sources_checked": list(dict.fromkeys(checked_sources))[:8],
        "truth_note": (
            f"Found {len(ranked_emails)} public email(s) from verified pages."
            if ranked_emails
            else "No public email address was exposed on the checked pages or search results. Use the LinkedIn leads or direct job link."
        ),
    }


def _find_headless_browser():
    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return None


def _write_minimal_pdf(lines, out_pdf):
    """Pure-Python fallback PDF generator when headless Edge/Chrome is unavailable."""
    def _esc(s):
        return (s or "").encode("latin-1", "replace").decode("latin-1").replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream_cmds = ["BT", "/F1 10.5 Tf", "50 760 Td", "14 TL"]
    for i, ln in enumerate(lines[:48]):
        prefix = "" if i == 0 else "T* "
        stream_cmds.append(f"{prefix}({_esc(ln[:96])}) Tj")
    stream_cmds.append("ET")
    stream_bytes = ("\n".join(stream_cmds)).encode("latin-1")

    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream_bytes)} >> stream\n".encode("latin-1") + stream_bytes + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    with open(out_pdf, "wb") as f:
        f.write(out)


def _render_resume_pdf(html_str, plain_lines, pdf_path):
    """Render tailored HTML resume to sleek single-page PDF via Edge/Chrome headless, with pure-Python fallback."""
    browser = _find_headless_browser()
    html_path = os.path.splitext(pdf_path)[0] + ".html"
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_str)
    if browser:
        try:
            url = "file:///" + os.path.abspath(html_path).replace("\\", "/")
            cmd = [
                browser,
                "--headless",
                "--disable-gpu",
                "--no-sandbox",
                "--no-pdf-header-footer",
                f"--print-to-pdf={os.path.abspath(pdf_path)}",
                url,
            ]
            subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=25, check=False)
            if os.path.isfile(pdf_path) and os.path.getsize(pdf_path) > 800:
                return "headless_browser", html_path
        except Exception:
            pass
    _write_minimal_pdf(plain_lines, pdf_path)
    return "python_fallback", html_path


def _html_esc(s):
    return (
        str(s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def prepare_tailored_resume(company="", role="", job_description="", job_url="", job_index=None, **_):
    """Build a job-tailored ATS-friendly PDF resume strictly from real saved memory.json data."""
    st, job, (company, role, job_url) = _resolve_job(company, role, job_url, job_index)
    mem = memory_tool.load_memory()
    prof = mem.get("profile") or {}
    name = (prof.get("name") or "Tarun Nani").strip()
    skills = list(prof.get("skills") or [])
    projects = list(prof.get("projects") or [])
    education = list(prof.get("education") or [])
    certs = list(prof.get("certifications") or [])
    location = (prof.get("location") or "India").strip()
    experience = (prof.get("experience") or "").strip()
    github = (prof.get("github") or "").strip()
    linkedin = (prof.get("linkedin") or "").strip()
    portfolio = (prof.get("portfolio_site") or "").strip()

    jd_text = (job_description or (job or {}).get("summary") or "").strip()
    if not jd_text and job_url and research_tool._is_safe_public_url(job_url):
        jd_text = _fetch_url_text(job_url, max_chars=3000)

    target_desc = f"{role or 'Software / AI Engineer'} at {company or 'Target Company'}"
    tailor = {
        "headline": f"{role or (prof.get('preferred_roles') or ['Software Engineer'])[0]}",
        "summary": experience or f"Computer Science & AI builder skilled in {', '.join(skills[:8])}.",
        "prioritized_skills": skills[:16],
        "highlighted_projects": projects[:4],
    }

    if jd_text or role or company:
        prompt_payload = {
            "target_role": role or "Software Engineer",
            "target_company": company or "Company",
            "job_excerpt": jd_text[:1800],
            "candidate_profile": {
                "name": name,
                "experience": experience,
                "skills": skills,
                "projects": projects,
                "education": education,
                "certifications": certs,
            },
        }
        try:
            out = router.chat(
                [
                    {
                        "role": "system",
                        "content": (
                            "Return STRICT JSON ONLY with keys: headline (string), summary (string, 2-3 punchy ATS sentences), "
                            "prioritized_skills (array of up to 14 exact strings from candidate_profile.skills ordered best match first), "
                            "highlighted_projects (array of up to 4 concise strings grounded strictly in candidate_profile.projects). "
                            "Never invent employers, degrees, dates, or fake metrics."
                        ),
                    },
                    {"role": "user", "content": json.dumps(prompt_payload, ensure_ascii=False)},
                ],
                task="analysis",
                max_tokens=900,
            )
            raw = (out["message"].get("content") or "").strip()
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            if m:
                parsed = json.loads(m.group(0))
                if parsed.get("summary"):
                    tailor["summary"] = str(parsed["summary"])
                if parsed.get("headline"):
                    tailor["headline"] = str(parsed["headline"])
                if isinstance(parsed.get("prioritized_skills"), list) and parsed["prioritized_skills"]:
                    tailor["prioritized_skills"] = [str(s) for s in parsed["prioritized_skills"][:16]]
                if isinstance(parsed.get("highlighted_projects"), list) and parsed["highlighted_projects"]:
                    tailor["highlighted_projects"] = [str(p) for p in parsed["highlighted_projects"][:4]]
        except Exception:
            # Deterministic skill-matching fallback when offline/rate-limited
            jd_low = (jd_text + " " + target_desc).lower()
            scored = sorted(skills, key=lambda s: (0 if s.lower() in jd_low else 1))
            if scored:
                tailor["prioritized_skills"] = scored[:16]

    os.makedirs(RESUMES_DIR, exist_ok=True)
    stamp = datetime.date.today().strftime("%Y%m%d")
    fname = f"Resume_{_slug(name, 18)}_{_slug(company or 'Target', 20)}_{_slug(role or 'Role', 22)}_{stamp}.pdf"
    pdf_path = os.path.join(RESUMES_DIR, fname)

    links_html = " &middot; ".join(
        f'<a href="{_html_esc(u)}">{_html_esc(lbl)}</a>'
        for lbl, u in [("Portfolio", portfolio), ("GitHub", github), ("LinkedIn", linkedin)]
        if u
    )
    proj_lis = "".join(f"<li>{_html_esc(p)}</li>" for p in tailor["highlighted_projects"])
    edu_lis = "".join(f"<li>{_html_esc(e)}</li>" for e in education[:3])
    cert_lis = "".join(f"<li>{_html_esc(c)}</li>" for c in certs[:4])
    skill_chips = " ".join(f'<span class="sk">{_html_esc(s)}</span>' for s in tailor["prioritized_skills"])

    html_doc = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"/>
<style>
@page {{ size: A4; margin: 13mm 15mm; }}
body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #16181d; font-size: 10.2pt; line-height: 1.45; margin: 0; }}
.hdr {{ border-bottom: 2px solid #9a6b1e; padding-bottom: 8px; margin-bottom: 10px; }}
.name {{ font-size: 20pt; font-weight: 700; letter-spacing: 0.04em; color: #111318; margin: 0; }}
.role {{ font-size: 10.8pt; font-weight: 600; color: #8c5e14; margin-top: 2px; }}
.meta {{ font-size: 9pt; color: #4b5260; margin-top: 4px; }}
.meta a {{ color: #1a4b8c; text-decoration: none; }}
h2 {{ font-size: 10.5pt; text-transform: uppercase; letter-spacing: 0.09em; color: #8c5e14; border-bottom: 1px solid #dfd6c3; padding-bottom: 2px; margin: 11px 0 5px; }}
p {{ margin: 0 0 6px; }}
.skills {{ display: flex; flex-wrap: wrap; gap: 5px; margin-top: 4px; }}
.sk {{ border: 1px solid #d5cab2; background: #faf7f0; padding: 2px 7px; border-radius: 4px; font-size: 9pt; }}
ul {{ margin: 4px 0 0 18px; padding: 0; }}
li {{ margin-bottom: 4px; }}
</style></head>
<body>
  <div class="hdr">
    <div class="name">{_html_esc(name)}</div>
    <div class="role">{_html_esc(tailor["headline"])}</div>
    <div class="meta">{_html_esc(location)}{(" &middot; " + links_html) if links_html else ""}</div>
  </div>
  <h2>Tailored Summary {("— " + _html_esc(company)) if company else ""}</h2>
  <p>{_html_esc(tailor["summary"])}</p>
  <h2>Core Technical Skills</h2>
  <div class="skills">{skill_chips}</div>
  {f"<h2>Selected Projects</h2><ul>{proj_lis}</ul>" if proj_lis else ""}
  {f"<h2>Education</h2><ul>{edu_lis}</ul>" if edu_lis else ""}
  {f"<h2>Certifications</h2><ul>{cert_lis}</ul>" if cert_lis else ""}
</body></html>"""

    plain_lines = [
        name,
        tailor["headline"],
        f"{location} | {github} | {linkedin} | {portfolio}".strip(" |"),
        "",
        "SUMMARY",
        tailor["summary"],
        "",
        "SKILLS: " + ", ".join(tailor["prioritized_skills"]),
        "",
        "PROJECTS",
        *[f"- {p}" for p in tailor["highlighted_projects"]],
        "",
        "EDUCATION",
        *[f"- {e}" for e in education[:3]],
    ]

    renderer, html_path = _render_resume_pdf(html_doc, plain_lines, pdf_path)

    if job is not None:
        job["resume_path"] = pdf_path
        _save_jobs_state(st)

    return {
        "status": "ok",
        "company": company,
        "role": role,
        "pdf_path": pdf_path,
        "pdf_filename": fname,
        "html_path": html_path,
        "renderer": renderer,
        "headline": tailor["headline"],
        "tailored_summary": tailor["summary"],
        "matched_skills": tailor["prioritized_skills"][:10],
    }


def apply_to_job(to_email="", company="", role="", job_url="", job_index=None, send_now=None, notes="", **_):
    """End-to-end apply: resolve HR email, generate tailored PDF resume, compose mail, and draft/send via Gmail."""
    st, job, (company, role, job_url) = _resolve_job(company, role, job_url, job_index)
    to_email = (to_email or "").strip()

    email_lookup = None
    if not to_email:
        cached = (job or {}).get("discovered_emails") or []
        if cached:
            to_email = cached[0].get("email", "")
        elif company or job_url:
            email_lookup = find_hr_emails(company=company, role=role, job_url=job_url, job_index=job_index)
            found = email_lookup.get("emails_found") or []
            if found:
                to_email = found[0]["email"]

    res_out = prepare_tailored_resume(company=company, role=role, job_url=job_url, job_index=job_index)
    if res_out.get("status") != "ok":
        return res_out
    pdf_path = res_out["pdf_path"]

    mem = memory_tool.load_memory()
    prof = mem.get("profile") or {}
    mail_pref = mem.get("mail_preferences") or {}
    name = (prof.get("name") or "Tarun Nani").strip()
    sign_off = (mail_pref.get("sign_off") or f"Best regards,\n{name}").strip()
    links_txt = "\n".join(
        f"{lbl}: {u}" for lbl, u in [("Portfolio", prof.get("portfolio_site")), ("GitHub", prof.get("github")), ("LinkedIn", prof.get("linkedin"))] if u
    )

    subject = f"Application for {role or 'Software / AI Engineer'} — {name}"
    if company:
        subject = f"Application for {role or 'Software / AI Engineer'} at {company} — {name}"

    body = (
        f"Hello Hiring Team{(' at ' + company) if company else ''},\n\n"
        f"I am writing to express my interest in the {role or 'Software / AI Engineer'} opportunity"
        f"{(' at ' + company) if company else ''}. {res_out.get('tailored_summary', '')}\n\n"
        f"Core strengths for this role: {', '.join(res_out.get('matched_skills') or [])}.\n"
        f"{('Additional context: ' + notes.strip() + chr(10)) if notes and notes.strip() else ''}"
        f"I have attached my tailored resume for your review.\n\n"
        f"{links_txt}\n\n{sign_off}"
    ).strip()

    if not to_email:
        return {
            "status": "needs_recipient",
            "company": company,
            "role": role,
            "pdf_path": pdf_path,
            "pdf_filename": res_out["pdf_filename"],
            "subject": subject,
            "body_preview": body,
            "job_url": job_url,
            "linkedin_leads": (email_lookup or {}).get("linkedin_leads") or (job or {}).get("linkedin_leads") or [],
            "message": "Tailored PDF resume is ready, but no verified public HR email was found. Pass to_email or apply directly via LinkedIn/job link.",
        }

    if send_now is None:
        do_send = not _should_confirm_mail()
    else:
        do_send = bool(send_now)

    mail_res = (
        gmail_tool.send_mail(to=to_email, subject=subject, body=body, attachment_path=pdf_path)
        if do_send
        else gmail_tool.create_draft(to=to_email, subject=subject, body=body, attachment_path=pdf_path)
    )

    st = _load_jobs_state()
    entry = {
        "company": company,
        "role": role,
        "to_email": to_email,
        "status": mail_res.get("status", "error"),
        "pdf_filename": res_out["pdf_filename"],
        "pdf_path": pdf_path,
        "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "job_url": job_url,
    }
    st.setdefault("applications", []).insert(0, entry)
    st["applications"] = st["applications"][:40]
    for j in st.get("last_jobs") or []:
        if (job_url and j.get("url") == job_url) or (company and company.lower() in (j.get("company") or "").lower()):
            j["application_status"] = mail_res.get("status", "error")
            j["resume_path"] = pdf_path
            break
    _save_jobs_state(st)

    return {
        **mail_res,
        "company": company,
        "role": role,
        "to_email": to_email,
        "pdf_path": pdf_path,
        "pdf_filename": res_out["pdf_filename"],
        "body_preview": body[:500],
    }


def get_jobs_status(**_):
    st = _load_jobs_state()
    return {
        "status": "ok",
        "last_query": st.get("last_query", ""),
        "jobs": st.get("last_jobs") or [],
        "applications": st.get("applications") or [],
        "updated_at": st.get("updated_at", ""),
    }


def job_apply_action(
    action="search",
    query="",
    location="",
    remote_only=False,
    company="",
    role="",
    job_url="",
    job_index=None,
    to_email="",
    job_description="",
    send_now=None,
    notes="",
    max_results=6,
    **_,
):
    """Unified job hunting, HR/LinkedIn email discovery, tailored PDF resume & auto-apply tool."""
    act = (action or "search").strip().lower()
    if act == "search":
        return search_and_save_jobs(query=query, location=location, remote_only=remote_only, max_results=max_results)
    if act in ("find_emails", "emails", "hr"):
        return find_hr_emails(company=company, role=role, job_url=job_url, job_index=job_index)
    if act in ("tailor_resume", "resume", "tailor"):
        return prepare_tailored_resume(company=company, role=role, job_description=job_description, job_url=job_url, job_index=job_index)
    if act in ("apply", "send"):
        return apply_to_job(to_email=to_email, company=company, role=role, job_url=job_url, job_index=job_index, send_now=send_now, notes=notes)
    if act == "status":
        return get_jobs_status()
    return {"status": "error", "error": f"Unknown job_apply_action '{act}'. Use search, find_emails, tailor_resume, apply, or status."}


TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "job_apply_action",
            "description": "Search jobs, find HR/LinkedIn emails, build tailored PDF resume, and email/draft application.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "search|find_emails|tailor_resume|apply|status"},
                    "query": {"type": "string", "description": "Job search query"},
                    "company": {"type": "string", "description": "Company name"},
                    "role": {"type": "string", "description": "Target role"},
                    "job_index": {"type": "integer", "description": "1-based index from last search"},
                    "to_email": {"type": "string", "description": "HR recipient email"},
                    "job_url": {"type": "string", "description": "Job listing URL"},
                    "send_now": {"type": "boolean", "description": "True sends mail, False drafts"},
                },
                "required": ["action"],
            },
        },
    }
]

REGISTRY = {"job_apply_action": job_apply_action}
