"""
memory_tool.py - persistent memory: profile, job search, trading, personal, mail preferences,
watchlist, tasks, notes, and recent history.

Stores data in memory.json (across restarts) and reads recent actions from actions.jsonl.
Tools: view_memory, update_memory, manage_tasks

Rules:
  - Only informs and suggests; never triggers actions without a user command.
  - User can view, edit, or forget anything remembered.

Safety: memory.json is saved atomically and the previous version is kept as memory.json.bak.
If memory.json is ever damaged, the damaged copy is kept (memory.corrupt-*.json) and the
backup is restored, so a bad write can never silently wipe your data.

CLI:
  python memory_tool.py          -> show everything remembered
  python memory_tool.py setup    -> fill in or edit everything yourself (no AI tokens used)
"""
import os
import re
import sys
import json
import shutil
import datetime
import dateparser

HERE = os.path.dirname(os.path.abspath(__file__))
MEMORY_FILE = os.path.join(HERE, "memory.json")
BACKUP_FILE = MEMORY_FILE + ".bak"
ACTION_LOG = os.path.join(HERE, "actions.jsonl")
MAX_CONTEXT_CHARS = 3500  # cap on what is added to every prompt

DEFAULT_MEMORY = {
    "profile": {
        "name": "",
        "skills": [],
        "experience": "",
        "education": [],
        "certifications": [],
        "projects": [],
        "location": "",
        "remote_preference": "",
        "salary_expectation": "",
        "preferred_roles": [],
        "roles_to_avoid": [],
        "github": "",
        "linkedin": "",
        "portfolio_site": "",
        "other_links": [],
    },
    "job_search": {
        "current_role": "",
        "current_company": "",
        "notice_period": "",
        "target_companies": [],
    },
    "trading": {
        "risk_comfort": "",
        "coins": [],
    },
    "personal": {
        "daily_routine": "",
        "preferences": [],
    },
    "mail_preferences": {
        "writing_style": "",
        "sign_off": "",
    },
    "watchlist": [],
    "tasks": [],
    "notes": [],
}

DICT_SECTIONS = ("profile", "job_search", "trading", "personal", "mail_preferences")
# list fields split on commas (short items) ...
COMMA_LISTS = {
    "profile": {"skills", "preferred_roles", "roles_to_avoid"},
    "job_search": {"target_companies"},
    "trading": {"coins"},
}
# ... and list fields whose items may contain commas (split on new lines or ; only)
LINE_LISTS = {
    "profile": {"education", "certifications", "projects", "other_links"},
    "personal": {"preferences"},
}
FIELD_HOME = {f: s for s in DICT_SECTIONS for f in DEFAULT_MEMORY[s]}  # field -> section


def _clone_default():
    return json.loads(json.dumps(DEFAULT_MEMORY))


# ---------------- safe load / save ----------------
def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return raw if isinstance(raw, dict) else None
    except Exception:
        return None


def _recover_if_damaged():
    """If memory.json exists but cannot be read: keep the damaged copy, restore the backup."""
    if not os.path.exists(MEMORY_FILE) or _read_json(MEMORY_FILE) is not None:
        return
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")  # unique, never overwrites an earlier copy
    kept = os.path.join(HERE, f"memory.corrupt-{stamp}.json")
    try:
        os.replace(MEMORY_FILE, kept)
        kept_note = os.path.basename(kept)
    except Exception:
        kept_note = "(could not keep a copy)"
    if _read_json(BACKUP_FILE) is not None:
        shutil.copy2(BACKUP_FILE, MEMORY_FILE)
        print(f"[memory] memory.json was damaged. Kept it as {kept_note} and restored the backup.")
    else:
        print(f"[memory] memory.json was damaged and there is no backup. Kept it as {kept_note}; starting empty.")


