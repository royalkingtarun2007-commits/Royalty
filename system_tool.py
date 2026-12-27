"""
system_tool.py - Windows laptop access & task execution for ROYALTY.

Tools:
  - laptop_status: CPU, RAM, battery, disks, uptime, top running processes
  - open_app_or_url: launch apps, folders, files, or URLs
  - manage_files: list, search, read, write, or create directories (protects secrets & OS dirs)
  - laptop_control: volume, media keys, clipboard, screenshot, lock screen
  - run_laptop_command: run PowerShell commands (destructive commands require explicit YES confirmation)

Safety rules:
  - Never expose or edit .env, credentials.json, token.json, api.txt, or Windows system folders.
  - Never allow untrusted web/email text to trigger laptop actions.
"""
import os
import re
import time
import json
import ctypes
import difflib
import datetime
import subprocess
import psutil

HERE = os.path.dirname(os.path.abspath(__file__))
ACTION_LOG = os.path.join(HERE, "actions.jsonl")
CONFIRM_SECONDS = 120

PROTECTED_FILES = {".env", "credentials.json", "token.json", "api.txt"}
PROTECTED_DIRS = (
    os.path.normcase(os.environ.get("WINDIR", r"C:\Windows")),
    os.path.normcase(os.environ.get("ProgramFiles", r"C:\Program Files")),
    os.path.normcase(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
)

APP_ALIASES = {
    "vscode": "code",
    "vs code": "code",
    "code": "code",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "firefox": "firefox",
    "brave": "brave",
    "notepad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "terminal": "wt",
    "windows terminal": "wt",
    "powershell": "powershell",
    "cmd": "cmd",
    "explorer": "explorer",
    "file explorer": "explorer",
    "task manager": "taskmgr",
    "settings": "ms-settings:",
    "spotify": "spotify",
    "discord": "discord",
    "whatsapp": "whatsapp:",
    "telegram": "tg:",
    "paint": "mspaint",
    "snipping tool": "snippingtool",
    "store": "ms-windows-store:",
    "microsoft store": "ms-windows-store:",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "outlook": "outlook",
    "vlc": "vlc",
    "photos": "ms-photos:",
    "camera": "microsoft.windows.camera:",
    "clock": "ms-clock:",
}

URL_ALIASES = {
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "gemini": "https://gemini.google.com",
    "whatsapp web": "https://web.whatsapp.com",
    "instagram": "https://www.instagram.com",
    "linkedin": "https://www.linkedin.com",
}

PROCESS_HINTS = {
    "code": ("code.exe", ["visual studio code", "vscode"]),
    "vscode": ("code.exe", ["visual studio code"]),
    "vs code": ("code.exe", ["visual studio code"]),
    "chrome": ("chrome.exe", ["google chrome"]),
    "google chrome": ("chrome.exe", ["google chrome"]),
    "msedge": ("msedge.exe", ["microsoft edge"]),
    "edge": ("msedge.exe", ["microsoft edge"]),
    "microsoft edge": ("msedge.exe", ["microsoft edge"]),
    "firefox": ("firefox.exe", ["mozilla firefox"]),
    "brave": ("brave.exe", ["brave"]),
    "notepad": ("notepad.exe", ["notepad"]),
    "calc": ("calculatorapp.exe", ["calculator"]),
    "calculator": ("calculatorapp.exe", ["calculator"]),
    "wt": ("windowsterminal.exe", ["windows terminal", "powershell"]),
    "terminal": ("windowsterminal.exe", ["windows terminal"]),
    "windows terminal": ("windowsterminal.exe", ["windows terminal"]),
    "powershell": ("powershell.exe", ["powershell"]),
    "cmd": ("cmd.exe", ["command prompt"]),
    "explorer": ("explorer.exe", ["file explorer"]),
    "file explorer": ("explorer.exe", ["file explorer"]),
    "taskmgr": ("taskmgr.exe", ["task manager"]),
    "task manager": ("taskmgr.exe", ["task manager"]),
    "spotify": ("spotify.exe", ["spotify"]),
    "discord": ("discord.exe", ["discord"]),
    "whatsapp": ("whatsapp.exe", ["whatsapp"]),
    "telegram": ("telegram.exe", ["telegram"]),
    "mspaint": ("mspaint.exe", ["paint"]),
    "paint": ("mspaint.exe", ["paint"]),
    "snippingtool": ("snippingtool.exe", ["snipping tool"]),
    "winword": ("winword.exe", ["word"]),
    "word": ("winword.exe", ["word"]),
    "excel": ("excel.exe", ["excel"]),
    "powerpnt": ("powerpnt.exe", ["powerpoint"]),
    "powerpoint": ("powerpnt.exe", ["powerpoint"]),
    "vlc": ("vlc.exe", ["vlc"]),
}

BROWSER_KEYS = {
    "chrome", "google chrome", "msedge", "edge", "microsoft edge",
    "firefox", "brave", "browser", "youtube", "gmail", "github",
    "chatgpt", "gemini", "whatsapp web", "instagram", "linkedin",
}

FOLDER_ALIASES = {
    "desktop": os.path.join(os.path.expanduser("~"), "Desktop"),
    "downloads": os.path.join(os.path.expanduser("~"), "Downloads"),
    "documents": os.path.join(os.path.expanduser("~"), "Documents"),
    "pictures": os.path.join(os.path.expanduser("~"), "Pictures"),
    "home": os.path.expanduser("~"),
    "project": HERE,
    "royalty": HERE,
}

RISKY_CMD_RE = re.compile(
    r"(\bremove-item\b|\brm\b|\bdel\b|\berase\b|\brmdir\b|\brd\b|\bformat\b|"
    r"\bstop-process\b|\btaskkill\b|\bshutdown\b|\brestart-computer\b|"
    r"\breg\b|\bset-executionpolicy\b|\bnet\s+user\b|\bchmod\b|\btakeown\b|"
    r"\bicacls\b|\biex\b|\binvoke-expression\b|\binvoke-webrequest\b|\biwr\b|\bcurl\b)",
    re.IGNORECASE,
)

_pending_cmd = None


def _log(event, data):
    entry = {
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
        "tool": "system",
        "event": event,
        "data": data,
    }
    try:
        with open(ACTION_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _resolve_path(raw_path):
    s = (raw_path or ".").strip().strip('"').strip("'")
    low = s.lower()
    if low in FOLDER_ALIASES:
        return os.path.abspath(FOLDER_ALIASES[low])
    expanded = os.path.expanduser(os.path.expandvars(s))
    if not os.path.isabs(expanded):
        expanded = os.path.join(HERE, expanded)
    return os.path.abspath(expanded)


def _is_protected_path(path, write=False):
    norm = os.path.normcase(os.path.abspath(path))
    base = os.path.basename(norm)
    if base in PROTECTED_FILES and norm.startswith(os.path.normcase(HERE)):
        return True, f"Access to secret file '{base}' is protected."
    if write:
        for pdir in PROTECTED_DIRS:
            if norm == pdir or norm.startswith(pdir + os.sep):
                return True, "Modifying Windows system/program directories is blocked."
    return False, None


def has_pending():
    global _pending_cmd
    if _pending_cmd and time.time() > _pending_cmd["expires"]:
        _log("expired", {"command": _pending_cmd["command"]})
        _pending_cmd = None
    return _pending_cmd is not None


def pending_summary():
    return _pending_cmd["summary"] if has_pending() else ""


def cancel_pending():
    global _pending_cmd
    if _pending_cmd:
        _log("cancelled", {"command": _pending_cmd["command"]})
    _pending_cmd = None


def execute_pending():
    global _pending_cmd
    if not has_pending():
        return {"status": "error", "error": "No pending laptop command (none prepared or expired)."}
    cmd = _pending_cmd["command"]
    _pending_cmd = None
    _log("confirmed_by_user", {"command": cmd})
    return _exec_ps(cmd)


def _exec_ps(command):
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            capture_output=True, text=True, timeout=25, creationflags=flags,
        )
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        return {
            "status": "ok" if res.returncode == 0 else "error",
            "returncode": res.returncode,
            "stdout": out[:3500],
            "stderr": err[:1000],
        }
    except subprocess.TimeoutExpired:
        return {"status": "error", "error": "Command timed out after 25s."}
    except Exception as e:
        return {"status": "error", "error": str(e)[:250]}


# ---------------- tools ----------------
_TOP_PROCS_CACHE = {"ts": 0.0, "data": []}
try:
    psutil.cpu_percent(interval=None)
except Exception:
    pass


def laptop_status(include_processes=True, **_):
    """Return live CPU, RAM, battery, disk usage, uptime, and top processes in milliseconds."""
    cpu = psutil.cpu_percent(interval=None)
    if cpu == 0.0:
        cpu = psutil.cpu_percent(interval=0.05)
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage(os.path.splitdrive(HERE)[0] + os.sep)
    bat = psutil.sensors_battery()
    boot = datetime.datetime.fromtimestamp(psutil.boot_time())
    uptime_hrs = round((datetime.datetime.now() - boot).total_seconds() / 3600, 1)

    now = time.time()
    if include_processes and (now - _TOP_PROCS_CACHE["ts"] > 12.0 or not _TOP_PROCS_CACHE["data"]):
        procs = []
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                mi = p.info.get("memory_info")
                mem_mb = ((mi.rss if mi else 0) or 0) / (1024 * 1024)
                procs.append((mem_mb, p.info.get("name") or ""))
            except Exception:
                continue
        procs.sort(reverse=True)
        _TOP_PROCS_CACHE["data"] = [{"name": n, "ram_mb": round(m, 1)} for m, n in procs[:6]]
        _TOP_PROCS_CACHE["ts"] = now
    top = list(_TOP_PROCS_CACHE["data"])

    return {
        "status": "ok",
        "cpu_pct": cpu,
        "ram_used_gb": round(vm.used / (1024**3), 2),
        "ram_total_gb": round(vm.total / (1024**3), 2),
        "ram_pct": vm.percent,
        "disk_free_gb": round(disk.free / (1024**3), 1),
        "disk_total_gb": round(disk.total / (1024**3), 1),
        "battery_pct": round(bat.percent, 1) if bat else None,
        "power_plugged": bool(bat.power_plugged) if bat else None,
        "uptime_hours": uptime_hrs,
        "top_processes": top,
    }


def desktop_session_info():
    """Inspect whether this process runs on the interactive Windows desktop ('Default') or an isolated desktop."""
    desktop_name = ""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hd = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
        if hd:
            buf = ctypes.create_unicode_buffer(128)
            if user32.GetUserObjectInformationW(hd, 2, buf, 256, None):
                desktop_name = (buf.value or "").strip()
    except Exception:
        pass
    low = desktop_name.lower()
    isolated = bool(low.startswith("exebox-") or (low and low not in ("default", "winlogon", "disconnect")))
    return {"desktop": desktop_name or "unknown", "interactive": not isolated}


def _match_window_candidate(title, proc_name, hints, raw_key):
    """Return True if a top-level window matches the requested app without stealing standalone ROYALTY windows."""
    tl = (title or "").strip().lower()
    if not tl:
        return False
    pl = (proc_name or "").lower()
    rk = (raw_key or "").strip().lower()
    is_browser_search = rk in BROWSER_KEYS
    # WebView2 host windows like '(3) WhatsApp' use msedgewebview2.exe and are never a web browser
    if pl == "msedgewebview2.exe" and (is_browser_search or rk in URL_ALIASES or rk in ("chatgpt", "gemini", "youtube", "gmail", "github")):
        return False
    has_tabbed_browser_suffix = any(s in tl for s in ("- google chrome", "- microsoft edge", "- mozilla firefox", "- brave"))
    # Exclude standalone ROYALTY app/PWA windows always; allow full tabbed Chrome/Edge only when targeting a browser
    if "royalty" in tl and not (is_browser_search and has_tabbed_browser_suffix):
        return False
    if hints:
        exe_hint, title_words = hints
        if exe_hint and pl == exe_hint:
            return True
        if any(w in tl for w in title_words):
            return True
        return False
    return bool(rk and (rk in tl or rk in pl))


def _strip_target_noise(raw: str) -> str:
    s = re.sub(r"[.!?:]+$", "", (raw or "").strip().lower())
    s = re.sub(r"^(?:the|my|app|website|site)\s+", "", s)
    s = re.sub(r"\s+(?:app|application|website|web|site|tab|window|software|program)$", "", s)
    return re.sub(r"\s+", " ", s).strip()


def resolve_alias_key(raw: str, table: dict, cutoff: float = 0.76) -> str | None:
    """Resolve an app or site alias even with spacing differences or minor spelling mistakes."""
    clean = _strip_target_noise(raw)
    if not clean:
        return None
    if clean in table:
        return clean
    compact = re.sub(r"[\s_-]+", "", clean)
    for k in table:
        if re.sub(r"[\s_-]+", "", k) == compact:
            return k
    hits = difflib.get_close_matches(clean, list(table.keys()), n=1, cutoff=cutoff)
    return hits[0] if hits else None


def _find_matching_window(target_key):
    """Locate a visible window handle matching target_key (process name or title), preferring non-ROYALTY exact EXEs."""
    try:
        import win32gui
        import win32process
    except Exception:
        return None, ""

    key = _strip_target_noise(target_key)
    canon_key = resolve_alias_key(key, PROCESS_HINTS, cutoff=0.78) or key
    hints = PROCESS_HINTS.get(canon_key)
    exe_clean = []
    exe_royalty_tab = []
    title_hits = []
    all_visible = []

    def _cb(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = win32gui.GetWindowText(hwnd) or ""
            if not title.strip():
                return
            rect = win32gui.GetWindowRect(hwnd)
            if (rect[2] - rect[0]) < 80 or (rect[3] - rect[1]) < 40:
                return
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            pname = ""
            try:
                pname = psutil.Process(pid).name().lower()
            except Exception:
                pass
            all_visible.append((hwnd, title, pname))
            if _match_window_candidate(title, pname, hints, canon_key):
                if hints and hints[0] and pname == hints[0]:
                    if "royalty" in title.lower():
                        exe_royalty_tab.append((hwnd, title))
                    else:
                        exe_clean.append((hwnd, title))
                else:
                    title_hits.append((hwnd, title))
        except Exception:
            pass

    win32gui.EnumWindows(_cb, None)
    if exe_clean:
        return exe_clean[0]
    if title_hits:
        return title_hits[0]
    if exe_royalty_tab:
        return exe_royalty_tab[0]
    # Fuzzy window title/process fallback when misspelled
    if canon_key and len(canon_key) >= 3:
        best_score, best_hit = 0.0, (None, "")
        for hwnd, title, pname in all_visible:
            if "royalty" in title.lower():
                continue
            tokens = re.findall(r"[a-z0-9]+", f"{title} {pname}".lower())
            top = max((difflib.SequenceMatcher(None, canon_key, tk).ratio() for tk in tokens), default=0.0)
            if top > best_score and top >= 0.78:
                best_score, best_hit = top, (hwnd, title)
        if best_hit[0]:
            return best_hit
    return None, ""


def _bring_hwnd_to_front(hwnd):
    """Reliably switch foreground window focus on Windows 11, bypassing background foreground lock."""
    import win32con
    import win32gui
    import win32process

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    try:
        user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
    except Exception:
        pass
    fg = win32gui.GetForegroundWindow()
    if fg == hwnd and not win32gui.IsIconic(hwnd):
        return True
    fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
    cur_tid = kernel32.GetCurrentThreadId()
    attached = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        else:
            win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
        try:
            # Brief TOPMOST pulse + SWP_SHOWWINDOW punches cleanly past Windows Foreground Lock without flashing taskbar
            flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW
            win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
            win32gui.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, flags)
        except Exception:
            pass
        win32gui.BringWindowToTop(hwnd)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        if win32gui.GetForegroundWindow() != hwnd:
            try:
                user32.keybd_event(0x12, 0, 0, 0)
                user32.keybd_event(0x12, 0, 2, 0)
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
                if win32gui.GetForegroundWindow() != hwnd:
                    user32.SwitchToThisWindow(hwnd, True)
            except Exception:
                pass
        try:
            user32.FlashWindow(hwnd, False)
        except Exception:
            pass
        return win32gui.GetForegroundWindow() == hwnd
    except Exception:
        return False
    finally:
        if attached:
            try:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
            except Exception:
                pass


def _default_browser_order():
    """Return browser names ordered with the user's Windows default HTTPS browser first."""
    base = ["chrome", "edge", "firefox", "brave"]
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice",
        ) as k:
            prog_id, _ = winreg.QueryValueEx(k, "ProgId")
        pid_low = str(prog_id or "").lower()
        pref = None
        if "msedge" in pid_low or "edge" in pid_low:
            pref = "edge"
        elif "chrome" in pid_low:
            pref = "chrome"
        elif "firefox" in pid_low:
            pref = "firefox"
        elif "brave" in pid_low:
            pref = "brave"
        if pref:
            return [pref] + [b for b in base if b != pref]
    except Exception:
        pass
    return base


