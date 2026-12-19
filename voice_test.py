"""
voice_test.py - checks whether free voice is good enough for the agent.

Install (Python 3.11 recommended):
    pip install requests sounddevice numpy pygame edge-tts pyttsx3
    pip install faster-whisper        (optional, only for the offline test)

Modes:
    python voice_test.py stt          mic -> Groq Whisper (free cloud)   -> prints what it heard
    python voice_test.py stt-local    mic -> faster-whisper (offline)    -> prints what it heard
    python voice_test.py tts          plays the same sentences with each voice so you can compare
    python voice_test.py loop         the real thing: you speak, the agent answers, it speaks back

Push-to-talk: press Enter to start recording, Enter again to stop.
Needs GROQ_API_KEY in .env for the cloud speech-to-text.
"""
import env_loader  # loads keys from .env
import os
import re
import sys
import time
import wave
import asyncio
import requests

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
HERE = os.path.dirname(os.path.abspath(__file__))

STT_MODEL = "whisper-large-v3-turbo"
EDGE_VOICE = "en-IN-NeerjaNeural"          # Indian English; try en-US-AriaNeural to compare
GROQ_TTS_MODEL = "canopylabs/orpheus-v1-english"
GROQ_TTS_VOICE = "hannah"
HINT = "BTC, Bitcoin, ETH, CoinDCX, INR, USDT, market report, limit order, portfolio, Gmail, Ravi"
SAMPLES = [
    "Bitcoin is trading at fifty nine lakh rupees, down about two percent today.",
    "Your order is ready. Type yes to place it.",
    "Your portfolio is worth \u20b92,371 and the RSI is thirty four.",
]


# ---------------- recording ----------------
def record():
    import numpy as np
    import sounddevice as sd
    frames = []
    input("Press Enter to START recording... ")
    with sd.InputStream(samplerate=16000, channels=1, dtype="int16",
                        callback=lambda data, n, t, s: frames.append(data.copy())):
        input("Recording - speak now. Press Enter to STOP. ")
    if not frames:
        raise RuntimeError("no audio captured (check microphone permission and default device)")
    audio = np.concatenate(frames)
    path = os.path.join(HERE, "voice_tmp_input.wav")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(audio.tobytes())
    rms = float(np.sqrt(np.mean(audio.astype("float64") ** 2)))
    return path, len(audio) / 16000, rms


# ---------------- speech to text ----------------
def transcribe_cloud(path):
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise RuntimeError("GROQ_API_KEY not set")
    start = time.time()
    with open(path, "rb") as f:
        r = requests.post("https://api.groq.com/openai/v1/audio/transcriptions",
                          headers={"Authorization": "Bearer " + key},
                          files={"file": ("speech.wav", f, "audio/wav")},
                          data={"model": STT_MODEL, "language": "en", "temperature": "0",
                                "prompt": HINT, "response_format": "json"}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"Groq STT error {r.status_code}: {r.text[:200]}")
    return r.json()["text"].strip(), round(time.time() - start, 2)


