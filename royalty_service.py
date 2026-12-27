"""
royalty_service.py — Silent Background Voice Core Host & Tray Service for ROYALTY.

Capabilities:
  - Runs the local FastAPI / uvicorn server (127.0.0.1:8000) silently in the background.
  - Sits invisible in the Windows System Tray while the offline Vosk 'Arise'/'Fall' Core listens locally.
  - Say "Arise" to wake the floating Obsidian & Molten Gold Silk-Ribbon Sphere; say "Fall" to stop & hide.
  - Backup hotkeys Ctrl+Alt+Space / Ctrl+Shift+R available if the microphone is muted or unplugged.
"""

import ctypes
from ctypes import wintypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
try:
    os.chdir(BASE_DIR)
except OSError:
    pass

# pythonw.exe has sys.stdout/sys.stderr == None; redirect to log so print() and uvicorn never crash
_LOG_FILE = os.path.join(BASE_DIR, "royalty_service.log")
if sys.stdout is None or sys.stderr is None:
    try:
        if os.path.exists(_LOG_FILE) and os.path.getsize(_LOG_FILE) > 1_000_000:
            os.remove(_LOG_FILE)
        _stream = open(_LOG_FILE, "a", encoding="utf-8", buffering=1)
    except OSError:
        _stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = _stream
    if sys.stderr is None:
        sys.stderr = _stream

import requests
from PIL import Image, ImageDraw
import pystray

import setup_startup
import voice
import wake_hud
from wake_hud import parse_wake_phrase
import web_app


PORT = int(os.environ.get("ROYALTY_PORT", "8000"))
BASE_URL = f"http://127.0.0.1:{PORT}"

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

VK_SPACE = 0x20
VK_R = 0x52
VK_F11 = 0x7A
SM_CXSCREEN = 0
SM_CYSCREEN = 1

HOTKEY_PRIMARY_ID = 1  # Ctrl + Alt + Space (backup if mic muted)
HOTKEY_ALT_ID = 2      # Ctrl + Shift + R (backup if mic muted)

_listen_lock = threading.Lock()
_hotkey_thread_id = None
_tray_icon = None


