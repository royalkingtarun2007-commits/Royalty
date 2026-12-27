"""
voice.py - push-to-talk speech-to-text and natural, fast text-to-speech for main.py.

Features:
  - Input (unchanged): push-to-talk 16 kHz mono WAV, rejects quiet (<150 RMS) or <0.35s clips
  - STT: Groq Whisper (whisper-large-v3-turbo) -> offline faster-whisper fallback
  - Smart speech prep: removes tables/dashes/URLs and rewrites dense/structured answers
    into natural spoken English covering all key points before speaking
  - Fast TTS: 2-chunk Edge TTS streaming (first sentence starts fast while the rest
    synthesizes in parallel) -> offline Windows pyttsx3 fallback

Env options (.env):
  GROQ_API_KEY=...             (needed for cloud STT and fast speech rewrite)
  AGENT_VOICE=en-IN-NeerjaNeural
"""
import env_loader  # loads keys from .env
import io
import os
import re
import time
import wave
import queue
import socket
import asyncio
import threading
import requests
from requests.adapters import HTTPAdapter

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
HERE = os.path.dirname(os.path.abspath(__file__))

STT_MODEL = "whisper-large-v3-turbo"
GEMINI_VOICES = ("Neno", "Arlo", "Finn", "Gero")
GEMINI_TTS_MODELS = ("gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts", "gemini-2.5-flash-preview-tts")
_GEMINI_LEGACY_MAP = {"Neno": "Orus", "Arlo": "Puck", "Finn": "Fenrir", "Gero": "Charon"}
_GEMINI_TTS_COOLDOWN: dict[str, float] = {}
_GENAI_CLIENT = None
_GENAI_LOCK = threading.Lock()
_ACTIVE_PCM_STREAM = None


def resolve_gemini_voice(name: str = "") -> str:
    """Resolve user voice selection onto native Gemini 3.8 voices (Neno default)."""
    cand = (name or "").strip().lower()
    for v in GEMINI_VOICES:
        if cand == v.lower():
            return v
    return "Neno"


GEMINI_VOICE = resolve_gemini_voice(os.environ.get("ROYALTY_VOICE", "") or os.environ.get("AGENT_VOICE", "") or "Neno")
EDGE_VOICE = os.environ.get("EDGE_BACKUP_VOICE", "").strip() or "en-US-AndrewMultilingualNeural"
EDGE_RATE = "+0%"


def set_voice_profile(name: str) -> str:
    """Switch active ROYALTY studio voice live ('Neno', 'Arlo', 'Finn', 'Gero')."""
    global GEMINI_VOICE
    GEMINI_VOICE = resolve_gemini_voice(name)
    return GEMINI_VOICE


def _get_genai_client():
    global _GENAI_CLIENT
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    with _GENAI_LOCK:
        if _GENAI_CLIENT is None:
            from google import genai
            _GENAI_CLIENT = genai.Client(api_key=key)
        return _GENAI_CLIENT
LIVE_GREETING = "I am at your command, my king. What can I do for you?"
MIN_RMS = 85.0
MIN_SECONDS = 0.28
MAX_SPEECH_CHARS = 2400
HINT = ""

_local_whisper_model = None
_STT_SESSION_LOCK = threading.Lock()
_STT_SESSION = None
_EDGE_LOOP = None
_EDGE_CONN = None
_EDGE_LOOP_LOCK = threading.Lock()


def _stt_session():
    global _STT_SESSION
    with _STT_SESSION_LOCK:
        if _STT_SESSION is None:
            s = requests.Session()
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8)
            s.mount("https://", adapter)
            s.mount("http://", adapter)
            _STT_SESSION = s
        return _STT_SESSION


def _get_edge_runner():
    """Keep one background asyncio loop + persistent TCPConnector for warm Edge TTS connections."""
    global _EDGE_LOOP, _EDGE_CONN
    with _EDGE_LOOP_LOCK:
        if _EDGE_LOOP is not None and _EDGE_LOOP.is_running():
            return _EDGE_LOOP, _EDGE_CONN
        ready = threading.Event()
        loop_holder = {}

        def _runner():
            import aiohttp
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop_holder["loop"] = loop

            async def _init():
                loop_holder["conn"] = aiohttp.TCPConnector(limit=8, ttl_dns_cache=300, family=socket.AF_INET)
                ready.set()

            loop.create_task(_init())
            loop.run_forever()

        t = threading.Thread(target=_runner, daemon=True, name="royalty-edge-loop")
        t.start()
        if not ready.wait(timeout=3.0) or not loop_holder.get("loop") or not loop_holder["loop"].is_running():
            return None, None
        _EDGE_LOOP = loop_holder["loop"]
        _EDGE_CONN = loop_holder.get("conn")
        return _EDGE_LOOP, _EDGE_CONN


def _reset_edge_connector():
    loop = _EDGE_LOOP
    if loop is None or not loop.is_running():
        return None
    async def _recreate():
        import aiohttp
        global _EDGE_CONN
        old = _EDGE_CONN
        _EDGE_CONN = aiohttp.TCPConnector(limit=8, ttl_dns_cache=300, family=socket.AF_INET)
        if old is not None:
            try:
                await old.close()
            except Exception:
                pass
        return _EDGE_CONN
    try:
        return asyncio.run_coroutine_threadsafe(_recreate(), loop).result(timeout=3.0)
    except Exception:
        return None


