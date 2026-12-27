"""
wake_hud.py — Hidden-by-Default Offline 'Arise'/'Fall' Hollow Silk-Ribbon Core for ROYALTY.

Lifecycle & Design:
  - Sits silently hidden in the background using 100% LOCAL offline Vosk grammar-restricted
    wake-word detection (zero cloud API calls while idle, zero privacy leak, no qwertyuiop).
  - Say "Arise" -> smoothly materializes the Obsidian Glass & Molten Gold Silk-Ribbon Sphere
    (inspired by hollow caustic silk energy glass) and listens immediately for your command.
  - Say "Fall" (even while speaking or thinking!) -> stops speech in <25ms, cancels the active
    turn, smoothly dissolves, and disappears back into silent background listening.
  - Double-click the sphere or say "open royalty" / "open main interface" to launch the full UI.
"""

from __future__ import annotations

import ctypes
import io
import json
import math
import os
import pickle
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

# Always mirror stdout/stderr to wake_hud.log when running windowless (pythonw.exe)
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
_ORB_CACHE_FILE = os.path.join(BASE_DIR, "orb_sprites_v4.pkl")
_VOSK_MODEL_DIR = os.path.join(BASE_DIR, "models", "vosk-small-en")

# Strict offline Vosk grammar (rejects normal chatter into '[unk]')
VOSK_GRAMMAR = [
    "arise",
    "hey arise",
    "ok arise",
    "okay arise",
    "royalty arise",
    "fall",
    "royalty fall",
    "ok fall",
    "go to sleep",
    "stand by",
    "disappear",
    "dismiss",
    "[unk]",
]

# Strict regexes — NO loose 'rise' / 'arrive' / 'rize' false triggers!
_ARISE_TOKEN = r"(?:arr?ise|arice|aryse|arize|a\s+rise|all\s+rise)"
_WAKE_RE = re.compile(
    rf"^\s*(?:(?:hey|ok|okay|yo|hello|royalty)\s+)*{_ARISE_TOKEN}\b[\s,.:;!\-]*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_OPEN_UI_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|show|launch|bring\s+up|display)\s+(?:the\s+)?(?:main\s+)?(?:royalty\s+)?(?:main\s+interface|web\s+interface|interface|dashboard|full\s*screen|main\s+window|royalty(?:\s+(?:ui|app|window|interface|dashboard))?)\s*[.!?]*$",
    re.IGNORECASE,
)
_FALL_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:hey|ok|okay|royalty)\s+)?(?:fall(?:\s+(?:back|now|down|asleep|silent))?|go\s+to\s+sleep|sleep(?:\s+now)?|stand\s*by|disappear|dismiss|hide(?:\s+(?:yourself|orb|core))?|stop\s+live|end\s+live|be\s+quiet|shut\s+up)\s*[.!?]*$",
    re.IGNORECASE,
)

_NOISE_HALLUCINATIONS = {
    "thank you", "thank you.", "thanks for watching", "thanks for watching.",
    "you", "you.", "bye", "bye.", "okay", "ok", "oh", "um", "uh", "hmm",
    "...", ".", ",", "subtitles by", "amara.org",
}


def parse_wake_phrase(text: str) -> tuple[bool, str]:
    """Strict wake check for 'Arise' (rejects 'rise', 'arrive', 'realize', etc.)."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False, ""
    m = _WAKE_RE.match(cleaned)
    if m:
        return True, (m.group(1) or "").strip()
    # Allow short prefix ("please arise open youtube")
    m2 = re.search(rf"\b{_ARISE_TOKEN}\b[\s,.:;!\-]*(.*)$", cleaned, re.IGNORECASE)
    if m2 and len(cleaned[: m2.start()].split()) <= 2:
        return True, (m2.group(1) or "").strip()
    return False, ""


def parse_fall_phrase(text: str) -> bool:
    """Return True when user says 'Fall' (or sleep/disappear alias) to stop speaking & hide."""
    return bool(_FALL_RE.match((text or "").strip()))


# Backward-compatible alias used by tests/imports
parse_sleep_phrase = parse_fall_phrase


def parse_open_ui_phrase(text: str) -> bool:
    """Return True only when user explicitly commands opening the main ROYALTY UI/dashboard."""
    return bool(_OPEN_UI_RE.match((text or "").strip()))


def _is_noise_transcript(text: str) -> bool:
    low = re.sub(r"\s+", " ", (text or "").strip().lower())
    bare = re.sub(r"[.!?,;:]+$", "", low).strip()
    if len(bare) < 3 or low in _NOISE_HALLUCINATIONS or bare in _NOISE_HALLUCINATIONS:
        return True
    if not any(c.isalpha() for c in low):
        return True
    return False


def _vosk_extract_keyword(res_json: str, min_conf_arise: float = 0.72, min_conf_fall: float = 0.78) -> tuple[str | None, float]:
    """Inspect Vosk JSON result and return ('arise'|'fall'|None, confidence) strictly."""
    try:
        data = json.loads(res_json or "{}")
    except Exception:
        return None, 0.0
    txt = (data.get("text") or "").strip().lower()
    if not txt or txt == "[unk]":
        return None, 0.0
    words = data.get("result") or []
    confs = [float(w.get("conf", 0.0)) for w in words if w.get("word") and w.get("word") != "[unk]"]
    avg_conf = (sum(confs) / len(confs)) if confs else 0.75

    # Match exact wake phrases
    tokens = [w for w in txt.split() if w != "[unk]"]
    if not tokens:
        return None, 0.0
    joined = " ".join(tokens)
    if "arise" in tokens and len(tokens) <= 3:
        ac = max((float(w.get("conf", 0.0)) for w in words if w.get("word") == "arise"), default=avg_conf)
        if ac >= min_conf_arise:
            return "arise", ac
    if parse_fall_phrase(joined):
        if avg_conf >= min_conf_fall:
            return "fall", avg_conf
    return None, 0.0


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
    """Play a subtle, crisp non-blocking chime."""
    def _beep():
        try:
            import winsound

            if kind == "wake":
                winsound.Beep(740, 32)
                winsound.Beep(1046, 48)
            else:
                winsound.Beep(520, 34)
        except Exception:
            pass

    threading.Thread(target=_beep, daemon=True).start()


def _send_svc_signal(msg: str) -> bool:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.3)
        sock.sendto(msg.encode("utf-8"), ("127.0.0.1", SVC_UDP_PORT))
        sock.close()
        return True
    except Exception:
        return False


def notify_orb_signal(msg: str) -> bool:
    """Send a control command ('WAKE', 'FALL', 'SHOW', 'HIDE', 'QUIT') to the Core daemon."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.25)
        sock.sendto(msg.encode("utf-8"), ("127.0.0.1", ORB_UDP_PORT))
        sock.close()
        return True
    except Exception:
        return False