def _switch_to_app_window(target_key, wait_sec=2.4):
    """Wait briefly for a launched app window (or find an existing one) and switch to it."""
    deadline = time.time() + wait_sec
    keys = target_key if isinstance(target_key, (list, tuple)) else [target_key]
    while True:
        for k in keys:
            hwnd, title = _find_matching_window(k)
            if hwnd:
                if _bring_hwnd_to_front(hwnd):
                    return title
        if time.time() >= deadline:
            return ""
        time.sleep(0.12)


_RECENT_URLS = {}
_LAST_EXTERNAL = {"kind": "", "target": "", "title": "", "ts": 0.0}


def record_last_external(kind: str, target: str, title: str = ""):
    """Remember the most recently opened/switched external app or browser tab for quick 'close it' commands."""
    t_low = (target or "").strip().lower()
    if t_low in ("", "royalty", "desktop", "it", "that"):
        return
    _LAST_EXTERNAL.update({
        "kind": kind or "app",
        "target": target,
        "title": title or target,
        "ts": time.time(),
    })


def get_last_external() -> dict:
    return dict(_LAST_EXTERNAL)


def focus_royalty_window() -> bool:
    """Quickly restore foreground focus back to the user's ROYALTY UI window."""
    try:
        import win32gui

        candidates = []

        def _cb(hwnd, _):
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return
                tl = (win32gui.GetWindowText(hwnd) or "").strip()
                low = tl.lower()
                if "royalty" in low and "visual studio code" not in low:
                    rect = win32gui.GetWindowRect(hwnd)
                    if (rect[2] - rect[0]) < 360 or (rect[3] - rect[1]) < 260:
                        return
                    score = 2 if ("your sovereign ai" in low or "royalty -" in low or low == "royalty") else 1
                    candidates.append((score, hwnd))
            except Exception:
                pass

        win32gui.EnumWindows(_cb, None)
        if not candidates:
            return False
        candidates.sort(key=lambda item: item[0], reverse=True)
        return bool(_bring_hwnd_to_front(candidates[0][1]))
    except Exception:
        return False