def record_until_enter(stop_prompt="  [Listening... speak now, press Enter to STOP] "):
    """Record 16 kHz mono audio until the user presses Enter. Returns (wav_path, seconds, rms)."""
    import numpy as np
    import sounddevice as sd

    frames = []
    with sd.InputStream(
        samplerate=16000,
        channels=1,
        dtype="int16",
        callback=lambda data, n, t, s: frames.append(data.copy()),
    ):
        input(stop_prompt)

    if not frames:
        raise RuntimeError("No audio captured (check microphone permission and default input device).")

    audio = np.concatenate(frames)
    seconds = len(audio) / 16000.0
    rms = float(np.sqrt(np.mean(audio.astype("float64") ** 2)))
    path = os.path.join(HERE, "voice_tmp_input.wav")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(audio.tobytes())
    return path, seconds, rms


_HALLUCINATION_PHRASES = {
    "thank you", "thank you.", "thanks for watching", "thanks for watching.",
    "thank you for watching", "thank you for watching.", "you", "you.", "bye", "bye.",
    "bye bye", "thanks", "okay", "thank you very much", "you're welcome",
    "mbc", "subtitles by", "amara.org", "silence", "...", ".", "sigh", "sigh.",
    "hmm", "hmm.", "uh", "um",
}


def _transcribe_cloud_bytes(wav_bytes, prompt=None, wake_mode=False):
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GROQ_API_KEY not set")
    start = time.time()
    use_prompt = (prompt if prompt is not None else HINT) or ""
    use_prompt = use_prompt.strip()
    data_form = {
        "model": STT_MODEL,
        "language": "en",
        "temperature": "0",
        "response_format": "verbose_json",
    }
    if use_prompt:
        data_form["prompt"] = use_prompt
    r = _stt_session().post(
        "https://api.groq.com/openai/v1/audio/transcriptions",
        headers={"Authorization": "Bearer " + key},
        files={"file": ("speech.wav", io.BytesIO(wav_bytes), "audio/wav")},
        data=data_form,
        timeout=(3.0, 9.0),
    )
    if r.status_code != 200:
        raise RuntimeError(f"Groq STT HTTP {r.status_code}: {r.text[:200]}")
    payload = r.json()
    text = (payload.get("text") or "").strip()
    secs = round(time.time() - start, 2)
    # Reject accidental prompt-echo hallucinations from Whisper
    if text.lower().strip(" .,!?") in ("royalty, whatsapp, and laptop", "natural spoken english conversation with royalty, whatsapp, and laptop commands"):
        return "", secs
    # Strip bracketed Whisper noise descriptors like [Music] or (sighs)
    if re.fullmatch(r"[\[(][^\])\r\n]{1,40}[\])]\.?", text):
        return "", secs
    segs = payload.get("segments") or []
    if segs:
        avg_no_speech = sum(float(s.get("no_speech_prob", 0.0) or 0.0) for s in segs) / len(segs)
        avg_logprob = sum(float(s.get("avg_logprob", 0.0) or 0.0) for s in segs) / len(segs)
        ns_cap = 0.80 if wake_mode else 0.38
        if (avg_no_speech >= ns_cap and avg_logprob < -0.50) or avg_no_speech >= 0.82:
            return "", secs
        if not wake_mode and avg_logprob < -0.78:
            return "", secs
        if not wake_mode and text.lower().strip(" .,!?") in _HALLUCINATION_PHRASES and (avg_no_speech >= 0.24 or avg_logprob < -0.60):
            return "", secs
    if not re.search(r"[a-zA-Z0-9]", text):
        return "", secs
    if not wake_mode and text.lower().strip(" .,!?") in _HALLUCINATION_PHRASES and float(payload.get("duration") or 0) <= 1.8:
        return "", secs
    return text, secs


def _transcribe_cloud(path, prompt=None):
    with open(path, "rb") as f:
        return _transcribe_cloud_bytes(f.read(), prompt=prompt)


def _transcribe_local(path, prompt=None):
    global _local_whisper_model
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise RuntimeError(
            "Offline STT unavailable (faster-whisper not installed; run: pip install faster-whisper)"
        ) from e

    start = time.time()
    if _local_whisper_model is None:
        _local_whisper_model = WhisperModel("base.en", device="cpu", compute_type="int8")
    segments, _ = _local_whisper_model.transcribe(path, language="en", initial_prompt=(prompt or HINT))
    text = " ".join(s.text.strip() for s in segments).strip()
    return text, round(time.time() - start, 2)