def ping_orb_alive(timeout: float = 0.25) -> bool:
    """Verify the Core HUD UDP listener is genuinely alive and responsive."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        sock.sendto(b"PING", ("127.0.0.1", ORB_UDP_PORT))
        resp, _ = sock.recvfrom(64)
        sock.close()
        return resp.strip().upper() == b"PONG"
    except Exception:
        return False


# ---------------- Hollow Silk-Ribbon Obsidian & Molten Gold Glass Sphere ----------------
def _cubic_bezier(p0, p1, p2, p3, n=120):
    import numpy as np

    u = np.linspace(0.0, 1.0, n, dtype=np.float32)[:, None]
    omt = 1.0 - u
    return (
        (omt ** 3) * np.array(p0, dtype=np.float32)
        + 3.0 * (omt ** 2) * u * np.array(p1, dtype=np.float32)
        + 3.0 * omt * (u ** 2) * np.array(p2, dtype=np.float32)
        + (u ** 3) * np.array(p3, dtype=np.float32)
    )


def _stroke_silk_ribbon(size, cx, cy, rad, pts, color_rgb, base_alpha, max_width, blur_px, taper_pow=1.1, peak_u=0.52):
    from PIL import Image, ImageDraw, ImageFilter

    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    dr = ImageDraw.Draw(layer)
    n = len(pts)
    r, g, b = color_rgb
    for i in range(n - 1):
        u = i / float(max(1, n - 2))
        env_l = math.sin(max(0.0, min(1.0, u)) * math.pi) ** taper_pow
        bias = math.exp(-((u - peak_u) ** 2) / 0.16)
        env = env_l * (0.42 + 0.58 * bias)
        a = int(max(0, min(255, base_alpha * env)))
        if a <= 1:
            continue
        w = max(1, int(round(max_width * (0.38 + 0.62 * env))))
        x0, y0 = cx + float(pts[i, 0]) * rad, cy + float(pts[i, 1]) * rad
        x1, y1 = cx + float(pts[i + 1, 0]) * rad, cy + float(pts[i + 1, 1]) * rad
        dr.line((x0, y0, x1, y1), fill=(int(r), int(g), int(b), a), width=w)
    if blur_px > 0:
        layer = layer.filter(ImageFilter.GaussianBlur(radius=blur_px))
    return layer


def _render_ribbon_sheet(size, cx, cy, rad, curve_a, curve_b, color_rgb, alpha_max, blur_px, steps=16):
    from PIL import Image, ImageDraw, ImageFilter

    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    dr = ImageDraw.Draw(layer)
    r, g, b = color_rgb
    n = len(curve_a)
    for k in range(steps):
        f = k / float(max(1, steps - 1))
        fade = (1.0 - f) ** 1.25
        pts = curve_a * (1.0 - f) + curve_b * f
        for i in range(n - 1):
            u = i / float(max(1, n - 2))
            env = math.sin(u * math.pi) ** 1.05
            a = int(max(0, min(255, alpha_max * fade * env)))
            if a <= 1:
                continue
            x0, y0 = cx + float(pts[i, 0]) * rad, cy + float(pts[i, 1]) * rad
            x1, y1 = cx + float(pts[i + 1, 0]) * rad, cy + float(pts[i + 1, 1]) * rad
            dr.line((x0, y0, x1, y1), fill=(int(r), int(g), int(b), a), width=max(3, size // 92))
    if blur_px > 0:
        layer = layer.filter(ImageFilter.GaussianBlur(radius=blur_px))
    return layer


def _add_composite(dst_arr, src_img, gain=1.0):
    import numpy as np

    src = np.array(src_img, dtype=np.float32)
    sa = (src[..., 3:4] / 255.0) * gain
    dst_arr[..., :3] += src[..., :3] * sa
    dst_arr[..., 3:4] = np.maximum(dst_arr[..., 3:4], src[..., 3:4] * gain)


def _render_sphere_rgba(size: int, state: str, frame_idx: int, total_frames: int):
    """Render one 32-bit RGBA hollow Obsidian crystal sphere with sweeping luminous silk ribbons."""
    import numpy as np
    from PIL import Image, ImageFilter

    t = (frame_idx / float(max(1, total_frames))) * math.tau
    b_wave = math.sin(t)
    c_wave = math.cos(t)
    breathe = 0.5 + 0.5 * b_wave

    ss = size * 2
    cx = cy = ss * 0.5
    rad = ss * 0.365

    if state in ("listening", "standby"):
        hot = (255, 248, 224)     # Incandescent Champagne White-Gold
        bright = (255, 200, 82)   # Radiant Molten Gold
        deep = (198, 108, 24)     # Rich Amber-Bronze Silk
        irid = (232, 126, 68)     # Warm Rose-Copper Fold
        glow_scale = 1.04 + 0.16 * breathe
    elif state == "busy":
        hot = (255, 246, 238)
        bright = (238, 184, 96)   # Molten Gold
        deep = (132, 68, 204)     # Royal Amethyst Silk
        irid = (190, 118, 255)    # Luminous Violet Fold
        glow_scale = 1.00 + 0.18 * breathe
    else:  # speaking
        hot = (242, 255, 238)
        bright = (244, 208, 96)   # Champagne Gold
        deep = (44, 168, 146)     # Luminous Emerald-Teal
        irid = (102, 238, 194)    # Biolume Emerald Fold
        glow_scale = 1.08 + 0.20 * breathe

    yy, xx = np.ogrid[0:ss, 0:ss]
    nx = (xx - cx).astype(np.float32) / rad
    ny = (yy - cy).astype(np.float32) / rad
    r = np.sqrt(nx * nx + ny * ny)
    silk = np.zeros((ss, ss, 4), dtype=np.float32)

    d1 = 0.036 * b_wave
    d2 = 0.028 * c_wave

    # 1. Right/lower-right sweeping silk crescent (tangential curves hugging hollow sphere)
    c_rim_r = _cubic_bezier((-0.26, -0.96), (0.72, -1.04 + d2 * 0.3), (1.16, 0.10 + d1 * 0.4), (0.18, 0.99))
    c_mid_r = _cubic_bezier((-0.22, -0.94), (0.52, -0.68 + d1 * 0.8), (0.78, 0.18 - d2 * 0.7), (-0.18, 0.84))
    c_deep_r = _cubic_bezier((-0.30, -0.90), (0.36, -0.44 + d2), (0.58, 0.34 - d1 * 0.8), (-0.34, 0.78))
    c_bot_out = _cubic_bezier((-0.44, 0.89), (0.28, 1.05 + d1 * 0.2), (1.02, 0.62 - d2 * 0.3), (0.95, -0.18))
    c_bot_in = _cubic_bezier((-0.36, 0.78), (0.22, 0.62 + d2 * 0.6), (0.76, 0.32 - d1 * 0.5), (0.72, -0.32))
    c_cres_a = _cubic_bezier((0.02, -0.96), (0.92, -0.82 + d1 * 0.4), (1.12, 0.26 + d2 * 0.4), (0.28, 0.95))
    c_cres_b = _cubic_bezier((0.08, -0.92), (0.58, -0.42 + d2 * 0.7), (0.64, 0.44 - d1 * 0.5), (-0.28, 0.82))

    _add_composite(silk, _render_ribbon_sheet(ss, cx, cy, rad, c_rim_r, c_mid_r, deep, 118, ss * 0.022, steps=16), gain=glow_scale)
    _add_composite(silk, _render_ribbon_sheet(ss, cx, cy, rad, c_cres_a, c_cres_b, bright, 128, ss * 0.024, steps=16), gain=glow_scale)
    _add_composite(silk, _render_ribbon_sheet(ss, cx, cy, rad, c_bot_out, c_bot_in, irid, 98, ss * 0.020, steps=12), gain=glow_scale)
    _add_composite(silk, _render_ribbon_sheet(ss, cx, cy, rad, c_mid_r, c_deep_r, deep, 58, ss * 0.026, steps=10), gain=glow_scale)

    _add_composite(silk, _stroke_silk_ribbon(ss, cx, cy, rad, c_rim_r, bright, 240, ss * 0.036, ss * 0.015, peak_u=0.58), gain=glow_scale)
    _add_composite(silk, _stroke_silk_ribbon(ss, cx, cy, rad, c_cres_a, bright, 225, ss * 0.028, ss * 0.012, peak_u=0.54), gain=glow_scale)
    _add_composite(silk, _stroke_silk_ribbon(ss, cx, cy, rad, c_bot_out, bright, 210, ss * 0.024, ss * 0.010, peak_u=0.50), gain=glow_scale)
    _add_composite(silk, _stroke_silk_ribbon(ss, cx, cy, rad, c_mid_r, irid, 155, ss * 0.018, ss * 0.010, peak_u=0.62), gain=glow_scale)

    _add_composite(silk, _stroke_silk_ribbon(ss, cx, cy, rad, c_rim_r, hot, 255, ss * 0.014, ss * 0.0035, peak_u=0.58), gain=glow_scale)
    _add_composite(silk, _stroke_silk_ribbon(ss, cx, cy, rad, c_bot_out, hot, 245, ss * 0.011, ss * 0.003, peak_u=0.45), gain=glow_scale)
    _add_composite(silk, _stroke_silk_ribbon(ss, cx, cy, rad, c_cres_a, hot, 235, ss * 0.010, ss * 0.003, peak_u=0.55), gain=glow_scale)

    # 2. Delicate upper-left translucent veil
    ul_a = _cubic_bezier((-0.97, 0.24), (-1.04, -0.62 - d1 * 0.5), (-0.42, -1.04), (0.28, -0.94))
    ul_b = _cubic_bezier((-0.88, -0.06), (-0.46, -0.32 + d2 * 0.8), (-0.12, -0.66 - d1 * 0.6), (0.14, -0.92))
    _add_composite(silk, _render_ribbon_sheet(ss, cx, cy, rad, ul_a, ul_b, deep, 76, ss * 0.022, steps=10), gain=glow_scale)
    _add_composite(silk, _stroke_silk_ribbon(ss, cx, cy, rad, ul_a, bright, 190, ss * 0.018, ss * 0.008, peak_u=0.42), gain=glow_scale)
    _add_composite(silk, _stroke_silk_ribbon(ss, cx, cy, rad, ul_a, hot, 210, ss * 0.008, ss * 0.0025, peak_u=0.44), gain=glow_scale)

    # 3. Bottom-left razor glass rim caustic
    bl_arc = _cubic_bezier((-0.94, 0.34), (-0.80, 0.78), (-0.40, 0.99), (-0.06, 1.00))
    _add_composite(silk, _stroke_silk_ribbon(ss, cx, cy, rad, bl_arc, bright, 225, ss * 0.022, ss * 0.010, peak_u=0.52), gain=glow_scale)
    _add_composite(silk, _stroke_silk_ribbon(ss, cx, cy, rad, bl_arc, hot, 255, ss * 0.010, ss * 0.0025, peak_u=0.52), gain=glow_scale)

    in_sphere = np.clip((1.005 - r) / 0.016, 0.0, 1.0)[..., None]
    silk_clipped = silk * in_sphere

    bloom_src = Image.fromarray(np.clip(silk_clipped, 0, 255).astype(np.uint8), mode="RGBA")
    bloom_wide = bloom_src.filter(ImageFilter.GaussianBlur(radius=ss * 0.052))
    bloom_tight = bloom_src.filter(ImageFilter.GaussianBlur(radius=ss * 0.020))

    out = np.zeros((ss, ss, 4), dtype=np.float32)
    _add_composite(out, bloom_wide, gain=0.88)
    _add_composite(out, bloom_tight, gain=0.72)

    base_rgb = np.zeros((ss, ss, 3), dtype=np.float32)
    base_rgb[..., 0] = 2.0 + 3.0 * np.clip(r * r, 0.0, 1.0)
    base_rgb[..., 1] = 3.0 + 4.0 * np.clip(r * r, 0.0, 1.0)
    base_rgb[..., 2] = 7.0 + 9.0 * np.clip(r * r, 0.0, 1.0)
    base_a = in_sphere[..., 0] * (205.0 + 42.0 * np.clip(r * r, 0.0, 1.0))

    ba = (base_a / 255.0)[..., None]
    out[..., :3] = out[..., :3] * (1.0 - ba * 0.72) + base_rgb * ba
    out[..., 3:4] = np.maximum(out[..., 3:4], base_a[..., None])

    rim_line = np.exp(-((r - 0.992) ** 2) / (0.009 ** 2)) * 0.30
    out[..., 0] += rim_line * bright[0]
    out[..., 1] += rim_line * bright[1]
    out[..., 2] += rim_line * bright[2]
    out[..., 3] = np.maximum(out[..., 3], rim_line * 200.0)

    out[..., :3] += silk_clipped[..., :3]
    out[..., 3] = np.maximum(out[..., 3], silk_clipped[..., 3])
    out[..., :3] = 255.0 * (1.0 - np.exp(-np.maximum(0.0, out[..., :3]) / 170.0))

    edge_fade = np.clip((1.36 - r) / 0.16, 0.0, 1.0)
    out[..., 3] *= edge_fade
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), mode="RGBA").resize((size, size), Image.Resampling.LANCZOS)


def _pil_to_premul_bgra_bytes(pil_rgba) -> bytes:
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


def _build_orb_sprite_bank(size: int = 196) -> dict[str, list[bytes]]:
    """Load cached silk-ribbon sprites in <0.05s or build once & persist to orb_sprites_v4.pkl."""
    try:
        if os.path.isfile(_ORB_CACHE_FILE):
            with open(_ORB_CACHE_FILE, "rb") as f:
                cached = pickle.load(f)
            if isinstance(cached, dict) and cached.get("_size") == size and isinstance(cached.get("bank"), dict):
                return cached["bank"]
    except Exception:
        pass

    bank = {}
    n_frames = 18
    for st_name in ("listening", "busy", "speaking"):
        frames = []
        for i in range(n_frames):
            pil_im = _render_sphere_rgba(size, st_name, i, n_frames)
            frames.append(_pil_to_premul_bgra_bytes(pil_im))
        bank[st_name] = frames
    bank["standby"] = bank["listening"]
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


def _prewarm_voice_conn():
    try:
        import voice
        voice._stt_session()
        voice._get_edge_runner()
    except Exception:
        pass


# ---------------- Win32 Layered Window Structs ----------------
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
    """Hidden-by-default offline 'Arise'/'Fall' hollow silk-ribbon Obsidian-Gold Core HUD."""

    ORB_SIZE = 196

    def __init__(self):
        self.events: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.speaking_ev = threading.Event()
        self.active_mode = False
        self.passive_arise = True   # 100% LOCAL offline Vosk listener (zero cloud calls while hidden!)
        self.orb_visible = False    # Hidden silently in background until 'Arise' is spoken
        self.orb_state = "listening"
        self.frame_idx = 0
        self.tick_acc = 0
        self.active_until = 0.0
        self._turn_id = 0
        self._last_wake_ts = 0.0
        self._caption_hide_at = 0.0
        self._drag_origin = None
        self._drag_moved = False
        self._click_deadline = 0.0
        self._hover_shown = False
        self._alpha = 0
        self._target_alpha = 0
        self._vosk_ready = False

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("ROYALTY Utility")

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.orb_x, self.orb_y = self._load_pos(sw, sh)

        self._sprites = _build_orb_sprite_bank(self.ORB_SIZE)
        self._init_layered_orb_window()

        self.pill_win = tk.Toplevel(self.root)
        self.pill_win.overrideredirect(True)
        self.pill_win.attributes("-topmost", True)
        try:
            self.pill_win.attributes("-alpha", 0.94)
        except Exception:
            pass
        self.pill_win.configure(bg="#C99B3B")
        self._pill_lbl = tk.Label(
            self.pill_win, text="", bg="#05070D", fg="#F8EBCB",
            font=("Segoe UI", 9, "bold"), padx=12, pady=5, wraplength=290,
        )
        self._pill_lbl.pack(padx=1, pady=1)
        self.pill_win.withdraw()

        self.menu = tk.Menu(
            self.root, tearoff=0, bg="#080B13", fg="#F4E9CE",
            activebackground="#1A2033", activeforeground="#FFD87D", bd=0,
        )
        self.menu.add_command(label="Open Main ROYALTY Interface", command=self._open_main_ui)
        self.menu.add_command(label="Toggle Offline 'Arise'/'Fall' Mic", command=self._toggle_passive)
        self.menu.add_separator()
        self.menu.add_command(label="Fall (Stop & Hide)", command=lambda: self.events.put(("fall_now", "")))
        self.menu.add_command(label="Quit ROYALTY", command=self._quit_all)

        # Push initial frame hidden (alpha=0, SW_HIDE)
        self._push_orb_frame(self._sprites["listening"][0], alpha=0)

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
            # ZERO tkinter calls inside Win32 WNDPROC — queue events only to prevent UI freeze!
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
                        self.events.put(("reposition_pill", ""))
                    return 0
                elif msg == 0x0202:  # WM_LBUTTONUP
                    user32.ReleaseCapture()
                    was_drag = self._drag_moved
                    self._drag_origin = None
                    self._drag_moved = False
                    if was_drag:
                        self.events.put(("save_pos", ""))
                    else:
                        self._click_deadline = time.monotonic() + 0.19
                    return 0
                elif msg == 0x0203:  # WM_LBUTTONDBLCLK
                    self._click_deadline = 0.0
                    self.events.put(("open_ui", ""))
                    return 0
                elif msg == 0x0205:  # WM_RBUTTONUP
                    pt = POINT()
                    user32.GetCursorPos(ctypes.byref(pt))
                    self.events.put(("popup_menu", (pt.x, pt.y)))
                    return 0
            except Exception as exc:
                print(f"[ROYALTY Core WndProc err] {exc}", flush=True)
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wnd_proc_ref = WNDPROC(_wnd_proc)
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = f"RoyaltySilkCore_{os.getpid()}"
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
        # Created HIDDEN (no WS_VISIBLE) until user says "Arise"!
        self._hwnd = user32.CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
            cls_name,
            "ROYALTY Core",
            WS_POPUP,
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
        bmi.biHeight = -self.ORB_SIZE
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0
        self._bits_ptr = ctypes.c_void_p()
        self._dib = gdi32.CreateDIBSection(
            self._screen_dc, ctypes.byref(bmi), 0, ctypes.byref(self._bits_ptr), None, 0
        )
        self._old_bmp = gdi32.SelectObject(self._mem_dc, self._dib)
        self._blend = BLENDFUNCTION(0, 0, 0, 1)

    def _push_orb_frame(self, bgra_bytes: bytes, alpha: int | None = None):
        if not self._hwnd or not self._bits_ptr:
            return
        if alpha is not None:
            self._blend.SourceConstantAlpha = max(0, min(255, int(alpha)))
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
            2,
        )

    def _load_pos(self, sw: int, sh: int) -> tuple[int, int]:
        default_x = max(20, sw - self.ORB_SIZE - 28)
        default_y = max(20, sh - self.ORB_SIZE - 56)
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

    def _show_caption(self, text: str, duration_s: float = 3.0):
        if not text or not self.active_mode:
            self.pill_win.withdraw()
            return
        self._pill_lbl.config(text=text[:94])
        self.pill_win.deiconify()
        self._reposition_pill()
        self._caption_hide_at = (time.monotonic() + duration_s) if duration_s > 0 else 0.0

    def _handle_single_click(self):
        self._click_deadline = 0.0
        if self.active_mode:
            # Single-click while awake = instant Fall (stop speech & hide!)
            self._trigger_fall(play_sound=False)
        else:
            self.trigger_active_wake()

    def _popup_menu(self, x: int, y: int):
        try:
            self.menu.tk_popup(x, y)
        finally:
            self.menu.grab_release()

    def trigger_active_wake(self, pre_cmd: str = ""):
        self.events.put(("wake_now", pre_cmd))

    def _trigger_fall(self, play_sound: bool = False):
        """Immediately stop speech, cancel in-flight command, fade out, and disappear."""
        self._turn_id += 1
        self.active_mode = False
        self.speaking_ev.clear()
        self._target_alpha = 0
        self._caption_hide_at = 0.0
        self.pill_win.withdraw()
        try:
            import voice
            voice.stop_speaking()
        except Exception:
            pass
        if play_sound:
            play_chime("fall")

    def _show_core_window(self):
        self.orb_visible = True
        self._target_alpha = 255
        if self._hwnd:
            ctypes.windll.user32.ShowWindow(self._hwnd, 8)  # SW_SHOWNA (never steals keyboard focus!)
            ctypes.windll.user32.SetWindowPos(self._hwnd, self._topmost_hwnd, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

    def _hide_core_window_now(self):
        self.orb_visible = False
        self._alpha = 0
        self.pill_win.withdraw()
        if self._hwnd:
            ctypes.windll.user32.ShowWindow(self._hwnd, 0)  # SW_HIDE

    def _toggle_passive(self):
        self.passive_arise = not self.passive_arise
        print(f"[ROYALTY Core] Offline 'Arise'/'Fall' listening={'ON' if self.passive_arise else 'OFF'}", flush=True)

    def _open_main_ui(self):
        if not _send_svc_signal("OPEN_UI"):
            webbrowser.open(BASE_URL)
        self._trigger_fall(play_sound=False)

    def _quit_all(self):
        print(f"[ROYALTY Orb] _quit_all invoked at {time.strftime('%H:%M:%S')}", flush=True)
        self.stop_event.set()
        try:
            import voice
            voice.stop_speaking()
        except Exception:
            pass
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
        """Listen on 127.0.0.1:8009 for PING / WAKE / FALL / SHOW / HIDE / QUIT."""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", ORB_UDP_PORT))
            sock.settimeout(0.5)
        except Exception as exc:
            print(f"[ROYALTY Core UDP warn] {exc}", flush=True)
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
                elif msg in ("WAKE", "SHOW"):
                    self.events.put(("wake_now", ""))
                elif msg in ("FALL", "HIDE"):
                    self.events.put(("fall_now", ""))
                elif msg == "TOGGLE_SHOW":
                    self.events.put(("fall_now" if self.active_mode else "wake_now", ""))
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

    def _speak_with_turn(self, text: str, turn_id: int):
        if turn_id != self._turn_id or not self.active_mode or self.stop_event.is_set():
            return
        self.speaking_ev.set()
        self.events.put(("state", "speaking"))
        self.events.put(("caption", (text[:90], 0.0)))
        try:
            import voice
            voice.speak(text, smart_rewrite=False)
        except Exception:
            pass
        finally:
            if turn_id == self._turn_id:
                time.sleep(0.28)  # reverb guard before re-opening command VAD
            self.speaking_ev.clear()
            if turn_id == self._turn_id and self.active_mode and not self.stop_event.is_set():
                self.active_until = time.monotonic() + 28.0
                self.events.put(("state", "listening"))
                self.events.put(("caption", ("Listening... (say 'Fall' to hide)", 0.0)))

    def _execute_command_async(self, cmd_text: str, turn_id: int):
        """Run spoken command cleanly on worker thread so 'Fall' can interrupt ANY stage instantly."""
        if turn_id != self._turn_id or not self.active_mode or self.stop_event.is_set():
            return
        clean = (cmd_text or "").strip()
        if not clean or _is_noise_transcript(clean):
            if turn_id == self._turn_id and self.active_mode:
                self.events.put(("state", "listening"))
                self.events.put(("caption", ("Didn't catch that — speak clearly...", 2.5)))
            return
        if parse_fall_phrase(clean):
            self.events.put(("fall_now", "chime"))
            return
        aw, stripped = parse_wake_phrase(clean)
        if aw and stripped:
            clean = stripped
        elif aw and not stripped:
            self.events.put(("state", "listening"))
            self.events.put(("caption", ("Yes — go ahead...", 2.5)))
            return
        if parse_open_ui_phrase(clean):
            self.events.put(("open_ui", ""))
            return

        self.events.put(("state", "busy"))
        self.events.put(("caption", (f"Working: {clean[:54]}...", 0.0)))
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

        if turn_id != self._turn_id or not self.active_mode or self.stop_event.is_set():
            return

        if not answer:
            try:
                import main as _main_mod
                ans, _prov = _main_mod.handle(clean)
                answer = (ans or "").strip()
            except Exception as exc:
                answer = f"I hit a local snag: {str(exc)[:60]}"

        if turn_id != self._turn_id or not self.active_mode or self.stop_event.is_set():
            return
        if not answer:
            answer = "I couldn't process that command clearly."

        self._speak_with_turn(answer, turn_id)

    def _load_vosk_recognizer(self):
        """Load 100% local offline grammar-restricted Vosk keyword spotter (zero cloud calls!)."""
        try:
            if not os.path.isdir(_VOSK_MODEL_DIR):
                print(f"[ROYALTY Core] Vosk model missing at {_VOSK_MODEL_DIR} (use Ctrl+Alt+Space backup)", flush=True)
                return None
            import vosk

            vosk.SetLogLevel(-1)
            model = vosk.Model(_VOSK_MODEL_DIR)
            rec = vosk.KaldiRecognizer(model, 16000, json.dumps(VOSK_GRAMMAR))
            rec.SetWords(True)
            self._vosk_ready = True
            print("[ROYALTY Core] Offline Vosk 'Arise'/'Fall' listener armed (100% local)", flush=True)
            return rec
        except Exception as exc:
            print(f"[ROYALTY Core] Vosk init warn: {exc}", flush=True)
            return None

    def _audio_worker(self):
        """Single 16kHz mic loop: 100% offline Vosk 'Arise'/'Fall' + cloud Whisper ONLY while awake."""
        try:
            import numpy as np
            import sounddevice as sd
            import voice
        except Exception as exc:
            print(f"[ROYALTY Core] Mic offline: {exc}", flush=True)
            return

        threading.Thread(target=_prewarm_voice_conn, daemon=True).start()
        rec = self._load_vosk_recognizer()

        sample_rate = 16000
        chunk_ms = 60
        chunk_frames = int(sample_rate * chunk_ms / 1000)
        hp_state = [0.0, 0.0]
        noise_floor = 55.0
        cal_count = 0

        pre_chunks = []
        speech_chunks = []
        in_speech = False
        hits = 0
        quiet = 0
        last_cmd_done = 0.0

        while not self.stop_event.is_set():
            try:
                with sd.InputStream(
                    samplerate=sample_rate, channels=1, dtype="int16", blocksize=chunk_frames
                ) as stream:
                    while not self.stop_event.is_set():
                        data, _ = stream.read(chunk_frames)
                        arr = data.reshape(-1).copy()
                        pcm_bytes = arr.tobytes()

                        # 1. Always feed 100% LOCAL offline Vosk for instant "Arise" / "Fall"
                        if rec is not None and (self.passive_arise or self.active_mode):
                            kw = None
                            if rec.AcceptWaveform(pcm_bytes):
                                res_str = rec.Result()
                                if self.speaking_ev.is_set():
                                    # Stricter confidence while speaking so TTS echo doesn't falsely self-hide
                                    kw, _ = _vosk_extract_keyword(res_str, min_conf_arise=0.95, min_conf_fall=0.90)
                                elif self.active_mode:
                                    kw, _ = _vosk_extract_keyword(res_str, min_conf_arise=0.90, min_conf_fall=0.76)
                                else:
                                    kw, _ = _vosk_extract_keyword(res_str, min_conf_arise=0.72, min_conf_fall=0.95)
                            else:
                                # Fast partial check ONLY for crisp "fall" barge-in while awake!
                                if self.active_mode and not self.speaking_ev.is_set():
                                    try:
                                        p_txt = (json.loads(rec.PartialResult() or "{}").get("partial") or "").strip().lower()
                                        if p_txt in ("fall", "royalty fall", "go to sleep", "disappear"):
                                            rec.Reset()
                                            kw = "fall"
                                    except Exception:
                                        pass

                            if kw == "arise" and not self.active_mode:
                                now_w = time.monotonic()
                                if (now_w - self._last_wake_ts) > 1.2:
                                    self._last_wake_ts = now_w
                                    in_speech = False
                                    speech_chunks.clear()
                                    pre_chunks.clear()
                                    hits = 0
                                    quiet = 0
                                    self.events.put(("wake_now", ""))
                                continue
                            elif kw == "fall" and self.active_mode:
                                in_speech = False
                                speech_chunks.clear()
                                pre_chunks.clear()
                                hits = 0
                                quiet = 0
                                self.events.put(("fall_now", "chime"))
                                continue

                        # 2. Only run command VAD & Groq Whisper when AWAKE and NOT speaking!
                        if not self.active_mode or self.speaking_ev.is_set():
                            in_speech = False
                            speech_chunks.clear()
                            pre_chunks.clear()
                            hits = 0
                            quiet = 0
                            continue

                        if self.active_until and time.monotonic() > self.active_until:
                            self.events.put(("fall_now", ""))
                            continue

                        if (time.monotonic() - last_cmd_done) < 0.25:
                            continue

                        hp = _highpass_i16_chunk(arr, hp_state, sample_rate=sample_rate)
                        rms = float(np.sqrt(np.mean(hp ** 2)))

                        if cal_count < 3:
                            cal_count += 1
                            noise_floor = max(24.0, min(140.0, rms if cal_count == 1 else (noise_floor * 0.7 + rms * 0.3)))
                            continue

                        thresh = max(34.0, min(300.0, noise_floor * 1.75))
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
                                self.active_until = time.monotonic() + 35.0
                                self.events.put(("caption", ("Hearing you...", 0.0)))
                        else:
                            speech_chunks.append(arr)
                            if rms >= hold:
                                quiet = 0
                            else:
                                quiet += 1
                            max_clip_chunks = int(9.0 * 1000 / chunk_ms)
                            if quiet >= 7 or len(speech_chunks) >= max_clip_chunks:
                                pcm = np.concatenate(speech_chunks)
                                speech_chunks.clear()
                                in_speech = False
                                hits = 0
                                quiet = 0

                                buf = io.BytesIO()
                                with wave.open(buf, "wb") as wf:
                                    wf.setnchannels(1)
                                    wf.setsampwidth(2)
                                    wf.setframerate(sample_rate)
                                    wf.writeframes(pcm.tobytes())
                                norm_wav, secs, peak_rms = voice.active_rms_and_normalize_bytes(
                                    buf.getvalue(), trim_silence=False
                                )
                                if secs < 0.24 or peak_rms < 36.0:
                                    if self.active_mode:
                                        self.events.put(("caption", ("Listening... (say 'Fall' to hide)", 0.0)))
                                    continue

                                my_turn = self._turn_id
                                self.active_until = time.monotonic() + 45.0
                                self.events.put(("state", "busy"))
                                self.events.put(("caption", ("Understanding...", 0.0)))
                                try:
                                    txt, _, _ = voice.transcribe_bytes(norm_wav, prompt=voice.HINT, wake_mode=False)
                                except Exception:
                                    txt = ""
                                txt = (txt or "").strip()
                                if my_turn != self._turn_id or not self.active_mode:
                                    continue
                                if txt:
                                    if parse_fall_phrase(txt):
                                        self.events.put(("fall_now", "chime"))
                                        continue
                                    last_cmd_done = time.monotonic()
                                    self.events.put(("caption", (f"Heard: {txt[:56]}", 0.0)))
                                    # Run on dedicated thread so 'Fall' stays instant during thinking/speaking!
                                    threading.Thread(
                                        target=self._execute_command_async,
                                        args=(txt, my_turn),
                                        daemon=True,
                                        name=f"CoreTurn-{my_turn}",
                                    ).start()
                                elif self.active_mode:
                                    self.events.put(("state", "listening"))
                                    self.events.put(("caption", ("Didn't catch that — Listening...", 2.5)))
            except Exception as exc:
                print(f"[ROYALTY Core mic warn] {exc}", flush=True)
                time.sleep(1.0)

    def _tick(self):
        if self._click_deadline and time.monotonic() >= self._click_deadline:
            self._handle_single_click()

        while not self.events.empty():
            ev, val = self.events.get_nowait()
            if ev == "wake_now":
                self._turn_id += 1
                self.active_mode = True
                self.active_until = time.monotonic() + 35.0
                self.orb_state = "listening"
                self.frame_idx = 0
                self._show_core_window()
                play_chime("wake")
                cmd = str(val or "").strip()
                if cmd:
                    threading.Thread(
                        target=self._execute_command_async,
                        args=(cmd, self._turn_id),
                        daemon=True,
                    ).start()
                else:
                    self._show_caption("Listening... (say 'Fall' to hide)", 0.0)
            elif ev == "fall_now":
                self._trigger_fall(play_sound=(val == "chime"))
            elif ev == "standby":
                self._trigger_fall(play_sound=False)
            elif ev == "state":
                new_st = str(val)
                if new_st != self.orb_state:
                    self.orb_state = new_st
                    self.frame_idx = 0
            elif ev == "caption":
                txt, dur = val
                self._show_caption(txt, dur)
            elif ev == "reposition_pill":
                self._reposition_pill()
            elif ev == "save_pos":
                self._save_pos()
            elif ev == "popup_menu":
                px, py = val
                self._popup_menu(px, py)
            elif ev == "open_ui":
                self._open_main_ui()
            elif ev == "quit":
                try:
                    self.root.destroy()
                except Exception:
                    pass
                return

        if self._caption_hide_at and time.monotonic() >= self._caption_hide_at and not self.active_mode:
            self._caption_hide_at = 0.0
            self.pill_win.withdraw()

        # Silky fade-in / fade-out animation + subtle living silk ribbon shimmer when visible
        if self.orb_visible or self._alpha != self._target_alpha:
            if self._alpha < self._target_alpha:
                self._alpha = min(self._target_alpha, self._alpha + 42)  # ~200ms silky fade-in
            elif self._alpha > self._target_alpha:
                self._alpha = max(self._target_alpha, self._alpha - 48)  # ~175ms dissolve on 'Fall'

            if self._alpha <= 0 and self._target_alpha == 0:
                self._hide_core_window_now()
            else:
                self.tick_acc += 1
                stride = 2 if self.orb_state == "listening" else 1
                if self.tick_acc >= stride:
                    self.tick_acc = 0
                    frames = self._sprites.get(self.orb_state) or self._sprites["listening"]
                    self.frame_idx = (self.frame_idx + 1) % len(frames)
                frames = self._sprites.get(self.orb_state) or self._sprites["listening"]
                self._push_orb_frame(frames[self.frame_idx], alpha=self._alpha)

        if not self.stop_event.is_set():
            self.root.after(34, self._tick)

    def run(self):
        threading.Thread(target=self._udp_listener, daemon=True, name="OrbUDP").start()
        threading.Thread(target=self._audio_worker, daemon=True, name="OrbAudio").start()
        self.root.after(34, self._tick)
        self.root.mainloop()
        self.stop_event.set()


WakeHUD = RoyaltyOrbHUD


if __name__ == "__main__":
    if "--headless-test" in sys.argv:
        assert parse_wake_phrase("Arise") == (True, "")
        assert parse_wake_phrase("Arise open VS Code") == (True, "open VS Code")
        assert parse_wake_phrase("hey arise check my mail") == (True, "check my mail")
        assert parse_wake_phrase("hello world") == (False, "")
        assert parse_wake_phrase("we will arrive soon") == (False, "")
        assert parse_wake_phrase("prices rise tomorrow") == (False, "")
        assert parse_fall_phrase("Fall") is True
        assert parse_fall_phrase("royalty fall") is True
        assert parse_fall_phrase("go to sleep") is True
        assert parse_fall_phrase("disappear") is True
        assert parse_fall_phrase("check my emails") is False
        assert parse_open_ui_phrase("open main interface") is True
        assert parse_open_ui_phrase("open royalty") is True
        assert parse_open_ui_phrase("open youtube") is False
        assert _vosk_extract_keyword('{"text":"arise","result":[{"word":"arise","conf":0.92}]}') == ("arise", 0.92)
        assert _vosk_extract_keyword('{"text":"fall","result":[{"word":"fall","conf":0.91}]}') == ("fall", 0.91)
        assert _vosk_extract_keyword('{"text":"[unk]"}') == (None, 0.0)
        orb = _render_sphere_rgba(128, "listening", 0, 12)
        assert orb.size == (128, 128) and orb.mode == "RGBA"
        g_orb = _build_glow_orb(64, (223, 185, 110))
        assert g_orb.size == (64, 64)
        print(json.dumps({"hud_module": "ok"}))
        sys.exit(0)

    hud = RoyaltyOrbHUD()
    hud.run()
