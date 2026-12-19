"""
wake_hud.py — Ultra-Smooth Anti-Aliased 2x Supersampled Celestial Wake HUD for ROYALTY.

Triggered instantly when the user types "qwertyuiop" anywhere on Windows.
Renders 2x-supersampled PIL RGBA graphics (radial bokeh halo, dual champagne-gold
orbital waves, smooth anti-aliased rings, glowing 4-point celestial star, and drifting
golden sparks) composited cleanly onto a native Windows 11 rounded-corner HUD.
Hands foreground permission cleanly back to royalty_service.py on Arise.

Outputs a single JSON line to stdout:
    {"awoken": true, "command": "..."}   or   {"awoken": false, "command": ""}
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

from PIL import Image, ImageDraw, ImageFilter, ImageTk

WAKE_PROMPT = "Arise. Hey Arise. Arise, open VS Code. Arise, check my mail."
_ARISE_TOKEN = r"(?:a\s+r[iy][sz]e|a\s+rice|a\s+rys[e]?|arr?ise|arice|aryse|arais|urise|erise)"

_WAKE_RE = re.compile(
    rf"^\s*(?:(?:hey|ok|okay|yo|hello|royalty)\s+)*{_ARISE_TOKEN}\b[\s,.:;!\-]*(.*)$",
    re.IGNORECASE | re.DOTALL,
)


def parse_wake_phrase(text: str) -> tuple[bool, str]:
    """Check whether transcript contains wake word 'Arise' (including close ASR split forms) and return (awoken, command)."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False, ""
    m = _WAKE_RE.match(cleaned)
    if m:
        return True, (m.group(1) or "").strip()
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
    """Play a soft celestial chime asynchronously so it never blocks HUD animation."""
    def _beep():
        try:
            import winsound

            winsound.Beep(784, 50)
            winsound.Beep(1046, 75)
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