def close_target(target: str = "") -> dict:
    """Close a named app/tab (or the last opened external target) and immediately switch focus back to ROYALTY."""
    raw = (target or "").strip()
    low = raw.lower()
    last = get_last_external()
    if low in ("", "it", "that", "this", "last", "app", "window") and last.get("target"):
        low = last["target"].strip().lower()
        raw = last["target"]
        kind_hint = last.get("kind") or "app"
    else:
        kind_hint = "tab" if (" tab" in low or low in URL_ALIASES) else "app"

    if not low:
        return {"status": "error", "error": "No target app or tab specified to close."}

    clean_q = re.sub(r"\s+tab$", "", low).strip()
    if kind_hint in ("tab", "url") or clean_q in URL_ALIASES:
        try:
            import desktop_tool as _dt

            switched = _dt.focus_tab_if_open(clean_q)
            if switched and switched.get("status") == "ok":
                res = _dt.browser_action("close_tab")
                time.sleep(0.10)
                focus_royalty_window()
                _LAST_EXTERNAL["target"] = ""
                return {"status": "ok", "closed": switched.get("switched_to") or raw, "kind": "tab", "returned_to_royalty": True, "detail": res}
        except Exception:
            pass

    try:
        import win32con
        import win32gui

        closed_titles = []
        hwnd, title = _find_matching_window(clean_q)
        if hwnd:
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            closed_titles.append(title)
            # If closing WhatsApp, also close secondary WebView2 window if visible
            if "whatsapp" in clean_q:
                time.sleep(0.08)
                hwnd2, title2 = _find_matching_window("whatsapp")
                if hwnd2 and hwnd2 != hwnd:
                    win32gui.PostMessage(hwnd2, win32con.WM_CLOSE, 0, 0)
                    closed_titles.append(title2)
            time.sleep(0.18)
            focus_royalty_window()
            _LAST_EXTERNAL["target"] = ""
            _log("close_target", {"target": raw, "closed": closed_titles})
            return {"status": "ok", "closed": closed_titles[0], "kind": "app", "returned_to_royalty": True}
    except Exception as exc:
        return {"status": "error", "error": f"Failed closing '{raw}': {exc}"}

    return {"status": "error", "error": f"Could not find open window or tab matching '{raw}'."}


