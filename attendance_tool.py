"""
attendance_tool.py — Daily Attendance Sheet Extractor, Formatter, Config & WhatsApp Dispatcher for ROYALTY.

Capabilities:
  - Extracts handwritten regular & LE absentee roll numbers from rotated/vertical or upright photos.
  - Formats messages to Tarun's exact college format:
        CSE- II C
        Date : DD.MM.YYYY(FN/AN)
        Absentees: N

        <sorted regular rolls>,

        LE - <sorted LE rolls>
  - Remembers default class name, daily WhatsApp recipients, and skip-Sundays preference.
  - Dispatches to one or multiple WhatsApp contacts inside a single priority control session and returns focus to ROYALTY.
"""

from __future__ import annotations

import datetime
import io
import json
import os
import re
import time

from PIL import Image, ImageOps

import env_loader  # noqa: F401
import system_tool

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "attendance_config.json")
UPLOAD_DIR = os.path.join(HERE, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

DEFAULT_CONFIG = {
    "class_name": "CSE- II C",
    "default_contacts": [],
    "skip_sundays": True,
    "fn_cutoff_hour": 12,
    "fn_cutoff_minute": 30,
    "last_image_path": "",
    "last_sent": {},
    "history": [],
}

VISION_MODELS = ("gemini-3.5-flash-lite", "gemini-3.5-flash")

_EXTRACT_PROMPT = (
    "Extract ALL handwritten college absentee roll numbers from this attendance paper. "
    "IMPORTANT: The photo may be rotated 90 degrees sideways — carefully inspect all lines in natural writing order. "
    "Ignore any scratched-out / crossed-out letters at the edge or header labels. "
    "Separate REGULAR alphanumeric roll numbers (like C9, D1, E0, F4, G7, H2, J6, K1) from "
    "Lateral Entry (LE) numeric roll numbers written after 'LE' or 'LE-' (like 15, 16, 17, 19, 20, 21). "
    "Return ONLY two lines in this exact format:\n"
    "REGULAR: C9, D1, ...\n"
    "LE: 15, 16, ..."
)


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            if isinstance(saved, dict):
                cfg.update(saved)
        except Exception:
            pass
    if not isinstance(cfg.get("default_contacts"), list):
        cfg["default_contacts"] = []
    if not isinstance(cfg.get("last_sent"), dict):
        cfg["last_sent"] = {}
    if not isinstance(cfg.get("history"), list):
        cfg["history"] = []
    return cfg


def save_config(cfg: dict) -> dict:
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, CONFIG_FILE)
    return cfg


def current_date_and_session(dt: datetime.datetime | None = None, session_override: str = "") -> tuple[str, str, bool]:
    """Return (DD.MM.YYYY, 'FN'|'AN', is_sunday)."""
    now = dt or datetime.datetime.now()
    date_str = now.strftime("%d.%m.%Y")
    is_sunday = now.weekday() == 6
    ov = (session_override or "").strip().upper()
    if ov in ("FN", "AN"):
        return date_str, ov, is_sunday
    cfg = load_config()
    cutoff_h = int(cfg.get("fn_cutoff_hour", 12))
    cutoff_m = int(cfg.get("fn_cutoff_minute", 30))
    sess = "FN" if (now.hour, now.minute) < (cutoff_h, cutoff_m) else "AN"
    return date_str, sess, is_sunday


def _reg_sort_key(code: str) -> tuple[str, int, str]:
    m = re.match(r"^([A-Z]+)(\d+)$", code)
    if m:
        return (m.group(1), int(m.group(2)), code)
    return ("~", 0, code)


def _le_sort_key(code: str) -> tuple[int, str]:
    m = re.search(r"(\d+)", code)
    return (int(m.group(1)) if m else 99999, code)


