"""
wake_hud.py — Ultra-Fast 60 FPS Obsidian & Gold Wake HUD for ROYALTY.

Triggered instantly when the user types "qwertyuiop" anywhere on Windows.
Opens immediately at full obsidian opacity (never stuck semi-transparent),
renders smooth pre-baked anti-aliased glow orbs, fluid bezier/spline audio
ribbons, rotating champagne orbital arcs, and bokeh dust at 60 FPS.
"""

import ctypes
import io
import json
import math
import queue
import random
import re
import sys
import threading
import time
import tkinter as tk
import wave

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


def parse_wake_phrase(text: str) -> tuple[bool, str]:
    """Check whether transcript contains wake word 'Arise' (including close ASR variants) and return (awoken, command)."""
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


def _highpass_i16_chunk(arr_i16, state: list[float], sample_rate: int = 16000, cutoff_hz: float = 85.0):
    """Apply a continuous 1st-order high-pass filter cleanly across chunks to reject <85Hz fan/desk rumble."""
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


def play_chime():
    """Play a soft celestial chime asynchronously without blocking HUD render."""
    def _beep():
        try:
            import winsound

            winsound.Beep(740, 45)
            winsound.Beep(1046, 65)
        except Exception:
            pass

    threading.Thread(target=_beep, daemon=True).start()


def _apply_win11_round_corners(root):
    """Enable native Windows 11 DWM rounded corners on the borderless HUD."""
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), 33, ctypes.byref(pref), ctypes.sizeof(pref)
        )
    except Exception:
        pass


def _build_glow_orb(size: int, rgb: tuple[int, int, int]):
    """Pre-bake a smooth anti-aliased radial glow sprite (loaded lazily once at startup)."""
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