def create_tray_icon_image(size: int = 64) -> Image.Image:
    """Render an obsidian + champagne-gold Crown + silver R tray icon."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    pad = 2
    d.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=max(10, size // 4),
        fill=(7, 8, 12, 255),
        outline=(229, 188, 105, 220),
        width=max(2, size // 28),
    )

    crown_pts = [
        (size * 0.28, size * 0.34),
        (size * 0.33, size * 0.19),
        (size * 0.43, size * 0.28),
        (size * 0.50, size * 0.16),
        (size * 0.57, size * 0.28),
        (size * 0.67, size * 0.19),
        (size * 0.72, size * 0.34),
    ]
    d.polygon(crown_pts, fill=(238, 198, 112, 255))
    d.rectangle([size * 0.28, size * 0.35, size * 0.72, size * 0.39], fill=(255, 240, 198, 255))

    x0, x1 = size * 0.32, size * 0.68
    y0, ym, y1 = size * 0.43, size * 0.64, size * 0.84
    sw = max(4, int(size * 0.095))
    d.rectangle([x0, y0, x0 + sw, y1], fill=(232, 236, 244, 255))
    d.rounded_rectangle(
        [x0, y0, x1 - 2, ym],
        radius=max(4, int(size * 0.09)),
        outline=(210, 216, 228, 255),
        width=sw,
    )
    d.line([(x0 + sw * 1.4, ym - 1), (x1, y1 - 1)], fill=(182, 190, 206, 255), width=sw)
    return img


_uvicorn_server = None
_server_lock = threading.Lock()


def _is_port_open(port: int = PORT) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.25):
            return True
    except OSError:
        return False


def _ensure_server_running():
    global _uvicorn_server
    with _server_lock:
        if _is_port_open(PORT):
            return
        import uvicorn

        cfg = uvicorn.Config(
            web_app.app,
            host="127.0.0.1",
            port=PORT,
            log_level="warning",
            log_config=None,
        )
        srv = uvicorn.Server(cfg)
        _uvicorn_server = srv

        def _run():
            try:
                print(f"[ROYALTY] Starting uvicorn on http://127.0.0.1:{PORT}", flush=True)
                srv.run()
            except Exception as exc:
                print(f"[ROYALTY server error] {exc}", flush=True)

        t = threading.Thread(target=_run, daemon=True, name="RoyaltyUvicorn")
        t.start()

    for _ in range(80):
        if _is_port_open(PORT):
            print(f"[ROYALTY] Server live on http://127.0.0.1:{PORT}", flush=True)
            return
        time.sleep(0.15)
    print(f"[ROYALTY] Timed out waiting for port {PORT}", flush=True)


def _stop_server():
    global _uvicorn_server
    with _server_lock:
        if _uvicorn_server is not None:
            _uvicorn_server.should_exit = True
            _uvicorn_server = None
    for _ in range(25):
        if not _is_port_open(PORT):
            return
        time.sleep(0.1)


def _toggle_server(icon, item):
    if _is_port_open(PORT):
        _stop_server()
    else:
        _ensure_server_running()
    try:
        icon.update_menu()
    except Exception:
        pass


def _send_f11():
    try:
        user32 = ctypes.windll.user32
        user32.keybd_event(VK_F11, 0, 0, 0)
        time.sleep(0.03)
        user32.keybd_event(VK_F11, 0, 2, 0)
    except Exception:
        pass


def _focus_existing_window(fullscreen: bool = True) -> bool:
    """Bring an existing ROYALTY app window to foreground cleanly and enforce full screen if requested."""
    try:
        import win32gui
        import system_tool

        matches = []

        def _cb(hwnd, _):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd) or ""
                up = title.upper()
                if "ROYALTY" in up and "VISUAL STUDIO CODE" not in up and "POWERSHELL" not in up:
                    rect = win32gui.GetWindowRect(hwnd)
                    if (rect[2] - rect[0]) >= 360 and (rect[3] - rect[1]) >= 260:
                        score = 2 if ("YOUR SOVEREIGN AI" in up or up.startswith("ROYALTY")) else 1
                        matches.append((score, hwnd))

        win32gui.EnumWindows(_cb, None)
        if matches:
            matches.sort(key=lambda item: item[0], reverse=True)
            hwnd = matches[0][1]
            ok = system_tool._bring_hwnd_to_front(hwnd)
            if fullscreen:
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                sw = ctypes.windll.user32.GetSystemMetrics(SM_CXSCREEN)
                sh = ctypes.windll.user32.GetSystemMetrics(SM_CYSCREEN)
                if (right - left) < sw or (bottom - top) < sh:
                    time.sleep(0.10)
                    _send_f11()
            return ok or True
    except Exception:
        pass
    return False


def open_royalty_window(fullscreen: bool = True, query_param: str = "awakened=1") -> bool:
    """Focus existing ROYALTY window (returns False) or launch a fresh full-screen app window (returns True)."""
    if _focus_existing_window(fullscreen=fullscreen):
        return False

    q = (query_param or "").strip().lstrip("?")
    url = f"{BASE_URL}/?{q}" if (fullscreen and q) else (f"{BASE_URL}/?awakened=1" if fullscreen else BASE_URL)
    profile_dir = os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.dirname(os.path.abspath(__file__))),
        "ROYALTY_ShellProfile",
    )
    os.makedirs(profile_dir, exist_ok=True)

    candidates = [
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    for exe in candidates:
        if exe and os.path.exists(exe):
            try:
                cmd = [
                    exe,
                    f"--app={url}",
                    f"--user-data-dir={profile_dir}",
                    "--no-first-run",
                    "--autoplay-policy=no-user-gesture-required",
                ]
                if fullscreen:
                    cmd.append("--start-fullscreen")
                subprocess.Popen(cmd)
                # Poll briefly and force foreground on the newly spawned window so it never flashes pink in taskbar
                for _ in range(20):
                    time.sleep(0.15)
                    if _focus_existing_window(fullscreen=fullscreen):
                        break
                return True
            except Exception:
                continue
    webbrowser.open(url)
    return True


def _set_tray_tooltip(text: str):
    if _tray_icon is not None:
        try:
            _tray_icon.title = text[:127]
        except Exception:
            pass


_orb_proc = None
_orb_proc_lock = threading.Lock()
_svc_stopping = False


def _ensure_orb_running(wait_sec: float = 0.0) -> bool:
    """Keep the always-live Obsidian & Molten Gold Core running cleanly in the background."""
    global _orb_proc
    if wake_hud.ping_orb_alive(timeout=0.2):
        return True
    with _orb_proc_lock:
        if (_orb_proc is None or _orb_proc.poll() is not None) and not wake_hud.ping_orb_alive(timeout=0.15):
            hud_script = os.path.join(BASE_DIR, "wake_hud.py")
            py_exe = setup_startup.find_pythonw()
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                _orb_proc = subprocess.Popen(
                    [py_exe, hud_script],
                    creationflags=flags,
                )
            except Exception as exc:
                print(f"[ROYALTY Orb spawn error] {exc}", flush=True)
                return False
    if wait_sec > 0:
        deadline = time.monotonic() + wait_sec
        while time.monotonic() < deadline:
            if wake_hud.ping_orb_alive(timeout=0.2):
                wake_hud.notify_orb_signal("SHOW")
                return True
            time.sleep(0.15)
    return True


def _orb_watchdog_loop():
    """Auto-restart the Core HUD within 5s if it ever exits unexpectedly."""
    while not _svc_stopping:
        time.sleep(5.0)
        if _svc_stopping:
            break
        try:
            if (_orb_proc is None or _orb_proc.poll() is not None) and not wake_hud.ping_orb_alive(timeout=0.25):
                _ensure_orb_running(wait_sec=2.0)
        except Exception:
            pass


def _svc_udp_listener():
    """Listen for OPEN_UI / QUIT signals from the floating ROYALTY Orb (<1ms response)."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", wake_hud.SVC_UDP_PORT))
        sock.settimeout(0.8)
    except Exception as exc:
        print(f"[ROYALTY SVC UDP warn] {exc}", flush=True)
        return

    while True:
        try:
            data, addr = sock.recvfrom(512)
            msg = data.decode("utf-8", errors="ignore").strip().upper()
            print(f"[ROYALTY SVC UDP] {msg} from {addr}", flush=True)
            if msg == "OPEN_UI":
                _ensure_server_running()
                threading.Thread(target=lambda: open_royalty_window(fullscreen=True, query_param="awakened=1"), daemon=True).start()
            elif msg == "QUIT":
                if _tray_icon is not None:
                    threading.Thread(target=lambda: _quit_service(_tray_icon, None, source="udp"), daemon=True).start()
                break
        except socket.timeout:
            continue
        except Exception:
            break