def parse_roll_lists(raw_text: str) -> tuple[list[str], list[str]]:
    """Parse regular roll numbers and LE numbers from vision output or raw pasted text."""
    txt = (raw_text or "").strip()
    if not txt:
        return [], []

    reg_part = txt
    le_part = ""

    m_le_block = re.search(r"(?:^|\n)\s*LE\s*[:\-–—]?\s*(.*)$", txt, re.IGNORECASE | re.DOTALL)
    if m_le_block:
        le_part = m_le_block.group(1).strip()
        reg_part = txt[: m_le_block.start()].strip()

    # Handle JSON if a caller passed JSON string
    if txt.startswith("{") and "}" in txt:
        try:
            obj = json.loads(txt)
            regs_j = [str(x).strip().upper() for x in (obj.get("regular") or []) if str(x).strip()]
            les_j = [re.sub(r"^LE\s*[-:]?\s*", "", str(x).strip().upper()) for x in (obj.get("le") or []) if str(x).strip()]
            return sorted(dict.fromkeys(regs_j), key=_reg_sort_key), sorted(dict.fromkeys(les_j), key=_le_sort_key)
        except Exception:
            pass

    reg_part = re.sub(r"(?im)^\s*REGULAR\s*:\s*", "", reg_part)
    # Match tokens like C9, D1, AA0, or standalone 2-char alphanumeric codes
    reg_tokens = re.findall(r"\b([A-Z]{1,2}\s*\d{1,2})\b", reg_part.upper())
    regular = []
    seen_reg = set()
    for tok in reg_tokens:
        clean = re.sub(r"\s+", "", tok)
        if clean.startswith("LE"):
            continue
        if clean not in seen_reg:
            seen_reg.add(clean)
            regular.append(clean)

    # Fallback: if NO alphanumeric prefixes exist and raw text also contains LE tokens inside reg_part
    le_tokens = []
    if le_part:
        le_clean = re.sub(r"\bLE\b\s*[-–—:]?\s*", "", le_part.upper())
        for tok in re.findall(r"\b(\d{1,3}[A-Z]?)\b", le_clean):
            if tok not in le_tokens:
                le_tokens.append(tok)

    regular.sort(key=_reg_sort_key)
    le_tokens.sort(key=_le_sort_key)
    return regular, le_tokens


def format_attendance_message(
    regular: list[str],
    le: list[str],
    class_name: str = "",
    date_str: str = "",
    session: str = "",
    total_override: int | None = None,
) -> dict:
    """Format parsed roll numbers into Tarun's exact attendance message template."""
    cfg = load_config()
    cls_nm = (class_name or cfg.get("class_name") or "CSE- II C").strip()
    d_default, s_default, is_sun = current_date_and_session(session_override=session)
    d_final = (date_str or d_default).strip()
    s_final = (session or s_default).strip().upper()
    if s_final not in ("FN", "AN"):
        s_final = s_default

    reg_clean = sorted(dict.fromkeys(r.strip().upper() for r in regular if str(r).strip()), key=_reg_sort_key)
    le_clean = sorted(dict.fromkeys(re.sub(r"^LE\s*[-:]?\s*", "", str(x).strip().upper()) for x in le if str(x).strip()), key=_le_sort_key)

    total = int(total_override) if (total_override is not None and int(total_override) >= 0) else (len(reg_clean) + len(le_clean))

    lines = [
        cls_nm,
        f"Date : {d_final}({s_final})",
        f"Absentees: {total}",
        "",
    ]
    if reg_clean and le_clean:
        lines.append(", ".join(reg_clean) + ",")
        lines.append("")
        lines.append("LE - " + ", ".join(le_clean))
    elif reg_clean:
        lines.append(", ".join(reg_clean))
    elif le_clean:
        lines.append("LE - " + ", ".join(le_clean))

    return {
        "class_name": cls_nm,
        "date": d_final,
        "session": s_final,
        "is_sunday": is_sun,
        "absentees_count": total,
        "regular": reg_clean,
        "le": le_clean,
        "message": "\n".join(lines).strip(),
    }


