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

# Always mirror stdout/stderr to wake_hud.log when running headless/windowless (pythonw.exe or DEVNULL)
_HUD_LOG_FILE = os.path.join(BASE_DIR, "wake_hud.log")
try:
    if sys.stdout is None or sys.stderr is None or os.path.basename(sys.executable).lower().startswith("pythonw"):
        if os.path.exists(_HUD_LOG_FILE) and os.path.getsize(_HUD_LOG_FILE) > 512_000:
            os.remove(_HUD_LOG_FILE)
        _hud_stream = open(_HUD_LOG_FILE, "a", encoding="utf-8", buffering=1)
        sys.stdout = _hud_stream
        sys.stderr = _hud_stream
except OSError:
    pass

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


def ping_orb_alive(timeout: float = 0.25) -> bool:
    """Verify the floating Core HUD UDP listener is genuinely alive and responsive."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        sock.sendto(b"PING", ("127.0.0.1", ORB_UDP_PORT))
        resp, _ = sock.recvfrom(64)
        sock.close()
        return resp.strip().upper() == b"PONG"
    except Exception:
        return False


def _render_sphere_rgba(size: int, state: str, frame_idx: int, total_frames: int):
    """Render one crisp 32-bit RGBA holographic Obsidian & Molten Gold Core frame (fast analytical AA)."""
    import numpy as np
    from PIL import Image

    t = (frame_idx / float(max(1, total_frames))) * math.tau
    breathe = 0.5 + 0.5 * math.sin(t)
    cy, cx = np.ogrid[0:size, 0:size]
    half = size * 0.5
    core_rad = size * 0.255
    dx = (cx - half).astype(np.float32)
    dy = (cy - half).astype(np.float32)
    nx = dx / core_rad
    ny = dy / core_rad
    r2 = nx * nx + ny * ny
    r = np.sqrt(np.maximum(0.0, r2))
    theta = np.arctan2(dy, dx)

    if state == "standby":
        c1, c2 = (232.0, 174.0, 58.0), (168.0, 92.0, 26.0)
        ring_col = (240.0, 194.0, 88.0)
        core_glow = 0.58 + 0.16 * breathe
        aura_strength = 0.34 + 0.10 * breathe
        ring_speed1, ring_speed2 = 1.0, -1.0
        pulse_wave = 0.0
    elif state == "listening":
        c1, c2 = (255.0, 214.0, 106.0), (242.0, 138.0, 36.0)
        ring_col = (255.0, 226.0, 128.0)
        core_glow = 0.88 + 0.22 * breathe
        aura_strength = 0.56 + 0.18 * breathe
        ring_speed1, ring_speed2 = 2.0, -2.0
        pulse_wave = 1.0
    elif state == "busy":
        c1, c2 = (255.0, 202.0, 92.0), (166.0, 104.0, 238.0)
        ring_col = (235.0, 186.0, 255.0)
        core_glow = 0.84 + 0.20 * math.sin(t * 2.0)
        aura_strength = 0.54 + 0.14 * math.sin(t * 2.0)
        ring_speed1, ring_speed2 = 3.0, -3.0
        pulse_wave = 0.65
    else:  # speaking
        c1, c2 = (255.0, 224.0, 132.0), (88.0, 216.0, 168.0)
        ring_col = (146.0, 240.0, 196.0)
        core_glow = 0.90 + 0.24 * math.sin(t * 2.0)
        aura_strength = 0.58 + 0.18 * math.sin(t * 2.0)
        ring_speed1, ring_speed2 = 2.0, -2.0
        pulse_wave = 1.15

    out_r = np.zeros((size, size), dtype=np.float32)
    out_g = np.zeros((size, size), dtype=np.float32)
    out_b = np.zeros((size, size), dtype=np.float32)
    out_a = np.zeros((size, size), dtype=np.float32)

    # 1. Soft volumetric outer aura bloom
    edge_fade = np.clip((1.92 - r) / 0.55, 0.0, 1.0)
    aura = np.exp(-np.maximum(0.0, r - 0.82) ** 2 * 3.6) * aura_strength * edge_fade
    out_r += aura * c1[0] * 0.78
    out_g += aura * c1[1] * 0.68
    out_b += aura * c1[2] * 0.45
    out_a += aura * 165.0

    # 2. Expanding sonar ripples
    if pulse_wave > 0.0:
        for ph_off in (0.0, 0.5):
            phase = ((frame_idx / float(max(1, total_frames))) + ph_off) % 1.0
            rp = 1.02 + phase * 0.78
            fade = (1.0 - phase) ** 1.45
            ripple = np.exp(-((r - rp) ** 2) * 320.0) * fade * 0.55 * pulse_wave
            out_r += ripple * ring_col[0]
            out_g += ripple * ring_col[1]
            out_b += ripple * ring_col[2]
            out_a += ripple * 190.0

    # 3. Dual counter-rotating segmented holographic orbital rings
    a1 = (theta - t * ring_speed1) % math.tau
    seg1 = (np.sin(a1 * 3.0) > -0.15).astype(np.float32)
    tip1 = np.clip(np.cos(a1 * 3.0 - 0.6), 0.0, 1.0) ** 3 * 0.6
    ring1 = (np.exp(-((r - 1.23) ** 2) * 900.0) * 0.85 + np.exp(-((r - 1.23) ** 2) * 190.0) * 0.25) * seg1 * (0.65 + tip1)

    a2 = (theta - t * ring_speed2) % math.tau
    seg2 = (np.sin(a2 * 2.0) > 0.05).astype(np.float32)
    ring2 = (np.exp(-((r - 1.42) ** 2) * 1100.0) * 0.75 + np.exp(-((r - 1.42) ** 2) * 220.0) * 0.20) * seg2
    rings = np.clip(ring1 + ring2, 0.0, 1.2)
    out_r += rings * ring_col[0]
    out_g += rings * ring_col[1]
    out_b += rings * ring_col[2]
    out_a += rings * 210.0

    # 4. Orbiting golden stardust particles (localized bounding slices -> 30x faster!)
    pr_rad = 9
    for p_i in range(14):
        orb_r = 1.15 + 0.46 * ((p_i * 0.37) % 1.0)
        spd = (1 if p_i % 2 == 0 else -1) * (1.0 + (p_i % 3))
        ang_p = p_i * (math.tau / 14.0) + t * spd
        pcx = half + orb_r * core_rad * math.cos(ang_p)
        pcy = half + orb_r * core_rad * math.sin(ang_p)
        x0, x1 = max(0, int(pcx) - pr_rad), min(size, int(pcx) + pr_rad + 1)
        y0, y1 = max(0, int(pcy) - pr_rad), min(size, int(pcy) + pr_rad + 1)
        if x1 <= x0 or y1 <= y0:
            continue
        pnx = (np.arange(x0, x1, dtype=np.float32)[None, :] - pcx) / core_rad
        pny = (np.arange(y0, y1, dtype=np.float32)[:, None] - pcy) / core_rad
        twinkle = 0.55 + 0.45 * math.sin(t * 2.0 + p_i * 1.7)
        pt = np.exp(-(pnx * pnx + pny * pny) * 340.0) * twinkle
        out_r[y0:y1, x0:x1] += pt * 255.0
        out_g[y0:y1, x0:x1] += pt * 232.0
        out_b[y0:y1, x0:x1] += pt * 165.0
        out_a[y0:y1, x0:x1] += pt * 235.0

    # 5. Deep 3D Obsidian Glass Sphere Core with smooth analytical anti-aliasing
    core_mask = np.clip((1.015 - r) / 0.042, 0.0, 1.0)
    w1 = 0.5 + 0.5 * np.sin(nx * 3.1 + t + np.cos(ny * 2.6 - t))
    w2 = 0.5 + 0.5 * np.cos(ny * 3.4 - t + nx * 1.8)
    plasma = np.exp(-r2 * 1.55) * (0.45 + 0.55 * w1 * w2) * core_glow
    heart = np.exp(-r2 * 5.2) * (0.45 + 0.25 * breathe)
    fresnel = np.exp(-((r - 0.94) ** 2) * 240.0) * (0.55 + 0.25 * breathe)
    spec = np.exp(-(((nx + 0.24) ** 2) * 3.2 + ((ny + 0.48) ** 2) * 11.0)) * 0.26

    sph_r = 7.0 + 10.0 * r2 + plasma * c1[0] + heart * 255.0 + fresnel * ring_col[0] + spec * 255.0
    sph_g = 9.0 + 12.0 * r2 + plasma * c1[1] + heart * 224.0 + fresnel * ring_col[1] + spec * 246.0
    sph_b = 18.0 + 18.0 * r2 + plasma * c2[2] * 0.8 + heart * 150.0 + fresnel * ring_col[2] + spec * 228.0

    out_r = out_r * (1.0 - core_mask) + np.maximum(out_r * 0.35, sph_r) * core_mask
    out_g = out_g * (1.0 - core_mask) + np.maximum(out_g * 0.35, sph_g) * core_mask
    out_b = out_b * (1.0 - core_mask) + np.maximum(out_b * 0.35, sph_b) * core_mask
    out_a = np.maximum(out_a, core_mask * 248.0)

    rgba = np.stack(
        [
            np.clip(out_r, 0, 255),
            np.clip(out_g, 0, 255),
            np.clip(out_b, 0, 255),
            np.clip(out_a, 0, 255),
        ],
        axis=2,
    ).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def _pil_to_premul_bgra_bytes(pil_rgba) -> bytes:
    """Convert PIL RGBA image into Win32 premultiplied BGRA bytes for UpdateLayeredWindow."""
    import numpy as np

    arr = np.array(pil_rgba.convert("RGBA"), dtype=np.uint16)
    alpha = arr[..., 3:4]
    rgb_pre = (arr[..., :3] * alpha) // 255
    bgra = np.empty((arr.shape[0], arr.shape[1], 4), dtype=np.uint8)
    bgra[..., 0] = rgb_pre[..., 2]
    bgra[..., 1] = rgb_pre[..., 1]
    bgra[..., 2] = rgb_pre[..., 0]
    bgra[..., 3] = arr[..., 3]
    return bgra.tobytes()


_ORB_CACHE_FILE = os.path.join(BASE_DIR, "orb_sprites_cache.pkl")


def _build_orb_sprite_bank(size: int = 196) -> dict[str, list[bytes]]:
    """Load cached 24-frame premultiplied BGRA buffers in <0.05s or build in <1.8s."""
    import pickle

    try:
        if os.path.isfile(_ORB_CACHE_FILE):
            with open(_ORB_CACHE_FILE, "rb") as f:
                cached = pickle.load(f)
            if isinstance(cached, dict) and cached.get("_size") == size and isinstance(cached.get("bank"), dict):
                return cached["bank"]
    except Exception:
        pass

    bank = {}
    n_frames = 24
    for st_name in ("standby", "listening", "busy", "speaking"):
        frames = []
        for i in range(n_frames):
            pil_im = _render_sphere_rgba(size, st_name, i, n_frames)
            frames.append(_pil_to_premul_bgra_bytes(pil_im))
        bank[st_name] = frames
    try:
        with open(_ORB_CACHE_FILE, "wb") as f:
            pickle.dump({"_size": size, "bank": bank}, f, protocol=pickle.HIGHEST_PROTOCOL)
    except Exception:
        pass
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


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("style", ctypes.c_uint),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.c_void_p),
        ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", ctypes.c_wchar_p),
        ("lpszClassName", ctypes.c_wchar_p),
        ("hIconSm", ctypes.c_void_p),
    ]


class RoyaltyOrbHUD:
    """Always-Live 32-bit Per-Pixel Alpha Holographic Obsidian & Molten Gold Core HUD."""

    ORB_SIZE = 196

    def __init__(self):
        self.events: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.speaking_ev = threading.Event()
        self.wake_trigger_ev = threading.Event()
        self.active_mode = False
        self.passive_arise = False  # Deliberate wake by default (click / qwertyuiop / hotkey)
        self.orb_visible = True
        self.orb_state = "standby"  # standby | listening | busy | speaking
        self.frame_idx = 0
        self.tick_acc = 0
        self.audio_level = 0.0
        self.active_until = 0.0
        self._caption_hide_at = 0.0
        self._drag_origin = None
        self._drag_moved = False
        self._pending_click_id = None
        self._hover_shown = False

        # Hidden Tk utility root solely for glass status pill, popup menu & main loop
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("ROYALTY Utility")

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.orb_x, self.orb_y = self._load_pos(sw, sh)

        self._sprites = _build_orb_sprite_bank(self.ORB_SIZE)
        self._init_layered_orb_window()

        # Compact floating glass pill shown during active turns / hover
        self.pill_win = tk.Toplevel(self.root)
        self.pill_win.overrideredirect(True)
        self.pill_win.attributes("-topmost", True)
        try:
            self.pill_win.attributes("-alpha", 0.94)
        except Exception:
            pass
        self.pill_win.configure(bg="#C99B3B")
        self._pill_lbl = tk.Label(
            self.pill_win, text="", bg="#070910", fg="#F7E9C8",
            font=("Segoe UI", 9, "bold"), padx=12, pady=5, wraplength=280,
        )
        self._pill_lbl.pack(padx=1, pady=1)
        self.pill_win.withdraw()

        # Right-click Obsidian context menu
        self.menu = tk.Menu(
            self.root, tearoff=0, bg="#0B0E18", fg="#F2E7CC",
            activebackground="#1E2438", activeforeground="#FFD87D", bd=0,
        )
        self.menu.add_command(label="Activate Live Voice ('Arise')", command=self.trigger_active_wake)
        self.menu.add_command(label="Open Main ROYALTY Interface", command=self._open_main_ui)
        self.menu.add_separator()
        self.menu.add_command(label="Toggle Hands-Free 'Arise' Wake", command=self._toggle_passive)
        self.menu.add_command(label="Go to Quiet Standby", command=self._enter_standby)
        self.menu.add_command(label="Hide Core (Summon via qwertyuiop)", command=self._hide_orb)
        self.menu.add_separator()
        self.menu.add_command(label="Quit ROYALTY", command=self._quit_all)

        self._push_orb_frame(self._sprites["standby"][0])

    def _init_layered_orb_window(self):
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        kernel32 = ctypes.windll.kernel32
        LRESULT = ctypes.c_ssize_t

        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)
        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.DefWindowProcW.restype = LRESULT
        user32.LoadCursorW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.LoadCursorW.restype = ctypes.c_void_p
        user32.RegisterClassExW.argtypes = [ctypes.c_void_p]
        user32.RegisterClassExW.restype = ctypes.c_uint16
        user32.CreateWindowExW.argtypes = [
            ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ]
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.GetDC.argtypes = [ctypes.c_void_p]
        user32.GetDC.restype = ctypes.c_void_p
        user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        user32.GetCursorPos.restype = ctypes.c_int
        user32.SetCapture.argtypes = [ctypes.c_void_p]
        user32.SetCapture.restype = ctypes.c_void_p
        user32.ReleaseCapture.argtypes = []
        user32.ReleaseCapture.restype = ctypes.c_int
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = ctypes.c_int
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.c_int
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        user32.DestroyWindow.restype = ctypes.c_int
        user32.UpdateLayeredWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
            ctypes.c_void_p, ctypes.POINTER(POINT), ctypes.c_uint32,
            ctypes.POINTER(BLENDFUNCTION), ctypes.c_uint32,
        ]
        user32.UpdateLayeredWindow.restype = ctypes.c_int
        gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        gdi32.CreateDIBSection.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
            ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint,
        ]
        gdi32.CreateDIBSection.restype = ctypes.c_void_p
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.SelectObject.restype = ctypes.c_void_p

        def _wnd_proc(hwnd, msg, wparam, lparam):
            try:
                if msg == 0x0201:  # WM_LBUTTONDOWN
                    pt = POINT()
                    user32.GetCursorPos(ctypes.byref(pt))
                    user32.SetCapture(hwnd)
                    self._drag_origin = (pt.x, pt.y, self.orb_x, self.orb_y)
                    self._drag_moved = False
                    return 0
                elif msg == 0x0200:  # WM_MOUSEMOVE
                    if self._drag_origin:
                        pt = POINT()
                        user32.GetCursorPos(ctypes.byref(pt))
                        dx = pt.x - self._drag_origin[0]
                        dy = pt.y - self._drag_origin[1]
                        if abs(dx) > 4 or abs(dy) > 4:
                            self._drag_moved = True
                        self.orb_x = self._drag_origin[2] + dx
                        self.orb_y = self._drag_origin[3] + dy
                        user32.SetWindowPos(hwnd, self._topmost_hwnd, int(self.orb_x), int(self.orb_y), 0, 0, 0x0001 | 0x0010)
                        self._reposition_pill()
                    elif not self._hover_shown and not self.active_mode:
                        self._hover_shown = True
                        self._show_caption("ROYALTY · Click to Talk · Double-Click for UI", 2.2)
                    return 0
                elif msg == 0x0202:  # WM_LBUTTONUP
                    user32.ReleaseCapture()
                    was_drag = self._drag_moved
                    self._drag_origin = None
                    self._drag_moved = False
                    if was_drag:
                        self._save_pos()
                    else:
                        if self._pending_click_id:
                            try:
                                self.root.after_cancel(self._pending_click_id)
                            except Exception:
                                pass
                        self._pending_click_id = self.root.after(220, self._handle_single_click)
                    return 0
                elif msg == 0x0203:  # WM_LBUTTONDBLCLK
                    if self._pending_click_id:
                        try:
                            self.root.after_cancel(self._pending_click_id)
                        except Exception:
                            pass
                        self._pending_click_id = None
                    self._open_main_ui()
                    return 0
                elif msg == 0x0205:  # WM_RBUTTONUP
                    pt = POINT()
                    user32.GetCursorPos(ctypes.byref(pt))
                    self.root.after(0, lambda x=pt.x, y=pt.y: self._popup_menu(x, y))
                    return 0
                elif msg == 0x02A3:  # WM_MOUSELEAVE
                    self._hover_shown = False
                    return 0
            except Exception as exc:
                print(f"[ROYALTY Orb WndProc err] {exc}", flush=True)
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wnd_proc_ref = WNDPROC(_wnd_proc)
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = f"RoyaltyLayeredOrb_{os.getpid()}"
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0x0008  # CS_DBLCLKS
        wc.lpfnWndProc = ctypes.cast(self._wnd_proc_ref, ctypes.c_void_p).value
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32649))  # IDC_HAND
        wc.lpszClassName = cls_name
        user32.RegisterClassExW(ctypes.byref(wc))

        WS_EX_LAYERED = 0x00080000
        WS_EX_TOPMOST = 0x00000008
        WS_EX_TOOLWINDOW = 0x00000080
        WS_POPUP = 0x80000000
        WS_VISIBLE = 0x10000000
        self._hwnd = user32.CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
            cls_name,
            "ROYALTY Core",
            WS_POPUP | WS_VISIBLE,
            int(self.orb_x),
            int(self.orb_y),
            self.ORB_SIZE,
            self.ORB_SIZE,
            None,
            None,
            hinst,
            None,
        )
        self._topmost_hwnd = ctypes.c_void_p(-1 & ((1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1))

        self._screen_dc = user32.GetDC(None)
        self._mem_dc = gdi32.CreateCompatibleDC(self._screen_dc)
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = self.ORB_SIZE
        bmi.biHeight = -self.ORB_SIZE  # top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB
        self._bits_ptr = ctypes.c_void_p()
        self._dib = gdi32.CreateDIBSection(
            self._screen_dc, ctypes.byref(bmi), 0, ctypes.byref(self._bits_ptr), None, 0
        )
        self._old_bmp = gdi32.SelectObject(self._mem_dc, self._dib)
        self._blend = BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, AC_SRC_ALPHA

    def _push_orb_frame(self, bgra_bytes: bytes):
        if not self._hwnd or not self._bits_ptr:
            return
        ctypes.memmove(self._bits_ptr, bgra_bytes, len(bgra_bytes))
        pt_dst = POINT(int(self.orb_x), int(self.orb_y))
        sz = SIZE(self.ORB_SIZE, self.ORB_SIZE)
        pt_src = POINT(0, 0)
        ctypes.windll.user32.UpdateLayeredWindow(
            self._hwnd,
            self._screen_dc,
            ctypes.byref(pt_dst),
            ctypes.byref(sz),
            self._mem_dc,
            ctypes.byref(pt_src),
            0,
            ctypes.byref(self._blend),
            2,  # ULW_ALPHA
        )

    def _handle_single_click(self):
        self._pending_click_id = None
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

    def _popup_menu(self, x: int, y: int):
        try:
            self.menu.tk_popup(x, y)
        finally:
            self.menu.grab_release()

    def _load_pos(self, sw: int, sh: int) -> tuple[int, int]:
        default_x = max(20, sw - self.ORB_SIZE - 26)
        default_y = max(20, sh - self.ORB_SIZE - 54)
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
                json.dump({"x": int(self.orb_x), "y": int(self.orb_y)}, f)
        except Exception:
            pass

    def _reposition_pill(self):
        if not self.pill_win.winfo_viewable():
            return
        self.pill_win.update_idletasks()
        pw = self.pill_win.winfo_reqwidth()
        ph = self.pill_win.winfo_reqheight()
        ox = int(self.orb_x) + (self.ORB_SIZE - pw) // 2
        oy = int(self.orb_y) - ph - 2
        sw = self.root.winfo_screenwidth()
        ox = max(10, min(sw - pw - 10, ox))
        if oy < 10:
            oy = int(self.orb_y) + self.ORB_SIZE + 2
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
        """Instantly awaken the floating Core into Active Live conversation without opening main UI."""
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
        if self._hwnd:
            ctypes.windll.user32.ShowWindow(self._hwnd, 0)  # SW_HIDE

    def _show_orb(self):
        self.orb_visible = True
        if self._hwnd:
            ctypes.windll.user32.ShowWindow(self._hwnd, 5)  # SW_SHOW
            ctypes.windll.user32.SetWindowPos(self._hwnd, self._topmost_hwnd, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

    def _open_main_ui(self):
        self._show_caption("Opening main ROYALTY interface...", 2.2)
        if not _send_svc_signal("OPEN_UI"):
            webbrowser.open(BASE_URL)
        self._enter_standby()

    def _quit_all(self):
        self.stop_event.set()
        _send_svc_signal("QUIT")
        try:
            if self._hwnd:
                ctypes.windll.user32.DestroyWindow(self._hwnd)
                self._hwnd = None
        except Exception:
            pass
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
                data, addr = sock.recvfrom(1024)
                msg = data.decode("utf-8", errors="ignore").strip().upper()
                if msg == "PING":
                    try:
                        sock.sendto(b"PONG", addr)
                    except Exception:
                        pass
                elif msg == "WAKE":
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
        self.events.put(("caption", (f"Thinking: {clean[:54]}...", 0.0)))
        answer = ""
        try:
            import requests

            r = requests.post(
                f"{BASE_URL}/api/wake_command",
                json={"message": clean},
                timeout=60,
            )
            data = r.json() if r.ok else {}
            answer = (data.get("answer") or "").strip()
        except Exception:
            answer = ""

        if not answer:
            try:
                import main as _main_mod
                ans, _prov = _main_mod.handle(clean)
                answer = (ans or "").strip()
            except Exception as exc:
                answer = f"I hit a local snag: {str(exc)[:60]}"

        if not answer:
            answer = "I couldn't process that command clearly."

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

                        # Tighter gate in Standby so background chatter doesn't ping Groq; sensitive gate in Active Live
                        mult = 1.72 if self.active_mode else 2.30
                        floor_min = 32.0 if self.active_mode else 110.0
                        thresh = max(floor_min, min(320.0, noise_floor * mult))
                        hold = thresh * 0.62

                        if not in_speech:
                            pre_chunks.append(arr)
                            if len(pre_chunks) > 5:
                                pre_chunks.pop(0)
                            if rms >= thresh * 1.30:
                                hits += 2
                            elif rms >= thresh:
                                hits += 1
                            else:
                                hits = 0
                                noise_floor = max(24.0, min(140.0, noise_floor * 0.92 + rms * 0.08))
                            if hits >= 2:
                                in_speech = True
                                quiet = 0
                                speech_chunks = list(pre_chunks)
                                pre_chunks.clear()
                                if self.active_mode:
                                    self.active_until = time.monotonic() + 35.0
                                    self.events.put(("caption", ("Hearing you...", 0.0)))
                        else:
                            speech_chunks.append(arr)
                            if rms >= hold:
                                quiet = 0
                            else:
                                quiet += 1
                            max_clip_chunks = int((9.0 if self.active_mode else 2.6) * 1000 / chunk_ms)
                            end_sil = 7 if self.active_mode else 5  # ~420ms crisp turn end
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
                                norm_wav, secs, peak_rms = voice.active_rms_and_normalize_bytes(
                                    buf.getvalue(), trim_silence=not self.active_mode
                                )
                                min_rms = 34.0 if self.active_mode else 105.0
                                if secs < 0.24 or peak_rms < min_rms:
                                    if self.active_mode:
                                        self.events.put(("caption", ("Listening... (speak closer)", 2.2)))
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
                                    self.active_until = time.monotonic() + 45.0
                                    self.events.put(("state", "busy"))
                                    self.events.put(("caption", ("Understanding...", 0.0)))
                                    try:
                                        txt, _, _ = voice.transcribe_bytes(norm_wav, prompt=voice.HINT, wake_mode=False)
                                    except Exception:
                                        txt = ""
                                    txt = (txt or "").strip()
                                    if txt:
                                        self.events.put(("caption", (f"Heard: {txt[:54]}", 0.0)))
                                        self._execute_command_async(txt)
                                        try:
                                            avail = getattr(stream, "read_available", 0)
                                            if avail > 0:
                                                stream.read(min(avail, sample_rate * 2))
                                        except Exception:
                                            pass
                                    elif self.active_mode:
                                        self.events.put(("state", "listening"))
                                        self.events.put(("caption", ("Didn't catch that — Listening...", 2.5)))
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
            # Smooth 36fps holographic rings, orbiting particles & reactive energy waves
            stride = 2 if self.orb_state == "standby" else 1
            self.tick_acc += 1
            if self.tick_acc >= stride:
                self.tick_acc = 0
                frames = self._sprites.get(self.orb_state) or self._sprites["standby"]
                self.frame_idx = (self.frame_idx + 1) % len(frames)
                self._push_orb_frame(frames[self.frame_idx])

        if not self.stop_event.is_set():
            self.root.after(28, self._tick)

    def run(self):
        threading.Thread(target=self._udp_listener, daemon=True, name="OrbUDP").start()
        threading.Thread(target=self._audio_worker, daemon=True, name="OrbAudio").start()
        self.root.after(28, self._tick)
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
