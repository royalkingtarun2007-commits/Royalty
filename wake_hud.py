"""
wake_hud.py — Always-Live Floating Obsidian & Molten Gold Sphere HUD for ROYALTY.

Design & Behavior:
  - Pure circular 3D-shaded Obsidian Glass Sphere with Molten Gold & Amber Aurora Core
    floating cleanly over the desktop (transparent exterior via Win32 color key).
  - Always live & lightweight: stays in quiet Standby on desktop (waiting for "Arise",
    left-click, "qwertyuiop", or Ctrl+Alt+Space / Ctrl+Shift+R) and launches instantly
    in <10ms over UDP 127.0.0.1:8009 without cold-starting Python.
  - Continuous multi-turn Live voice loop right inside the Sphere: executes desktop,
    WhatsApp, Gmail, outreach, and system tasks via /api/wake_command and speaks aloud.
  - Opens the main ROYALTY browser/app interface ONLY when explicitly commanded
    ("open main interface", "open royalty", "open dashboard", or double-click).
"""

from __future__ import annotations

import ctypes
import io
import json
import math
import os
import queue
import re
import socket
import sys
import threading
import time
import tkinter as tk
import wave
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

PORT = int(os.environ.get("ROYALTY_PORT", "8000"))
BASE_URL = f"http://127.0.0.1:{PORT}"
ORB_UDP_PORT = int(os.environ.get("ROYALTY_ORB_PORT", "8009"))
SVC_UDP_PORT = int(os.environ.get("ROYALTY_SVC_PORT", "8010"))
ORB_POS_FILE = os.path.join(BASE_DIR, "orb_state.json")

TRANSP_HEX = "#010203"
TRANSP_RGB = (1, 2, 3)

WAKE_PROMPT = "Arise. Hey Arise. Arise, open VS Code. Arise, check my mail. All rise."
_ARISE_TOKEN = r"(?:(?:all|a|i)\s+r[iy][sz]e|are\s+eyes|arr?ise|arice|aryse|arize|arais|urise|erise|orise|arrive[sd]?|rize)"

_WAKE_RE = re.compile(
    rf"^\s*(?:(?:hey|ok|okay|yo|hello|royalty)\s+)*{_ARISE_TOKEN}\b[\s,.:;!\-]*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_STANDALONE_RISE_RE = re.compile(
    r"^\s*(?:(?:hey|ok|okay|yo|hello|royalty)\s+)*rise(?:[.,!?\s]+(?!and\b)(.*)|$)",
    re.IGNORECASE | re.DOTALL,
)

_OPEN_UI_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|show|launch|bring\s+up|display)\s+(?:the\s+)?(?:main\s+)?(?:royalty\s+)?(?:main\s+interface|web\s+interface|interface|dashboard|full\s*screen|main\s+window|royalty(?:\s+(?:ui|app|window|interface|dashboard))?)\s*[.!?]*$",
    re.IGNORECASE,
)

_SLEEP_RE = re.compile(
    r"^\s*(?:please\s+)?(?:go\s+to\s+sleep|sleep(?:\s+now)?|stand\s*by|goodbye|bye(?:\s+royalty)?|stop\s+live|end\s+live|close\s+orb|dismiss|that'?s\s+all(?:\s+for\s+now)?)\s*[.!?]*$",
    re.IGNORECASE,
)