def handle_wake_session():
    """Wake the floating silk-ribbon Core (backup hotkey / tray) WITHOUT opening main UI."""
    if not _listen_lock.acquire(blocking=False):
        return
    try:
        _set_tray_tooltip("ROYALTY — Active | Say 'Fall' to stop & hide")
        if not _is_port_open(PORT):
            threading.Thread(target=_ensure_server_running, daemon=True).start()
        if not wake_hud.ping_orb_alive(timeout=0.25):
            _ensure_orb_running(wait_sec=4.5)
        wake_hud.notify_orb_signal("WAKE")
    finally:
        _set_tray_tooltip("ROYALTY — Say 'Arise' to wake, 'Fall' to hide")
        _listen_lock.release()


def trigger_wake_listen():
    threading.Thread(target=handle_wake_session, daemon=True, name="RoyaltyWake").start()


def _hotkey_loop():
    """Lightweight backup hotkeys (Ctrl+Alt+Space / Ctrl+Shift+R) — NO global keyboard keylogger/hook."""
    global _hotkey_thread_id
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    _hotkey_thread_id = kernel32.GetCurrentThreadId()

    hk1 = user32.RegisterHotKey(None, HOTKEY_PRIMARY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_SPACE)
    hk2 = user32.RegisterHotKey(None, HOTKEY_ALT_ID, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_R)
    print(f"[ROYALTY] Backup hotkeys armed (Ctrl+Alt+Space={bool(hk1)}, Ctrl+Shift+R={bool(hk2)})", flush=True)

    msg = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == WM_HOTKEY and msg.wParam in (HOTKEY_PRIMARY_ID, HOTKEY_ALT_ID):
                print("[ROYALTY] Backup hotkey wake received", flush=True)
                trigger_wake_listen()
    finally:
        user32.UnregisterHotKey(None, HOTKEY_PRIMARY_ID)
        user32.UnregisterHotKey(None, HOTKEY_ALT_ID)