def active_rms_and_normalize_bytes(wav_bytes, trim_silence=True):
    """Analyze, trim dead leading/trailing silence, and normalize speech in memory without disk I/O."""
    import numpy as np

    with wave.open(io.BytesIO(wav_bytes), "rb") as w:
        frames = w.getnframes()
        rate = w.getframerate() or 16000
        chans = w.getnchannels() or 1
        sampwidth = w.getsampwidth() or 2
        raw = w.readframes(frames)

    secs = frames / float(rate)
    if not raw or sampwidth != 2:
        return wav_bytes, secs, 0.0

    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    if chans > 1:
        pcm = pcm.reshape(-1, chans).mean(axis=1)
    if len(pcm) == 0:
        return wav_bytes, secs, 0.0

    # Remove DC bias & <80Hz laptop fan/desk rumble so voice detection + Whisper hear pure speech
    pcm = pcm - np.mean(pcm)
    hp_win = max(3, int(rate * 0.012))
    if len(pcm) > hp_win * 2:
        c = np.cumsum(np.insert(pcm, 0, 0.0))
        low_freq = (c[hp_win:] - c[:-hp_win]) / float(hp_win)
        pad_left = np.full(hp_win // 2, low_freq[0], dtype=np.float32)
        pad_right = np.full(len(pcm) - len(low_freq) - len(pad_left), low_freq[-1], dtype=np.float32)
        pcm = pcm - np.concatenate([pad_left, low_freq, pad_right])

    # Measure max 200ms window RMS so silence padding never hides genuine spoken speech
    win = max(1, min(len(pcm), int(rate * 0.2)))
    if len(pcm) <= win:
        peak_rms = float(np.sqrt(np.mean(pcm ** 2)))
    else:
        step = max(1, win // 2)
        rms_wins = [float(np.sqrt(np.mean(pcm[i : i + win] ** 2))) for i in range(0, len(pcm) - win + 1, step)]
        peak_rms = max(rms_wins) if rms_wins else 0.0

    out_pcm = pcm
    if trim_silence and peak_rms >= 42.0 and len(pcm) > int(rate * 0.5):
        gate = max(14.0, peak_rms * 0.04)
        active = np.where(np.abs(pcm) >= gate)[0]
        if len(active) > 0:
            pad = int(rate * 0.24)
            lo = max(0, int(active[0]) - pad)
            hi = min(len(pcm), int(active[-1]) + pad)
            if hi - lo >= int(rate * 0.24):
                out_pcm = pcm[lo:hi]

    # Gently boost quiet spoken speech without amplifying sub-threshold ambient noise
    abs_peak = float(np.max(np.abs(out_pcm)))
    boost_floor = 42.0
    if peak_rms >= boost_floor and 0 < abs_peak < 14000.0:
        gain = min(8.0, 14000.0 / abs_peak)
        out_pcm = np.clip(out_pcm * gain, -32767.0, 32767.0)

    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as wo:
        wo.setnchannels(1)
        wo.setsampwidth(2)
        wo.setframerate(rate)
        wo.writeframes(out_pcm.astype(np.int16).tobytes())
    return out_buf.getvalue(), secs, peak_rms


def active_rms_and_normalize(wav_path):
    """Return (seconds, peak_window_rms) and normalize quiet speech cleanly in place for STT."""
    with open(wav_path, "rb") as f:
        orig_bytes = f.read()
    norm_bytes, secs, peak_rms = active_rms_and_normalize_bytes(orig_bytes, trim_silence=False)
    if norm_bytes is not orig_bytes and peak_rms >= MIN_RMS:
        with open(wav_path, "wb") as wo:
            wo.write(norm_bytes)
    return secs, peak_rms


def _transcribe_gemini_bytes(wav_bytes, prompt=None):
    """Automatic Gemini audio transcription fallback when Groq Whisper hits rate limits."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return "", 0.0
    from google import genai
    from google.genai import types
    t0 = time.time()
    client = genai.Client(api_key=api_key)
    p_txt = "Transcribe the exact spoken words in English. Return only the plain transcript with no extra words."
    if prompt:
        p_txt += f" Context: {prompt[:160]}"
    for model in ("gemini-3.5-flash-lite", "gemini-2.5-flash"):
        try:
            resp = client.models.generate_content(
                model=model,
                contents=[types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"), p_txt],
            )
            txt = (getattr(resp, "text", None) or "").strip()
            if txt:
                return txt, round(time.time() - t0, 2)
        except Exception:
            continue
    return "", round(time.time() - t0, 2)


def transcribe_bytes(wav_bytes, prompt=None, wake_mode=False):
    """Transcribe in-memory WAV bytes using Groq Whisper -> Gemini Flash -> offline fallback.
    If Groq Whisper succeeds (HTTP 200) and filters silence/noise as empty, return empty immediately
    instead of stalling 10-15s on Gemini Audio + offline Whisper CPU hallucinations."""
    errors = []
    if os.environ.get("GROQ_API_KEY", "").strip():
        try:
            text, secs = _transcribe_cloud_bytes(wav_bytes, prompt=prompt, wake_mode=wake_mode)
            if text:
                return text, "groq-whisper", secs
            return "", "groq-whisper-filtered", secs
        except Exception as e:
            errors.append(f"groq-whisper: {e}")
    else:
        errors.append("groq-whisper: GROQ_API_KEY not set")

    if os.environ.get("GEMINI_API_KEY", "").strip():
        try:
            text, secs = _transcribe_gemini_bytes(wav_bytes, prompt=prompt)
            if text:
                return text, "gemini-stt", secs
            errors.append("gemini-stt: empty transcript")
        except Exception as e:
            errors.append(f"gemini-stt: {e}")

    tmp = os.path.join(HERE, "voice_tmp_fallback.wav")
    try:
        with open(tmp, "wb") as f:
            f.write(wav_bytes)
        text, secs = _transcribe_local(tmp, prompt=prompt)
        if text:
            return text, "offline-whisper", secs
        errors.append("offline-whisper: empty transcript")
    except Exception as e:
        errors.append(f"offline-whisper: {e}")
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    raise RuntimeError("; ".join(errors))


def transcribe(path, prompt=None):
    """Transcribe WAV file using cloud Groq Whisper with offline faster-whisper fallback."""
    errors = []
    for backend, fn in (("groq-whisper", _transcribe_cloud), ("offline-whisper", _transcribe_local)):
        try:
            text, secs = fn(path, prompt=prompt)
            if not text:
                errors.append(f"{backend}: empty transcript")
                continue
            return text, backend, secs
        except Exception as e:
            errors.append(f"{backend}: {e}")
    raise RuntimeError("; ".join(errors))


def listen():
    """Push-to-talk capture + transcription. Returns (text, backend, secs) or (None, reason, 0)."""
    path, seconds, rms = record_until_enter()
    if seconds < MIN_SECONDS:
        return None, f"Recording too short ({seconds:.2f}s). Hold a bit longer while speaking.", 0.0
    if rms < MIN_RMS:
        return None, f"Too quiet or unclear (mic level {rms:.0f}). Speak closer to the microphone.", 0.0
    text, backend, secs = transcribe(path)
    return text, backend, secs


def _fix_mojibake(text: str, strip: bool = True) -> str:
    """Repair Latin-1/Windows-1252 UTF-8 mojibake (e.g. em-dash/quote turning into 'â' or C1 bytes)."""
    if not text:
        return ""
    s = str(text)
    if any(m in s for m in ("â\x80", "â€™", "â€˜", "â€œ", "â€\x9d", "â€”", "â€“", "â€¦", "â‚¹", "Ã©", "Ã")):
        for enc in ("latin-1", "cp1252"):
            try:
                fixed = s.encode(enc).decode("utf-8")
                if fixed:
                    s = fixed
                    break
            except Exception:
                pass
    # Replace explicit C1/corrupted mojibake sequences if partial bytes were already stripped
    for bad, rep in (
        ("â\x80\x94", ", "), ("â\x80\x93", ", "),
        ("â\x80\x99", "'"), ("â\x80\x98", "'"),
        ("â\x80\x9c", '"'), ("â\x80\x9d", '"'),
        ("â\x80\xa6", "..."),
        ("â€”", ", "), ("â€“", ", "),
        ("â€™", "'"), ("â€˜", "'"), ("â€œ", '"'), ("â€\x9d", '"'), ("â€", '"'),
    ):
        s = s.replace(bad, rep)
    s = re.sub(r"[\x80-\x9f]", "", s)
    # Remove orphaned corrupted 'â' delimiters (e.g. "Chess.com â âSubjectâ" or trailing "Hereâ")
    s = re.sub(r"(?:(?<=^)|(?<=[\s(\"'.,]))â+|â+(?=\s|$|[.,!?;:\"'\)])", " ", s)
    if strip:
        return re.sub(r"\s+", " ", s).strip()
    return s


# ---------------- faithful speech formatting & emotional prosody ----------------
def _clean_for_speech(text, space_acronyms: bool = False):
    """Strip markdown formatting while keeping EVERY actual word faithful to the screen text."""
    if not text:
        return ""
    text = _fix_mojibake(text)
    lines = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.match(r"^\|?[\s:\-–—\|]+\|?$", s) and ("-" in s or "–" in s or "=" in s):
            continue
        if re.match(r"^[\s\-_*=~]{3,}$", s):
            continue
        if "|" in s and s.count("|") >= 2:
            cells = [c.strip() for c in s.strip("|").split("|") if c.strip()]
            s = ". ".join(cells)
        s = re.sub(r"^#{1,6}\s+", "", s)
        s = re.sub(r"^[-*•+]\s+", "", s)
        s = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", s)
        s = re.sub(r"\(?\bhttps?://\S+\)?", "", s)
        s = s.strip()
        if not s:
            continue
        if s[-1] not in ".!?:;":
            s += "."
        lines.append(s)

    clean = " ".join(lines)
    clean = re.sub(r"```[\s\S]*?```", " code shown on screen. ", clean)
    clean = clean.replace("—", ", ").replace("–", ", ")
    clean = clean.replace("“", " ").replace("”", " ").replace("‘", "'").replace("’", "'")
    clean = re.sub(r"[-–—_=]{2,}", ", ", clean)
    clean = re.sub(r"[*`~>#]", "", clean)
    clean = re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf]", "", clean)
    clean = re.sub(r"\u20b9\s*([0-9,]+(?:\.[0-9]+)?)", r"\1 rupees", clean)
    clean = clean.replace("\u20b9", "rupees ")
    clean = re.sub(r"(\d)\s*%", r"\1 percent", clean)
    if space_acronyms:
        for pat, rep in (
            (r"\bVS\s*Code\b", "V S Code"),
            (r"\bCSE\b", "C S E"),
            (r"\bCPU\b", "C P U"),
            (r"\bGPU\b", "G P U"),
            (r"\bAPI\b", "A P I"),
            (r"\bURL\b", "U R L"),
            (r"\bPDF\b", "P D F"),
            (r"\bSMS\b", "S M S"),
            (r"\bOTP\b", "O T P"),
        ):
            clean = re.sub(pat, rep, clean, flags=re.IGNORECASE if pat.startswith(r"\bVS") else 0)
    for pat, rep in (
        (r"\bTarun\b", "Tharun"),
        (r"\be\.g\.\b", "for example"),
        (r"\bi\.e\.\b", "that is"),
        (r"\betc\.", "etcetera"),
        (r"\s*&\s*", " and "),
        (r"@gmail\.com\b", " at gmail dot com"),
        (r"_+", " "),
    ):
        clean = re.sub(pat, rep, clean, flags=re.IGNORECASE)
    clean = re.sub(r"\s+([.,!?;:])", r"\1", clean)
    clean = re.sub(r"\.{2,}", ".", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean


def _rewrite_for_speech(raw_text):
    """Deprecated alias preserved for backward compatibility; returns faithful cleaned text."""
    return _clean_for_speech(raw_text)


def speakable(text, limit=MAX_SPEECH_CHARS, smart_rewrite=False):
    """Prepare exact, faithful speech text matching what is displayed (never swaps/hallucinates text)."""
    if not text:
        return ""
    clean = _clean_for_speech(text)
    if not clean:
        return "See the screen for details."
    if len(clean) <= limit:
        return clean

    cut = clean[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if end > 120:
        return cut[: end + 1].strip()
    return cut.rsplit(" ", 1)[0].strip() + "."


def supports_pitch(voice_name: str) -> bool:
    """Edge Multilingual voices reject custom pitch tags; standard Expressive/Neural voices support them."""
    return "Multilingual" not in (voice_name or "")


def base_pitch_hz(voice_name: str) -> int:
    """Keep native neural pitch (0 Hz) so Edge TTS voice output stays crisp with zero vocoder distortion."""
    return 0


def sanitize_live_speech(text: str) -> str:
    """Repair mojibake and strip repeated personal names ('Tarun'/'Nani') or repetitive royal titles in Live replies."""
    if not text:
        return ""
    text = _fix_mojibake(text)
    voc = r"(?:Tarun(?:\s+Nani)?|Nani|My\s+King|Your\s+Majesty)"
    s = re.sub(rf"\s*(?:,|—|–|-)\s*\b{voc}\b(?=[.!?,;:]|\s+(?:—|–|-)|\s*$)", "", text, flags=re.IGNORECASE)
    s = re.sub(rf"^\s*\b{voc}\b\s*(?:,|—|–|:|-)\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\bTarun(?:\s+Nani)?\b", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\bNani\b", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+([.,!?;:])", r"\1", s)
    s = re.sub(r"^[,.;:\-\s]+", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _parse_rate_pct(rate_str: str) -> int:
    m = re.match(r"^\s*([+-]?\d+)\s*%?\s*$", str(rate_str or "+4%"))
    return int(m.group(1)) if m else 4


def _sentence_emotion(sentence: str) -> tuple[int, int]:
    """Return subtle natural pacing delta (rate_delta_pct, 0) without artificial pitch warping."""
    low = sentence.lower()
    if any(w in low for w in ("warning", "caution", "careful", "blocked", "danger", "risk", "error", "failed", "cannot", "never")):
        return -4, 0
    if "?" in sentence:
        return -1, 0
    if "!" in sentence or any(w in low for w in ("ready", "on it", "done", "sent", "at your command")):
        return +1, 0
    return 0, 0


def _prosody_segments(text: str, voice_name: str = EDGE_VOICE, base_rate: str = EDGE_RATE) -> list[tuple[str, str, str | None]]:
    """Split text into natural emotional prosody segments without altering any words."""
    base_pct = _parse_rate_pct(base_rate)
    if not supports_pitch(voice_name):
        return [(text, f"{base_pct:+d}%", None)]

    raw_parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    # Merge very short fragments with neighbors for fluid natural pacing
    parts: list[str] = []
    for p in raw_parts:
        if parts and len(p) < 18:
            parts[-1] = f"{parts[-1]} {p}"
        else:
            parts.append(p)
    if not parts or len(parts) > 12:
        dr, dp = _sentence_emotion(text)
        return [(text, f"{max(-20, min(35, base_pct + dr)):+d}%", f"{dp:+d}Hz" if dp else None)]

    out = []
    for p in parts:
        dr, dp = _sentence_emotion(p)
        rate_str = f"{max(-20, min(35, base_pct + dr)):+d}%"
        pitch_str = f"{dp:+d}Hz" if dp else "+0Hz"
        out.append((p, rate_str, pitch_str))
    return out


# ---------------- TTS playback ----------------
_STOP_SPEAK_EVENT = threading.Event()
_SPEAK_GEN_LOCK = threading.Lock()
_SPEAK_GEN = 0
_ACTIVE_OFFLINE_ENGINE = None


def stop_speaking():
    """Immediately interrupt Gemini PCM stream, Edge TTS, or offline speech playback (<25ms)."""
    global _SPEAK_GEN, _ACTIVE_PCM_STREAM
    _STOP_SPEAK_EVENT.set()
    with _SPEAK_GEN_LOCK:
        _SPEAK_GEN += 1
    pcm_st = _ACTIVE_PCM_STREAM
    if pcm_st is not None:
        try:
            pcm_st.abort()
        except Exception:
            pass
    try:
        import pygame
        if pygame.mixer.get_init():
            pygame.mixer.music.stop()
            pygame.mixer.music.unload()
    except Exception:
        pass
    eng = _ACTIVE_OFFLINE_ENGINE
    if eng is not None:
        try:
            eng.stop()
        except Exception:
            pass


def _play_mp3_bytes(data: bytes, gen: int | None = None):
    """Play MP3 bytes straight from RAM via pygame with 15ms stop_speaking() interruption."""
    if not data or _STOP_SPEAK_EVENT.is_set():
        return
    if gen is not None and gen != _SPEAK_GEN:
        return
    import pygame

    if not pygame.mixer.get_init():
        pygame.mixer.init()
    tmp_fallback = None
    try:
        try:
            pygame.mixer.music.load(io.BytesIO(data), "mp3")
        except Exception:
            tmp_fallback = os.path.join(HERE, f"voice_tmp_mem_{os.getpid()}_{time.monotonic_ns()}.mp3")
            with open(tmp_fallback, "wb") as f:
                f.write(data)
            pygame.mixer.music.load(tmp_fallback)
        if _STOP_SPEAK_EVENT.is_set() or (gen is not None and gen != _SPEAK_GEN):
            try:
                pygame.mixer.music.unload()
            except Exception:
                pass
            return
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            if _STOP_SPEAK_EVENT.is_set() or (gen is not None and gen != _SPEAK_GEN):
                pygame.mixer.music.stop()
                break
            time.sleep(0.015)
        try:
            pygame.mixer.music.unload()
        except Exception:
            pass
    finally:
        if tmp_fallback and os.path.exists(tmp_fallback):
            try:
                os.remove(tmp_fallback)
            except OSError:
                pass


def _play_audio(path):
    if _STOP_SPEAK_EVENT.is_set():
        return
    import pygame
    if not pygame.mixer.get_init():
        pygame.mixer.init()
    pygame.mixer.music.load(path)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        if _STOP_SPEAK_EVENT.is_set():
            pygame.mixer.music.stop()
            break
        time.sleep(0.015)
    try:
        pygame.mixer.music.unload()
    except Exception:
        pass


async def _synth_edge_segment(chunk: str, voice_name: str, rate: str, pitch: str | None, connector=None) -> bytes:
    import edge_tts
    buf = bytearray()
    kwargs = {"rate": rate, "connect_timeout": 5, "receive_timeout": 15, "max_retries": 0}
    if pitch:
        kwargs["pitch"] = pitch
    if connector is not None:
        kwargs["connector"] = connector
    comm = edge_tts.Communicate(chunk, voice_name, **kwargs)
    async for ch in comm.stream():
        if ch["type"] == "audio":
            buf.extend(ch["data"])
    return bytes(buf)


def synthesize_edge_sync(text: str, voice_name: str = None, rate_str: str = None) -> bytes:
    """Synthesize Edge TTS synchronously onto the persistent warm event loop & TCPConnector."""
    vname = (voice_name or EDGE_VOICE or "").strip() or "en-US-ChristopherNeural"
    base_rate = rate_str or EDGE_RATE or "+4%"
    base_pct = _parse_rate_pct(base_rate)
    dr, dp = _sentence_emotion(text)
    r_str = f"{max(-20, min(35, base_pct + dr)):+d}%"
    pitch_val = base_pitch_hz(vname) + dp
    p_str = f"{pitch_val:+d}Hz" if (pitch_val and supports_pitch(vname)) else None

    loop, conn = _get_edge_runner()
    if loop is None:
        return asyncio.run(_synth_edge_segment(text, vname, r_str, p_str))

    async def _run():
        nonlocal conn
        try:
            data = await _synth_edge_segment(text, vname, r_str, p_str, connector=conn)
            if data:
                return data
        except Exception:
            conn = _EDGE_CONN
        return await _synth_edge_segment(text, vname, r_str, None, connector=None)

    fut = asyncio.run_coroutine_threadsafe(_run(), loop)
    return fut.result(timeout=20)


async def synthesize_edge_bytes(text):
    """Synthesize a single clean, continuous MP3 stream using the warm persistent Edge connector."""
    return await asyncio.to_thread(synthesize_edge_sync, text, EDGE_VOICE, EDGE_RATE)


def start_edge_stream(text: str, voice_name: str = None, rate_str: str = None):
    """Start Edge TTS synthesis and return (first_chunk, chunk_queue) as soon as first MP3 chunk arrives."""
    import edge_tts

    vname = (voice_name or EDGE_VOICE or "").strip() or "en-US-ChristopherNeural"
    base_rate = rate_str or EDGE_RATE or "+4%"
    base_pct = _parse_rate_pct(base_rate)
    dr, dp = _sentence_emotion(text)
    r_str = f"{max(-20, min(35, base_pct + dr)):+d}%"
    pitch_val = base_pitch_hz(vname) + dp
    p_str = f"{pitch_val:+d}Hz" if (pitch_val and supports_pitch(vname)) else None

    chunk_q = queue.Queue()
    first_ready = threading.Event()
    first_box = []
    loop, conn = _get_edge_runner()

    async def _pump():
        got_any = False
        attempts = [(r_str, p_str, conn), (base_rate, None, None)]
        for rt, pt, cn in attempts:
            try:
                kwargs = {"rate": rt, "connect_timeout": 3, "receive_timeout": 12, "max_retries": 0}
                if pt:
                    kwargs["pitch"] = pt
                if cn is not None:
                    kwargs["connector"] = cn
                comm = edge_tts.Communicate(text, vname, **kwargs)
                async for ch in comm.stream():
                    if ch["type"] == "audio" and ch.get("data"):
                        data = ch["data"]
                        if not got_any:
                            got_any = True
                            first_box.append(data)
                            first_ready.set()
                        else:
                            chunk_q.put(data)
                if got_any:
                    break
            except Exception:
                if got_any:
                    break
                continue
        if not got_any:
            first_ready.set()
        chunk_q.put(None)

    if loop is not None and loop.is_running():
        asyncio.run_coroutine_threadsafe(_pump(), loop)
    else:
        threading.Thread(target=lambda: asyncio.run(_pump()), daemon=True).start()

    first_ready.wait(timeout=12.0)
    if not first_box:
        return None
    return first_box[0], chunk_q


_GREET_CACHE = {}
_GREET_LOCK = threading.Lock()


def get_cached_live_greeting(voice_name: str = None, rate_str: str = None) -> bytes:
    """Return cached MP3 bytes for the Live greeting in the configured bass/base voice."""
    vname = (voice_name or EDGE_VOICE or "").strip() or "en-US-ChristopherNeural"
    r_str = rate_str or EDGE_RATE or "+4%"
    key = (vname, r_str, LIVE_GREETING)
    with _GREET_LOCK:
        cached = _GREET_CACHE.get(key)
        if cached:
            return cached
    data = synthesize_edge_sync(LIVE_GREETING, vname, r_str)
    if data:
        with _GREET_LOCK:
            _GREET_CACHE.clear()
            _GREET_CACHE[key] = data
    return data


def warmup_connections():
    """Pre-warm Groq STT TLS pool + Edge TTS WebSocket connection and cache Live greeting."""
    try:
        key = os.environ.get("GROQ_API_KEY", "").strip()
        if key:
            _stt_session().get("https://api.groq.com/openai/v1/models", headers={"Authorization": "Bearer " + key}, timeout=4)
    except Exception:
        pass
    try:
        get_cached_live_greeting(EDGE_VOICE, EDGE_RATE)
    except Exception:
        pass


def _chunk_speech_smooth(text: str, target_chars: int = 360) -> list[str]:
    """Emit first sentence separately for ultra-fast speech start when reply >160 chars; keep short replies seamless."""
    if len(text) <= 160:
        return [text]
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    if len(sents) <= 1:
        return [text]
    chunks: list[str] = [sents[0]]  # First sentence starts playing immediately while the rest prefetches!
    cur = ""
    for s in sents[1:]:
        cand = f"{cur} {s}".strip() if cur else s
        if cur and len(cand) > target_chars:
            chunks.append(cur)
            cur = s
        else:
            cur = cand
    if cur:
        chunks.append(cur)
    return chunks


def _speak_edge(text, gen: int | None = None):
    """Synthesize smoothly via warm persistent Edge connector into RAM with fast backup voice failover."""
    voice_chain = [EDGE_VOICE]
    if EDGE_VOICE != "en-US-ChristopherNeural":
        voice_chain.append("en-US-ChristopherNeural")

    chunks = _chunk_speech_smooth(text, target_chars=380)
    last_err = None
    for v_try in voice_chain:
        try:
            if len(chunks) == 1:
                if _STOP_SPEAK_EVENT.is_set() or (gen is not None and gen != _SPEAK_GEN):
                    return
                data = synthesize_edge_sync(chunks[0], v_try, EDGE_RATE)
                if not data:
                    raise RuntimeError(f"Empty Edge TTS audio ({v_try})")
                _play_mp3_bytes(data, gen=gen)
                return

            ready: queue.Queue = queue.Queue()

            def _prefetch(vn=v_try):
                try:
                    for ch in chunks:
                        if _STOP_SPEAK_EVENT.is_set() or (gen is not None and gen != _SPEAK_GEN):
                            break
                        data = synthesize_edge_sync(ch, vn, EDGE_RATE)
                        if not data:
                            raise RuntimeError(f"Empty Edge TTS chunk ({vn})")
                        ready.put(data)
                except Exception as e:
                    ready.put(e)
                finally:
                    ready.put(None)

            threading.Thread(target=_prefetch, daemon=True, name="royalty-tts-prefetch").start()
            while True:
                item = ready.get()
                if item is None:
                    return
                if isinstance(item, Exception):
                    raise item
                if _STOP_SPEAK_EVENT.is_set() or (gen is not None and gen != _SPEAK_GEN):
                    return
                _play_mp3_bytes(item, gen=gen)
        except Exception as e:
            last_err = e
            continue
    raise last_err or RuntimeError("Edge TTS unavailable")


def _speak_offline(text, gen: int | None = None):
    global _ACTIVE_OFFLINE_ENGINE
    import pyttsx3
    if _STOP_SPEAK_EVENT.is_set() or (gen is not None and gen != _SPEAK_GEN):
        return
    engine = pyttsx3.init()
    _ACTIVE_OFFLINE_ENGINE = engine
    try:
        rate = engine.getProperty("rate") or 200
        engine.setProperty("rate", min(210, int(rate * 1.02)))
        engine.say(text)
        engine.runAndWait()
    finally:
        if _ACTIVE_OFFLINE_ENGINE is engine:
            _ACTIVE_OFFLINE_ENGINE = None


def _parse_pcm_rate(mime: str) -> int:
    m = re.search(r"rate=(\d+)", mime or "", re.IGNORECASE)
    return int(m.group(1)) if m else 24000


def _speak_gemini_stream(text: str, gen: int | None = None, on_audio_start=None):
    """Stream real Gemini 3.8 Native TTS voices (Neno/Arlo/Finn/Gero) directly to speakers as 24kHz PCM."""
    global _ACTIVE_PCM_STREAM
    client = _get_genai_client()
    if client is None:
        raise RuntimeError("GEMINI_API_KEY not set")
    from google.genai import types
    import sounddevice as sd

    voice_pref = resolve_gemini_voice(GEMINI_VOICE)
    now = time.time()
    errors = []
    for mdl in GEMINI_TTS_MODELS:
        if _STOP_SPEAK_EVENT.is_set() or (gen is not None and gen != _SPEAK_GEN):
            return True
        if _GEMINI_TTS_COOLDOWN.get(mdl, 0.0) > now:
            continue
        use_voice = _GEMINI_LEGACY_MAP.get(voice_pref, "Orus") if mdl.startswith("gemini-2.5") else voice_pref
        stream_out = None
        got_audio = False
        first_chunk = True
        try:
            resp_iter = client.models.generate_content_stream(
                model=mdl,
                contents=text,
                config=types.GenerateContentConfig(
                    response_modalities=["AUDIO"],
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=use_voice)
                        )
                    ),
                ),
            )
            for ch in resp_iter:
                if _STOP_SPEAK_EVENT.is_set() or (gen is not None and gen != _SPEAK_GEN):
                    return True
                cands = getattr(ch, "candidates", None) or []
                if not cands or not getattr(cands[0], "content", None):
                    continue
                for part in getattr(cands[0].content, "parts", None) or []:
                    idata = getattr(part, "inline_data", None)
                    raw = getattr(idata, "data", None) if idata else None
                    if not raw:
                        continue
                    mime = (getattr(idata, "mime_type", "") or "").lower()
                    pcm = raw
                    if first_chunk and ("wav" in mime or raw[:4] == b"RIFF"):
                        if len(raw) > 44:
                            pcm = raw[44:]
                        else:
                            continue
                    if len(pcm) % 2 == 1:
                        pcm = pcm[:-1]
                    if not pcm:
                        continue
                    if stream_out is None:
                        sr = _parse_pcm_rate(mime)
                        stream_out = sd.RawOutputStream(samplerate=sr, channels=1, dtype="int16", blocksize=0)
                        stream_out.start()
                        _ACTIVE_PCM_STREAM = stream_out
                        if on_audio_start:
                            try:
                                on_audio_start()
                            except Exception:
                                pass
                    got_audio = True
                    first_chunk = False
                    slice_bytes = 1920
                    for off in range(0, len(pcm), slice_bytes):
                        if _STOP_SPEAK_EVENT.is_set() or (gen is not None and gen != _SPEAK_GEN):
                            stream_out.abort()
                            return True
                        stream_out.write(pcm[off : off + slice_bytes])
            if got_audio:
                return True
            errors.append(f"{mdl}: empty audio")
        except Exception as e:
            msg = str(e)
            low_msg = msg.lower()
            if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                # Daily/free-tier quota exhaustion wastes >1s/turn if retried every 45s — cool down 10 min
                if any(tok in low_msg for tok in ("quota", "free_tier", "per day", "limit: 0")):
                    _GEMINI_TTS_COOLDOWN[mdl] = time.time() + 600.0
                else:
                    _GEMINI_TTS_COOLDOWN[mdl] = time.time() + 90.0
            elif "404" in msg or "NOT_FOUND" in msg:
                _GEMINI_TTS_COOLDOWN[mdl] = time.time() + 600.0
            errors.append(f"{mdl}: {msg[:100]}")
            if got_audio:
                return True
        finally:
            if stream_out is not None:
                try:
                    if not _STOP_SPEAK_EVENT.is_set():
                        stream_out.stop()
                    stream_out.close()
                except Exception:
                    pass
                if _ACTIVE_PCM_STREAM is stream_out:
                    _ACTIVE_PCM_STREAM = None
    raise RuntimeError("; ".join(errors or ["No Gemini TTS model available"]))


def speak(text, smart_rewrite=False, on_audio_start=None):
    """Speak cleanly with Gemini 3.8 Native TTS (Neno default) -> Edge Multilingual -> Windows offline."""
    global _SPEAK_GEN
    spoken = speakable(text, smart_rewrite=smart_rewrite)
    if not spoken:
        return None
    with _SPEAK_GEN_LOCK:
        _SPEAK_GEN += 1
        my_gen = _SPEAK_GEN
        _STOP_SPEAK_EVENT.clear()

    if os.environ.get("GEMINI_API_KEY", "").strip():
        try:
            _speak_gemini_stream(spoken, gen=my_gen, on_audio_start=on_audio_start)
            return "stopped" if (_STOP_SPEAK_EVENT.is_set() or my_gen != _SPEAK_GEN) else f"gemini-tts:{GEMINI_VOICE.lower()}"
        except Exception:
            pass

    edge_text = _clean_for_speech(text, space_acronyms=True) or spoken
    for name, fn in (("edge", _speak_edge), ("offline-windows", _speak_offline)):
        if _STOP_SPEAK_EVENT.is_set() or my_gen != _SPEAK_GEN:
            return "stopped"
        try:
            if on_audio_start:
                try:
                    on_audio_start()
                except Exception:
                    pass
            fn(edge_text, gen=my_gen)
            return "stopped" if (_STOP_SPEAK_EVENT.is_set() or my_gen != _SPEAK_GEN) else name
        except Exception:
            continue
    return None