def transcribe_local(path):
    from faster_whisper import WhisperModel
    start = time.time()
    model = WhisperModel("base.en", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(path, language="en", initial_prompt=HINT)
    text = " ".join(s.text.strip() for s in segments)
    return text.strip(), round(time.time() - start, 2)


# ---------------- text to speech ----------------
def speakable(text, limit=600):
    """Make a reply pleasant to hear: no markdown, rupee sign spoken, not too long."""
    text = re.sub(r"[*#`_>|]", "", text)
    text = text.replace("\u20b9", "rupees ")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        cut = text[:limit]
        text = cut[:cut.rfind(". ") + 1] if ". " in cut else cut
    return text


def play(path):
    import pygame
    pygame.mixer.init()
    pygame.mixer.music.load(path)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        time.sleep(0.1)
    pygame.mixer.music.unload()


def _speak_edge(text):
    """Generate sentence by sentence in a background thread and play as each is ready."""
    import queue
    import threading
    import edge_tts
    sentences = [x for x in re.split(r"(?<=[.!?])\s+", text) if x.strip()] or [text]
    ready = queue.Queue()

    def worker():
        for i, sentence in enumerate(sentences):
            try:
                path = os.path.join(HERE, f"voice_tmp_{i}.mp3")
                asyncio.run(edge_tts.Communicate(sentence, EDGE_VOICE).save(path))
                ready.put(path)
            except Exception as e:  # report to the main thread
                ready.put(e)
                return
        ready.put(None)

    threading.Thread(target=worker, daemon=True).start()
    while True:
        item = ready.get()
        if item is None:
            return None
        if isinstance(item, Exception):
            raise item
        play(item)
        os.remove(item)


def _speak_groq(text):
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise RuntimeError("GROQ_API_KEY not set")
    r = requests.post("https://api.groq.com/openai/v1/audio/speech",
                      headers={"Authorization": "Bearer " + key},
                      json={"model": GROQ_TTS_MODEL, "input": text[:190], "voice": GROQ_TTS_VOICE,
                            "response_format": "wav"}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"Groq TTS error {r.status_code}: {r.text[:600]}")
    path = os.path.join(HERE, "voice_tmp_out.wav")
    with open(path, "wb") as f:
        f.write(r.content)
    return path


def _speak_offline(text):
    import pyttsx3
    engine = pyttsx3.init()
    engine.say(text)
    engine.runAndWait()
    return None


BACKENDS = [("edge", _speak_edge), ("groq-orpheus", _speak_groq), ("offline-windows", _speak_offline)]


def speak(text, only=None):
    """Speak with the first backend that works (or only the named one). Returns its name."""
    for name, fn in BACKENDS:
        if only and name != only:
            continue
        try:
            start = time.time()
            path = fn(text)
            made = round(time.time() - start, 2)
            if path:
                play(path)
                os.remove(path)
            print(f"   [voice: {name}, {made}s{' total incl. playing' if not path else ' to generate'}]")
            return name
        except Exception as e:
            print(f"   [voice {name} failed: {str(e)[:700]}]")
    return None


# ---------------- modes ----------------
def mode_stt(local=False):
    print("Try: 'How is Bitcoin looking?'  then  'Buy five hundred rupees of BTC'  "
          "then  'Mail Ravi that the meeting moved to Friday'\n")
    while True:
        path, secs, rms = record()
        print(f"(mic level {rms:.0f}{' - very quiet, the text may be wrong' if rms < 150 else ''})")
        try:
            text, took = (transcribe_local if local else transcribe_cloud)(path)
            print(f"\nHeard ({took}s for {secs:.1f}s of audio): {text}\n")
        except Exception as e:
            print(f"\nFAILED: {e}\n")
        if input("Again? (Enter = yes, q = quit) ").strip().lower() == "q":
            break


def mode_tts():
    for name, _ in BACKENDS:
        print(f"\n=== {name} ===")
        for s in SAMPLES:
            print(" ", speakable(s))
            speak(speakable(s), only=name)
    print("\nWhich voice sounded best? Tell me, and mention any that failed.")


def mode_loop():
    from main import handle, trade_tool, turns  # the real agent
    print("Voice loop. Speak a command; press Enter to start/stop. Ctrl+C to quit.\n")
    while True:
        path, secs, rms = record()
        if rms < 150:
            print(f"Too quiet (mic level {rms:.0f}), not sent. Speak closer to the microphone.\n")
            continue
        t0 = time.time()
        try:
            text, stt_s = transcribe_cloud(path)
        except Exception as e:
            print("STT failed:", e)
            continue
        print(f"\nYou said ({stt_s}s): {text}")
        if not text:
            continue
        t1 = time.time()
        try:
            answer, provider = handle(text)
        except RuntimeError as e:
            print("Brain unavailable:", e)
            continue
        print(f"Agent ({provider}, {round(time.time() - t1, 2)}s): {answer}\n")
        speak(speakable(answer))
        if trade_tool.has_pending():
            print("=== ORDER READY (NOT placed yet) ===\n" + trade_tool.pending_summary())
            if input("Type YES to place it (anything else cancels): ").strip().lower() == "yes":
                print("[ORDER]", trade_tool.execute_pending())
            else:
                trade_tool.cancel_pending()
                print("[ORDER] cancelled")
        print(f"(total from end of speech to answer: {round(time.time() - t0, 2)}s)\n")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        if mode == "stt":
            mode_stt()
        elif mode == "stt-local":
            mode_stt(local=True)
        elif mode == "tts":
            mode_tts()
        elif mode == "loop":
            mode_loop()
        else:
            print(__doc__)
    except KeyboardInterrupt:
        print("\nbye")