def _toggle_startup(icon, item):
    try:
        st = setup_startup.get_status()
        if st["installed"]:
            setup_startup.uninstall()
        else:
            setup_startup.install()
        icon.update_menu()
    except Exception:
        pass


def _quit_service(icon, item, source: str = "tray"):
    global _svc_stopping
    _svc_stopping = True
    msg = f"[ROYALTY {time.strftime('%Y-%m-%d %H:%M:%S')}] _quit_service(source={source})"
    print(msg, flush=True)
    try:
        with open(_LOG_FILE, "a", encoding="utf-8") as lf:
            lf.write(msg + "\n")
    except OSError:
        pass
    wake_hud.notify_orb_signal("QUIT")
    time.sleep(0.05)
    wake_hud.notify_orb_signal("QUIT")
    _stop_server()
    if _hotkey_thread_id:
        try:
            ctypes.windll.user32.PostThreadMessageW(_hotkey_thread_id, WM_QUIT, 0, 0)
        except Exception:
            pass
    try:
        icon.stop()
    except Exception:
        pass


def _acquire_single_instance_mutex():
    """Ensure only one ROYALTY silent background listener runs per user session."""
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\ROYALTY_Assistant_Service_v1")
    ERROR_ALREADY_EXISTS = 183
    if ctypes.windll.kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        return None
    return mutex


def run_service():
    global _tray_icon
    mutex = _acquire_single_instance_mutex()
    if mutex is None:
        # Already armed in background: show the Wake HUD synchronously before exiting
        handle_wake_session()
        return

    _ensure_server_running()
    threading.Thread(target=_hotkey_loop, daemon=True, name="RoyaltyHotkeys").start()
    threading.Thread(target=_svc_udp_listener, daemon=True, name="RoyaltyOrbCtrl").start()
    threading.Thread(target=voice.warmup_connections, daemon=True, name="RoyaltyWarmup").start()
    _ensure_orb_running(wait_sec=2.0)
    threading.Thread(target=_orb_watchdog_loop, daemon=True, name="RoyaltyOrbWatchdog").start()

    voice_menu = pystray.Menu(
        pystray.MenuItem("Neno (Default)", lambda icon, item: wake_hud.notify_orb_signal("VOICE:Neno")),
        pystray.MenuItem("Arlo", lambda icon, item: wake_hud.notify_orb_signal("VOICE:Arlo")),
        pystray.MenuItem("Finn", lambda icon, item: wake_hud.notify_orb_signal("VOICE:Finn")),
        pystray.MenuItem("Gero", lambda icon, item: wake_hud.notify_orb_signal("VOICE:Gero")),
    )
    menu = pystray.Menu(
        pystray.MenuItem('Wake ROYALTY ("Arise")', lambda icon, item: trigger_wake_listen(), default=True),
        pystray.MenuItem("Work in the Shadows (Transparent)", lambda icon, item: wake_hud.notify_orb_signal("SHADOW")),
        pystray.MenuItem("Reveal Core (Full Opacity)", lambda icon, item: wake_hud.notify_orb_signal("REVEAL")),
        pystray.MenuItem('Fall / Hide ("Fall")', lambda icon, item: wake_hud.notify_orb_signal("FALL")),
        pystray.MenuItem("Voice", voice_menu),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Open Main ROYALTY Interface", lambda icon, item: open_royalty_window(fullscreen=True)),
        pystray.MenuItem("Open 127.0.0.1:8000 in Browser", lambda icon, item: webbrowser.open(BASE_URL)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(
            "Server Live (127.0.0.1:8000)",
            _toggle_server,
            checked=lambda item: _is_port_open(PORT),
        ),
        pystray.MenuItem(
            "Run automatically when PC turns on",
            _toggle_startup,
            checked=lambda item: setup_startup.get_status().get("installed", False),
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit ROYALTY (Turn Off All)", lambda icon, item: _quit_service(icon, item, source="tray")),
    )

    _tray_icon = pystray.Icon(
        "ROYALTY",
        create_tray_icon_image(64),
        "ROYALTY — Say 'Arise' to wake, 'Fall' to hide",
        menu=menu,
    )
    _tray_icon.run()


if __name__ == "__main__":
    run_service()