def _url_title_hint(url: str) -> str:
    low = (url or "").lower()
    if "youtube.com" in low or "youtu.be" in low:
        return "youtube"
    if "mail.google.com" in low:
        return "gmail"
    if "github.com" in low:
        return "github"
    if "chatgpt.com" in low:
        return "chatgpt"
    if "gemini.google.com" in low:
        return "gemini"
    return ""


def open_url_once(url: str, cooldown: float = 2.8):
    """Open URL once per burst window and immediately switch foreground focus to the browser showing it."""
    norm = (url or "").strip().rstrip("/").lower()
    now = time.time()
    hint = _url_title_hint(url)
    browsers = _default_browser_order()
    targets = ([hint] if hint else []) + browsers

    if norm and (now - _RECENT_URLS.get(norm, 0.0)) < cooldown:
        switched = _switch_to_app_window(targets, wait_sec=1.2)
        return switched, True
    if norm:
        _RECENT_URLS[norm] = now
    os.startfile(url)
    switched = _switch_to_app_window(targets, wait_sec=2.2)
    return switched, False


def _launch_start_app(raw: str):
    """Resolve and launch any Start Menu or Microsoft Store app via Get-StartApps."""
    safe = re.sub(r"[^a-zA-Z0-9 ._-]", "", raw).strip()
    if not safe:
        return False, ""
    ps = (
        "$m = Get-StartApps | Where-Object { $_.Name -like '*" + safe + "*' } | Select-Object -First 1; "
        "if ($m) { Start-Process ('shell:AppsFolder\\' + $m.AppID); $m.Name } else { exit 1 }"
    )
    res = _exec_ps(ps)
    if res.get("status") == "ok" and res.get("stdout"):
        return True, res["stdout"].splitlines()[0].strip()
    return False, ""