def _load_image_jpeg_bytes(image_path: str = "", image_bytes: bytes | None = None) -> tuple[bytes, str]:
    """Load image from bytes, file path, or Windows clipboard and return resized RGB JPEG bytes + saved path."""
    saved_path = ""
    if image_bytes:
        with Image.open(io.BytesIO(image_bytes)) as im:
            img = ImageOps.exif_transpose(im).copy()
        saved_path = os.path.join(UPLOAD_DIR, f"att_{time.strftime('%Y%m%d_%H%M%S')}.jpg")
        img.convert("RGB").save(saved_path, "JPEG", quality=90)
    elif image_path:
        low = image_path.strip().lower()
        if low == "clipboard":
            from PIL import ImageGrab

            clip = ImageGrab.grabclipboard()
            if isinstance(clip, Image.Image):
                img = ImageOps.exif_transpose(clip).copy()
                saved_path = os.path.join(UPLOAD_DIR, f"att_clip_{time.strftime('%Y%m%d_%H%M%S')}.jpg")
                img.convert("RGB").save(saved_path, "JPEG", quality=90)
            elif isinstance(clip, list) and clip and os.path.isfile(clip[0]):
                with Image.open(clip[0]) as im:
                    img = ImageOps.exif_transpose(im).copy()
                saved_path = clip[0]
            else:
                raise ValueError("Clipboard does not currently contain an attendance image.")
        else:
            resolved = system_tool._resolve_path(image_path) if hasattr(system_tool, "_resolve_path") else os.path.abspath(image_path)
            if hasattr(system_tool, "_is_protected_path"):
                blocked, reason = system_tool._is_protected_path(resolved, write=False)
                if blocked:
                    raise PermissionError(reason)
            if not os.path.isfile(resolved):
                raise FileNotFoundError(f"Attendance image not found: '{image_path}'")
            with Image.open(resolved) as im:
                img = ImageOps.exif_transpose(im).copy()
            saved_path = resolved
    else:
        raise ValueError("Provide an image file, uploaded image bytes, or image_path='clipboard'.")

    max_dim = 1400
    if max(img.width, img.height) > max_dim:
        scale = max_dim / float(max(img.width, img.height))
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))))

    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=90)
    return buf.getvalue(), saved_path