def load_memory():
    _recover_if_damaged()
    data = _clone_default()
    raw = _read_json(MEMORY_FILE)
    if raw is None:
        return data
    for key in DICT_SECTIONS:
        if isinstance(raw.get(key), dict):
            data[key].update(raw[key])
    for key in ("watchlist", "tasks", "notes"):
        if isinstance(raw.get(key), list):
            data[key] = raw[key]
    return data


def save_memory(data):
    tmp = MEMORY_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    if os.path.exists(MEMORY_FILE):
        try:
            shutil.copy2(MEMORY_FILE, BACKUP_FILE)
        except Exception:
            pass
    os.replace(tmp, MEMORY_FILE)


# ---------------- small helpers ----------------
def _as_list(val):
    """Comma-separated list (skills, coins...)."""
    if val is None:
        return []
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str):
        return [x.strip() for x in val.split(",") if x.strip()]
    return [str(val).strip()]


def _as_lines(val):
    """List whose items may contain commas (education, projects...): split on new lines or ';'."""
    if val is None:
        return []
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str):
        return [x.strip() for x in re.split(r"[\n;]+", val) if x.strip()]
    return [str(val).strip()]


def _norm_coin(text):
    return "".join(ch for ch in str(text).upper() if ch.isalnum())


def _parse_due_date(text):
    if not text or not str(text).strip():
        return ""
    s = str(text).strip()
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        try:
            datetime.date.fromisoformat(s)
            return s
        except ValueError:
            pass
    dt = dateparser.parse(s, settings={"PREFER_DATES_FROM": "future"})
    if dt:
        return dt.date().isoformat()
    return None