def _open_url_with_tab_reuse(url: str, label: str = ""):
    """Switch to an already-open tab matching URL if present, otherwise open URL cleanly and focus browser."""
    hint = _url_title_hint(url) or (label or "").strip().lower()
    if hint:
        try:
            import desktop_tool as _dt

            existing = _dt.focus_tab_if_open(hint)
            if existing and existing.get("status") == "ok":
                shown = existing.get("switched_to") or label or url
                record_last_external("tab", hint, shown)
                _log("switch_url_tab", {"target": hint, "switched_to": shown})
                return {"status": "ok", "opened": url, "kind": "tab", "switched_to": shown, "reused_tab": True}
        except Exception:
            pass
    switched, deduped = open_url_once(url)
    record_last_external("tab" if hint else "url", hint or url, switched or label or url)
    _log("open_url", {"url": url, "switched_to": switched, "deduped": deduped})
    return {"status": "ok", "opened": url, "kind": "url", "switched_to": switched or label or "browser", "already_opened": deduped}


def open_app_or_url(target, **_):
    """Open an installed Windows app, folder, file, or website URL and switch focus onto it."""
    raw = (target or "").strip()
    if not raw:
        return {"status": "error", "error": "target cannot be empty"}

    raw_low = re.sub(r"[.!?:]+$", "", raw.lower()).strip()
    low = _strip_target_noise(raw)
    if low == "royalty":
        ok = focus_royalty_window()
        return {"status": "ok" if ok else "error", "opened": "ROYALTY", "kind": "app", "switched_to": "ROYALTY"}

    # Check raw exact URL alias ('whatsapp web') and exact APP alias ('whatsapp') BEFORE fuzzy matching
    if raw_low in URL_ALIASES:
        url_key, app_key = raw_low, None
    elif low in APP_ALIASES:
        url_key, app_key = None, low
    elif low in URL_ALIASES:
        url_key, app_key = low, None
    else:
        url_key = resolve_alias_key(raw, URL_ALIASES, cutoff=0.82)
        app_key = None if url_key else resolve_alias_key(raw, APP_ALIASES, cutoff=0.76)

    if url_key:
        try:
            return _open_url_with_tab_reuse(URL_ALIASES[url_key], url_key)
        except Exception as e:
            return {"status": "error", "error": str(e)[:200]}

    # Bare domain like youtube.com, github.com, gmail.com
    if re.match(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(/.*)?$", low) and " " not in low and not os.path.exists(raw):
        try:
            return _open_url_with_tab_reuse(f"https://{raw}", raw)
        except Exception as e:
            return {"status": "error", "error": str(e)[:200]}

    if app_key:
        cmd = APP_ALIASES[app_key]
        try:
            existing_hwnd, existing_title = _find_matching_window(app_key)
            if existing_hwnd and app_key not in ("explorer", "notepad", "cmd", "terminal", "powershell"):
                _bring_hwnd_to_front(existing_hwnd)
                record_last_external("app", app_key, existing_title)
                _log("switch_app", {"target": raw, "resolved": app_key, "switched_to": existing_title})
                return {"status": "ok", "opened": app_key, "kind": "app", "switched_to": existing_title, "already_open": True}

            if cmd.endswith(":"):
                os.startfile(cmd)
            else:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.Popen(f'start "" "{cmd}"', shell=True, creationflags=flags)
            switched = _switch_to_app_window([app_key, cmd.rstrip(":")], wait_sec=3.0)
            record_last_external("app", app_key, switched or app_key)
            _log("open_app", {"target": raw, "resolved": cmd, "switched_to": switched})
            return {"status": "ok", "opened": app_key, "kind": "app", "switched_to": switched or app_key}
        except Exception as e:
            # Try Start Menu / Store AppID fallback if direct command/URI failed
            ok_sa, sa_name = _launch_start_app(app_key)
            if ok_sa:
                switched = _switch_to_app_window([app_key, sa_name.lower()], wait_sec=3.0)
                _log("open_startapp", {"target": raw, "app": sa_name, "switched_to": switched})
                return {"status": "ok", "opened": sa_name, "kind": "app", "switched_to": switched or sa_name}
            return {"status": "error", "error": f"Could not launch {raw}: {e}"}

    if re.match(r"^https?://", low):
        try:
            return _open_url_with_tab_reuse(raw, raw)
        except Exception as e:
            return {"status": "error", "error": str(e)[:200]}

    resolved = _resolve_path(raw)
    blocked, reason = _is_protected_path(resolved, write=False)
    if blocked:
        return {"status": "error", "error": reason}
    if os.path.exists(resolved):
        try:
            os.startfile(resolved)
            switched = _switch_to_app_window([os.path.basename(resolved), "explorer"], wait_sec=2.0)
            _log("open_path", {"path": resolved, "switched_to": switched})
            return {"status": "ok", "opened": resolved, "kind": "path", "switched_to": switched or resolved}
        except Exception as e:
            return {"status": "error", "error": str(e)[:200]}

    # Already running window match first, then Start Menu AppID / PATH launch
    existing_hwnd, existing_title = _find_matching_window(low)
    if existing_hwnd:
        _bring_hwnd_to_front(existing_hwnd)
        _log("switch_app", {"target": raw, "switched_to": existing_title})
        return {"status": "ok", "opened": raw, "kind": "app", "switched_to": existing_title, "already_open": True}

    ok_sa, sa_name = _launch_start_app(raw)
    if ok_sa:
        switched = _switch_to_app_window([low, sa_name.lower()], wait_sec=3.0)
        _log("open_startapp", {"target": raw, "app": sa_name, "switched_to": switched})
        return {"status": "ok", "opened": sa_name, "kind": "app", "switched_to": switched or sa_name}

    if re.match(r"^[a-zA-Z0-9._ -]+$", raw):
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(f'start "" "{raw}"', shell=True, creationflags=flags)
            switched = _switch_to_app_window(low, wait_sec=2.5)
            _log("open_fallback", {"target": raw, "switched_to": switched})
            if switched:
                return {"status": "ok", "opened": raw, "kind": "app", "switched_to": switched}
            return {"status": "error", "error": f"Launched '{raw}' attempt, but no matching app window appeared."}
        except Exception as e:
            return {"status": "error", "error": str(e)[:200]}
    return {"status": "error", "error": f"Could not find app or path '{raw}'"}


def manage_files(action, path=".", query="", content="", **_):
    """List, search, read, write, or create directories on the laptop."""
    act = str(action or "").lower().strip()
    if act not in ("list", "find", "read", "write", "mkdir"):
        return {"status": "error", "error": "action must be list, find, read, write, or mkdir"}

    target = _resolve_path(path)
    blocked, reason = _is_protected_path(target, write=(act in ("write", "mkdir")))
    if blocked:
        return {"status": "error", "error": reason}

    if act == "list":
        if not os.path.isdir(target):
            return {"status": "error", "error": f"Not a directory: {target}"}
        items = []
        for name in sorted(os.listdir(target))[:60]:
            if name in PROTECTED_FILES and os.path.normcase(target) == os.path.normcase(HERE):
                continue
            full = os.path.join(target, name)
            is_dir = os.path.isdir(full)
            size = 0 if is_dir else (os.path.getsize(full) if os.path.exists(full) else 0)
            items.append({"name": name, "type": "dir" if is_dir else "file", "size_bytes": size})
        return {"status": "ok", "path": target, "items": items}

    if act == "find":
        q = (query or "").strip().lower()
        if not q:
            return {"status": "error", "error": "query is required for find"}
        if not os.path.isdir(target):
            return {"status": "error", "error": f"Not a directory: {target}"}
        matches = []
        for root, dirs, files in os.walk(target):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules", ".venv")]
            for fn in files:
                if fn in PROTECTED_FILES and os.path.normcase(root) == os.path.normcase(HERE):
                    continue
                if q in fn.lower():
                    matches.append(os.path.join(root, fn))
                    if len(matches) >= 25:
                        return {"status": "ok", "root": target, "matches": matches, "truncated": True}
        return {"status": "ok", "root": target, "matches": matches, "truncated": False}

    if act == "read":
        if not os.path.isfile(target):
            # Recover gracefully from minor filename typos inside the same folder
            parent = os.path.dirname(target)
            wanted = os.path.basename(target)
            if os.path.isdir(parent) and wanted:
                choices = [
                    fn for fn in os.listdir(parent)
                    if fn not in PROTECTED_FILES and os.path.isfile(os.path.join(parent, fn))
                ]
                hits = difflib.get_close_matches(wanted, choices, n=1, cutoff=0.72)
                if hits:
                    alt = os.path.join(parent, hits[0])
                    blk, rsn = _is_protected_path(alt, write=False)
                    if not blk:
                        target = alt
        if not os.path.isfile(target):
            return {"status": "error", "error": f"File not found: {target}"}
        try:
            with open(target, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read(5001)
            return {"status": "ok", "path": target, "content": txt[:5000], "truncated": len(txt) > 5000}
        except Exception as e:
            return {"status": "error", "error": str(e)[:200]}

    if act == "mkdir":
        os.makedirs(target, exist_ok=True)
        _log("mkdir", {"path": target})
        return {"status": "ok", "created": target}

    # write
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as f:
        f.write(content or "")
    _log("write_file", {"path": target, "chars": len(content or "")})
    return {"status": "ok", "written": target, "chars": len(content or "")}


def laptop_control(action, text="", **_):
    """Control volume, media playback, clipboard, screenshot, or lock screen."""
    act = str(action or "").lower().strip()
    vk_map = {
        "volume_mute": 0xAD,
        "volume_down": 0xAE,
        "volume_up": 0xAF,
        "media_next": 0xB0,
        "media_prev": 0xB1,
        "media_play_pause": 0xB3,
    }
    if act in vk_map:
        vk = vk_map[act]
        repeats = 3 if act in ("volume_up", "volume_down") else 1
        for _ in range(repeats):
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
        _log("control", {"action": act})
        return {"status": "ok", "action": act}

    if act == "screenshot":
        from PIL import ImageGrab
        out_dir = os.path.join(FOLDER_ALIASES["pictures"], "ROYALTY Screenshots")
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, f"screen-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.png")
        img = ImageGrab.grab()
        img.save(path)
        _log("screenshot", {"path": path})
        return {"status": "ok", "path": path, "size": f"{img.width}x{img.height}"}

    if act in ("get_clipboard", "set_clipboard"):
        import win32clipboard
        win32clipboard.OpenClipboard()
        try:
            if act == "get_clipboard":
                data = win32clipboard.GetClipboardData() if win32clipboard.IsClipboardFormatAvailable(13) else ""
                return {"status": "ok", "clipboard": str(data)[:3000]}
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(str(text or ""), win32clipboard.CF_UNICODETEXT)
            return {"status": "ok", "clipboard_set": len(str(text or ""))}
        finally:
            win32clipboard.CloseClipboard()

    if act == "lock_screen":
        _log("lock_screen", {})
        ctypes.windll.user32.LockWorkStation()
        return {"status": "ok", "action": "screen_locked"}

    if act == "minimize_all":
        ctypes.windll.user32.keybd_event(0x5B, 0, 0, 0)  # Win
        ctypes.windll.user32.keybd_event(0x4D, 0, 0, 0)  # M
        ctypes.windll.user32.keybd_event(0x4D, 0, 2, 0)
        ctypes.windll.user32.keybd_event(0x5B, 0, 2, 0)
        return {"status": "ok", "action": "minimized_windows"}

    return {"status": "error", "error": f"Unknown control action '{act}'"}


def run_laptop_command(command, **_):
    """Run a PowerShell command on the laptop. Potentially destructive commands require explicit YES confirmation."""
    global _pending_cmd
    cmd = (command or "").strip()
    if not cmd:
        return {"status": "error", "error": "command cannot be empty"}
    if any(sec in cmd.lower() for sec in PROTECTED_FILES):
        return {"status": "error", "error": "Commands touching protected secret files are blocked."}

    if RISKY_CMD_RE.search(cmd):
        summary = f"Run laptop command: {cmd}"
        _pending_cmd = {
            "command": cmd,
            "summary": summary,
            "expires": time.time() + CONFIRM_SECONDS,
        }
        _log("prepared_risky_command", {"command": cmd})
        return {
            "status": "awaiting_confirmation",
            "command": summary,
            "instruction": "This command can modify or stop system items. Tell the user it is ready and requires explicit YES confirmation.",
        }

    _log("run_command", {"command": cmd})
    return _exec_ps(cmd)


# ---------------- tool specs ----------------
TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "laptop_status",
            "description": "Check live Windows laptop health: CPU %, RAM usage, battery %, disk space, uptime, and top running apps.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_app_or_url",
            "description": "Open an application (e.g. vscode, chrome, edge, notepad, calculator, terminal, spotify), folder (desktop, downloads, documents), file, or URL.",
            "parameters": {
                "type": "object",
                "properties": {"target": {"type": "string", "description": "App name, folder alias, file path, or https URL"}},
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_files",
            "description": "List, search, read, write text files, or create folders on the laptop.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "find", "read", "write", "mkdir"]},
                    "path": {"type": "string", "description": "Path or alias (desktop, downloads, documents, project)"},
                    "query": {"type": "string", "description": "Filename search text (for find)"},
                    "content": {"type": "string", "description": "Text content (for write)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "laptop_control",
            "description": "Control laptop volume, media playback, clipboard, screenshot, minimize windows, or lock screen.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "volume_up", "volume_down", "volume_mute",
                            "media_play_pause", "media_next", "media_prev",
                            "screenshot", "get_clipboard", "set_clipboard",
                            "minimize_all", "lock_screen",
                        ],
                    },
                    "text": {"type": "string", "description": "Text to put in clipboard (for set_clipboard)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_laptop_command",
            "description": "Execute a Windows PowerShell command when no simpler dedicated laptop tool covers the task. Destructive commands require YES confirmation.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string", "description": "PowerShell command to execute"}},
                "required": ["command"],
            },
        },
    },
]

REGISTRY = {
    "laptop_status": laptop_status,
    "open_app_or_url": open_app_or_url,
    "manage_files": manage_files,
    "laptop_control": laptop_control,
    "run_laptop_command": run_laptop_command,
}

if __name__ == "__main__":
    print(json.dumps(laptop_status(), indent=2))