def _extract_raw_text_with_vision(jpeg_bytes: bytes) -> tuple[str, str]:
    """Read handwritten absentee sheet quickly using Gemini Vision with 18s timeout."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=18000))
            parts = [
                types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"),
                _EXTRACT_PROMPT,
            ]
            cfg = types.GenerateContentConfig(max_output_tokens=400, temperature=0.0)
            for model in VISION_MODELS:
                try:
                    resp = client.models.generate_content(model=model, contents=parts, config=cfg)
                    txt = (getattr(resp, "text", None) or "").strip()
                    if txt:
                        return txt, model
                except Exception:
                    continue
        except Exception:
            pass
    return "", ""


def extract_and_format(
    image_path: str = "",
    image_bytes: bytes | None = None,
    raw_text: str = "",
    class_name: str = "",
    date_str: str = "",
    session: str = "",
) -> dict:
    """Extract handwritten absentee rolls from photo (or parse raw_text) and return formatted attendance card."""
    saved_path = ""
    vision_model = ""
    extracted_raw = (raw_text or "").strip()

    if not extracted_raw:
        try:
            jpeg_bytes, saved_path = _load_image_jpeg_bytes(image_path=image_path, image_bytes=image_bytes)
        except Exception as exc:
            return {"status": "error", "error": str(exc)}

        if saved_path:
            cfg = load_config()
            cfg["last_image_path"] = saved_path
            save_config(cfg)

        extracted_raw, vision_model = _extract_raw_text_with_vision(jpeg_bytes)
        if not extracted_raw:
            return {
                "status": "error",
                "error": "Could not read handwritten roll numbers from image (check GEMINI_API_KEY or retry).",
            }

    reg, le = parse_roll_lists(extracted_raw)
    if not reg and not le:
        return {
            "status": "error",
            "error": f"No roll numbers detected from input: {extracted_raw[:200]}",
        }

    formatted = format_attendance_message(
        reg, le, class_name=class_name, date_str=date_str, session=session
    )
    return {
        "status": "ok",
        **formatted,
        "image_path": saved_path,
        "vision_model": vision_model or "text_parser",
        "raw_extracted": extracted_raw,
    }


def _normalize_recipients(recipients) -> list[str]:
    if isinstance(recipients, str):
        items = [p.strip() for p in re.split(r"[,;\n]+", recipients) if p.strip()]
    elif isinstance(recipients, (list, tuple)):
        items = [str(p).strip() for p in recipients if str(p).strip()]
    else:
        items = []
    seen, out = set(), []
    for it in items:
        low = it.lower()
        if low not in seen:
            seen.add(low)
            out.append(it)
    return out


def send_attendance(
    message: str = "",
    image_path: str = "",
    image_bytes: bytes | None = None,
    raw_text: str = "",
    recipients=None,
    class_name: str = "",
    date_str: str = "",
    session: str = "",
    allow_sunday: bool = False,
) -> dict:
    """Format (if needed) and send today's attendance message to saved or specified WhatsApp contacts (skips Sundays by default)."""
    cfg = load_config()
    d_def, s_def, is_sun = current_date_and_session(session_override=session)
    if is_sun and cfg.get("skip_sundays", True) and not bool(allow_sunday):
        return {
            "status": "skipped_sunday",
            "is_sunday": True,
            "date": d_def,
            "error": "Today is Sunday — daily attendance is automatically skipped on Sundays unless allow_sunday=True is confirmed.",
        }

    targets = _normalize_recipients(recipients) if recipients else _normalize_recipients(cfg.get("default_contacts"))
    if not targets:
        return {
            "status": "needs_contacts",
            "error": "No WhatsApp contacts configured for attendance. Tell me who to send it to or save default contacts in the Attendance tab.",
        }

    msg_final = (message or "").strip()
    meta = {"date": d_def, "session": s_def, "absentees_count": None}
    if not msg_final:
        parsed = extract_and_format(
            image_path=image_path,
            image_bytes=image_bytes,
            raw_text=raw_text,
            class_name=class_name,
            date_str=date_str,
            session=session,
        )
        if parsed.get("status") != "ok":
            return parsed
        msg_final = parsed["message"]
        meta = parsed

    import desktop_tool
    import whatsapp_tool

    results = []
    sent_ok = []
    failed = []
    with desktop_tool.priority_control("Attendance WhatsApp Dispatch"):
        try:
            for rec in targets:
                res = whatsapp_tool.send_whatsapp(rec, msg_final)
                st = res.get("status")
                results.append({"recipient": rec, "status": st, "detail": res.get("error") or res.get("method") or st})
                if st == "sent":
                    sent_ok.append(rec)
                else:
                    failed.append({"recipient": rec, "error": res.get("error") or st})
                time.sleep(0.35)
        finally:
            system_tool.focus_royalty_window()

    if sent_ok:
        day_key = f"{meta.get('date', d_def)}:{meta.get('session', s_def)}"
        cfg["last_sent"][day_key] = {
            "contacts": sent_ok,
            "count": meta.get("absentees_count"),
            "at": datetime.datetime.now().isoformat(timespec="seconds"),
            "message": msg_final,
        }
        hist = cfg.get("history") or []
        hist.insert(0, {"date": meta.get("date", d_def), "session": meta.get("session", s_def), "contacts": sent_ok, "count": meta.get("absentees_count"), "at": datetime.datetime.now().strftime("%H:%M")})
        cfg["history"] = hist[:30]
        save_config(cfg)

    return {
        "status": "sent" if sent_ok and not failed else ("partial" if sent_ok else "error"),
        "sent_to": sent_ok,
        "failed": failed,
        "results": results,
        "message": msg_final,
        "date": meta.get("date", d_def),
        "session": meta.get("session", s_def),
        "absentees_count": meta.get("absentees_count"),
        "returned_to_royalty": True,
    }


