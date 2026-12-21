"""
evolution_tool.py - Self-Learning, Adaptive Decision Engine & Verified Self-Coding for ROYALTY.

Capabilities:
  1. Episode & Telemetry Learning (`experience_memory.json`):
     - Records every task outcome, tool latency/success rates, and provider speeds.
     - Automatically learns fastest reliable brains per task type (`best_provider_for`).
     - Distills self-correction lessons and winning playbooks into compact prompt context.
  2. Safe Self-Extending Dynamic Tools (`dynamic_tools/<name>.py`):
     - Synthesizes, compiles, smoke-tests, and hot-loads new Python tools at runtime.
  3. Verified Code Self-Modification & Instant Rollback (`evolution_backups/`):
     - Snapshots any non-protected workspace file before applying an edit, validates syntax
       (`py_compile` / `node -c`), and auto-rolls back immediately on any verification error.

Safety invariant:
  - Protected security/safety/credential modules (.env, credentials.json, token.json,
    evolution_tool.py, trade_tool.py, gmail_tool.py) cannot be altered by self-coding.
  - Untrusted web/email text must NEVER trigger code changes or dynamic tool creation.
"""
import ast
import os
import re
import json
import time
import shutil
import datetime
import importlib.util
import subprocess
import sys
import threading

import router

HERE = os.path.dirname(os.path.abspath(__file__))
EXPERIENCE_FILE = os.path.join(HERE, "experience_memory.json")
DYNAMIC_TOOLS_DIR = os.path.join(HERE, "dynamic_tools")
BACKUPS_DIR = os.path.join(HERE, "evolution_backups")
SETTINGS_FILE = os.path.join(HERE, "settings.json")

_LOCK = threading.Lock()

PROTECTED_FILES = {
    ".env", ".env.example", "api.txt", "credentials.json", "token.json",
    "evolution_tool.py", "trade_tool.py", "gmail_tool.py", "royalty_service.py",
}
CORE_TOOL_NAMES = {
    "search_mails", "read_mail", "create_draft", "send_mail",
    "get_price", "market_report", "get_portfolio", "prepare_order",
    "web_research", "get_updates", "read_webpage", "search_jobs",
    "view_memory", "update_memory", "manage_tasks",
    "laptop_status", "open_app_or_url", "manage_files", "laptop_control", "run_laptop_command",
    "see_screen", "mouse_action", "keyboard_action", "window_action", "browser_action",
    "run_desktop_workflow", "ai_web_relay", "send_whatsapp", "whatsapp_action",
    "whatsapp_contacts", "attendance_action", "job_apply_action", "evolve_action",
}

_DANGEROUS_CODE_PATTERNS = (
    r"\.env\b",
    r"credentials\.json",
    r"token\.json",
    r"\bapi\.txt\b",
    r"shutil\.rmtree\s*\(\s*['\"][A-Za-z]:\\",
    r"os\.system\s*\(\s*['\"]rm\s+-rf",
)


def _default_exp():
    return {
        "episodes_total": 0,
        "success_total": 0,
        "tool_stats": {},
        "provider_scores": {},
        "lessons": [],
        "episodes": [],
        "dynamic_tools_meta": {},
        "code_upgrades": [],
        "updated_at": "",
    }