def parse_wake_phrase(text: str) -> tuple[bool, str]:
    """Check whether transcript contains wake word 'Arise' and return (awoken, command)."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False, ""
    m = _WAKE_RE.match(cleaned)
    if m:
        return True, (m.group(1) or "").strip()
    m_rise = _STANDALONE_RISE_RE.match(cleaned)
    if m_rise:
        return True, (m_rise.group(1) or "").strip()
    m2 = re.search(rf"\b{_ARISE_TOKEN}\b[\s,.:;!\-]*(.*)$", cleaned, re.IGNORECASE)
    if m2 and len(cleaned[: m2.start()].split()) <= 3:
        return True, (m2.group(1) or "").strip()
    return False, ""


def parse_open_ui_phrase(text: str) -> bool:
    """Return True only when user explicitly commands opening the main ROYALTY UI/dashboard."""
    return bool(_OPEN_UI_RE.match((text or "").strip()))


def parse_sleep_phrase(text: str) -> bool:
    """Return True when user tells the active Orb to return to quiet Standby."""
    return bool(_SLEEP_RE.match((text or "").strip()))


def _highpass_i16_chunk(arr_i16, state: list[float], sample_rate: int = 16000, cutoff_hz: float = 85.0):
    """Apply continuous 1st-order high-pass filter across chunks to reject <85Hz fan rumble."""
    import numpy as np

    if len(arr_i16) == 0:
        return arr_i16.astype(np.float32)
    alpha = 1.0 / (1.0 + (2.0 * math.pi * cutoff_hz / float(sample_rate)))
    x = arr_i16.astype(np.float32)
    y = np.empty_like(x)
    px, py = state[0], state[1]
    for i in range(len(x)):
        xi = float(x[i])
        yi = alpha * (py + xi - px)
        y[i] = yi
        px, py = xi, yi
    state[0], state[1] = px, py
    return y


def play_chime(kind: str = "wake"):
    """Play a soft subtle chime asynchronously without blocking UI render."""
    def _beep():
        try:
            import winsound

            if kind == "wake":
                winsound.Beep(784, 38)
                winsound.Beep(1046, 55)
            else:
                winsound.Beep(620, 38)
        except Exception:
            pass

    threading.Thread(target=_beep, daemon=True).start()


def _send_svc_signal(msg: str):
    """Notify persistent royalty_service.py over localhost UDP (<1ms), falling back cleanly."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.3)
        sock.sendto(msg.encode("utf-8"), ("127.0.0.1", SVC_UDP_PORT))
        sock.close()
        return True
    except Exception:
        return False


