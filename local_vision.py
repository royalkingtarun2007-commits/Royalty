"""
local_vision.py — Fast, UTF-8-safe, zero-API-limit local Windows WinRT OCR engine for ROYALTY.

Uses Windows 10/11 built-in `Windows.Media.Ocr.OcrEngine` inside one warm background
PowerShell/.NET WinRT worker process using a compiled StringBuilder JSON serializer
(no slow PowerShell ConvertTo-Json overhead) and explicit UTF-8 streams.
"""

from __future__ import annotations

import ctypes
import difflib
import json
import os
import re
import subprocess
import tempfile
import threading
import time

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

_LOCK = threading.Lock()
_PROC: subprocess.Popen | None = None
_PS_PATH: str | None = None
_IMG_PATH: str = os.path.join(tempfile.gettempdir(), f"royalty_ocr_{os.getpid()}.bmp")

_PS_WORKER = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine,Windows.Media.Ocr,ContentType=WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.GetAwaiter().GetResult()
}
function Esc([string]$s) {
    if ($null -eq $s) { return '""' }
    $clean = ($s -replace '[\x00-\x1F]', ' ').Replace('\', '\\').Replace('"', '\"')
    return '"' + $clean + '"'
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new("en-US"))
}
if (-not $engine) {
    Write-Output "ERR|no_ocr_engine"
    [Console]::Out.Flush()
    exit 1
}
Write-Output ("READY|" + $engine.RecognizerLanguage.LanguageTag)
[Console]::Out.Flush()
while ($null -ne ($imgPath = [Console]::In.ReadLine())) {
    if (-not $imgPath) { continue }
    try {
        $fs = [System.IO.File]::OpenRead($imgPath)
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $res = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $stream.Dispose()
        $fs.Dispose()
        $bitmap.Dispose()
        $sb = [System.Text.StringBuilder]::new(4096)
        [void]$sb.Append('{"status":"ok","lines":[')
        $firstL = $true
        foreach ($ln in $res.Lines) {
            if (-not $firstL) { [void]$sb.Append(',') }
            $firstL = $false
            [void]$sb.Append('{"text":').Append((Esc $ln.Text)).Append(',"words":[')
            $firstW = $true
            foreach ($w in $ln.Words) {
                if (-not $firstW) { [void]$sb.Append(',') }
                $firstW = $false
                [void]$sb.Append('{"text":').Append((Esc $w.Text))
                [void]$sb.Append(',"x":').Append([int]$w.BoundingRect.X)
                [void]$sb.Append(',"y":').Append([int]$w.BoundingRect.Y)
                [void]$sb.Append(',"w":').Append([int]$w.BoundingRect.Width)
                [void]$sb.Append(',"h":').Append([int]$w.BoundingRect.Height).Append('}')
            }
            [void]$sb.Append(']}')
        }
        [void]$sb.Append(']}')
        Write-Output $sb.ToString()
    } catch {
        Write-Output ('{"status":"error","error":' + (Esc $_.Exception.Message) + '}')
    }
    [Console]::Out.Flush()
}
"""


def _ensure_worker_locked() -> subprocess.Popen | None:
    global _PROC, _PS_PATH
    if _PROC is not None and _PROC.poll() is None:
        return _PROC
    if not _PS_PATH or not os.path.isfile(_PS_PATH):
        _PS_PATH = os.path.join(tempfile.gettempdir(), f"royalty_ocr_worker_v2_{os.getpid()}.ps1")
        with open(_PS_PATH, "w", encoding="utf-8") as fh:
            fh.write(_PS_WORKER)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", _PS_PATH],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=flags,
        )
        ready = (proc.stdout.readline() or "").strip() if proc.stdout else ""
        if ready.startswith("READY|"):
            _PROC = proc
            return _PROC
        proc.kill()
    except Exception:
        pass
    _PROC = None
    return None


def warmup():
    """Start the local WinRT OCR worker in background so subsequent calls stay fast."""
    def _bg():
        with _LOCK:
            _ensure_worker_locked()

    threading.Thread(target=_bg, daemon=True, name="local-ocr-warmup").start()


def _run_worker_on_pil(pil_img) -> dict:
    with _LOCK:
        proc = _ensure_worker_locked()
        if proc is None or proc.stdin is None or proc.stdout is None:
            return {}
        try:
            pil_img.convert("RGB").save(_IMG_PATH, "BMP")
            proc.stdin.write(_IMG_PATH + "\n")
            proc.stdin.flush()
            raw = proc.stdout.readline()
            return json.loads(raw or "{}")
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
            globals()["_PROC"] = None
            return {}


def ocr_image(
    pil_img,
    offset: tuple[int, int] = (0, 0),
    max_width: int = 1360,
    upscale: float = 1.0,
    dark_retry: bool = True,
) -> list[dict]:
    """Run local Windows OCR on a PIL image and return grouped lines with exact screen coordinates."""
    if pil_img is None:
        return []
    ox, oy = int(offset[0]), int(offset[1])
    img = pil_img
    scale = float(upscale or 1.0)
    if scale == 1.0 and max_width > 0 and img.width > max_width:
        scale = max_width / float(img.width)
    if scale != 1.0 and scale > 0:
        img = img.resize((max(1, int(round(img.width * scale))), max(1, int(round(img.height * scale)))))

    data = _run_worker_on_pil(img)
    lines_raw = data.get("lines") or []

    # Auto contrast-invert retry when dark-mode UI yields zero lines
    if dark_retry and not lines_raw and img.width >= 60 and img.height >= 40:
        try:
            from PIL import ImageOps, ImageStat

            gray = img.convert("L")
            mean_luma = ImageStat.Stat(gray).mean[0]
            if mean_luma < 95:
                boosted = ImageOps.autocontrast(ImageOps.invert(gray), cutoff=1).convert("RGB")
                data2 = _run_worker_on_pil(boosted)
                lines_raw = data2.get("lines") or []
        except Exception:
            pass

    if not lines_raw:
        return []

    out = []
    for ln in lines_raw:
        text = (ln.get("text") or "").strip()
        words_raw = ln.get("words") or []
        if not text or not words_raw:
            continue
        words = []
        min_x = 10**9
        min_y = 10**9
        max_r = -10**9
        max_b = -10**9
        for w in words_raw:
            wx = int(round(w["x"] / scale)) + ox
            wy = int(round(w["y"] / scale)) + oy
            ww = max(1, int(round(w["w"] / scale)))
            wh = max(1, int(round(w["h"] / scale)))
            min_x = min(min_x, wx)
            min_y = min(min_y, wy)
            max_r = max(max_r, wx + ww)
            max_b = max(max_b, wy + wh)
            words.append({
                "text": w["text"],
                "x": wx + ww // 2,
                "y": wy + wh // 2,
                "w": ww,
                "h": wh,
            })
        out.append({
            "text": text,
            "x": (min_x + max_r) // 2,
            "y": (min_y + max_b) // 2,
            "w": max(1, max_r - min_x),
            "h": max(1, max_b - min_y),
            "top": min_y,
            "bottom": max_b,
            "words": words,
        })
    return out


def ocr_screen(bbox: tuple[int, int, int, int] | None = None, max_width: int = 1360, upscale: float = 1.0) -> dict:
    """Capture screen (or crop bbox) and return OCR lines with exact screen pixel centers."""
    from PIL import ImageGrab

    t0 = time.time()
    shot = ImageGrab.grab(bbox=bbox)
    ox, oy = (int(bbox[0]), int(bbox[1])) if bbox else (0, 0)
    lines = ocr_image(shot, offset=(ox, oy), max_width=max_width, upscale=upscale)
    return {
        "status": "ok",
        "elapsed_ms": round((time.time() - t0) * 1000),
        "lines": lines,
    }


def ocr_window(hwnd: int, frac_box: tuple[float, float, float, float] | None = None, max_width: int = 1360) -> dict:
    """OCR a window handle (or fractional sub-region like right chat pane) locally."""
    try:
        import win32gui

        rect = win32gui.GetWindowRect(int(hwnd))
    except Exception as e:
        return {"status": "error", "error": str(e), "lines": []}

    l, t, r, b = rect
    w = max(1, r - l)
    h = max(1, b - t)
    if frac_box:
        fl, ft, fr, fb = frac_box
        bbox = (
            max(0, l + int(w * fl)),
            max(0, t + int(h * ft)),
            max(1, l + int(w * fr)),
            max(1, t + int(h * fb)),
        )
    else:
        bbox = (max(0, l), max(0, t), max(1, r), max(1, b))
    return ocr_screen(bbox=bbox, max_width=max_width)


def find_text_coords(
    query: str | list[str] | tuple[str, ...],
    bbox: tuple[int, int, int, int] | None = None,
    min_y: int = 0,
    max_width: int = 1360,
) -> dict | None:
    """Locate visible text on screen via local Windows OCR and return exact clickable (x, y) center."""
    queries = [query] if isinstance(query, str) else list(query)
    clean_qs = [re.sub(r"\s+", " ", str(q or "").strip()).lower() for q in queries if str(q or "").strip()]
    if not clean_qs:
        return None

    res = ocr_screen(bbox=bbox, max_width=max_width)
    lines = res.get("lines") or []
    best = None

    for q in clean_qs:
        q_words = [w for w in re.split(r"\W+", q) if w]
        for ln in lines:
            if ln["y"] < min_y:
                continue
            ltxt = re.sub(r"\s+", " ", ln["text"]).strip().lower()
            if ltxt == q:
                cand = (100, ln["x"], ln["y"], ln["w"], ln["h"], ln["text"])
                if best is None or cand[0] > best[0]:
                    best = cand
            elif q in ltxt:
                matched_words = [w for w in ln["words"] if any(qw in w["text"].lower() for qw in q_words)]
                if matched_words:
                    mx = sum(w["x"] for w in matched_words) // len(matched_words)
                    my = sum(w["y"] for w in matched_words) // len(matched_words)
                else:
                    mx, my = ln["x"], ln["y"]
                cand = (85, mx, my, ln["w"], ln["h"], ln["text"])
                if best is None or cand[0] > best[0]:
                    best = cand
            elif q_words:
                hits = sum(1 for qw in q_words if qw in ltxt)
                if hits >= max(1, len(q_words) - (1 if len(q_words) >= 3 else 0)):
                    ratio = hits / len(q_words)
                    if ratio >= 0.66:
                        matched_words = [w for w in ln["words"] if any(qw in w["text"].lower() for qw in q_words)]
                        mx = (sum(w["x"] for w in matched_words) // len(matched_words)) if matched_words else ln["x"]
                        my = (sum(w["y"] for w in matched_words) // len(matched_words)) if matched_words else ln["y"]
                        cand = (int(50 + ratio * 30), mx, my, ln["w"], ln["h"], ln["text"])
                        if best is None or cand[0] > best[0]:
                            best = cand

    # Fuzzy fallback for minor button/UI spelling mistakes (e.g. "Submt" -> "Submit")
    if best is None and lines:
        for q in clean_qs:
            for ln in lines:
                if ln["y"] < min_y:
                    continue
                ltxt = re.sub(r"\s+", " ", ln["text"]).strip().lower()
                r_line = difflib.SequenceMatcher(None, q, ltxt).ratio()
                if r_line >= 0.76:
                    cand = (int(45 + r_line * 25), ln["x"], ln["y"], ln["w"], ln["h"], ln["text"])
                    if best is None or cand[0] > best[0]:
                        best = cand
                for w in ln["words"]:
                    wt = w["text"].strip().lower()
                    if len(wt) < 3:
                        continue
                    rw = difflib.SequenceMatcher(None, q, wt).ratio()
                    if rw >= 0.76:
                        cand = (int(45 + rw * 25), w["x"], w["y"], w["w"], w["h"], w["text"])
                        if best is None or cand[0] > best[0]:
                            best = cand

    if best is None:
        return None
    return {
        "x": best[1],
        "y": best[2],
        "w": best[3],
        "h": best[4],
        "label": best[5][:80],
        "via": "local_ocr",
    }