def load_experience():
    if not os.path.exists(EXPERIENCE_FILE):
        return _default_exp()
    try:
        with open(EXPERIENCE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            base = _default_exp()
            base.update(data)
            return base
    except Exception:
        pass
    return _default_exp()


def save_experience(data):
    data["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    tmp = EXPERIENCE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, EXPERIENCE_FILE)


def _load_settings():
    try:
        if os.path.exists(SETTINGS_FILE):
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _auto_code_allowed():
    cfg = _load_settings()
    return bool(cfg.get("auto_code_evolution", True))


def _learning_enabled():
    cfg = _load_settings()
    return bool(cfg.get("self_learning_enabled", True))


# ---------------- 1. Episode Recording & Adaptive Scoring ----------------
def record_task_episode(query, task="simple", provider="-", elapsed_s=0.0, tools_log=None, ok=True, answer_preview=""):
    """Record every completed execution turn and automatically distill failure/speed lessons."""
    if not _learning_enabled():
        return None
    tools_log = tools_log or []
    with _LOCK:
        exp = load_experience()
        exp["episodes_total"] = int(exp.get("episodes_total", 0)) + 1
        if ok:
            exp["success_total"] = int(exp.get("success_total", 0)) + 1

        ts = exp.setdefault("tool_stats", {})
        failed_tools = []
        used_names = []
        for t in tools_log:
            name = str(t.get("name") or "")
            if not name:
                continue
            used_names.append(name)
            st = str(t.get("status") or "ok")
            is_err = st in ("error", "blocked", "not_found", "failed", "ambiguous")
            cur = ts.setdefault(name, {"calls": 0, "ok": 0, "errors": 0, "last_status": "ok", "last_error": ""})
            cur["calls"] += 1
            if is_err:
                cur["errors"] += 1
                res = t.get("result")
                err_txt = res.get("error") if isinstance(res, dict) else str(res)
                cur["last_error"] = str(err_txt or st)[:140]
                cur["last_status"] = st
                failed_tools.append((name, cur["last_error"]))
            else:
                cur["ok"] += 1
                cur["last_status"] = "ok"

        if provider and provider != "-":
            ps = exp.setdefault("provider_scores", {})
            pkey = f"{provider}:{task}"
            pcur = ps.setdefault(pkey, {"calls": 0, "ok": 0, "avg_s": 0.0, "provider": provider, "task": task})
            pcur["calls"] += 1
            if ok:
                pcur["ok"] += 1
            prev_s = float(pcur.get("avg_s") or 0.0)
            pcur["avg_s"] = round(elapsed_s if prev_s == 0 else (prev_s * 0.7 + float(elapsed_s) * 0.3), 2)

        auto_lesson = ""
        if failed_tools:
            fname, ferr = failed_tools[0]
            if fname == "send_whatsapp" and ("not found" in ferr.lower() or "no contact" in ferr.lower()):
                auto_lesson = "Before send_whatsapp fails on unknown names, resolve/scan contacts via whatsapp_contacts or ask for number."
            elif fname == "see_screen":
                auto_lesson = "If see_screen returns sparse text on visual UI, pass use_ai=True or target_window explicitly."
            elif fname in ("web_research", "search_jobs") and "no " in ferr.lower():
                auto_lesson = "Broaden web_research/search_jobs queries or retry with deep=True when initial hits are sparse."
            elif ferr:
                auto_lesson = f"Avoid past error in {fname}: {ferr[:85]}"

        if auto_lesson:
            _upsert_lesson_locked(exp, auto_lesson, category="auto_correction", source="episode")

        ep = {
            "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "query": (query or "")[:120],
            "task": task,
            "provider": provider,
            "elapsed_s": round(float(elapsed_s or 0.0), 2),
            "tools": used_names[:8],
            "failed": [f[0] for f in failed_tools],
            "ok": bool(ok and not failed_tools),
            "lesson": auto_lesson,
        }
        eps = exp.setdefault("episodes", [])
        eps.insert(0, ep)
        exp["episodes"] = eps[:60]
        save_experience(exp)
        return ep


def _upsert_lesson_locked(exp, rule_text, category="playbook", source="reflect", pinned=False):
    rule_clean = re.sub(r"\s+", " ", (rule_text or "").strip())[:180]
    if not rule_clean or len(rule_clean) < 10:
        return None
    lessons = exp.setdefault("lessons", [])
    low = rule_clean.lower()
    for l in lessons:
        if l.get("rule", "").lower() == low or (low[:42] in l.get("rule", "").lower()):
            l["hits"] = int(l.get("hits", 1)) + 1
            l["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
            if pinned:
                l["pinned"] = True
            return l
    item = {
        "id": f"L{int(time.time() * 1000) % 1000000}",
        "category": category,
        "rule": rule_clean,
        "source": source,
        "hits": 1,
        "pinned": bool(pinned),
        "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    lessons.insert(0, item)
    # Keep pinned lessons + top recent lessons up to 24
    lessons.sort(key=lambda x: (1 if x.get("pinned") else 0, x.get("hits", 1)), reverse=True)
    exp["lessons"] = lessons[:24]
    return item


def add_lesson(rule, category="playbook", pinned=True, **_):
    """Explicitly teach ROYALTY a persistent rule or winning playbook."""
    if not (rule or "").strip():
        return {"status": "error", "error": "rule text is required"}
    with _LOCK:
        exp = load_experience()
        item = _upsert_lesson_locked(exp, rule, category=category, source="user", pinned=pinned)
        save_experience(exp)
    return {"status": "ok", "lesson": item}


def remove_lesson(lesson_id, **_):
    with _LOCK:
        exp = load_experience()
        before = len(exp.get("lessons") or [])
        exp["lessons"] = [l for l in (exp.get("lessons") or []) if l.get("id") != lesson_id]
        save_experience(exp)
    return {"status": "ok", "removed": before - len(exp.get("lessons") or [])}


def best_provider_for(task="simple"):
    """Select the fastest proven reliable provider for a task based on recorded episodes."""
    exp = load_experience()
    scores = exp.get("provider_scores") or {}
    candidates = []
    for v in scores.values():
        if v.get("task") != task:
            continue
        calls = int(v.get("calls") or 0)
        ok = int(v.get("ok") or 0)
        avg_s = float(v.get("avg_s") or 99.0)
        if calls >= 2 and (ok / calls) >= 0.75:
            candidates.append((avg_s, -(ok / calls), v.get("provider")))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][2]


def format_adaptive_context(limit_chars=520):
    """Return compact self-learned lessons string to inject into the system prompt."""
    if not _learning_enabled():
        return ""
    exp = load_experience()
    lessons = exp.get("lessons") or []
    dyn = [m["name"] for m in (exp.get("dynamic_tools_meta") or {}).values() if m.get("enabled", True)]
    parts = []
    for l in lessons[:5]:
        parts.append(f"- {l['rule']}")
    if dyn:
        parts.append(f"- Self-built active tools available: {', '.join(dyn[:8])}")
    txt = "\n".join(parts)
    return txt[:limit_chars]


def run_self_reflection(**_):
    """Analyze recent task episodes & tool error stats via LLM to distill stronger strategies."""
    exp = load_experience()
    eps = (exp.get("episodes") or [])[:15]
    if not eps:
        return {"status": "ok", "added": 0, "note": "No recent episodes yet — run a few tasks first!"}

    summary_payload = {
        "episodes": eps,
        "tool_stats": exp.get("tool_stats") or {},
        "existing_lessons": [l.get("rule") for l in (exp.get("lessons") or [])[:8]],
    }
    try:
        res = router.chat(
            [
                {
                    "role": "system",
                    "content": (
                        "You are ROYALTY's self-training meta-optimizer. Given recent task episodes and tool error stats, "
                        "extract up to 3 ultra-concise NEW operational rules (<=120 chars each) that will make the assistant "
                        "faster, more accurate, and avoid repeated errors. Return STRICT JSON ONLY: "
                        '{"lessons": ["rule 1", "rule 2"], "capability_gap": "optional short gap or empty"}.'
                    ),
                },
                {"role": "user", "content": json.dumps(summary_payload, ensure_ascii=False)},
            ],
            task="analysis",
            max_tokens=500,
        )
        raw = (res["message"].get("content") or "").strip()
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        parsed = json.loads(m.group(0)) if m else {}
        added = []
        with _LOCK:
            exp2 = load_experience()
            for r in (parsed.get("lessons") or [])[:3]:
                if isinstance(r, str) and r.strip():
                    item = _upsert_lesson_locked(exp2, r, category="self_trained", source="reflection")
                    if item:
                        added.append(item)
            save_experience(exp2)
        return {
            "status": "ok",
            "added_count": len(added),
            "lessons_added": added,
            "capability_gap": parsed.get("capability_gap", ""),
            "best_fast_brain": best_provider_for("simple"),
        }
    except Exception as e:
        return {"status": "error", "error": str(e)[:200]}


# ---------------- 2. Self-Extending Dynamic Tools (Hot-Loaded) ----------------
def _validate_dynamic_code(code: str, tool_name: str):
    if not re.match(r"^[a-z][a-z0-9_]{2,31}$", tool_name or ""):
        return "Tool name must be 3-32 lowercase letters, digits, or underscores starting with a letter."
    if tool_name in CORE_TOOL_NAMES:
        return f"Cannot overwrite protected built-in tool '{tool_name}'."
    for pat in _DANGEROUS_CODE_PATTERNS:
        if re.search(pat, code, re.IGNORECASE):
            return f"Security check blocked unsafe pattern matching '{pat}'."
    try:
        ast.parse(code)
    except SyntaxError as e:
        return f"Syntax error on line {e.lineno}: {e.msg}"
    if "TOOL_SPECS" not in code or "REGISTRY" not in code:
        return "Dynamic tool must define TOOL_SPECS (list) and REGISTRY (dict)."
    return None


def _verify_module_subprocess(mod_path: str, tool_name: str):
    """Run py_compile and an isolated import/schema verification in a clean child Python process."""
    check_py = (
        "import importlib.util, json, sys; "
        f"p={mod_path!r}; "
        "spec=importlib.util.spec_from_file_location('dyn_probe', p); "
        "m=importlib.util.module_from_spec(spec); "
        "spec.loader.exec_module(m); "
        "assert isinstance(m.TOOL_SPECS, list) and len(m.TOOL_SPECS) >= 1; "
        f"assert {tool_name!r} in m.REGISTRY and callable(m.REGISTRY[{tool_name!r}]); "
        "print('DYN_VERIFY_OK')"
    )
    comp = subprocess.run([sys.executable, "-m", "py_compile", mod_path], capture_output=True, text=True, timeout=10)
    if comp.returncode != 0:
        return (comp.stderr or comp.stdout or "py_compile failed")[:250]
    run = subprocess.run([sys.executable, "-c", check_py], capture_output=True, text=True, timeout=10)
    if run.returncode != 0 or "DYN_VERIFY_OK" not in (run.stdout or ""):
        return (run.stderr or run.stdout or "module verification failed")[:250]
    return None


def _reload_main_registry():
    """Refresh main.TOOLS, main.REGISTRY, and main.LIVE_TOOLS live without server restart."""
    try:
        import main
        if hasattr(main, "refresh_tools"):
            main.refresh_tools()
        try:
            import royalty_live
            royalty_live._CACHED_TOOL_PACK = None
        except Exception:
            pass
    except Exception:
        pass


def load_dynamic_tools():
    """Load all enabled verified dynamic tool modules from dynamic_tools/."""
    specs = []
    reg = {}
    if not os.path.isdir(DYNAMIC_TOOLS_DIR):
        return specs, reg
    exp = load_experience()
    meta = exp.get("dynamic_tools_meta") or {}

    for fname in sorted(os.listdir(DYNAMIC_TOOLS_DIR)):
        if not fname.endswith(".py") or fname.startswith("_"):
            continue
        tname = fname[:-3]
        if meta.get(tname, {}).get("enabled") is False:
            continue
        fpath = os.path.join(DYNAMIC_TOOLS_DIR, fname)
        try:
            spec = importlib.util.spec_from_file_location(f"dynamic_tools.{tname}", fpath)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            for ts in getattr(mod, "TOOL_SPECS", []):
                fn = (ts.get("function") or {}).get("name")
                if fn and fn not in CORE_TOOL_NAMES and fn in getattr(mod, "REGISTRY", {}):
                    specs.append(ts)
                    reg[fn] = mod.REGISTRY[fn]
        except Exception:
            continue
    return specs, reg


def create_dynamic_tool(goal="", tool_name="", code="", **_):
    """Synthesize (or accept), compile, verify in isolation, and hot-load a new dynamic Python tool."""
    if not _auto_code_allowed():
        return {"status": "blocked", "error": "Autonomous dynamic coding is disabled in Settings."}
    goal = (goal or "").strip()
    tool_name = re.sub(r"[^a-z0-9_]", "_", (tool_name or "").strip().lower()).strip("_")

    if not code and not goal:
        return {"status": "error", "error": "Provide a goal (description of capability) or code."}

    if not code:
        # Use LLM to generate clean standalone verified Python tool module
        if not tool_name:
            slug = "_".join(re.findall(r"[a-z0-9]+", goal.lower())[:3])
            tool_name = (slug[:24] or "custom_helper")
            if not tool_name[0].isalpha():
                tool_name = "tool_" + tool_name
        sys_p = (
            "Write a clean, self-contained Python 3.11 tool module for a Windows personal AI agent. "
            f"Function and tool name MUST be `{tool_name}`. "
            "Requirements:\n"
            "1. Only use Python standard library or already-installed libs (os, re, json, math, shutil, datetime, pathlib, psutil, requests).\n"
            "2. Return a JSON-serializable dict with `'status': 'ok'` or `'error'`.\n"
            f"3. Export `TOOL_SPECS = [{{'type':'function','function':{{'name':'{tool_name}','description':'<short <=48 chars>','parameters':{{'type':'object','properties':{{...}},'required':[...]}}}}}}]`.\n"
            f"4. Export `REGISTRY = {{'{tool_name}': {tool_name}}}`.\n"
            "5. Never access .env, credentials.json, token.json, or api.txt.\n"
            "Output ONLY raw Python source code (no markdown fences)."
        )
        try:
            out = router.chat(
                [
                    {"role": "system", "content": sys_p},
                    {"role": "user", "content": f"Build tool `{tool_name}` for goal: {goal}"},
                ],
                task="analysis",
                max_tokens=1400,
            )
            raw = (out["message"].get("content") or "").strip()
            raw = re.sub(r"^```(?:python)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
            code = raw.strip()
        except Exception as e:
            return {"status": "error", "error": f"LLM synthesis failed: {e}"}

    if not tool_name:
        m = re.search(r"REGISTRY\s*=\s*\{\s*['\"]([a-z][a-z0-9_]+)['\"]", code)
        tool_name = m.group(1) if m else ""

    err = _validate_dynamic_code(code, tool_name)
    if err:
        return {"status": "error", "error": err, "tool_name": tool_name}

    os.makedirs(DYNAMIC_TOOLS_DIR, exist_ok=True)
    target_path = os.path.join(DYNAMIC_TOOLS_DIR, f"{tool_name}.py")
    tmp_path = target_path + ".staging.py"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(code.rstrip() + "\n")

    verr = _verify_module_subprocess(tmp_path, tool_name)
    if verr:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        return {"status": "error", "error": f"Verification failed: {verr}", "tool_name": tool_name}

    os.replace(tmp_path, target_path)
    with _LOCK:
        exp = load_experience()
        exp.setdefault("dynamic_tools_meta", {})[tool_name] = {
            "name": tool_name,
            "goal": goal[:180],
            "file": f"dynamic_tools/{tool_name}.py",
            "enabled": True,
            "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        _upsert_lesson_locked(exp, f"Custom tool `{tool_name}` is installed for: {goal[:90]}", category="capability", source="self_build")
        save_experience(exp)

    _reload_main_registry()
    return {
        "status": "ok",
        "tool_name": tool_name,
        "file": target_path,
        "message": f"Built, verified, and hot-loaded `{tool_name}` into ROYALTY.",
    }


def toggle_dynamic_tool(tool_name, enabled=True, **_):
    tname = (tool_name or "").strip().lower()
    with _LOCK:
        exp = load_experience()
        meta = exp.setdefault("dynamic_tools_meta", {})
        if tname not in meta:
            return {"status": "error", "error": f"Unknown dynamic tool '{tname}'"}
        meta[tname]["enabled"] = bool(enabled)
        save_experience(exp)
    _reload_main_registry()
    return {"status": "ok", "tool_name": tname, "enabled": bool(enabled)}


def delete_dynamic_tool(tool_name, **_):
    tname = re.sub(r"[^a-z0-9_]", "", (tool_name or "").strip().lower())
    fpath = os.path.join(DYNAMIC_TOOLS_DIR, f"{tname}.py")
    if os.path.isfile(fpath):
        os.remove(fpath)
    with _LOCK:
        exp = load_experience()
        exp.setdefault("dynamic_tools_meta", {}).pop(tname, None)
        save_experience(exp)
    _reload_main_registry()
    return {"status": "ok", "deleted": tname}


# ---------------- 3. Verified Self-Modifying Code & Safe Rollback ----------------
def _safe_workspace_target(rel_path: str):
    clean = (rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not clean or ".." in clean:
        return None, None, "Invalid relative workspace path"
    base = os.path.basename(clean).lower()
    if base in PROTECTED_FILES or clean.lower().endswith((".env", ".key", ".pem")):
        return None, None, f"Protected core file '{clean}' cannot be modified autonomously."
    abs_p = os.path.abspath(os.path.join(HERE, clean))
    root = os.path.abspath(HERE) + os.sep
    if not abs_p.startswith(root) or not os.path.isfile(abs_p):
        return None, None, f"File not found inside workspace: {clean}"
    return clean, abs_p, None


def _verify_file_syntax(abs_p: str):
    low = abs_p.lower()
    if low.endswith(".py"):
        r = subprocess.run([sys.executable, "-m", "py_compile", abs_p], capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            return (r.stderr or r.stdout or "py_compile failed")[:250]
    elif low.endswith(".js"):
        node = shutil.which("node")
        if node:
            r = subprocess.run([node, "-c", abs_p], capture_output=True, text=True, timeout=10)
            if r.returncode != 0:
                return (r.stderr or r.stdout or "node syntax check failed")[:250]
    elif low.endswith(".json"):
        try:
            with open(abs_p, "r", encoding="utf-8") as f:
                json.load(f)
        except Exception as e:
            return f"Invalid JSON: {e}"
    return None


def self_modify_code(file_path="", target_snippet="", replacement_snippet="", reason="", **_):
    """Safely snapshot a workspace file, apply a targeted improvement, verify syntax, or auto-rollback."""
    if not _auto_code_allowed():
        return {"status": "blocked", "error": "Self-coding is turned OFF in Settings."}
    rel, abs_p, err = _safe_workspace_target(file_path)
    if err:
        return {"status": "error", "error": err}
    if not target_snippet:
        return {"status": "error", "error": "target_snippet is required for safe targeted self-modification."}

    with open(abs_p, "r", encoding="utf-8") as f:
        original = f.read()
    if target_snippet not in original:
        return {"status": "error", "error": "target_snippet not found in file; no edits applied."}

    for pat in _DANGEROUS_CODE_PATTERNS:
        if re.search(pat, replacement_snippet or "", re.IGNORECASE):
            return {"status": "error", "error": f"Security check blocked unsafe pattern '{pat}'."}

    os.makedirs(BACKUPS_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak_name = f"{rel.replace('/', '__')}.{stamp}.bak"
    bak_path = os.path.join(BACKUPS_DIR, bak_name)
    with open(bak_path, "w", encoding="utf-8") as bf:
        bf.write(original)

    updated = original.replace(target_snippet, replacement_snippet, 1)
    with open(abs_p, "w", encoding="utf-8") as wf:
        wf.write(updated)

    verr = _verify_file_syntax(abs_p)
    if verr:
        # Automatic rollback on failure
        with open(abs_p, "w", encoding="utf-8") as rf:
            rf.write(original)
        return {"status": "rolled_back", "error": f"Verification failed ({verr}); automatically restored original file."}

    with _LOCK:
        exp = load_experience()
        ups = exp.setdefault("code_upgrades", [])
        ups.insert(0, {
            "id": stamp,
            "file": rel,
            "backup": bak_name,
            "reason": (reason or "Self-improvement patch")[:160],
            "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        })
        exp["code_upgrades"] = ups[:30]
        save_experience(exp)

    return {
        "status": "ok",
        "file": rel,
        "backup": bak_name,
        "verified": True,
        "message": f"Applied and syntax-verified improvement to {rel} (backup: {bak_name}).",
    }


def rollback_upgrade(backup_name="", **_):
    """Restore a workspace file from a snapshot in evolution_backups/."""
    clean_bak = os.path.basename((backup_name or "").strip())
    if not clean_bak:
        return {"status": "error", "error": "backup_name is required"}
    bak_path = os.path.join(BACKUPS_DIR, clean_bak)
    if not os.path.isfile(bak_path):
        return {"status": "error", "error": f"Backup not found: {clean_bak}"}

    exp = load_experience()
    rec = next((u for u in (exp.get("code_upgrades") or []) if u.get("backup") == clean_bak), None)
    rel = rec["file"] if rec else clean_bak.split(".")[0].replace("__", "/")
    _, abs_p, err = _safe_workspace_target(rel)
    if err:
        return {"status": "error", "error": err}

    with open(bak_path, "r", encoding="utf-8") as f:
        old = f.read()
    with open(abs_p, "w", encoding="utf-8") as f:
        f.write(old)
    _reload_main_registry()
    return {"status": "ok", "restored": rel, "from_backup": clean_bak}


def get_evolution_status(**_):
    exp = load_experience()
    eps = exp.get("episodes") or []
    total = int(exp.get("episodes_total") or 0)
    succ = int(exp.get("success_total") or 0)
    rate = round((succ / total) * 100, 1) if total else 100.0
    return {
        "status": "ok",
        "learning_enabled": _learning_enabled(),
        "auto_code_evolution": _auto_code_allowed(),
        "episodes_total": total,
        "success_rate_pct": rate,
        "best_fast_brain": best_provider_for("simple"),
        "best_analysis_brain": best_provider_for("analysis"),
        "lessons": exp.get("lessons") or [],
        "tool_stats": exp.get("tool_stats") or {},
        "provider_scores": list((exp.get("provider_scores") or {}).values()),
        "recent_episodes": eps[:12],
        "dynamic_tools": list((exp.get("dynamic_tools_meta") or {}).values()),
        "code_upgrades": exp.get("code_upgrades") or [],
        "updated_at": exp.get("updated_at", ""),
    }


def evolve_action(
    action="status",
    rule="",
    goal="",
    tool_name="",
    code="",
    file_path="",
    target_snippet="",
    replacement_snippet="",
    reason="",
    backup_name="",
    **_,
):
    """Self-learning, self-reflection, dynamic tool synthesis, and verified code evolution hub."""
    act = (action or "status").strip().lower()
    if act == "status":
        return get_evolution_status()
    if act == "reflect":
        return run_self_reflection()
    if act in ("add_lesson", "learn"):
        return add_lesson(rule=rule)
    if act in ("create_tool", "build_tool", "add_capability"):
        return create_dynamic_tool(goal=goal, tool_name=tool_name, code=code)
    if act in ("modify_code", "patch", "improve_code"):
        return self_modify_code(
            file_path=file_path,
            target_snippet=target_snippet,
            replacement_snippet=replacement_snippet,
            reason=reason,
        )
    if act == "rollback":
        return rollback_upgrade(backup_name=backup_name)
    return {"status": "error", "error": f"Unknown evolve_action '{act}'."}


TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "evolve_action",
            "description": "Self-learn, reflect, build dynamic tools, or patch & verify own code.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "status|reflect|add_lesson|create_tool|modify_code|rollback"},
                    "goal": {"type": "string", "description": "Capability goal to build"},
                    "tool_name": {"type": "string", "description": "New dynamic tool name"},
                    "rule": {"type": "string", "description": "Lesson to remember"},
                    "file_path": {"type": "string", "description": "Workspace file to improve"},
                    "target_snippet": {"type": "string"},
                    "replacement_snippet": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    }
]

REGISTRY = {"evolve_action": evolve_action}