def _build_core_emblem_sprite(size: int = 128):
    """Pre-bake a crisp 2x supersampled glowing 4-point celestial star sprite."""
    from PIL import Image, ImageDraw, ImageFilter, ImageTk

    ss = size * 2
    im = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    cx = cy = ss * 0.5
    for rad, a in ((ss * 0.42, 34), (ss * 0.28, 72)):
        dr.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=(223, 185, 110, a))
    im = im.filter(ImageFilter.GaussianBlur(radius=14))
    dr2 = ImageDraw.Draw(im)
    # Concentric chamfered luxury emblem + sharp 4-point star
    s = ss * 0.19
    m = s * 0.21
    star = [
        (cx, cy - s), (cx + m, cy - m), (cx + s, cy), (cx + m, cy + m),
        (cx, cy + s), (cx - m, cy + m), (cx - s, cy), (cx - m, cy - m),
    ]
    dr2.polygon(star, fill=(255, 242, 206, 255))
    down = im.resize((size, size), Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(down)


def _build_halo_backdrop(w: int, h: int):
    """Pre-bake the warm champagne radial glow onto solid #070910 obsidian backdrop."""
    from PIL import Image, ImageTk

    bg = Image.new("RGBA", (w, h), (7, 9, 16, 255))
    halo = _build_glow_orb(min(w, h) + 80, (223, 185, 110))
    bg.alpha_composite(halo, ((w - halo.width) // 2, (h - halo.height) // 2))
    return ImageTk.PhotoImage(bg)


class WakeHUD:
    """Solid Obsidian & Champagne-Gold Wake HUD running cleanly at 60 FPS."""

    W_DISP, H_DISP = 472, 146

    def __init__(self):
        self.result = {"awoken": False, "command": ""}
        self.stop_event = threading.Event()
        self.events: queue.Queue = queue.Queue()
        self.phase = 0.0
        self.target_level = 0.0
        self.smooth_level = 0.0
        self.confirmed = False
        self.confirm_anim = 0.0
        self.closing = False
        self._last_heard = ""
        self._sprites_ready = False
        self._bg_photo = None
        self._star_photo = None
        self._spark_photos = []

        self.root = tk.Tk()
        self.root.title("ROYALTY — Say Arise")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        # Always solid high opacity immediately — never get stuck semi-transparent!
        try:
            self.root.attributes("-alpha", 0.98)
        except Exception:
            pass
        self.root.configure(bg="#B8934A")  # Refined metallic gold hairline border

        w, h = 514, 326
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 28)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

        self.frame = tk.Frame(self.root, bg="#070910")
        self.frame.pack(fill="both", expand=True, padx=1, pady=1)

        self.header = tk.Label(
            self.frame,
            text="R  O  Y  A  L  T  Y",
            fg="#E4C178",
            bg="#070910",
            font=("Georgia", 10, "bold"),
        )
        self.header.pack(pady=(16, 2))

        self.canvas = tk.Canvas(
            self.frame, width=self.W_DISP, height=self.H_DISP, bg="#070910", highlightthickness=0
        )
        self.canvas.pack()

        self.title_lbl = tk.Label(
            self.frame,
            text='Say "Arise"',
            fg="#F8F3E8",
            bg="#070910",
            font=("Georgia", 21),
        )
        self.title_lbl.pack(pady=(2, 2))

        self.sub_lbl = tk.Label(
            self.frame,
            text="Listening quietly — speak 'Arise' or 'Arise + command'",
            fg="#959EB4",
            bg="#070910",
            font=("Segoe UI", 9),
        )
        self.sub_lbl.pack(pady=(0, 10))

        btn_row = tk.Frame(self.frame, bg="#070910")
        btn_row.pack(pady=(0, 16))

        self.awaken_btn = tk.Button(
            btn_row,
            text="Awaken Now",
            command=self._manual_awaken,
            bg="#171B26",
            fg="#F6D58E",
            activebackground="#272D40",
            activeforeground="#FFF7DE",
            relief="flat",
            bd=0,
            padx=20,
            pady=6,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        self.awaken_btn.pack(side="left", padx=6)

        self.cancel_btn = tk.Button(
            btn_row,
            text="Dismiss (Esc)",
            command=self._cancel,
            bg="#0E1119",
            fg="#8D96AA",
            activebackground="#191D2A",
            activeforeground="#E0E5F0",
            relief="flat",
            bd=0,
            padx=16,
            pady=6,
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        self.cancel_btn.pack(side="left", padx=6)

        _apply_win11_round_corners(self.root)
        self._init_canvas_items()

        self.root.bind("<Escape>", lambda _e: self._cancel())
        self.root.bind("<Return>", lambda _e: self._manual_awaken())
        self.root.update_idletasks()
        self.root.lift()
        self.root.focus_force()

    def _init_canvas_items(self):
        cx, cy = self.W_DISP * 0.5, self.H_DISP * 0.5
        try:
            self._bg_photo = _build_halo_backdrop(self.W_DISP, self.H_DISP)
            self._star_photo = _build_core_emblem_sprite(92)
            self.canvas.create_image(0, 0, anchor="nw", image=self._bg_photo)
        except Exception:
            pass

        # Pre-create reusable vector items (smooth spline waves, concentric rings, star & sparks)
        self._wave_b = self.canvas.create_line(0, cy, self.W_DISP, cy, fill="#7E6129", width=1.6, smooth=True)
        self._wave_a = self.canvas.create_line(0, cy, self.W_DISP, cy, fill="#DFB96E", width=2.2, smooth=True)
        self._ring_outer = self.canvas.create_oval(cx - 44, cy - 44, cx + 44, cy + 44, outline="#5A4722", width=1.4)
        self._arc_a = self.canvas.create_arc(cx - 44, cy - 44, cx + 44, cy + 44, start=0, extent=108, style="arc", outline="#F0CD83", width=2.4)
        self._arc_b = self.canvas.create_arc(cx - 44, cy - 44, cx + 44, cy + 44, start=180, extent=108, style="arc", outline="#B58B3B", width=2.0)
        self._ring_inner = self.canvas.create_oval(cx - 28, cy - 28, cx + 28, cy + 28, fill="#090B14", outline="#9D7A39", width=1.8)
        if self._star_photo:
            self._star_item = self.canvas.create_image(cx, cy, image=self._star_photo)
        else:
            self._star_item = self.canvas.create_oval(cx - 6, cy - 6, cx + 6, cy + 6, fill="#F6D58E", outline="")

        rng = random.Random(77)
        self._particles = []
        for i in range(28):
            col = rng.choice(("#FCEAB9", "#DFB96E", "#CFA14D", "#FFF2CE"))
            r = rng.choice((1.4, 1.8, 2.2, 2.7))
            item = self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=col, outline="")
            self._particles.append({
                "item": item,
                "ang": rng.uniform(0, math.tau),
                "rad": rng.uniform(28, 96),
                "spd": rng.uniform(0.35, 1.05) * (1 if i % 2 == 0 else -1),
                "r": r,
                "phase": rng.uniform(0, math.tau),
                "drift": rng.uniform(0.88, 1.32),
            })

    def _begin_close(self, delay_ms: int = 120):
        if self.closing:
            return
        self.closing = True
        self.stop_event.set()
        try:
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
        except Exception:
            pass
        self.root.after(delay_ms, self._close)

    def _manual_awaken(self):
        self.confirmed = True
        self.result = {"awoken": True, "command": ""}
        self.title_lbl.config(text="Arise Confirmed", fg="#F6D58E")
        self.sub_lbl.config(text="Awakening ROYALTY full screen...", fg="#9BE5C2")
        self._begin_close(140)

    def _cancel(self):
        self.result = {"awoken": False, "command": ""}
        self._begin_close(10)

    def _close(self):
        try:
            self.root.destroy()
        except Exception:
            pass

    def _draw_scene(self):
        w, h = self.W_DISP, self.H_DISP
        cx, cy = w * 0.5, h * 0.5
        self.smooth_level += (self.target_level - self.smooth_level) * 0.28
        lvl = self.smooth_level
        if self.confirmed:
            self.confirm_anim = min(1.0, self.confirm_anim + 0.14)

        amp = (5.5 + lvl * 26.0) * (1.0 - self.confirm_anim * 0.35)
        pts_a, pts_b = [], []
        for ix in range(20, w - 16, 12):
            nx = (ix - cx) / (w * 0.46)
            env = max(0.0, (1.0 - nx * nx) ** 1.35)
            pts_a.extend((ix, cy + math.sin(ix * 0.03 - self.phase * 2.8) * amp * env))
            pts_b.extend((ix, cy + math.cos(ix * 0.026 + self.phase * 2.1) * (amp * 0.65) * env))
        self.canvas.coords(self._wave_b, *pts_b)
        self.canvas.coords(self._wave_a, *pts_a)

        breathe = math.sin(self.phase * 2.0) * 1.8
        ro = 44.0 + lvl * 10.0 + breathe + self.confirm_anim * 12.0
        ri = 28.0 + lvl * 5.5 - self.confirm_anim * 2.5
        deg = (self.phase * 52.0) % 360.0

        self.canvas.coords(self._ring_outer, cx - ro, cy - ro, cx + ro, cy + ro)
        self.canvas.coords(self._arc_a, cx - ro, cy - ro, cx + ro, cy + ro)
        self.canvas.coords(self._arc_b, cx - ro, cy - ro, cx + ro, cy + ro)
        self.canvas.itemconfig(self._arc_a, start=deg)
        self.canvas.itemconfig(self._arc_b, start=deg + 180.0)

        self.canvas.coords(self._ring_inner, cx - ri, cy - ri, cx + ri, cy + ri)
        self.canvas.itemconfig(
            self._ring_inner,
            outline="#F6D58E" if (lvl > 0.14 or self.confirmed) else "#A47F3B",
        )

        for pt in self._particles:
            ang = pt["ang"] + self.phase * pt["spd"] * (1.0 + lvl * 0.9)
            rad = pt["rad"] * (1.0 - self.confirm_anim * 0.4) * (0.94 + 0.07 * math.sin(self.phase * 1.5 + pt["phase"]))
            px = cx + math.cos(ang) * rad * 1.45 * pt["drift"]
            py = cy + math.sin(ang) * rad * 0.60
            r = pt["r"] * (0.85 + 0.25 * math.sin(self.phase * 3.0 + pt["phase"]))
            self.canvas.coords(pt["item"], px - r, py - r, px + r, py + r)

    def _tick(self):
        while not self.events.empty():
            ev, val = self.events.get_nowait()
            if ev == "level":
                self.target_level = float(val)
            elif ev == "status":
                self.sub_lbl.config(text=str(val), fg="#9EA8BA")
            elif ev == "retry":
                self.sub_lbl.config(text=str(val), fg="#E5B15E")
            elif ev == "awoken":
                self.confirmed = True
                self.target_level = 0.75
                self.result = {"awoken": True, "command": str(val)}
                self.title_lbl.config(text="Arise Confirmed", fg="#F6D58E")
                self.sub_lbl.config(
                    text="Awakening ROYALTY full screen..." if not val else f'Command: "{val[:46]}"',
                    fg="#80E8BA",
                )
                self._begin_close(180)
            elif ev == "timeout":
                self.sub_lbl.config(text="No voice heard. Standing by silently.", fg="#7A8395")
                self._begin_close(160)

        self.phase += 0.04
        self._draw_scene()
        if not self.closing or not self.stop_event.is_set():
            self.root.after(16, self._tick)

    def _listen_worker(self):
        try:
            import numpy as np
            import sounddevice as sd
            import voice
        except Exception as exc:
            self.events.put(("status", f"Mic unavailable ({exc}) — click Awaken Now"))
            return

        try:
            voice._stt_session()
        except Exception:
            pass

        sample_rate = 16000
        chunk_ms = 60
        chunk_frames = int(sample_rate * chunk_ms / 1000)

        for attempt in range(3):
            if self.stop_event.is_set():
                return
            if attempt > 0 and self._last_heard:
                self.events.put(("retry", f'Heard "{self._last_heard[:24]}" — say "Arise" clearly...'))
            elif attempt > 0:
                self.events.put(("retry", "Say 'Arise' clearly..."))
            self._last_heard = ""

            pre_chunks = []
            chunks = []
            started = False
            speech_hits = 0
            quiet_chunks = 0
            hp_state = [0.0, 0.0]
            noise_floor = 65.0
            cal_samples = 0
            max_chunks = int(7.5 * 1000 / chunk_ms)
            wait_chunks = int(5.5 * 1000 / chunk_ms)
            end_quiet_chunks = 9

            try:
                with sd.InputStream(
                    samplerate=sample_rate, channels=1, dtype="int16", blocksize=chunk_frames
                ) as stream:
                    for idx in range(max_chunks):
                        if self.stop_event.is_set():
                            return
                        data, _ = stream.read(chunk_frames)
                        arr = data.reshape(-1).copy()
                        hp = _highpass_i16_chunk(arr, hp_state, sample_rate=sample_rate)
                        rms = float(np.sqrt(np.mean(hp ** 2)))
                        self.events.put(("level", min(1.0, max(0.0, (rms - noise_floor * 0.65) / 1100.0))))

                        # Brief baseline calibration clamped low so immediate speech/chime never locks out VAD
                        if cal_samples < 2:
                            cal_samples += 1
                            noise_floor = max(30.0, min(160.0, rms if cal_samples == 1 else (noise_floor * 0.65 + rms * 0.35)))
                            pre_chunks.append(arr)
                            if len(pre_chunks) > 6:
                                pre_chunks.pop(0)
                            continue

                        speech_thresh = max(58.0, min(320.0, noise_floor * 1.9))
                        hold_thresh = speech_thresh * 0.65

                        if not started:
                            pre_chunks.append(arr)
                            if len(pre_chunks) > 6:
                                pre_chunks.pop(0)
                            if rms >= speech_thresh * 1.35:
                                speech_hits += 2
                            elif rms >= speech_thresh:
                                speech_hits += 1
                            else:
                                speech_hits = 0
                                noise_floor = max(30.0, min(160.0, noise_floor * 0.90 + rms * 0.10))
                            if speech_hits >= 2:
                                started = True
                                quiet_chunks = 0
                                chunks = list(pre_chunks)
                                pre_chunks.clear()
                            if not started and idx >= wait_chunks:
                                break
                        else:
                            chunks.append(arr)
                            if rms >= hold_thresh:
                                quiet_chunks = 0
                            else:
                                quiet_chunks += 1
                                if quiet_chunks >= end_quiet_chunks:
                                    break
            except Exception as exc:
                self.events.put(("status", f"Mic error ({exc}) — click Awaken Now"))
                return

            self.events.put(("level", 0.0))
            if not started or not chunks:
                continue

            pcm = np.concatenate(chunks)
            raw_buf = io.BytesIO()
            with wave.open(raw_buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(pcm.tobytes())

            norm_wav, secs, peak_rms = voice.active_rms_and_normalize_bytes(raw_buf.getvalue(), trim_silence=False)
            if secs < 0.14 or peak_rms < 42.0:
                continue

            self.events.put(("status", "Recognizing 'Arise'..."))
            try:
                text, _backend, _secs = voice.transcribe_bytes(norm_wav, prompt=WAKE_PROMPT, wake_mode=True)
            except Exception as exc:
                self.events.put(("retry", f"Speech retry ({str(exc)[:28]})..."))
                text = ""

            text = (text or "").strip()
            self._last_heard = text
            awoken, command = parse_wake_phrase(text)
            if awoken:
                self.stop_event.set()
                self.events.put(("awoken", command))
                return

        if not self.stop_event.is_set():
            self.stop_event.set()
            self.events.put(("timeout", ""))

    def run(self) -> dict:
        play_chime()
        threading.Thread(target=self._listen_worker, daemon=True, name="HudListen").start()
        self.root.after(16, self._tick)
        self.root.mainloop()
        self.stop_event.set()
        return self.result


if __name__ == "__main__":
    if "--headless-test" in sys.argv:
        assert parse_wake_phrase("Arise") == (True, "")
        assert parse_wake_phrase("Arise open VS Code") == (True, "open VS Code")
        assert parse_wake_phrase("hello world") == (False, "")
        orb = _build_glow_orb(64, (223, 185, 110))
        assert orb.size == (64, 64)
        print(json.dumps({"hud_module": "ok"}))
        sys.exit(0)
    out = WakeHUD().run()
    print(json.dumps(out), flush=True)