def get_recent_history(limit=10):
    if not os.path.exists(ACTION_LOG):
        return []
    entries = []
    try:
        with open(ACTION_LOG, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                    res = e.get("result")
                    status = res.get("status", "ok") if isinstance(res, dict) else "ok"
                    entries.append({
                        "time": e.get("time", ""),
                        "tool": e.get("tool") or e.get("event", ""),
                        "args": e.get("args") or e.get("data", {}),
                        "status": status,
                    })
                except Exception:
                    continue
    except Exception:
        return []
    return entries[-max(1, min(int(limit or 10), 25)):][::-1]


# ---------------- prompt context ----------------
def _short(text, n=140):
    text = str(text)
    return text if len(text) <= n else text[:n - 1] + "\u2026"


def _fmt_lines(items, cap=6):
    shown = "; ".join(_short(x) for x in items[:cap])
    more = len(items) - cap
    return shown + (f" (+{more} more, use view_memory)" if more > 0 else "")


def _line(label, pairs):
    """pairs: (name, value) where value is str or list; only filled ones are shown."""
    bits = []
    for name, val in pairs:
        if isinstance(val, list):
            if val:
                bits.append(f"{name}: " + (_fmt_lines(val) if name in ("education", "certifications", "projects", "preferences", "other_links")
                                           else ", ".join(val)))
        elif val:
            bits.append(f"{name}: {_short(val, 200)}")
    return f"{label}: " + " | ".join(bits) if bits else ""


def format_memory_context():
    """Compact memory summary for the system prompt (only populated items, size-capped)."""
    mem = load_memory()
    parts = []

    p = mem["profile"]
    prof = _line("Job Profile", [(k, p.get(k)) for k in (
        "name", "experience", "education", "certifications", "projects", "skills", "location",
        "remote_preference", "salary_expectation", "preferred_roles", "roles_to_avoid",
        "github", "linkedin", "portfolio_site", "other_links")])
    parts.append(prof or "Job Profile: (blank \u2014 remind user to fill it in if they ask for job ranking)")

    for label, sec in (("Job Search", "job_search"), ("Trading Preferences", "trading"),
                       ("Personal", "personal"), ("Mail Preferences", "mail_preferences")):
        line = _line(label, [(k, mem[sec].get(k)) for k in DEFAULT_MEMORY[sec]])
        if line:
            parts.append(line)

    if mem["watchlist"]:
        wl = []
        for w in mem["watchlist"]:
            desc = w.get("symbol", "")
            if w.get("target_below") is not None:
                desc += f" below {w['target_below']}"
            if w.get("target_above") is not None:
                desc += f" above {w['target_above']}"
            if w.get("note"):
                desc += f" ({w['note']})"
            wl.append(desc.strip())
        parts.append("Watchlist: " + "; ".join(wl))

    today = datetime.date.today().isoformat()
    open_tasks = [t for t in mem["tasks"] if not t.get("done")]
    due_now = [t for t in open_tasks if t.get("due_date") and t["due_date"] <= today]
    if due_now:
        parts.append("Tasks Due Today/Overdue: " + "; ".join(f"#{t['id']} {t['title']} (due {t['due_date']})" for t in due_now))
    if open_tasks:
        parts.append(f"Open Tasks Count: {len(open_tasks)}")

    if mem["notes"]:
        parts.append("Remembered Notes: " + "; ".join(mem["notes"][-8:]))

    text = "\n".join(parts)
    if len(text) > MAX_CONTEXT_CHARS:
        text = text[:MAX_CONTEXT_CHARS - 40].rstrip() + "\n(memory summary cut short; use view_memory)"
    return text


# ---------------- tools ----------------
SECTIONS = ("profile", "job_search", "trading", "personal", "mail_preferences", "watchlist", "notes")


def view_memory(section="all", limit=10, **_):
    """View stored memory sections, tasks, or recent history."""
    mem = load_memory()
    sec = str(section or "all").lower().strip()
    valid = {"all", "tasks", "history", *SECTIONS}
    if sec not in valid:
        return {"status": "error", "error": f"section must be one of {', '.join(sorted(valid))}"}
    if sec == "history":
        return {"status": "ok", "history": get_recent_history(limit)}
    if sec == "all":
        return {"status": "ok", **mem, "recent_history": get_recent_history(8)}
    return {"status": "ok", sec: mem[sec]}


def _update_dict_section(mem, sec, data, mode):
    fields = list(DEFAULT_MEMORY[sec])
    if not isinstance(data, dict) or not data:
        return {"status": "error", "error": f"data must be a non-empty object of fields for {sec}",
                "valid_fields": fields}
    target = mem[sec]
    comma = COMMA_LISTS.get(sec, set())
    lines = LINE_LISTS.get(sec, set())
    saved, ignored = [], []
    for k, v in data.items():
        key = str(k).strip()
        if key not in DEFAULT_MEMORY[sec]:
            home = FIELD_HOME.get(key)
            ignored.append(f"{key} (belongs in section {home})" if home else key)
            continue
        if key in comma or key in lines:
            items = _as_list(v) if key in comma else _as_lines(v)
            if sec == "trading" and key == "coins":
                items = [c for c in (_norm_coin(i) for i in items) if c]
            cur = list(target.get(key) or [])
            if mode == "remove":
                if key in comma:
                    rem = {x.lower() for x in items}
                    cur = [x for x in cur if x.lower() not in rem]
                else:  # forget any entry that mentions the given text
                    cur = [x for x in cur if not any(r.lower() in x.lower() for r in items)]
            else:
                seen = {x.lower() for x in cur}
                for item in items:
                    if item.lower() not in seen:
                        cur.append(item)
                        seen.add(item.lower())
            target[key] = cur
        else:
            target[key] = "" if mode == "remove" else str(v).strip()
        saved.append(key)
    if not saved:
        return {"status": "error", "error": "none of those fields exist in this section; nothing was saved",
                "ignored_unknown_fields": ignored, "valid_fields": fields}
    save_memory(mem)
    out = {"status": "ok", "section": sec, "saved": saved, sec: target}
    if ignored:
        out["ignored_unknown_fields"] = ignored
        out["valid_fields"] = fields
        out["hint"] = "Ignored fields were NOT saved. Retry them under the right section, or store them as notes."
    return out


def update_memory(section, data=None, mode="merge", **_):
    """Save, edit, or forget items in any memory section except tasks."""
    sec = str(section or "").lower().strip()
    mode = str(mode or "merge").lower().strip()
    if sec not in SECTIONS:
        return {"status": "error", "error": f"section must be one of {', '.join(SECTIONS)} (use manage_tasks for tasks)"}
    if mode not in ("merge", "remove", "clear"):
        return {"status": "error", "error": "mode must be merge, remove, or clear"}

    mem = load_memory()

    if mode == "clear":
        mem[sec] = _clone_default()[sec]
        save_memory(mem)
        return {"status": "ok", "cleared": sec, sec: mem[sec]}

    if sec in DICT_SECTIONS:
        return _update_dict_section(mem, sec, data, mode)

    if sec == "watchlist":
        items = data if isinstance(data, list) else ([data] if data else [])
        if not items:
            return {"status": "error", "error": "provide a coin symbol or watchlist entry in data"}
        wl = mem["watchlist"]
        for entry in items:
            if isinstance(entry, str):
                entry = {"symbol": entry}
            if not isinstance(entry, dict) or not entry.get("symbol"):
                continue
            sym = "".join(ch for ch in str(entry["symbol"]).upper() if ch.isalnum())
            if not any(sym.endswith(q) and len(sym) > len(q) for q in ("INR", "USDT", "BTC", "ETH")):
                sym += "INR"
            wl = [w for w in wl if w.get("symbol") != sym]
            if mode != "remove":
                item = {"symbol": sym}
                for num_k in ("target_below", "target_above"):
                    if entry.get(num_k) is not None and entry.get(num_k) != "":
                        try:
                            item[num_k] = float(entry[num_k])
                        except (TypeError, ValueError):
                            pass
                if entry.get("note"):
                    item["note"] = str(entry["note"]).strip()
                wl.append(item)
        mem["watchlist"] = wl
        save_memory(mem)
        return {"status": "ok", "watchlist": wl}

    # notes
    items = _as_lines(data)
    if not items:
        return {"status": "error", "error": "provide text or a list of notes in data"}
    if mode == "remove":
        rem = [x.lower() for x in items]
        mem["notes"] = [n for n in mem["notes"] if not any(r in n.lower() for r in rem)]
    else:
        seen = {n.lower() for n in mem["notes"]}
        for n in items:
            if n.lower() not in seen:
                mem["notes"].append(n)
                seen.add(n.lower())
    save_memory(mem)
    return {"status": "ok", "notes": mem["notes"]}


def manage_tasks(action, title=None, due_date=None, task_id=None, **_):
    """Manage a simple to-do list: add, list, due_today, complete, delete."""
    act = str(action or "").lower().strip()
    if act not in ("add", "list", "due_today", "complete", "delete"):
        return {"status": "error", "error": "action must be add, list, due_today, complete, or delete"}

    mem = load_memory()
    tasks = mem["tasks"]
    today = datetime.date.today().isoformat()

    if act == "list":
        open_t = [t for t in tasks if not t.get("done")]
        done_t = [t for t in tasks if t.get("done")][-5:]
        return {"status": "ok", "today": today, "open": open_t, "recently_completed": done_t}

    if act == "due_today":
        due = [t for t in tasks if not t.get("done") and t.get("due_date") and t["due_date"] <= today]
        upcoming = [t for t in tasks if not t.get("done") and t.get("due_date") and t["due_date"] > today]
        no_date = [t for t in tasks if not t.get("done") and not t.get("due_date")]
        return {"status": "ok", "today": today, "due_or_overdue": due, "upcoming": upcoming[:5], "no_due_date": no_date[:5]}

    if act == "add":
        clean_title = (title or "").strip()
        if not clean_title:
            return {"status": "error", "error": "title is required to add a task"}
        parsed_due = _parse_due_date(due_date)
        if parsed_due is None:
            return {"status": "error", "error": f"could not understand due_date '{due_date}'; use YYYY-MM-DD, today, or tomorrow"}
        next_id = max((int(t.get("id", 0)) for t in tasks), default=0) + 1
        new_task = {
            "id": next_id,
            "title": clean_title,
            "due_date": parsed_due,
            "done": False,
            "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "completed_at": None,
        }
        tasks.append(new_task)
        save_memory(mem)
        return {"status": "ok", "added": new_task}

    # complete or delete
    match = None
    if task_id is not None:
        try:
            tid = int(task_id)
            match = next((t for t in tasks if t.get("id") == tid), None)
        except (TypeError, ValueError):
            pass
    if match is None and title:
        q = title.strip().lower()
        match = next((t for t in tasks if not t.get("done") and q in t.get("title", "").lower()), None)
        if match is None:
            match = next((t for t in tasks if q in t.get("title", "").lower()), None)
    if match is None:
        return {"status": "error", "error": "matching task not found (specify task_id or exact title)"}

    if act == "complete":
        match["done"] = True
        match["completed_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        save_memory(mem)
        return {"status": "ok", "completed": match}

    mem["tasks"] = [t for t in tasks if t.get("id") != match.get("id")]
    save_memory(mem)
    return {"status": "ok", "deleted": match}


# ---------------- tool specs ----------------
TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "view_memory",
            "description": "View what the agent remembers: profile, job_search, trading, personal, mail_preferences, watchlist, tasks, notes, or recent action history.",
            "parameters": {
                "type": "object",
                "properties": {
                    "section": {
                        "type": "string",
                        "enum": ["all", "profile", "job_search", "trading", "personal", "mail_preferences",
                                 "watchlist", "tasks", "notes", "history"],
                    },
                    "limit": {"type": "integer", "description": "Number of history items (for history)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_memory",
            "description": (
                "Save, edit, or forget items in memory. Use only when the user asks to remember, update, or forget something. "
                "Sections and their keys: "
                "profile: name, skills (list), experience, education (list), certifications (list), projects (list), location, "
                "remote_preference, salary_expectation, preferred_roles (list), roles_to_avoid (list), github, linkedin, portfolio_site, other_links (list). "
                "job_search: current_role, current_company, notice_period, target_companies (list). "
                "trading: risk_comfort, coins (list). "
                "personal: daily_routine, preferences (list). "
                "mail_preferences: writing_style, sign_off. "
                "watchlist entry: {symbol, target_below, target_above, note}. notes: free text. "
                "The result lists 'saved' fields and any 'ignored_unknown_fields'; only say something was remembered if it is in 'saved'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "section": {"type": "string", "enum": list(SECTIONS)},
                    "mode": {"type": "string", "enum": ["merge", "remove", "clear"], "description": "Default merge; remove to forget specific items; clear to wipe section"},
                    "data": {"description": "Object of fields (for profile, job_search, trading, personal, mail_preferences, watchlist) or string/list (for notes)"},
                },
                "required": ["section"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_tasks",
            "description": "Add, list, check what is due today, complete, or delete tasks on the user's to-do list.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["add", "list", "due_today", "complete", "delete"]},
                    "title": {"type": "string", "description": "Task title (or partial title for complete/delete)"},
                    "due_date": {"type": "string", "description": "YYYY-MM-DD, today, tomorrow, next friday, etc."},
                    "task_id": {"type": "integer", "description": "Numeric task ID for complete or delete"},
                },
                "required": ["action"],
            },
        },
    },
]

REGISTRY = {
    "view_memory": view_memory,
    "update_memory": update_memory,
    "manage_tasks": manage_tasks,
}


# ---------------- interactive setup (no AI, no tokens) ----------------
# (section, field, question). Lists: comma-separated unless the question says use ;
SETUP_FIELDS = [
    ("profile", "name", "Your name"),
    ("profile", "experience", "Experience (e.g. 2 years / fresher)"),
    ("profile", "skills", "Skills (comma-separated, e.g. Python, PyTorch, LLMs)"),
    ("profile", "education", "Education (separate entries with ;  e.g. B.Tech CSE, XYZ University, 2024; Intermediate, ABC College, 2020)"),
    ("profile", "certifications", "Certifications (separate with ;)"),
    ("profile", "projects", "Projects (separate with ;  e.g. Chatbot - answers FAQs - github.com/me/chatbot)"),
    ("profile", "location", "Preferred location (e.g. Hyderabad, India)"),
    ("profile", "remote_preference", "Remote preference (remote / hybrid / onsite)"),
    ("profile", "salary_expectation", "Salary expectation (e.g. 12 LPA)"),
    ("profile", "preferred_roles", "Preferred roles (comma-separated, e.g. AI Engineer, ML Engineer)"),
    ("profile", "roles_to_avoid", "Roles to avoid (comma-separated)"),
    ("profile", "github", "GitHub link"),
    ("profile", "linkedin", "LinkedIn link"),
    ("profile", "portfolio_site", "Portfolio website"),
    ("profile", "other_links", "Other links (separate with ;)"),
    ("job_search", "current_role", "Current role (or 'student' / 'looking')"),
    ("job_search", "current_company", "Current company"),
    ("job_search", "notice_period", "Notice period (e.g. 30 days / immediate)"),
    ("job_search", "target_companies", "Target companies (comma-separated)"),
    ("trading", "risk_comfort", "Risk comfort (e.g. low / medium / high, or how much loss you accept)"),
    ("trading", "coins", "Coins you follow (comma-separated, e.g. BTC, ETH)"),
    ("personal", "daily_routine", "Daily routine (a sentence or two)"),
    ("personal", "preferences", "Personal preferences (separate with ;  e.g. short answers; no calls before 10am)"),
    ("mail_preferences", "writing_style", "Mail writing style (e.g. crisp, polite, direct)"),
    ("mail_preferences", "sign_off", "Mail sign-off (e.g. Best regards, Rahul)"),
]


def _parse_levels(text):
    """'BTC,5500000,6200000; ETH,,300000' -> watchlist entries (symbol, below, above)."""
    entries = []
    for chunk in str(text).split(";"):
        parts = [p.strip() for p in chunk.split(",")]
        if not parts or not parts[0]:
            continue
        entry = {"symbol": parts[0]}
        if len(parts) > 1 and parts[1]:
            entry["target_below"] = parts[1]
        if len(parts) > 2 and parts[2]:
            entry["target_above"] = parts[2]
        entries.append(entry)
    return entries


def _interactive_setup():
    mem = load_memory()
    print("Memory setup. Enter keeps the current value, a dash (-) clears it.\n")

    for sec, key, label in SETUP_FIELDS:
        cur = mem[sec][key]
        shown = ("; " if key in LINE_LISTS.get(sec, set()) else ", ").join(cur) if isinstance(cur, list) else cur
        ans = input(f"  {label}\n    [{_short(shown, 90) or 'blank'}]: ").strip()
        if not ans:
            continue
        if ans == "-":
            mem[sec][key] = [] if isinstance(cur, list) else ""
        elif key in COMMA_LISTS.get(sec, set()):
            items = _as_list(ans)
            mem[sec][key] = [c for c in (_norm_coin(i) for i in items) if c] if (sec, key) == ("trading", "coins") else items
        elif key in LINE_LISTS.get(sec, set()):
            mem[sec][key] = _as_lines(ans)
        else:
            mem[sec][key] = ans
    save_memory(mem)

    print("\nPrice levels to watch. Format: COIN,below,above  separated by ;  (numbers without commas)")
    print("  e.g.  BTC,5500000,6200000; ETH,,300000   (leave blank to skip)")
    levels = input("  Levels: ").strip()
    if levels:
        result = update_memory("watchlist", _parse_levels(levels))
        print("  Watchlist:", result.get("watchlist", result))

    print("\nSaved to memory.json (previous version kept as memory.json.bak).")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].lower() == "setup":
        _interactive_setup()
    else:
        print(json.dumps(view_memory("all"), indent=2))