def _build_glow_orb(size: int, rgb: tuple[int, int, int]) -> Image.Image:
    """Pre-bake a smooth soft radial glow sprite."""
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    r, g, b = rgb
    steps = 18
    cx = cy = size / 2.0
    for i in range(steps, 0, -1):
        frac = i / steps
        rad = frac * (size * 0.48)
        alpha = int(14 * (1.0 - frac) ** 2 + 2)
        dr.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=(r, g, b, alpha))
    return im.filter(ImageFilter.GaussianBlur(radius=max(2, size // 12)))


class WakeHUD:
    """Floating anti-aliased Obsidian & Champagne-Gold Wake HUD listening for 'Arise'."""

    W_DISP, H_DISP = 468, 140
    SS = 2  # 2x supersampling for silky crisp anti-aliased arcs, curves & particles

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
        self.alpha = 0.0
        self._last_heard = ""
        self._photo = None

        self.root = tk.Tk()
        self.root.title("ROYALTY — Say Arise")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        try:
            self.root.attributes("-alpha", 0.02)
        except Exception:
            pass
        self.root.configure(bg="#3E311B")

        w, h = 508, 316
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 28)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

        self.frame = tk.Frame(self.root, bg="#05060C")
        self.frame.pack(fill="both", expand=True, padx=1, pady=1)

        self.header = tk.Label(
            self.frame,
            text="R  O  Y  A  L  T  Y",
            fg="#E4C178",
            bg="#05060C",
            font=("Georgia", 10, "bold"),
        )
        self.header.pack(pady=(16, 2))

        self.canvas = tk.Canvas(
            self.frame, width=self.W_DISP, height=self.H_DISP, bg="#05060C", highlightthickness=0
        )
        self.canvas.pack()

        self.title_lbl = tk.Label(
            self.frame,
            text='Say "Arise"',
            fg="#F8F3E8",
            bg="#05060C",
            font=("Georgia", 21),
        )
        self.title_lbl.pack(pady=(2, 2))

        self.sub_lbl = tk.Label(
            self.frame,
            text="Listening quietly — speak 'Arise' or 'Arise + command'",
            fg="#919AB0",
            bg="#05060C",
            font=("Segoe UI", 9),
        )
        self.sub_lbl.pack(pady=(0, 10))

        btn_row = tk.Frame(self.frame, bg="#05060C")
        btn_row.pack(pady=(0, 16))

        self.awaken_btn = tk.Button(
            btn_row,
            text="Awaken Now",
            command=self._manual_awaken,
            bg="#171A25",
            fg="#F6D58E",
            activebackground="#25293A",
            activeforeground="#FFF7DE",
            relief="flat",
            bd=0,
            padx=18,
            pady=6,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        self.awaken_btn.pack(side="left", padx=6)

        self.cancel_btn = tk.Button(
            btn_row,
            text="Dismiss (Esc)",
            command=self._cancel,
            bg="#0D0E16",
            fg="#828B9E",
            activebackground="#171925",
            activeforeground="#E0E5F0",
            relief="flat",
            bd=0,
            padx=15,
            pady=6,
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        self.cancel_btn.pack(side="left", padx=6)

        # Pre-render smooth ambient glow & bokeh sprites for anti-aliased compositing
        self._bg_base = Image.new("RGBA", (self.W_DISP * self.SS, self.H_DISP * self.SS), (5, 6, 12, 255))
        halo = _build_glow_orb(240 * self.SS, (223, 185, 110))
        self._bg_base.alpha_composite(
            halo,
            ((self.W_DISP * self.SS - halo.width) // 2, (self.H_DISP * self.SS - halo.height) // 2),
        )

        rng = random.Random(77)
        self._particles = [
            {
                "ang": rng.uniform(0, math.tau),
                "rad": rng.uniform(26, 98),
                "spd": rng.uniform(0.32, 1.05) * (1 if i % 2 == 0 else -1),
                "sz": rng.choice((1.4, 1.8, 2.2, 2.8, 3.4)),
                "phase": rng.uniform(0, math.tau),
                "col": rng.choice(((252, 234, 185), (223, 185, 110), (205, 158, 72), (255, 241, 204))),
                "drift": rng.uniform(0.85, 1.32),
            }
            for i in range(44)
        ]

        _apply_win11_round_corners(self.root)
        self.root.bind("<Escape>", lambda _e: self._cancel())
        self.root.bind("<Return>", lambda _e: self._manual_awaken())
        self.root.focus_force()

    def _begin_close(self, delay_ms: int = 160):
        if self.closing:
            return
        self.closing = True
        self.stop_event.set()
        try:
            # Transfer foreground activation privileges cleanly to launching parent service
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
        except Exception:
            pass
        self.root.after(delay_ms, self._fade_out_step)

    def _fade_out_step(self):
        self.alpha = max(0.0, self.alpha - 0.16)
        try:
            self.root.attributes("-alpha", self.alpha)
        except Exception:
            pass
        if self.alpha <= 0.04:
            self._close()
        else:
            self.root.after(16, self._fade_out_step)

    def _manual_awaken(self):
        self.confirmed = True
        self.result = {"awoken": True, "command": ""}
        self.title_lbl.config(text="Arise Confirmed", fg="#F6D58E")
        self.sub_lbl.config(text="Awakening ROYALTY full screen...", fg="#9BE5C2")
        self._begin_close(180)

    def _cancel(self):
        self.result = {"awoken": False, "command": ""}
        self._begin_close(10)

    def _close(self):
        try:
            self.root.destroy()
        except Exception:
            pass

    def _draw_scene(self):
        ss = self.SS
        w, h = self.W_DISP * ss, self.H_DISP * ss
        cx, cy = w * 0.5, h * 0.5

        self.smooth_level += (self.target_level - self.smooth_level) * 0.24
        lvl = self.smooth_level
        if self.confirmed:
            self.confirm_anim = min(1.0, self.confirm_anim + 0.12)

        frame = self._bg_base.copy()
        dr = ImageDraw.Draw(frame, "RGBA")

        # Soft silky glowing dual sine ribbons
        amp = (6.0 + lvl * 28.0) * ss * (1.0 - self.confirm_anim * 0.35)
        pts_a, pts_b = [], []
        for ix in range(36, w - 32, 10):
            nx = (ix - cx) / (w * 0.46)
            env = max(0.0, (1.0 - nx * nx) ** 1.35)
            pts_a.append((ix, cy + math.sin(ix * 0.015 - self.phase * 2.5) * amp * env))
            pts_b.append((ix, cy + math.cos(ix * 0.013 + self.phase * 1.9) * (amp * 0.65) * env))
        if len(pts_b) >= 2:
            dr.line(pts_b, fill=(135, 102, 46, 130), width=int(2.2 * ss), joint="curve")
        if len(pts_a) >= 2:
            gold_col = (248, 218, 152, 235) if self.confirmed else (223, 185, 110, 210)
            dr.line(pts_a, fill=gold_col, width=int(2.8 * ss), joint="curve")

        # Smooth concentric glass core & rotating twin orbital arcs
        breathe = math.sin(self.phase * 1.8) * 2.0
        r_outer = (44.0 + lvl * 11.0 + breathe + self.confirm_anim * 14.0) * ss
        r_inner = (29.0 + lvl * 6.5 - self.confirm_anim * 3.0) * ss
        dr.ellipse((cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer), outline=(92, 72, 34, 140), width=int(1.6 * ss))
        deg = (self.phase * 44.0) % 360.0
        dr.arc((cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer), start=deg, end=deg + 112, fill=(235, 198, 122, 240), width=int(2.4 * ss))
        dr.arc((cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer), start=deg + 180, end=deg + 292, fill=(176, 136, 62, 200), width=int(2.0 * ss))
        rim_col = (246, 213, 142, 235) if (lvl > 0.14 or self.confirmed) else (152, 118, 56, 200)
        dr.ellipse((cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner), fill=(7, 8, 15, 225), outline=rim_col, width=int(2.0 * ss))

        # 4-point celestial star centerpiece
        s = (13.5 + lvl * 5.0 + self.confirm_anim * 5.0) * ss
        m = s * 0.22
        star = [
            (cx, cy - s), (cx + m, cy - m), (cx + s, cy), (cx + m, cy + m),
            (cx, cy + s), (cx - m, cy + m), (cx - s, cy), (cx - m, cy - m),
        ]
        dr.polygon(star, fill=(255, 244, 214, 255) if self.confirmed else (246, 212, 138, 245))

        # Smooth glowing particles with soft outer halos
        for pt in self._particles:
            ang = pt["ang"] + self.phase * pt["spd"] * (1.0 + lvl * 0.9)
            rad = pt["rad"] * (1.0 - self.confirm_anim * 0.45) * (0.94 + 0.08 * math.sin(self.phase * 1.4 + pt["phase"]))
            px = cx + math.cos(ang) * rad * ss * 1.45 * pt["drift"]
            py = cy + math.sin(ang) * rad * ss * 0.62
            tw = 0.65 + 0.35 * math.sin(self.phase * 3.0 + pt["phase"])
            r_dot = pt["sz"] * ss * (0.8 + 0.3 * tw)
            r_halo = r_dot * 2.2
            cr, cg, cb = pt["col"]
            dr.ellipse((px - r_halo, py - r_halo, px + r_halo, py + r_halo), fill=(cr, cg, cb, int(48 * tw)))
            dr.ellipse((px - r_dot, py - r_dot, px + r_dot, py + r_dot), fill=(cr, cg, cb, int(235 * tw)))

        disp = frame.resize((self.W_DISP, self.H_DISP), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(disp)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self._photo)

    def _tick(self):
        if not self.closing and self.alpha < 0.97:
            self.alpha = min(0.97, self.alpha + 0.14)
            try:
                self.root.attributes("-alpha", self.alpha)
            except Exception:
                pass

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
                self._begin_close(260)
            elif ev == "timeout":
                self.sub_lbl.config(text="No voice heard. Standing by silently.", fg="#7A8395")
                self._begin_close(220)

        self.phase += 0.045
        self._draw_scene()
        if not self.closing or not self.stop_event.is_set():
            self.root.after(22, self._tick)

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
            noise_floor = 75.0
            cal_samples = 0
            max_chunks = int(7.5 * 1000 / chunk_ms)
            wait_chunks = int(5.5 * 1000 / chunk_ms)
            end_quiet_chunks = 10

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
                        self.events.put(("level", min(1.0, max(0.0, (rms - noise_floor * 0.7) / 1400.0))))

                        if cal_samples < 4:
                            cal_samples += 1
                            noise_floor = max(45.0, min(420.0, rms if cal_samples == 1 else (noise_floor * 0.65 + rms * 0.35)))
                            pre_chunks.append(arr)
                            if len(pre_chunks) > 4:
                                pre_chunks.pop(0)
                            continue

                        speech_thresh = max(85.0, min(900.0, noise_floor * 2.2))
                        hold_thresh = speech_thresh * 0.70

                        if not started:
                            pre_chunks.append(arr)
                            if len(pre_chunks) > 4:
                                pre_chunks.pop(0)
                            if rms >= speech_thresh:
                                speech_hits += 1
                                if speech_hits >= 2:
                                    started = True
                                    quiet_chunks = 0
                                    chunks = list(pre_chunks)
                                    pre_chunks.clear()
                            else:
                                speech_hits = 0
                                noise_floor = max(45.0, min(420.0, noise_floor * 0.92 + rms * 0.08))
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

            norm_wav, secs, peak_rms = voice.active_rms_and_normalize_bytes(raw_buf.getvalue(), trim_silence=True)
            if secs < 0.22 or peak_rms < max(70.0, float(getattr(voice, "MIN_RMS", 85.0)) * 0.8):
                continue

            self.events.put(("status", "Recognizing 'Arise'..."))
            try:
                text, _backend, _secs = voice.transcribe_bytes(norm_wav, prompt=WAKE_PROMPT)
            except Exception:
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