def notify_orb_signal(msg: str) -> bool:
    """Send a control command ('WAKE', 'SHOW', 'HIDE', 'QUIT') to the running Orb daemon."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.25)
        sock.sendto(msg.encode("utf-8"), ("127.0.0.1", ORB_UDP_PORT))
        sock.close()
        return True
    except Exception:
        return False


def _render_sphere_rgba(size: int, state: str, frame_idx: int, total_frames: int):
    """Render one crisp 3D-shaded Dark Obsidian Glass + Molten Gold Sphere frame (calm breathing, zero spin)."""
    import numpy as np
    from PIL import Image

    ang = (frame_idx / float(max(1, total_frames))) * math.tau
    breathe = 0.5 + 0.5 * math.sin(ang)  # smooth 0..1 breathing cycle
    ss = size * 2
    cy, cx = np.ogrid[0:ss, 0:ss]
    half = ss * 0.5
    rad = ss * 0.44
    nx = (cx - half) / rad
    ny = (cy - half) / rad
    r2 = nx * nx + ny * ny
    r = np.sqrt(np.maximum(0.0, r2))

    # Deep dark obsidian glass sphere (matches reference composition in ROYALTY obsidian & gold)
    bg_r = np.full((ss, ss), 4.0, dtype=np.float32) + 4.0 * np.clip(r2, 0.0, 1.0)
    bg_g = np.full((ss, ss), 6.0, dtype=np.float32) + 5.0 * np.clip(r2, 0.0, 1.0)
    bg_b = np.full((ss, ss), 11.0, dtype=np.float32) + 9.0 * np.clip(r2, 0.0, 1.0)

    # Calm anchored lower-hemisphere aurora (subtle horizontal drift & gentle breathe, NO circular spinning)
    if state == "standby":
        c1x, c1y = -0.10 + 0.03 * math.sin(ang), 0.50 - 0.02 * breathe
        c2x, c2y = 0.16 - 0.03 * math.sin(ang), 0.44
        col1 = (218.0, 156.0, 48.0, 0.64 + 0.14 * breathe)   # Calm Molten Gold
        col2 = (158.0, 86.0, 24.0, 0.48 + 0.10 * breathe)    # Warm Bronze
        rim_rgb = (182, 140, 58)
        rim_boost = 0.08 + 0.03 * breathe
    elif state == "listening":
        c1x, c1y = 0.04 * math.sin(ang), 0.42 - 0.04 * breathe
        c2x, c2y = -0.12, 0.48
        col1 = (250.0, 206.0, 96.0, 0.82 + 0.18 * breathe)   # Radiant Champagne Gold
        col2 = (218.0, 128.0, 34.0, 0.66 + 0.12 * breathe)   # Solar Amber
        rim_rgb = (242, 198, 102)
        rim_boost = 0.22 + 0.06 * breathe
    elif state == "busy":
        c1x, c1y = 0.14 * math.sin(ang), 0.34
        c2x, c2y = -0.14 * math.sin(ang), 0.38
        col1 = (244.0, 192.0, 82.0, 0.78 + 0.16 * breathe)   # Liquid Gold Shimmer
        col2 = (156.0, 94.0, 212.0, 0.52 + 0.10 * breathe)   # Subtle Cosmic Violet
        rim_rgb = (224, 178, 96)
        rim_boost = 0.20 + 0.06 * breathe
    else:  # speaking
        c1x, c1y = 0.05 * math.sin(ang), 0.40 - 0.03 * breathe
        c2x, c2y = -0.10, 0.34
        col1 = (252.0, 218.0, 126.0, 0.80 + 0.20 * breathe)
        col2 = (88.0, 204.0, 158.0, 0.48 + 0.12 * breathe)   # Champagne Gold + Biolume Emerald
        rim_rgb = (240, 210, 118)
        rim_boost = 0.20 + 0.08 * breathe

    g1 = np.exp(-(((nx - c1x) ** 2 + (ny - c1y) ** 2) * 2.2)) * col1[3]
    g2 = np.exp(-(((nx - c2x) ** 2 + (ny - c2y) ** 2) * 1.9)) * col2[3]

    # Subtle curved upper dome glass highlight + silky edge falloff
    spec = np.exp(-(((nx + 0.10) ** 2) * 2.0 + ((ny + 0.62) ** 2) * 14.0)) * 0.13
    rim = np.exp(-(((r - 0.94) ** 2) * 240.0)) * rim_boost

    out_r = np.clip(bg_r + g1 * col1[0] + g2 * col2[0] + spec * 255.0 + rim * rim_rgb[0], 4, 255)
    out_g = np.clip(bg_g + g1 * col1[1] + g2 * col2[1] + spec * 248.0 + rim * rim_rgb[1], 4, 255)
    out_b = np.clip(bg_b + g1 * col1[2] + g2 * col2[2] + spec * 224.0 + rim * rim_rgb[2], 5, 255)

    rgb = np.stack([out_r, out_g, out_b], axis=2).astype(np.uint8)
    im = Image.fromarray(rgb, mode="RGB").resize((size, size), Image.Resampling.LANCZOS)
    arr = np.array(im, dtype=np.uint8)
    sy, sx = np.ogrid[0:size, 0:size]
    shalf = size * 0.5
    srad = size * 0.438
    sr = np.sqrt(((sx - shalf) / srad) ** 2 + ((sy - shalf) / srad) ** 2)
    ext = sr > 1.00
    arr[ext] = TRANSP_RGB
    coll = (~ext) & (arr[..., 0] == 1) & (arr[..., 1] == 2) & (arr[..., 2] == 3)
    arr[coll] = (4, 6, 11)
    return Image.fromarray(arr, mode="RGB")


def _build_orb_sprite_bank(size: int = 128) -> dict[str, list]:
    """Pre-bake 24-frame smooth breathing plasma loops for every orb state once at startup."""
    from PIL import ImageTk

    bank = {}
    for st_name in ("standby", "listening", "busy", "speaking"):
        frames = []
        n_frames = 24
        for i in range(n_frames):
            pil_im = _render_sphere_rgba(size, st_name, i, n_frames)
            frames.append(ImageTk.PhotoImage(pil_im))
        bank[st_name] = frames
    return bank


def _build_glow_orb(size: int, rgb: tuple[int, int, int]):
    """Kept for backward compatibility with headless visual tests."""
    from PIL import Image, ImageDraw, ImageFilter

    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    r, g, b = rgb
    steps = 16
    cx = cy = size / 2.0
    for i in range(steps, 0, -1):
        frac = i / steps
        rad = frac * (size * 0.46)
        alpha = int(18 * (1.0 - frac) ** 1.9 + 2)
        dr.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=(r, g, b, alpha))
    return im.filter(ImageFilter.GaussianBlur(radius=max(2, size // 10)))


def _prewarm_orb_audio():
    """Pre-cache quick spoken confirmations into voice cache so Orb replies instantaneously."""
    try:
        import voice

        voice._stt_session()
        vname = getattr(voice, "EDGE_VOICE", "en-US-BrianNeural")
        rate = getattr(voice, "EDGE_RATE", "+4%")
        for phrase in ("At your command.", "Standing by.", "Opening the main ROYALTY interface."):
            key = (vname, rate, phrase)
            with voice._GREET_LOCK:
                has_it = key in voice._GREET_CACHE
            if not has_it:
                data = voice.synthesize_edge_sync(phrase, vname, rate)
                if data:
                    with voice._GREET_LOCK:
                        voice._GREET_CACHE[key] = data
    except Exception:
        pass


def _speak_fast_cached(phrase: str):
    """Speak pre-cached short phrase cleanly, falling back to voice.speak if uncached."""
    try:
        import voice

        vname = getattr(voice, "EDGE_VOICE", "en-US-BrianNeural")
        rate = getattr(voice, "EDGE_RATE", "+4%")
        key = (vname, rate, phrase)
        with voice._GREET_LOCK:
            cached = voice._GREET_CACHE.get(key)
        if cached and hasattr(voice, "_play_mp3_bytes"):
            voice._play_mp3_bytes(cached)
            return
        voice.speak(phrase, smart_rewrite=False)
    except Exception:
        pass


_NOISE_HALLUCINATIONS = {
    "thank you", "thank you.", "thanks for watching", "thanks for watching.",
    "you", "you.", "bye", "bye.", "okay", "ok", "oh", "um", "uh", "hmm",
    "...", ".", ",", "subtitles by", "amara.org",
}


def _is_noise_transcript(text: str) -> bool:
    low = re.sub(r"\s+", " ", (text or "").strip().lower())
    bare = re.sub(r"[.!?,;:]+$", "", low).strip()
    if len(bare) < 3 or low in _NOISE_HALLUCINATIONS or bare in _NOISE_HALLUCINATIONS:
        return True
    if not any(c.isalpha() for c in low):
        return True
    return False


class RoyaltyOrbHUD:
    """Always-Live Floating Circular Obsidian & Molten Gold Sphere HUD."""

    ORB_SIZE = 132

    def __init__(self):
        self.events: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.speaking_ev = threading.Event()
        self.wake_trigger_ev = threading.Event()
        self.active_mode = False
        self.passive_arise = False  # Strict deliberate wake by default (click / qwertyuiop / hotkey) — no accidental room-noise triggers
        self.orb_visible = True
        self.orb_state = "standby"  # standby | listening | busy | speaking
        self.frame_idx = 0
        self.tick_acc = 0
        self.audio_level = 0.0
        self.active_until = 0.0
        self._pending_cmd = ""
        self._caption_hide_at = 0.0
        self._drag_origin = None
        self._drag_moved = False

        self.root = tk.Tk()
        self.root.title("ROYALTY Orb")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        try:
            self.root.attributes("-transparentcolor", TRANSP_HEX)
        except Exception:
            pass
        self.root.configure(bg=TRANSP_HEX)

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x, y = self._load_pos(sw, sh)
        self.root.geometry(f"{self.ORB_SIZE}x{self.ORB_SIZE}+{x}+{y}")

        self.canvas = tk.Canvas(
            self.root, width=self.ORB_SIZE, height=self.ORB_SIZE, bg=TRANSP_HEX, highlightthickness=0, cursor="hand2"
        )
        self.canvas.pack()

        self._sprites = _build_orb_sprite_bank(self.ORB_SIZE)
        self._img_item = self.canvas.create_image(
            self.ORB_SIZE // 2, self.ORB_SIZE // 2, image=self._sprites["standby"][0]
        )

        # Compact floating pill shown briefly ONLY during active turns / hover (hidden in quiet Standby)
        self.pill_win = tk.Toplevel(self.root)
        self.pill_win.overrideredirect(True)
        self.pill_win.attributes("-topmost", True)
        try:
            self.pill_win.attributes("-alpha", 0.94)
        except Exception:
            pass
        self.pill_win.configure(bg="#A88642")
        self._pill_lbl = tk.Label(
            self.pill_win, text="", bg="#070910", fg="#F5E7C4",
            font=("Segoe UI", 9, "bold"), padx=11, pady=5, wraplength=260,
        )
        self._pill_lbl.pack(padx=1, pady=1)
        self.pill_win.withdraw()

        # Right-click Obsidian context menu
        self.menu = tk.Menu(self.root, tearoff=0, bg="#0B0E18", fg="#F2E7CC", activebackground="#1E2438", activeforeground="#FFD87D", bd=0)
        self.menu.add_command(label="Activate Live Chat ('Arise')", command=self.trigger_active_wake)
        self.menu.add_command(label="Open Main ROYALTY Interface", command=self._open_main_ui)
        self.menu.add_separator()
        self.menu.add_command(label="Toggle Hands-Free 'Arise' Wake", command=self._toggle_passive)
        self.menu.add_command(label="Go to Quiet Standby", command=self._enter_standby)
        self.menu.add_command(label="Hide Orb (Summon via qwertyuiop)", command=self._hide_orb)
        self.menu.add_separator()
        self.menu.add_command(label="Quit ROYALTY", command=self._quit_all)

        # Bind mouse & keyboard gestures cleanly
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Double-Button-1>", lambda _e: self._open_main_ui())
        self.canvas.bind("<Button-3>", self._on_right_click)
        self.canvas.bind("<Enter>", lambda _e: self._show_caption("ROYALTY · Click or say 'Arise'", 2.0) if not self.active_mode else None)
        self.root.bind("<Escape>", lambda _e: self._enter_standby())

    def _load_pos(self, sw: int, sh: int) -> tuple[int, int]:
        default_x = max(20, sw - self.ORB_SIZE - 42)
        default_y = max(20, sh - self.ORB_SIZE - 78)
        try:
            if os.path.isfile(ORB_POS_FILE):
                with open(ORB_POS_FILE, "r", encoding="utf-8") as f:
                    d = json.load(f)
                x = max(8, min(sw - self.ORB_SIZE - 8, int(d.get("x", default_x))))
                y = max(8, min(sh - self.ORB_SIZE - 40, int(d.get("y", default_y))))
                return x, y
        except Exception:
            pass
        return default_x, default_y

    def _save_pos(self):
        try:
            with open(ORB_POS_FILE, "w", encoding="utf-8") as f:
                json.dump({"x": self.root.winfo_x(), "y": self.root.winfo_y()}, f)
        except Exception:
            pass

    def _on_press(self, ev):
        self._drag_origin = (ev.x_root, ev.y_root, self.root.winfo_x(), self.root.winfo_y())
        self._drag_moved = False

    def _on_drag(self, ev):
        if not self._drag_origin:
            return
        dx = ev.x_root - self._drag_origin[0]
        dy = ev.y_root - self._drag_origin[1]
        if abs(dx) > 4 or abs(dy) > 4:
            self._drag_moved = True
        nx = self._drag_origin[2] + dx
        ny = self._drag_origin[3] + dy
        self.root.geometry(f"+{nx}+{ny}")
        self._reposition_pill()

    def _on_release(self, _ev):
        if self._drag_moved:
            self._save_pos()
            self._drag_origin = None
            return
        self._drag_origin = None
        if self.active_mode:
            if self.orb_state == "speaking":
                try:
                    import voice
                    voice.stop_speaking()
                except Exception:
                    pass
            else:
                self._enter_standby()
        else:
            self.trigger_active_wake()

    def _on_right_click(self, ev):
        try:
            self.menu.tk_popup(ev.x_root, ev.y_root)
        finally:
            self.menu.grab_release()

    def _reposition_pill(self):
        if not self.pill_win.winfo_viewable():
            return
        self.pill_win.update_idletasks()
        pw = self.pill_win.winfo_reqwidth()
        ph = self.pill_win.winfo_reqheight()
        ox = self.root.winfo_x() + (self.ORB_SIZE - pw) // 2
        oy = self.root.winfo_y() - ph - 8
        sw = self.root.winfo_screenwidth()
        ox = max(10, min(sw - pw - 10, ox))
        if oy < 10:
            oy = self.root.winfo_y() + self.ORB_SIZE + 8
        self.pill_win.geometry(f"+{ox}+{oy}")

    def _show_caption(self, text: str, duration_s: float = 3.2):
        if not text or not self.orb_visible:
            self.pill_win.withdraw()
            return
        self._pill_lbl.config(text=text[:90])
        self.pill_win.deiconify()
        self._reposition_pill()
        self._caption_hide_at = (time.monotonic() + duration_s) if duration_s > 0 else 0.0

    def trigger_active_wake(self, pre_cmd: str = ""):
        """Instantly awaken the floating Orb into Active Live conversation without opening main UI."""
        self.events.put(("wake_now", pre_cmd))

    def _enter_standby(self):
        self.active_mode = False
        self.orb_state = "standby"
        self.pill_win.withdraw()

    def _toggle_passive(self):
        self.passive_arise = not self.passive_arise
        self._show_caption(f"Hands-free 'Arise' {'ON' if self.passive_arise else 'OFF'}", 2.2)

    def _hide_orb(self):
        self.orb_visible = False
        self.active_mode = False
        self.orb_state = "standby"
        self.pill_win.withdraw()
        self.root.withdraw()

    def _show_orb(self):
        self.orb_visible = True
        self.root.deiconify()
        self.root.lift()

    def _open_main_ui(self):
        self._show_caption("Opening main ROYALTY interface...", 2.2)
        if not _send_svc_signal("OPEN_UI"):
            webbrowser.open(BASE_URL)
        self._enter_standby()

    def _quit_all(self):
        self.stop_event.set()
        _send_svc_signal("QUIT")
        try:
            self.root.destroy()
        except Exception:
            pass

    def _udp_listener(self):
        """Listen on 127.0.0.1:8009 for sub-10ms WAKE / SHOW / HIDE signals from hotkey hook."""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", ORB_UDP_PORT))
            sock.settimeout(0.5)
        except Exception as exc:
            print(f"[ROYALTY Orb UDP warn] {exc}", flush=True)
            return

        while not self.stop_event.is_set():
            try:
                data, _ = sock.recvfrom(1024)
                msg = data.decode("utf-8", errors="ignore").strip().upper()
                if msg == "WAKE":
                    self.events.put(("wake_now", ""))
                elif msg == "SHOW":
                    self.events.put(("show", ""))
                elif msg == "HIDE":
                    self.events.put(("hide", ""))
                elif msg == "TOGGLE_SHOW":
                    self.events.put(("toggle_show", ""))
                elif msg == "QUIT":
                    self.events.put(("quit", ""))
                    break
            except socket.timeout:
                continue
            except Exception:
                break
        try:
            sock.close()
        except Exception:
            pass

    def _speak_with_orb(self, text: str, cached_only: bool = False):
        self.speaking_ev.set()
        self.events.put(("state", "speaking"))
        self.events.put(("caption", (text[:86], 0.0)))
        try:
            if cached_only:
                _speak_fast_cached(text)
            else:
                import voice
                voice.speak(text, smart_rewrite=False)
        except Exception:
            pass
        finally:
            time.sleep(0.24)  # brief reverb tail guard before re-opening mic
            self.speaking_ev.clear()
            if self.active_mode and not self.stop_event.is_set():
                self.events.put(("state", "listening"))

    def _execute_command_async(self, cmd_text: str):
        """Run spoken command directly via /api/wake_command (no main UI opened unless requested)."""
        clean = (cmd_text or "").strip()
        if not clean or _is_noise_transcript(clean):
            if self.active_mode:
                self.events.put(("state", "listening"))
                self.events.put(("caption", ("Didn't catch that — speak clearly...", 2.5)))
            return
        # Strip accidental leading 'Arise' if user repeated it inside active mode
        aw, stripped = parse_wake_phrase(clean)
        if aw and stripped:
            clean = stripped
        elif aw and not stripped:
            self.events.put(("state", "listening"))
            self.events.put(("caption", ("Yes — go ahead...", 2.5)))
            return

        if parse_sleep_phrase(clean):
            self._speak_with_orb("Standing by.", cached_only=True)
            self.events.put(("standby", ""))
            return
        if parse_open_ui_phrase(clean):
            self._speak_with_orb("Opening the main ROYALTY interface.", cached_only=True)
            self.events.put(("open_ui", ""))
            return

        self.events.put(("state", "busy"))
        self.events.put(("caption", (f"Working: {clean[:54]}...", 0.0)))
        try:
            import requests

            r = requests.post(
                f"{BASE_URL}/api/wake_command",
                json={"message": clean},
                timeout=60,
            )
            data = r.json() if r.ok else {}
            answer = (data.get("answer") or "").strip()
            if not answer:
                answer = "I couldn't process that command clearly."
        except Exception as exc:
            answer = f"I hit a local connection snag: {str(exc)[:60]}"

        self._speak_with_orb(answer, cached_only=False)
        if self.active_mode and not self.stop_event.is_set():
            self.active_until = time.monotonic() + 18.0
            self.events.put(("state", "listening"))
            self.events.put(("caption", ("Listening... (say 'go to sleep' when done)", 3.0)))

    def _audio_worker(self):
        """Single low-CPU 16kHz input stream powering both passive 'Arise' wake & low-latency Active Live."""
        try:
            import numpy as np
            import sounddevice as sd
            import voice
        except Exception as exc:
            self.events.put(("caption", (f"Mic offline ({str(exc)[:30]})", 4.0)))
            return

        _prewarm_orb_audio()
        sample_rate = 16000
        chunk_ms = 60
        chunk_frames = int(sample_rate * chunk_ms / 1000)
        hp_state = [0.0, 0.0]
        noise_floor = 65.0
        cal_count = 0

        pre_chunks = []
        speech_chunks = []
        in_speech = False
        hits = 0
        quiet = 0
        last_passive_check = 0.0

        while not self.stop_event.is_set():
            try:
                with sd.InputStream(
                    samplerate=sample_rate, channels=1, dtype="int16", blocksize=chunk_frames
                ) as stream:
                    while not self.stop_event.is_set():
                        data, _ = stream.read(chunk_frames)
                        if self.speaking_ev.is_set():
                            in_speech = False
                            speech_chunks.clear()
                            pre_chunks.clear()
                            hits = 0
                            quiet = 0
                            continue

                        if self.active_mode and self.active_until and time.monotonic() > self.active_until:
                            self.events.put(("standby", ""))

                        # Skip mic transcription work when standby AND passive wake paused
                        if (not self.active_mode) and (not self.passive_arise):
                            in_speech = False
                            speech_chunks.clear()
                            time.sleep(0.05)
                            continue

                        arr = data.reshape(-1).copy()
                        hp = _highpass_i16_chunk(arr, hp_state, sample_rate=sample_rate)
                        rms = float(np.sqrt(np.mean(hp ** 2)))
                        self.audio_level = min(1.0, max(0.0, (rms - noise_floor * 0.7) / 1000.0))

                        if cal_count < 3:
                            cal_count += 1
                            noise_floor = max(32.0, min(150.0, rms if cal_count == 1 else (noise_floor * 0.7 + rms * 0.3)))
                            continue

                        # Tighter gate in Standby so background chatter doesn't ping Groq; responsive gate in Active Live
                        mult = 1.85 if self.active_mode else 2.35
                        floor_min = 62.0 if self.active_mode else 125.0
                        thresh = max(floor_min, min(360.0, noise_floor * mult))
                        hold = thresh * 0.64

                        if not in_speech:
                            pre_chunks.append(arr)
                            if len(pre_chunks) > 5:
                                pre_chunks.pop(0)
                            if rms >= thresh * 1.35:
                                hits += 2
                            elif rms >= thresh:
                                hits += 1
                            else:
                                hits = 0
                                noise_floor = max(32.0, min(150.0, noise_floor * 0.92 + rms * 0.08))
                            if hits >= 2:
                                in_speech = True
                                quiet = 0
                                speech_chunks = list(pre_chunks)
                                pre_chunks.clear()
                                if self.active_mode:
                                    self.active_until = time.monotonic() + 35.0
                        else:
                            speech_chunks.append(arr)
                            if rms >= hold:
                                quiet = 0
                            else:
                                quiet += 1
                            max_clip_chunks = int((9.0 if self.active_mode else 2.6) * 1000 / chunk_ms)
                            end_sil = 6 if self.active_mode else 5  # ~360ms crisp turn end!
                            if quiet >= end_sil or len(speech_chunks) >= max_clip_chunks:
                                pcm = np.concatenate(speech_chunks)
                                speech_chunks.clear()
                                in_speech = False
                                hits = 0
                                quiet = 0

                                now = time.monotonic()
                                if not self.active_mode and (now - last_passive_check) < 1.3:
                                    continue

                                buf = io.BytesIO()
                                with wave.open(buf, "wb") as wf:
                                    wf.setnchannels(1)
                                    wf.setsampwidth(2)
                                    wf.setframerate(sample_rate)
                                    wf.writeframes(pcm.tobytes())
                                norm_wav, secs, peak_rms = voice.active_rms_and_normalize_bytes(buf.getvalue(), trim_silence=True)
                                min_rms = 95.0 if self.active_mode else 135.0
                                if secs < 0.25 or peak_rms < min_rms:
                                    continue

                                if not self.active_mode:
                                    last_passive_check = now
                                    try:
                                        txt, _, _ = voice.transcribe_bytes(norm_wav, prompt=WAKE_PROMPT, wake_mode=True)
                                    except Exception:
                                        continue
                                    awoken, cmd = parse_wake_phrase(txt)
                                    if awoken:
                                        self.events.put(("wake_now", cmd))
                                else:
                                    self.events.put(("state", "busy"))
                                    self.events.put(("caption", ("Understanding...", 0.0)))
                                    try:
                                        txt, _, _ = voice.transcribe_bytes(norm_wav, prompt=voice.HINT, wake_mode=False)
                                    except Exception:
                                        txt = ""
                                    txt = (txt or "").strip()
                                    if txt:
                                        self._execute_command_async(txt)
                                        try:
                                            avail = getattr(stream, "read_available", 0)
                                            if avail > 0:
                                                stream.read(min(avail, sample_rate * 2))
                                        except Exception:
                                            pass
                                    elif self.active_mode:
                                        self.events.put(("state", "listening"))
                                        self.events.put(("caption", ("Listening...", 2.5)))
            except Exception:
                time.sleep(1.0)

    def _tick(self):
        while not self.events.empty():
            ev, val = self.events.get_nowait()
            if ev == "wake_now":
                if not self.orb_visible:
                    self._show_orb()
                cmd = str(val or "").strip()
                self.active_mode = True
                self.active_until = time.monotonic() + 35.0
                play_chime("wake")
                if cmd:
                    threading.Thread(target=self._execute_command_async, args=(cmd,), daemon=True).start()
                else:
                    self.orb_state = "listening"
                    self._show_caption("At your command — Listening...", 3.5)
                    threading.Thread(target=lambda: self._speak_with_orb("At your command.", cached_only=True), daemon=True).start()
            elif ev == "standby":
                self._enter_standby()
            elif ev == "state":
                self.orb_state = str(val)
            elif ev == "caption":
                txt, dur = val
                self._show_caption(txt, dur)
            elif ev == "show":
                self._show_orb()
            elif ev == "hide":
                self._hide_orb()
            elif ev == "toggle_show":
                if self.orb_visible:
                    self._hide_orb()
                else:
                    self._show_orb()
            elif ev == "open_ui":
                self._open_main_ui()
            elif ev == "quit":
                try:
                    self.root.destroy()
                except Exception:
                    pass
                return

        if self._caption_hide_at and time.monotonic() >= self._caption_hide_at and self.orb_state == "standby":
            self._caption_hide_at = 0.0
            self.pill_win.withdraw()

        if self.orb_visible:
            # Smooth calm breathing animation (zero jarring spinning!)
            stride = 3 if self.orb_state == "standby" else 2
            self.tick_acc += 1
            if self.tick_acc >= stride:
                self.tick_acc = 0
                frames = self._sprites.get(self.orb_state) or self._sprites["standby"]
                self.frame_idx = (self.frame_idx + 1) % len(frames)
                self.canvas.itemconfig(self._img_item, image=frames[self.frame_idx])

        if not self.stop_event.is_set():
            self.root.after(33, self._tick)

    def run(self):
        threading.Thread(target=self._udp_listener, daemon=True, name="OrbUDP").start()
        threading.Thread(target=self._audio_worker, daemon=True, name="OrbAudio").start()
        self.root.after(33, self._tick)
        self.root.mainloop()
        self.stop_event.set()


# Alias preserved for any external imports
WakeHUD = RoyaltyOrbHUD


if __name__ == "__main__":
    if "--headless-test" in sys.argv:
        assert parse_wake_phrase("Arise") == (True, "")
        assert parse_wake_phrase("Arise open VS Code") == (True, "open VS Code")
        assert parse_wake_phrase("hello world") == (False, "")
        assert parse_open_ui_phrase("open main interface") is True
        assert parse_open_ui_phrase("open royalty") is True
        assert parse_open_ui_phrase("open youtube") is False
        assert parse_sleep_phrase("go to sleep") is True
        assert parse_sleep_phrase("check my emails") is False
        orb = _render_sphere_rgba(128, "standby", 0, 12)
        assert orb.size == (128, 128)
        g_orb = _build_glow_orb(64, (223, 185, 110))
        assert g_orb.size == (64, 64)
        print(json.dumps({"hud_module": "ok"}))
        sys.exit(0)
    RoyaltyOrbHUD().run()