def is_due_now(now: datetime.datetime | None = None) -> dict:
    """Return whether today's Mon-Sat FN/AN attendance has not been sent yet."""
    dt = now or datetime.datetime.now()
    cfg = load_config()
    d_str, sess, is_sun = current_date_and_session(dt)
    if is_sun and cfg.get("skip_sundays", True):
        return {"due": False, "is_sunday": True, "date": d_str, "session": sess, "already_sent": False}

    key = f"{d_str}:{sess}"
    already_sent = key in (cfg.get("last_sent") or {})
    # Suggest politely on Mon-Sat during class windows (9:30+ for FN, 13:15+ for AN)
    in_window = (dt.hour, dt.minute) >= ((9, 30) if sess == "FN" else (13, 15))
    return {
        "due": bool(in_window and not already_sent),
        "is_sunday": is_sun,
        "date": d_str,
        "session": sess,
        "already_sent": already_sent,
        "sent_info": (cfg.get("last_sent") or {}).get(key),
    }


def attendance_action(
    action="status",
    image_path="",
    text="",
    recipients="",
    class_name="",
    date_str="",
    session="",
    skip_sundays=None,
    allow_sunday=False,
    **_,
):
    """Manage & automate daily college attendance: status, set_config, parse_image, format, or send."""
    act = (action or "status").strip().lower()
    cfg = load_config()

    if act == "status":
        due = is_due_now()
        return {
            "status": "ok",
            "class_name": cfg.get("class_name"),
            "default_contacts": cfg.get("default_contacts", []),
            "skip_sundays": cfg.get("skip_sundays", True),
            "last_image_path": cfg.get("last_image_path", ""),
            **due,
        }

    if act == "set_config":
        if (class_name or "").strip():
            cfg["class_name"] = class_name.strip()
        if recipients:
            cfg["default_contacts"] = _normalize_recipients(recipients)
        if skip_sundays is not None:
            cfg["skip_sundays"] = bool(skip_sundays)
        save_config(cfg)
        return {"status": "ok", "config": {k: cfg[k] for k in ("class_name", "default_contacts", "skip_sundays")}}

    if act in ("parse_image", "parse", "format"):
        img_p = (image_path or "").strip() or (cfg.get("last_image_path") if not text else "")
        return extract_and_format(
            image_path=img_p or "",
            raw_text=text or "",
            class_name=class_name,
            date_str=date_str,
            session=session,
        )

    if act == "send":
        img_p = (image_path or "").strip() or (cfg.get("last_image_path") if not text else "")
        return send_attendance(
            message=text if ("Absentees:" in (text or "")) else "",
            image_path=img_p or "",
            raw_text="" if ("Absentees:" in (text or "")) else (text or ""),
            recipients=recipients or None,
            class_name=class_name,
            date_str=date_str,
            session=session,
            allow_sunday=bool(allow_sunday),
        )

    return {"status": "error", "error": f"Unknown attendance_action '{act}'"}


TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "attendance_action",
            "description": "Format handwritten attendance image/rolls into CSE- II C report and send via WhatsApp (Mon-Sat, skips Sundays).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["status", "set_config", "parse_image", "format", "send"]},
                    "image_path": {"type": "string", "description": "Image file path or 'clipboard'"},
                    "text": {"type": "string", "description": "Raw roll numbers text or pre-formatted attendance message"},
                    "recipients": {"type": "string", "description": "Comma-separated WhatsApp contact names/numbers"},
                    "class_name": {"type": "string", "description": "Class header e.g. 'CSE- II C'"},
                    "session": {"type": "string", "enum": ["FN", "AN"]},
                    "skip_sundays": {"type": "boolean"},
                    "allow_sunday": {"type": "boolean"},
                },
                "required": ["action"],
            },
        },
    }
]

REGISTRY = {
    "attendance_action": attendance_action,
}
