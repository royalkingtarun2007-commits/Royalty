"""
web_app.py - local FastAPI web interface for the personal AI agent (ROYALTY).

Run:
  python web_app.py               (starts on http://127.0.0.1:8000 and opens browser)
  python royalty_service.py       (runs engraved in Windows tray with global hotkey + "Arise" wake)
  python web_app.py --no-browser  (starts without opening browser)
  python web_app.py --port 8080   (custom port)

Binds strictly to 127.0.0.1 (localhost only) so Gmail, CoinDCX, and memory stay on
your laptop. Terminal `python main.py` continues to work through the same core.
"""
import os
import re
import sys
import json
import time
import wave
import uuid
import queue
import base64
import difflib
import secrets
import asyncio
import datetime
import argparse
import threading
import webbrowser
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import uvicorn
from fastapi import FastAPI, File, Form, UploadFile, Query, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import env_loader  # loads keys from .env
import main
import router
import memory_tool
import coindcx_tool
import trade_tool
import gmail_tool
import system_tool
import desktop_tool
import whatsapp_tool
import attendance_tool
import jobs_tool
import outreach_tool
import evolution_tool
import local_vision
import cross_check
import voice
import royalty_live

HERE = os.path.dirname(os.path.abspath(__file__))
UI_FILE = os.path.join(HERE, "web_ui.html")
STATIC_DIR = os.path.join(HERE, "static")
CONV_FILE = os.path.join(HERE, "conversations.json")
SETTINGS_FILE = os.path.join(HERE, "settings.json")
os.makedirs(STATIC_DIR, exist_ok=True)

app = FastAPI(title="ROYALTY - Personal AI Agent")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.on_event("startup")
def _warmup_local_ocr():
    local_vision.warmup()


@app.middleware("http")
async def _no_stale_static_cache(request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response

_agent_lock = threading.Lock()
_conv_lock = threading.Lock()
_action_lock = threading.Lock()
_active_conv_id = None
_pending_order_token = None
_pending_order_summary = ""
_pending_kind = "order"
_seen_alerts = set()
_last_mail_check_ts = 0.0

DEFAULT_SETTINGS = {
    "app_name": "ROYALTY",
    "live_engine": "fast",
    "live_voice_name": "Charon",
    "voice_name": voice.EDGE_VOICE,
    "voice_speed": voice.EDGE_RATE,
    "speak_replies": False,
    "proactive_alerts": True,
    "auto_send_voice": False,
    "cross_check": main.cross_check_enabled,
    "default_mode": "fast",
    "desktop_control_enabled": True,
    "trading_enabled": False,
    "confirm_before_send_mail": False,
    "theme": "dark",
    "text_size": "normal",
    "backdrop": "cosmic",
    "font_style": "sovereign",
    "preferred_fast_brain": "",
    "self_learning_enabled": True,
    "auto_code_evolution": True,
    "daily_auto_discover": True,
    "inbox_safe_outreach": True,
    "low_motion": False,
    "recording_mode": False,
    "terminal_ticker": False,
    "privacy_mode": False,
    "demo_mode": False,
    "today_panel_open": True,
    "checklist_dismissed": False,
}

SECRET_KEY_NAMES = (
    "GEMINI_API_KEY", "GROQ_API_KEY", "CEREBRAS_API_KEY", "SAMBANOVA_API_KEY",
    "MISTRAL_API_KEY", "COHERE_API_KEY", "OPENROUTER_API_KEY", "NVIDIA_API_KEY",
    "CLOUDFLARE_API_TOKEN", "COINDCX_API_KEY", "COINDCX_API_SECRET", "TAVILY_API_KEY",
)


# ---------------- Pydantic request models ----------------
class ChatRequest(BaseModel):
    message: str
    mode: str = "fast"  # fast | deep | best
    conversation_id: str | None = None
    retry_stronger: bool = False
    live_voice: bool = False


class ConvPatchRequest(BaseModel):
    title: str | None = None
    pinned: bool | None = None
    group: str | None = None


class TTSRequest(BaseModel):
    text: str


class TaskRequest(BaseModel):
    action: str
    title: str | None = None
    due_date: str | None = None
    task_id: int | None = None


class MemoryRequest(BaseModel):
    section: str
    data: dict | list | str | None = None
    mode: str = "merge"


class MemoryImportRequest(BaseModel):
    data: dict


class OrderRequest(BaseModel):
    token: str = ""
    confirmation: str = ""
    cancel: bool = False


class MailActionRequest(BaseModel):
    to: str
    subject: str
    body: str
    reply_to_id: str | None = None


class SettingsRequest(BaseModel):
    settings: dict


class ConfirmClearRequest(BaseModel):
    confirm: str = ""


# ---------------- helpers: redaction, settings, conversations ----------------
def _redact_secrets(obj):
    """Strip any secret env values from exported logs/conversations."""
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    for k in SECRET_KEY_NAMES:
        val = os.environ.get(k, "").strip()
        if len(val) >= 6:
            text = text.replace(val, f"[REDACTED:{k}]")
    return text if isinstance(obj, str) else json.loads(text)


def load_settings():
    cfg = dict(DEFAULT_SETTINGS)
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                cfg.update({k: raw[k] for k in cfg if k in raw})
            if cfg.get("app_name") in ("AURA", "ARISE", "Arise"):
                cfg["app_name"] = "ROYALTY"
            if cfg.get("backdrop") in ("aurora", "dots", "lines", "plain", None, ""):
                cfg["backdrop"] = "cosmic"
            if cfg.get("font_style") not in ("sovereign", "modern", "editorial", "cyber"):
                cfg["font_style"] = "sovereign"
            if cfg.get("live_engine") not in ("fast", "ws"):
                cfg["live_engine"] = "fast"
        except Exception:
            pass
    main.cross_check_enabled = bool(cfg["cross_check"])
    voice.EDGE_VOICE = cfg["voice_name"] or "en-US-BrianNeural"
    voice.EDGE_RATE = cfg["voice_speed"] or "+4%"
    return cfg


def save_settings(cfg):
    merged = dict(DEFAULT_SETTINGS)
    merged.update({k: cfg[k] for k in merged if k in cfg})
    if merged.get("backdrop") in ("aurora", "dots", "lines", "plain", None, ""):
        merged["backdrop"] = "cosmic"
    if merged.get("font_style") not in ("sovereign", "modern", "editorial", "cyber"):
        merged["font_style"] = "sovereign"
    if merged.get("live_engine") not in ("fast", "ws"):
        merged["live_engine"] = "fast"
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2)
    main.cross_check_enabled = bool(merged["cross_check"])
    voice.EDGE_VOICE = merged["voice_name"] or "en-US-BrianNeural"
    voice.EDGE_RATE = merged["voice_speed"] or "+4%"
    return merged


def _load_convs():
    if not os.path.exists(CONV_FILE):
        return []
    try:
        with open(CONV_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_convs(convs):
    tmp = CONV_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(convs, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CONV_FILE)


def _auto_title(text):
    clean = re.sub(r"\s+", " ", (text or "").strip())
    clean = re.sub(r"^/(deep|best)\s+", "", clean)
    return (clean[:48] + "...") if len(clean) > 48 else (clean or "New conversation")


def _new_conv(title="New conversation"):
    now = datetime.datetime.now().isoformat(timespec="seconds")
    return {
        "id": uuid.uuid4().hex[:10],
        "title": title,
        "pinned": False,
        "group": "",
        "created_at": now,
        "updated_at": now,
        "messages": [],
    }


def _sync_main_turns(conv):
    main.turns.clear()
    main.last_context = None
    msgs = conv.get("messages") or []
    i = 0
    while i < len(msgs):
        m = msgs[i]
        if m.get("role") == "user":
            nxt = msgs[i + 1] if i + 1 < len(msgs) and msgs[i + 1].get("role") == "assistant" else None
            if nxt:
                main.turns.append([
                    {"role": "user", "content": m.get("content", "")},
                    {"role": "assistant", "content": nxt.get("content", "")},
                ])
                i += 2
                continue
        i += 1


def _get_or_create_conv(cid=None, persist_empty=True):
    with _conv_lock:
        convs = _load_convs()
        if cid:
            found = next((c for c in convs if c["id"] == cid), None)
            if found:
                return found, convs
        c = _new_conv()
        if cid and isinstance(cid, str) and len(cid) <= 32:
            c["id"] = cid
        if persist_empty:
            convs.insert(0, c)
            _save_convs(convs)
        return c, convs


def _append_conv_exchange(cid, user_msg, assistant_msg):
    with _conv_lock:
        convs = _load_convs()
        conv = next((c for c in convs if c["id"] == cid), None)
        if conv is None:
            conv = _new_conv(_auto_title(user_msg["content"]))
            if cid and isinstance(cid, str) and len(cid) <= 32:
                conv["id"] = cid
            convs.insert(0, conv)
        if not conv["messages"] or conv["title"] == "New conversation":
            conv["title"] = _auto_title(user_msg["content"])
        conv["messages"].append(user_msg)
        conv["messages"].append(assistant_msg)
        conv["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        convs.sort(key=lambda c: (not c.get("pinned", False), c.get("updated_at", "")), reverse=False)
        convs.sort(key=lambda c: c.get("updated_at", ""), reverse=True)
        convs.sort(key=lambda c: bool(c.get("pinned", False)), reverse=True)
        _save_convs(convs)
        return conv


# ---------------- demo mode data ----------------
DEMO_DATA = {
    "conversation": {
        "id": "demo-sample",
        "title": "Demo: BTC, AI jobs & Mail",
        "pinned": True,
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "messages": [
            {"role": "user", "content": "How is Bitcoin looking right now?", "created_at": "14:20"},
            {
                "role": "assistant",
                "content": (
                    "Bitcoin (BTCINR) is trading near INR 59,40,000, up +1.8% over the last 24 hours. "
                    "Price is above both the 20-hour and 50-hour moving averages, and RSI14 sits at 54.2 (neutral range). "
                    "Scenario: holding above 58,90,000 keeps short-term momentum constructive, while a drop below 58,20,000 would test support. "
                    "(Simulated demo data)"
                ),
                "provider": "gemini",
                "model": "gemini-3.5-flash-lite",
                "elapsed_s": 1.6,
                "tools": [{"name": "market_report", "args": {"symbol": "BTC", "interval": "1h"}, "status": "ok", "result": {"symbol": "BTCINR", "last_close": 5940000, "rsi14": 54.2, "sma20": 5895000, "sma50": 5842000}}],
                "review": {"status": "ok", "reviewer": "groq-qwen", "ok": True, "issues": []},
                "sources": [],
                "market_data": {"rsi14": 54.2, "readings": ["RSI in neutral range"]},
            },
        ],
    },
    "market": {
        "status": "ok", "symbol": "BTCINR", "last_price": 5940000.0, "change_24h_pct": 1.84,
        "high_24h": 5995000.0, "low_24h": 5810000.0, "rsi14": 54.2,
        "rsi_words": "Neutral momentum (54.2)", "sma20": 5895000.0, "sma50": 5842000.0,
        "candles": [
            {"o": 5830000, "h": 5860000, "l": 5815000, "c": 5850000},
            {"o": 5850000, "h": 5880000, "l": 5840000, "c": 5872000},
            {"o": 5872000, "h": 5890000, "l": 5855000, "c": 5861000},
            {"o": 5861000, "h": 5905000, "l": 5860000, "c": 5898000},
            {"o": 5898000, "h": 5920000, "l": 5885000, "c": 5912000},
            {"o": 5912000, "h": 5935000, "l": 5900000, "c": 5904000},
            {"o": 5904000, "h": 5955000, "l": 5902000, "c": 5948000},
            {"o": 5948000, "h": 5960000, "l": 5925000, "c": 5940000},
        ],
        "watchlist_distance": [{"symbol": "BTCINR", "target_below": 5700000, "pct_above_target": 4.21}],
        "simulated": True,
    },
    "portfolio": {
        "status": "ok", "total_value_inr": 24850.0, "available_inr": 6400.0, "locked_inr": 1200.0,
        "holdings": [
            {"currency": "BTC", "amount": 0.0025, "available": 0.0025, "locked_in_orders": 0.0, "value_inr": 14850.0},
            {"currency": "INR", "amount": 6400.0, "available": 6400.0, "locked_in_orders": 0.0, "value_inr": 6400.0},
            {"currency": "ETH", "amount": 0.014, "available": 0.010, "locked_in_orders": 0.004, "value_inr": 3600.0},
        ],
        "simulated": True,
    },
    "jobs": [
        {"title": "AI Engineer (LLM Agents)", "company": "Northstar AI (Simulated)", "location": "Bangalore / Remote", "match_reasons": ["matches Python, LLMs"], "url": "https://example.com/jobs/ai-engineer"},
        {"title": "Applied ML Engineer", "company": "VectorWorks (Simulated)", "location": "Remote India", "match_reasons": ["matches PyTorch, RAG"], "url": "https://example.com/jobs/ml-engineer"},
        {"title": "GenAI Backend Developer", "company": "PulseLabs (Simulated)", "location": "Hyderabad / Hybrid", "match_reasons": ["matches Python, FastAPI"], "url": "https://example.com/jobs/genai-dev"},
    ],
    "mail": {
        "unread_count": 3,
        "needs_reply": [
            {"from": "recruiter@example.com", "subject": "Interview availability this Thursday (Simulated)", "summary": "Asking for 2 time slots for a 30-min technical call."},
            {"from": "mentor@example.com", "subject": "Feedback on agent architecture (Simulated)", "summary": "Suggested adding a demo mode and activity log."},
        ],
        "simulated": True,
    },
}


# ---------------- brains & log parsing ----------------
def _plain_router_errors(limit=6):
    if not os.path.exists(router.LOG_FILE):
        return []
    errs = []
    try:
        with open(router.LOG_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()[-120:]
        for line in reversed(lines):
            s = line.strip()
            if not s or "  OK " in s or s.startswith("{") or s.startswith('"'):
                continue
            ts = s[:19] if len(s) >= 19 and s[4] == "-" else ""
            msg = s[21:] if ts else s
            if "rate limited" in msg:
                plain = msg.split("rate limited")[0].strip() + ": rate limited, cooling down briefly."
            elif "404" in msg:
                plain = msg.split("error")[0].strip() + " (404): model name may be out of date."
            elif "key rejected" in msg or "401" in msg or "403" in msg:
                plain = msg.split("key")[0].strip() + ": API key rejected or missing permission."
            elif "thought_signature" in msg or "400" in msg:
                plain = msg.split("error")[0].strip() + ": request format rejected; router switched brains."
            elif "network error" in msg:
                plain = msg.split("network")[0].strip() + ": network timeout or offline."
            else:
                plain = msg[:140]
            errs.append({"time": ts, "message": plain})
            if len(errs) >= limit:
                break
    except Exception:
        pass
    return errs


def _structured_usage():
    today = router._load_usage().get(router._utc_day(), {})
    providers = []
    now = time.time()
    for p in router.PROVIDERS:
        if not p["enabled"]:
            continue
        name = p["name"]
        key_present = bool(os.environ.get(p["key"], "").strip()) and all(
            bool(os.environ.get(n, "").strip()) for n in p.get("needs", [])
        )
        if not key_present:
            status = "no key"
        elif name in router.disabled_now:
            status = f"off ({router.disabled_now[name]})"
        elif router.cooldown_until.get(name, 0) > now:
            status = f"cooling down ({int(router.cooldown_until[name] - now)}s)"
        else:
            status = "ready"
        model_name = (os.environ.get(p["model_env"], "").strip() if p.get("model_env") else "") or p["model"]
        rt = router.get_provider_stats(name)
        providers.append({
            "name": name,
            "family": p.get("family", ""),
            "model": model_name,
            "today": today.get(name, 0),
            "daily_limit": p.get("daily_limit"),
            "pool": p.get("pool"),
            "key_present": key_present,
            "status": status,
            "last_latency_ms": rt.get("last_latency_ms"),
            "avg_latency_ms": rt.get("avg_latency_ms"),
            "last_ok_at": rt.get("last_ok_at"),
            "last_error": rt.get("last_error"),
        })
    pools = {}
    for pool, cfg in router.POOLS.items():
        used = router._pool_used(pool)
        pools[pool] = {
            "used": used,
            "total": cfg["total"],
            "left": max(0, cfg["total"] - used),
            "reserve": cfg["reserve"],
        }
    return {
        "providers": providers,
        "pools": pools,
        "recent_errors": _plain_router_errors(6),
        "summary": router.usage_summary(),
        "preferred_fast_brain": load_settings().get("preferred_fast_brain", ""),
    }


def _activity_entries(filter_by="all", limit=80):
    if not os.path.exists(main.ACTION_LOG):
        return []
    rows = []
    try:
        with open(main.ACTION_LOG, "r", encoding="utf-8") as f:
            lines = f.readlines()[-400:]
        for line in reversed(lines):
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except Exception:
                continue
            tool = e.get("tool") or e.get("event") or "action"
            args = e.get("args") or e.get("data") or {}
            res = e.get("result")
            status = res.get("status", "ok") if isinstance(res, dict) else "ok"
            if tool == "trade" and e.get("event") in ("cancelled", "expired", "send_failed"):
                status = "error" if e.get("event") == "send_failed" else e.get("event")

            if filter_by == "mail" and tool not in ("send_mail", "create_draft", "search_mails", "read_mail"):
                continue
            if filter_by == "orders" and tool not in ("prepare_order", "trade"):
                continue
            if filter_by == "research" and tool not in ("web_research", "get_updates", "read_webpage", "search_jobs"):
                continue
            if filter_by == "errors" and status != "error":
                continue

            summary = ""
            if isinstance(args, dict):
                if tool in ("send_mail", "create_draft"):
                    summary = f"To {args.get('to', '')} | {args.get('subject', '')}"
                elif tool in ("web_research", "search_jobs"):
                    summary = args.get("query", "")
                elif tool == "get_updates":
                    summary = args.get("topic", "")
                elif tool == "prepare_order":
                    summary = f"{args.get('side', '')} {args.get('symbol', '')}"
                elif tool == "manage_tasks":
                    summary = f"{args.get('action', '')} {args.get('title', args.get('task_id', ''))}"
                elif "order" in args:
                    summary = str(args["order"])[:90]
                else:
                    summary = json.dumps(args, ensure_ascii=False)[:90]

            rows.append({
                "time": e.get("time", ""),
                "tool": tool,
                "event": e.get("event", ""),
                "summary": _redact_secrets(summary)[:110],
                "status": status,
                "conversation_id": e.get("conversation_id", ""),
            })
            if len(rows) >= limit:
                break
    except Exception:
        pass
    return rows


def _extract_sources_and_cards(tools_log):
    sources, seen_urls = [], set()
    market_data, draft_preview, sent_receipt = None, None, None
    for t in tools_log:
        name, res = t.get("name"), t.get("result")
        if not isinstance(res, dict):
            continue
        if name in ("web_research", "get_updates", "search_jobs"):
            items = res.get("results") or res.get("updates") or res.get("jobs") or []
            for it in items:
                u = (it.get("url") or "").strip()
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    sources.append({
                        "title": it.get("title") or u,
                        "url": u,
                        "meta": it.get("published") or it.get("company") or it.get("source") or "",
                    })
        elif name == "read_webpage" and res.get("url") and res["url"] not in seen_urls:
            seen_urls.add(res["url"])
            sources.append({"title": res.get("title") or res["url"], "url": res["url"], "meta": "webpage"})
        elif name == "market_report" and res.get("rsi14") is not None:
            market_data = {"symbol": res.get("symbol"), "rsi14": res.get("rsi14"), "readings": res.get("readings", [])}
        elif name == "create_draft" and res.get("status") == "draft_saved":
            draft_preview = {
                "draft_id": res.get("draft_id"),
                "to": res.get("to"),
                "subject": res.get("subject"),
                "body": (t.get("args") or {}).get("body", ""),
                "reply_to_id": (t.get("args") or {}).get("reply_to_id"),
            }
        elif name == "send_mail" and res.get("status") == "sent":
            sent_receipt = {
                "id": res.get("id"),
                "to": res.get("to"),
                "subject": res.get("subject"),
                "time": datetime.datetime.now().strftime("%H:%M:%S"),
            }
    return sources[:8], market_data, draft_preview, sent_receipt


def _mint_order_token(cfg):
    global _pending_order_token, _pending_order_summary, _pending_kind
    if system_tool.has_pending():
        summary = system_tool.pending_summary()
        if summary != _pending_order_summary or not _pending_order_token or _pending_kind != "laptop":
            _pending_order_token = secrets.token_urlsafe(20)
            _pending_order_summary = summary
            _pending_kind = "laptop"
        return {
            "kind": "laptop",
            "token": _pending_order_token,
            "summary": summary,
            "expires_in": system_tool.CONFIRM_SECONDS,
            "simulated": False,
        }
    if not trade_tool.has_pending():
        _pending_order_token = None
        _pending_order_summary = ""
        _pending_kind = "order"
        return None
    if not cfg.get("trading_enabled") and not cfg.get("demo_mode"):
        trade_tool.cancel_pending()
        _pending_order_token = None
        _pending_order_summary = ""
        _pending_kind = "order"
        return None
    summary = trade_tool.pending_summary()
    if summary != _pending_order_summary or not _pending_order_token or _pending_kind != "order":
        _pending_order_token = secrets.token_urlsafe(20)
        _pending_order_summary = summary
        _pending_kind = "order"
    return {
        "kind": "order",
        "token": _pending_order_token,
        "summary": summary,
        "cap_inr": int(trade_tool.MAX_ORDER_INR),
        "expires_in": trade_tool.CONFIRM_SECONDS,
        "simulated": bool(cfg.get("demo_mode")),
    }


def _latest_cached_jobs(limit=3):
    if not os.path.exists(main.ACTION_LOG):
        return []
    try:
        with open(main.ACTION_LOG, "r", encoding="utf-8") as f:
            lines = f.readlines()[-150:]
        for line in reversed(lines):
            try:
                e = json.loads(line)
                if e.get("tool") == "search_jobs" and isinstance(e.get("result"), dict):
                    jobs = e["result"].get("jobs") or []
                    if jobs:
                        return jobs[:limit]
            except Exception:
                continue
    except Exception:
        pass
    return []


def _latest_mail_summary():
    if not os.path.exists(main.ACTION_LOG):
        return {"unread_count": None, "recent": []}
    try:
        with open(main.ACTION_LOG, "r", encoding="utf-8") as f:
            lines = f.readlines()[-150:]
        for line in reversed(lines):
            try:
                e = json.loads(line)
                if e.get("tool") == "search_mails" and isinstance(e.get("result"), dict):
                    msgs = e["result"].get("messages") or []
                    unread = sum(1 for m in msgs if m.get("unread"))
                    return {"unread_count": unread, "recent": msgs[:4]}
            except Exception:
                continue
    except Exception:
        pass
    return {"unread_count": None, "recent": []}


# ---------------- HTTP routes ----------------
@app.get("/", response_class=HTMLResponse)
def index():
    with open(UI_FILE, "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.get("/api/state")
def get_state():
    cfg = load_settings()
    mem = memory_tool.view_memory("all")
    prof = mem.get("profile") or {}
    keys_ready = bool(os.environ.get("GEMINI_API_KEY", "").strip() or os.environ.get("GROQ_API_KEY", "").strip())
    profile_ready = bool(prof.get("skills") or prof.get("preferred_roles"))
    convs = _load_convs()
    with _agent_lock:
        pending = _mint_order_token(cfg)
    if cfg.get("demo_mode"):
        convs = [DEMO_DATA["conversation"]] + convs
    return {
        "settings": cfg,
        "tools": list(main.REGISTRY.keys()),
        "order_cap_inr": int(trade_tool.MAX_ORDER_INR),
        "pending_order": pending,
        "memory": mem,
        "usage": _structured_usage(),
        "conversations": [
            {
                "id": c["id"],
                "title": c.get("title", "Conversation"),
                "pinned": bool(c.get("pinned")),
                "created_at": c.get("created_at", ""),
                "updated_at": c.get("updated_at", ""),
                "count": len(c.get("messages") or []),
            }
            for c in convs
        ],
        "checklist": {
            "keys_ready": keys_ready,
            "profile_ready": profile_ready,
            "tried_question": len(convs) > 0,
            "dismissed": bool(cfg.get("checklist_dismissed")),
        },
        "env_keys": {k: bool(os.environ.get(k, "").strip()) for k in SECRET_KEY_NAMES},
    }


@app.get("/api/conversations")
def list_conversations(q: str = ""):
    cfg = load_settings()
    convs = _load_convs()
    if cfg.get("demo_mode"):
        convs = [DEMO_DATA["conversation"]] + convs
    ql = q.strip().lower()
    out = []
    for c in convs:
        msgs = c.get("messages") or []
        snippet = ""
        if ql:
            hit_title = ql in (c.get("title") or "").lower()
            hit_msg = next((m.get("content", "") for m in msgs if ql in (m.get("content") or "").lower()), "")
            if not hit_title and not hit_msg:
                continue
            snippet = hit_msg[:140]
        out.append({
            "id": c["id"],
            "title": c.get("title", "Conversation"),
            "pinned": bool(c.get("pinned")),
            "group": c.get("group", ""),
            "created_at": c.get("created_at", ""),
            "updated_at": c.get("updated_at", ""),
            "count": len(msgs),
            "match_snippet": snippet,
        })
    return {"conversations": out}


@app.post("/api/conversations")
def create_conversation():
    conv = _new_conv()
    with _conv_lock:
        convs = _load_convs()
        convs.insert(0, conv)
        _save_convs(convs)
    with _agent_lock:
        main.turns.clear()
        main.last_context = None
    return {"conversation": conv}


@app.get("/api/conversations/{cid}")
def get_conversation(cid: str):
    if cid == "demo-sample":
        return {"conversation": DEMO_DATA["conversation"]}
    convs = _load_convs()
    conv = next((c for c in convs if c["id"] == cid), None)
    if not conv:
        return JSONResponse({"error": "Conversation not found"}, status_code=404)
    with _agent_lock:
        _sync_main_turns(conv)
    return {"conversation": conv}


@app.patch("/api/conversations/{cid}")
def patch_conversation(cid: str, req: ConvPatchRequest):
    with _conv_lock:
        convs = _load_convs()
        conv = next((c for c in convs if c["id"] == cid), None)
        if not conv:
            return JSONResponse({"error": "Conversation not found"}, status_code=404)
        if req.title is not None and req.title.strip():
            conv["title"] = req.title.strip()[:80]
        if req.pinned is not None:
            conv["pinned"] = bool(req.pinned)
        if req.group is not None:
            conv["group"] = req.group.strip()[:40]
        convs.sort(key=lambda c: c.get("updated_at", ""), reverse=True)
        convs.sort(key=lambda c: bool(c.get("pinned", False)), reverse=True)
        _save_convs(convs)
        return {"conversation": conv}


@app.delete("/api/conversations/{cid}")
def delete_conversation(cid: str):
    with _conv_lock:
        convs = _load_convs()
        new_convs = [c for c in convs if c["id"] != cid]
        if len(new_convs) == len(convs):
            return JSONResponse({"error": "Conversation not found"}, status_code=404)
        _save_convs(new_convs)
    return {"status": "deleted"}


@app.get("/api/conversations/{cid}/export")
def export_conversation(cid: str, fmt: str = "md"):
    conv = DEMO_DATA["conversation"] if cid == "demo-sample" else next((c for c in _load_convs() if c["id"] == cid), None)
    if not conv:
        return JSONResponse({"error": "Conversation not found"}, status_code=404)
    lines = [f"# {conv.get('title', 'Conversation')}", f"Created: {conv.get('created_at', '')}", ""]
    for m in conv.get("messages") or []:
        who = "You" if m.get("role") == "user" else f"Agent ({m.get('provider', 'assistant')})"
        lines.append(f"## {who}" if fmt == "md" else f"[{who}]")
        lines.append(_redact_secrets(m.get("content", "")))
        lines.append("")
    body = "\n".join(lines)
    ext = "md" if fmt == "md" else "txt"
    return Response(
        content=body,
        media_type="text/markdown" if ext == "md" else "text/plain",
        headers={"Content-Disposition": f'attachment; filename="chat-{cid}.{ext}"'},
    )


_LIVE_TTS_STREAMS = {}
_LIVE_TTS_LOCK = threading.Lock()


def _register_live_audio_stream(first_chunk: bytes, chunk_q: queue.Queue) -> str:
    now = time.time()
    tok = secrets.token_urlsafe(10)
    with _LIVE_TTS_LOCK:
        stale = [k for k, (ts, _, _) in _LIVE_TTS_STREAMS.items() if now - ts > 30.0]
        for k in stale:
            _LIVE_TTS_STREAMS.pop(k, None)
        _LIVE_TTS_STREAMS[tok] = (now, first_chunk, chunk_q)
    return tok


_LAST_SPOKEN_LOCK = threading.Lock()
_LAST_SPOKEN_MAP = {}


def _record_live_spoken(cid: str, spoken_text: str):
    txt = re.sub(r"[^a-z0-9\s]", "", (spoken_text or "").lower()).strip()
    if not txt:
        return
    with _LAST_SPOKEN_LOCK:
        _LAST_SPOKEN_MAP[cid or "__global__"] = (time.time(), txt)


def _is_self_echo(cid: str, transcript: str) -> bool:
    clean_t = re.sub(r"[^a-z0-9\s]", "", (transcript or "").lower()).strip()
    if not clean_t:
        return False
    now = time.time()
    greet_norm = re.sub(r"[^a-z0-9\s]", "", voice.LIVE_GREETING.lower()).strip()
    with _LAST_SPOKEN_LOCK:
        greet_ts, _ = _LAST_SPOKEN_MAP.get("__greeting__", (0.0, ""))
        last_ts, last_txt = _LAST_SPOKEN_MAP.get(cid or "__global__", (0.0, ""))
    if now - greet_ts <= 14.0:
        if any(p in clean_t for p in ("at your command", "what can i do for you", "i am at your command")):
            return True
        if difflib.SequenceMatcher(None, clean_t, greet_norm).ratio() >= 0.65:
            return True
    if last_txt and (now - last_ts <= 8.0) and len(clean_t) >= 8:
        if clean_t in last_txt or difflib.SequenceMatcher(None, clean_t, last_txt).ratio() >= 0.72:
            return True
    return False


class _LiveAudioPipeline:
    """Split streaming tokens into complete clean sentences and synthesize crystal-clear Edge MP3s in parallel."""

    def __init__(self, emit, voice_name: str, voice_speed: str):
        self.emit = emit
        self.voice_name = voice_name or "en-US-BrianNeural"
        self.voice_speed = voice_speed or "+4%"
        self._buf = ""
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="live-tts")
        self._q = queue.Queue()
        self._seq = 0
        self._consumer = threading.Thread(target=self._consume_loop, daemon=True, name="live-tts-emit")
        self._consumer.start()

    def _consume_loop(self):
        while True:
            item = self._q.get()
            if item is None:
                break
            seq, text, fut = item
            try:
                mp3 = fut.result(timeout=20)
                if mp3:
                    self.emit({
                        "type": "audio",
                        "seq": seq,
                        "text": text,
                        "b64": base64.b64encode(mp3).decode("ascii"),
                    })
            except Exception:
                pass

    def _submit(self, raw_seg: str):
        safe_seg = voice.sanitize_live_speech(raw_seg)
        spoken = voice.speakable(safe_seg, smart_rewrite=False)
        if not spoken:
            return
        idx = self._seq
        self._seq += 1
        fut = self._pool.submit(voice.synthesize_edge_sync, spoken, self.voice_name, self.voice_speed)
        self._q.put((idx, spoken, fut))

    def feed(self, delta: str):
        if not delta:
            return
        with self._lock:
            self._buf += delta
            while True:
                m = re.search(r"([.!?]+(?:\s+|$)|\n+)", self._buf)
                if not m and len(self._buf) >= 42:
                    m = re.search(r"([,;:]\s+|—\s*)", self._buf[32:])
                    if m:
                        cut = 32 + m.end()
                        head = self._buf[:cut].strip()
                        if len(re.sub(r"[*_`#>]", "", head).strip()) >= 20:
                            self._buf = self._buf[cut:].lstrip()
                            self._submit(head)
                            continue
                    break
                if not m:
                    break
                cut = m.end()
                head = self._buf[:cut].strip()
                if len(re.sub(r"[*_`#>]", "", head).strip()) >= 8:
                    self._buf = self._buf[cut:].lstrip()
                    self._submit(head)
                    continue
                break

    def reset_partial(self):
        with self._lock:
            self._buf = ""

    def finish(self):
        with self._lock:
            rem = self._buf.strip()
            self._buf = ""
        if rem:
            self._submit(rem)
        self._q.put(None)
        self._consumer.join(timeout=25)
        self._pool.shutdown(wait=False)


def _try_fast_command(raw_text: str, cfg: dict):
    """Execute unambiguous single-intent system, media, WhatsApp, mail, screen, browser & app commands in <0.25s with zero LLM latency."""
    clean = re.sub(r"[.!?]+$", "", (raw_text or "").strip()).strip()
    clean = re.sub(
        r"^(?:(?:hey|hi|ok|okay)\s+(?:royalty\s+)?)?(?:i\s+(?:said|asked(?:\s+you)?|told\s+you)(?:\s+you(?:'d|\s+would|\s+should))?(?:\s+to)?\s+|(?:can|could|would)\s+you\s+(?:go\s+ahead\s+and\s+)?|go\s+ahead\s+and\s+|please\s+|just\s+|now\s+)+",
        "",
        clean,
        flags=re.IGNORECASE,
    ).strip()
    clean = re.sub(r"^tell\s+me\s+(?=what\b)", "", clean, flags=re.IGNORECASE).strip()
    low = clean.lower()
    if not low:
        return None

    # 0. Instant 'open youtube and play ...' / 'play <song>' (skip Spotify!)
    m_ytplay = re.match(
        r"^(?:open\s+youtube\s+and\s+)?(?:play(?:\s+on\s+youtube)?|youtube\s+play)\s+(.+)$",
        clean, flags=re.IGNORECASE,
    )
    if (
        m_ytplay
        and cfg.get("desktop_control_enabled", True)
        and low not in ("play music", "resume music")
        and not re.search(r"\bon\s+spotify\s*$", low)
    ):
        raw_song = re.sub(r"\s+on\s+youtube$", "", m_ytplay.group(1).strip(), flags=re.IGNORECASE).strip()
        if raw_song.lower() in ("a song", "some song", "something", "something random", "a random song", "random song", "any song", "songs", "music"):
            raw_song = "trending chill hits playlist"
        res = desktop_tool.browser_action("youtube_play", raw_song)
        if res.get("status") == "ok":
            return "youtube_play", "browser_action", {"action": "youtube_play", "query_or_url": raw_song}, res, f"Playing {raw_song} on YouTube."

    # 0b. Instant multi-clause WhatsApp send (MUST run before comma/'and' skip!)
    m_wa_fast = (
        re.match(r"^(?:open\s+whatsapp\s+and\s+)?(?:send\s+(?:a\s+)?(?:whatsapp\s+|msg\s+|message\s+|text\s+)*to|whatsapp|message|text)\s+(.+?)\s+(?:saying|that|:|-)\s+(.+)$", clean, flags=re.IGNORECASE)
        or re.match(r"^(?:open\s+whatsapp\s+and\s+)?send\s+(.+?)\s+to\s+(.+?)\s+(?:on|in)\s+whatsapp$", clean, flags=re.IGNORECASE)
    )
    if m_wa_fast:
        if " to " in low and re.search(r"\s+(?:on|in)\s+whatsapp$", low):
            msg_body = m_wa_fast.group(1).strip().strip('"\'')
            recip = m_wa_fast.group(2).strip()
        else:
            recip = m_wa_fast.group(1).strip()
            msg_body = m_wa_fast.group(2).strip().strip('"\'')
        if recip and msg_body and recip.lower() != "royalty":
            res = whatsapp_tool.send_whatsapp(recipient=recip, message=msg_body)
            st = res.get("status")
            if st == "sent":
                return "send_whatsapp", "send_whatsapp", {"recipient": recip, "message": msg_body}, res, f"Sent to {res.get('recipient', recip)}."
            if st == "drafted_not_sent":
                return "send_whatsapp", "send_whatsapp", {"recipient": recip, "message": msg_body}, res, f"I typed the message to {recip}, but couldn't confirm it sent."
            if st == "not_found":
                return "send_whatsapp", "send_whatsapp", {"recipient": recip, "message": msg_body}, res, f"I couldn't find {recip} in WhatsApp contacts."

    if any(sep in low for sep in (",", ";", " and ", " then ")):
        return None

    # 0. Instant local time / date / main dashboard (0ms)
    if low in ("royalty", "dashboard", "main dashboard", "open dashboard", "open main dashboard", "open royalty", "open main interface", "main interface", "show dashboard", "show royalty"):
        def _open_dash_bg():
            try:
                import royalty_service as _rs
                _rs.open_royalty_window(fullscreen=True, query_param="awakened=1")
            except Exception:
                try:
                    import webbrowser
                    webbrowser.open("http://127.0.0.1:8000")
                except Exception:
                    pass
        threading.Thread(target=_open_dash_bg, daemon=True).start()
        return "open_ui", "open_dashboard", {}, {"status": "ok"}, "Opening the ROYALTY dashboard."
    if low in ("time", "what time is it", "what's the time", "whats the time", "current time", "tell me the time"):
        now_s = datetime.datetime.now().strftime("%I:%M %p").lstrip("0")
        return "time", "local_clock", {}, {"status": "ok", "time": now_s}, f"It's {now_s}."
    if low in ("date", "what is the date", "what's the date", "whats the date", "today's date", "todays date", "what day is it", "today"):
        dt_s = datetime.datetime.now().strftime("%A, %B %d, %Y")
        return "date", "local_clock", {}, {"status": "ok", "date": dt_s}, f"Today is {dt_s}."

    # 1. Instant audio/media/screenshot/window/shortcut hardware controls
    hw_map = {
        "mute": "volume_mute", "mute volume": "volume_mute", "unmute": "volume_mute", "unmute volume": "volume_mute",
        "volume up": "volume_up", "increase volume": "volume_up", "louder": "volume_up",
        "volume down": "volume_down", "decrease volume": "volume_down", "quieter": "volume_down",
        "pause": "media_play_pause", "pause music": "media_play_pause", "play music": "media_play_pause", "resume music": "media_play_pause",
        "next song": "media_next", "next track": "media_next", "skip song": "media_next",
        "previous song": "media_prev", "previous track": "media_prev",
        "take screenshot": "screenshot", "take a screenshot": "screenshot", "capture screen": "screenshot",
        "lock screen": "lock", "lock laptop": "lock", "lock computer": "lock", "lock pc": "lock",
    }
    if low in hw_map:
        act = hw_map[low]
        res = system_tool.laptop_control(act)
        if res.get("status") == "ok":
            msg = f"Saved screenshot to {res['path']}." if act == "screenshot" else f"Done — {act.replace('_', ' ')}."
            return act, "laptop_control", {"action": act}, res, msg

    # 1b. Instant scroll / key / clipboard shortcuts (zero LLM)
    if cfg.get("desktop_control_enabled", True):
        kb_shortcuts = {
            "copy that": ("hotkey", "ctrl+c", "Copied."),
            "copy": ("hotkey", "ctrl+c", "Copied."),
            "paste that": ("hotkey", "ctrl+v", "Pasted."),
            "paste": ("hotkey", "ctrl+v", "Pasted."),
            "undo": ("hotkey", "ctrl+z", "Undone."),
            "redo": ("hotkey", "ctrl+y", "Redone."),
            "select all": ("hotkey", "ctrl+a", "Selected all."),
            "press enter": ("press", "enter", "Pressed enter."),
            "press escape": ("press", "esc", "Pressed escape."),
            "minimize window": ("hotkey", "win+down", "Minimized."),
            "minimize": ("hotkey", "win+down", "Minimized."),
            "maximize window": ("hotkey", "win+up", "Maximized."),
            "maximize": ("hotkey", "win+up", "Maximized."),
            "show desktop": ("hotkey", "win+d", "Showing desktop."),
        }
        if low in kb_shortcuts:
            k_act, k_val, k_msg = kb_shortcuts[low]
            res = desktop_tool.keyboard_action(action=k_act, keys=k_val)
            if res.get("status") == "ok":
                return k_act, "keyboard_action", {"action": k_act, "keys": k_val}, res, k_msg
        if low in ("scroll down", "page down"):
            res = desktop_tool.mouse_action(action="scroll", scroll_amount=-6)
            if res.get("status") == "ok":
                return "scroll", "mouse_action", {"action": "scroll", "scroll_amount": -6}, res, "Scrolled down."
        if low in ("scroll up", "page up"):
            res = desktop_tool.mouse_action(action="scroll", scroll_amount=6)
            if res.get("status") == "ok":
                return "scroll", "mouse_action", {"action": "scroll", "scroll_amount": 6}, res, "Scrolled up."

        m_type = re.match(r"^type\s+(.+)$", clean, flags=re.IGNORECASE)
        if m_type:
            txt_to_type = m_type.group(1).strip().strip('"\'')
            if txt_to_type:
                res = desktop_tool.keyboard_action(action="type", text=txt_to_type)
                if res.get("status") == "ok":
                    return "type", "keyboard_action", {"action": "type", "text": txt_to_type}, res, f"Typed {txt_to_type[:60]}."

        m_click = re.match(r"^click(?:\s+on)?\s+(?:the\s+)?(.+)$", clean, flags=re.IGNORECASE)
        if m_click:
            tgt = m_click.group(1).strip()
            if tgt and len(tgt.split()) <= 4:
                res = desktop_tool.mouse_action(action="click", target=tgt)
                if res.get("status") == "ok":
                    return "click", "mouse_action", {"action": "click", "target": tgt}, res, f"Clicked {tgt}."

    # 1c. Instant See Screen / Describe Screen (skips extra LLM tool-selection round-trip!)
    if cfg.get("desktop_control_enabled", True) and low in (
        "see screen", "see my screen", "look at my screen", "what is on my screen",
        "what's on my screen", "whats on my screen", "read my screen", "describe my screen",
    ):
        res = desktop_tool.see_screen(question="Briefly describe what is on screen in 1-2 spoken sentences.", use_ai=True)
        if res.get("status") == "ok":
            summ = (res.get("vision_summary") or "").strip()
            if not summ:
                ocr = res.get("ocr_lines") or []
                win_t = res.get("active_window") or "your desktop"
                summ = f"You are on {win_t}." + (f" Visible text includes: {', '.join(ocr[:4])}." if ocr else "")
            return "see_screen", "see_screen", {"use_ai": True}, res, summ

    # 1d. Instant WhatsApp reads, chat lists & direct sends (zero LLM delay!)
    if low in ("list whatsapp chats", "show whatsapp chats", "recent whatsapp chats", "whatsapp chats"):
        res = whatsapp_tool.whatsapp_action(action="list_chats", limit=6)
        if res.get("status") == "ok":
            chats = [c.get("name") or c.get("title") or str(c) for c in (res.get("chats") or [])[:5] if c]
            msg = f"Recent WhatsApp chats: {', '.join(chats)}." if chats else "I couldn't see any recent WhatsApp chats."
            return "list_chats", "whatsapp_action", {"action": "list_chats"}, res, msg

    m_wa_read = re.match(
        r"^(?:read|check|show)\s+(?:my\s+)?(?:latest\s+|new\s+|unread\s+)?(?:whatsapp\s+)?messages?\s+(?:from|with)\s+(.+)$",
        clean, flags=re.IGNORECASE,
    )
    if not m_wa_read:
        m_wa_read = re.match(r"^(?:read|check)\s+(.+?)'s?\s+(?:whatsapp\s+)?messages?$", clean, flags=re.IGNORECASE)
    if m_wa_read or low in ("read whatsapp", "read whatsapp messages", "check whatsapp", "check whatsapp messages", "read my whatsapp", "read my messages", "check my messages"):
        recip = m_wa_read.group(1).strip() if m_wa_read else ""
        if recip.lower() in ("my", "new", "unread", "latest", "recent", "whatsapp"):
            recip = ""
        res = whatsapp_tool.whatsapp_action(action="read_messages", recipient=recip, limit=6)
        if res.get("status") == "ok":
            msgs = res.get("messages") or []
            label = res.get("chat") or recip or "the active chat"
            if msgs:
                preview = ". ".join(str(m)[:100] for m in msgs[-3:])
                return "read_messages", "whatsapp_action", {"action": "read_messages", "recipient": recip}, res, f"Latest messages from {label}: {preview}."
            return "read_messages", "whatsapp_action", {"action": "read_messages", "recipient": recip}, res, f"No readable recent messages in {label}."

    m_wa_send = re.match(
        r"^(?:send\s+(?:a\s+)?(?:whatsapp|message|msg|text)\s+to|whatsapp|message|text)\s+(.+?)\s+(?:saying|that|:|-)\s+(.+)$",
        clean, flags=re.IGNORECASE,
    )
    if m_wa_send:
        recip = m_wa_send.group(1).strip()
        msg_body = m_wa_send.group(2).strip()
        if recip and msg_body:
            res = whatsapp_tool.send_whatsapp(recipient=recip, message=msg_body)
            st = res.get("status")
            if st == "sent":
                return "send_whatsapp", "send_whatsapp", {"recipient": recip, "message": msg_body}, res, f"Sent to {res.get('recipient', recip)}."
            if st == "drafted_not_sent":
                return "send_whatsapp", "send_whatsapp", {"recipient": recip, "message": msg_body}, res, f"I typed the message to {recip}, but couldn't confirm it sent."
            if st == "not_found":
                return "send_whatsapp", "send_whatsapp", {"recipient": recip, "message": msg_body}, res, f"I couldn't find {recip} in WhatsApp contacts."

    # 1e. Instant unread email check (zero LLM detour!)
    if low in ("read my emails", "read my mail", "check my emails", "check my mail", "check mail", "check emails", "unread emails", "any new emails", "any new mail", "latest emails"):
        try:
            res = gmail_tool.search_mails("is:unread newer_than:7d", max_results=5)
            items = res.get("messages") or res.get("emails") or []
            if items:
                brief = []
                for it in items[:4]:
                    frm = re.sub(r"<.*?>", "", str(it.get("from", "Unknown"))).strip().strip('"')
                    subj = str(it.get("subject", "No subject")).strip()
                    brief.append(f"{frm}: {subj}")
                return "search_mails", "search_mails", {"query": "is:unread newer_than:7d"}, res, f"You have {len(items)} unread emails. " + ". ".join(brief) + "."
            return "search_mails", "search_mails", {"query": "is:unread newer_than:7d"}, res, "No unread emails from the past week."
        except Exception:
            pass

    if low in ("laptop status", "system status", "check cpu", "check ram", "battery status", "check battery"):
        res = system_tool.laptop_status(include_processes=False)
        if res.get("status") == "ok":
            bat = f"{res['battery_pct']}%" if res.get("battery_pct") is not None else "AC"
            msg = f"CPU is at {res['cpu_pct']}%, RAM at {res['ram_pct']}%, battery {bat}, and {res['disk_free_gb']} GB disk free."
            return "laptop_status", "laptop_status", {}, res, msg

    m_px = re.match(r"^(?:check\s+|get\s+)?(?:price\s+of\s+)?(btc|bitcoin|eth|ethereum|sol|solana|xrp|doge|bnb)\s*(?:price)?$", low)
    if m_px:
        sym = m_px.group(1)
        res = coindcx_tool.get_price(sym)
        if res.get("status") == "ok":
            px = res.get("last_price")
            chg = res.get("change_24h_pct")
            msg = f"{res.get('market', sym.upper())} is trading around {px} INR ({chg}% 24h)."
            return "get_price", "get_price", {"symbol": sym}, res, msg

    if low in ("stop outreach", "pause outreach", "stop sending outreach", "stop emails", "pause emails"):
        res = outreach_tool.stop_outreach()
        return "stop_outreach", "prospect_outreach", {"action": "stop"}, res, "Outreach campaign paused."

    if low in ("outreach status", "check outreach", "prospect status"):
        res = outreach_tool.prospect_outreach(action="status")
        sm = res.get("summary") or {}
        return (
            "outreach_status", "prospect_outreach", {"action": "status"}, res,
            f"Outreach: {sm.get('sent_total', 0)} sent, {sm.get('unsent_with_email', 0)} ready with email, {sm.get('due_followups', 0)} follow-ups due.",
        )

    if low in ("start outreach", "start sending outreach", "send cold emails", "start cold emails", "send batch emails"):
        res = outreach_tool.start_outreach(stage="cold", mode="send", limit=15, interval_sec=120)
        if res.get("status") == "started":
            return (
                "start_outreach", "prospect_outreach", {"action": "start", "stage": "cold", "limit": 15, "interval_sec": 120}, res,
                f"Started sending {res.get('queued')} cold emails with a strict 2-minute gap, starting with {res.get('first_prospect')}.",
            )
        return None

    m_show = re.match(r"^(?:show me where|highlight|point to|locate on screen)\s+(?:the\s+)?(.+?)(?:\s+button|\s+icon|\s+field)?$", low)
    if m_show and cfg.get("desktop_control_enabled", True):
        tgt = m_show.group(1).strip()
        res = desktop_tool.screen_guide(target=tgt, message=f"Here is '{tgt}'")
        if res.get("status") == "ok":
            return "screen_guide", "screen_guide", {"target": tgt}, res, f"Highlighted '{res.get('matched', tgt)}' directly on your screen."
        return None

    m_g = re.match(r"^(?:google|search google for|search on google)\s+(.+)$", low)
    if m_g and cfg.get("desktop_control_enabled", True):
        q = clean[len(clean) - len(m_g.group(1)):].strip()
        res = desktop_tool.browser_action("google_search", q)
        if res.get("status") == "ok":
            return "google_search", "browser_action", {"action": "google_search", "query_or_url": q}, res, f"Opened Google search for {q}."

    m_yt = re.match(r"^(?:search youtube for|youtube search|play on youtube)\s+(.+)$", low)
    if m_yt and cfg.get("desktop_control_enabled", True):
        q = clean[len(clean) - len(m_yt.group(1)):].strip()
        res = desktop_tool.browser_action("youtube_search", q)
        if res.get("status") == "ok":
            return "youtube_search", "browser_action", {"action": "youtube_search", "query_or_url": q}, res, f"Opened YouTube search for {q}."

    if any(sep in low for sep in (" search ", " play ", " message ", " send ")):
        return None

    m_tab = re.match(r"^(new tab|close tab|reopen tab|next tab|prev(?:ious)? tab)$", low)
    if m_tab:
        if not cfg.get("desktop_control_enabled", True):
            return None
        act_map = {
            "new tab": "new_tab",
            "close tab": "close_tab",
            "reopen tab": "reopen_tab",
            "next tab": "next_tab",
            "prev tab": "prev_tab",
            "previous tab": "prev_tab",
        }
        act = act_map[m_tab.group(1)]
        res = desktop_tool.browser_action(act)
        if res.get("status") == "ok":
            return act, "browser_action", {"action": act}, res, f"Done — {act.replace('_', ' ')}."
        return None

    m_switch = re.match(r"^switch(?:\s+to)?\s+(?:the\s+)?(.+?)\s+tab$", low) or re.match(r"^switch\s+tab\s+(?:to\s+)?(.+)$", low)
    if m_switch:
        if not cfg.get("desktop_control_enabled", True):
            return None
        tgt = m_switch.group(1).strip()
        res = desktop_tool.browser_action("switch_tab", tgt)
        if res.get("status") == "ok":
            shown = res.get("switched_to") or tgt
            return "switch_tab", "browser_action", {"action": "switch_tab", "query_or_url": tgt}, res, f"Switched to the {shown} tab."
        return None

    m_back = re.match(r"^(?:go\s+)?(?:back|switch\s+back|return)\s+(?:to\s+)?royalty$", low)
    if m_back:
        ok = system_tool.focus_royalty_window()
        return ("focus_royalty", "window_action", {"action": "focus", "target": "ROYALTY"}, {"status": "ok" if ok else "error"}, "Back on ROYALTY.") if ok else None

    m_close = re.match(r"^close\s+(?:the\s+)?(.+?)(?:\s+window|\s+app)?$", low)
    if m_close and cfg.get("desktop_control_enabled", True):
        tgt = m_close.group(1).strip()
        if tgt not in ("chat", "conversation", "this chat", "royalty"):
            res = system_tool.close_target(tgt)
            if res.get("status") == "ok":
                closed_nm = res.get("closed") or tgt
                return "close", "window_action", {"action": "close", "target": tgt}, res, f"Closed {closed_nm} and brought ROYALTY back."
            return None

    m_open = re.match(r"^(?:open|launch|go to|switch to)\s+(.+)$", low)
    if m_open:
        tgt = m_open.group(1).strip()
        if tgt in system_tool.APP_ALIASES:
            res = system_tool.open_app_or_url(tgt)
            if res.get("status") == "ok":
                return "open", "open_app_or_url", {"target": tgt}, res, f"Opened {res.get('switched_to') or tgt}."
        if tgt in system_tool.URL_ALIASES:
            url_key = tgt
            app_key = None
        else:
            url_key = system_tool.resolve_alias_key(tgt, system_tool.URL_ALIASES, cutoff=0.82)
            app_key = None if url_key else system_tool.resolve_alias_key(tgt, system_tool.APP_ALIASES, cutoff=0.76)
        if url_key:
            if cfg.get("desktop_control_enabled", True):
                existing = desktop_tool.focus_tab_if_open(url_key)
                if existing and existing.get("status") == "ok":
                    return "switch_tab", "browser_action", {"action": "switch_tab", "query_or_url": url_key}, existing, f"Switched to {existing.get('switched_to') or url_key}."
            res = system_tool.open_app_or_url(url_key)
            if res.get("status") == "ok":
                return "open", "open_app_or_url", {"target": url_key}, res, f"Opened {url_key} and brought it into focus."
        elif app_key:
            res = system_tool.open_app_or_url(app_key)
            if res.get("status") == "ok":
                return "open", "open_app_or_url", {"target": app_key}, res, f"Switched to {res.get('switched_to') or app_key}."
    return None


def _run_agent_stream(raw_text: str, cid: str, conv: dict, mode: str, retry_stronger: bool, live_voice: bool, cfg: dict, emit, audio_pipe: _LiveAudioPipeline | None = None):
    t_start = time.time()
    text = raw_text
    if retry_stronger:
        mode = "best"
    task = "live" if live_voice else "simple"
    if text.startswith("/deep "):
        task, text = "analysis", text[6:]
    elif text.startswith("/best "):
        task, text = "best", text[6:]
    elif mode == "deep":
        task = "analysis"
    elif mode == "best":
        task = "best"

    with _agent_lock:
        _sync_main_turns(conv)
        if trade_tool.has_pending():
            trade_tool.cancel_pending()

        emit({"type": "conv", "conversation_id": cid, "title": conv.get("title")})
        emit({"type": "status", "step": "thinking", "text": "Thinking..."})

        if cfg.get("demo_mode") and re.search(r"\b(buy|sell)\b", text.lower()):
            sym = "BTCINR"
            summary = f"Simulated BUY 0.00010000 BTC on {sym} | MARKET | about INR 594.00 (Simulated)"
            trade_tool._pending = {
                "market": sym, "side": "buy", "order_type": "market_order",
                "quantity": "0.00010000", "price": None,
                "expires": time.time() + trade_tool.CONFIRM_SECONDS, "summary": summary,
            }
            pending = _mint_order_token(cfg)
            ans = "Demo Mode: Prepared a simulated order. Confirm with typed YES on the order card below."
            asst_msg = {
                "role": "assistant", "content": ans, "provider": "demo", "model": "simulated",
                "elapsed_s": 0.2, "tools": [{"name": "prepare_order", "args": {"symbol": "BTC", "side": "buy", "amount_inr": 594}, "status": "awaiting_confirmation", "result": {"status": "awaiting_confirmation", "order": summary, "simulated": True}}],
                "sources": [], "created_at": datetime.datetime.now().strftime("%H:%M"),
            }
            _append_conv_exchange(cid, {"role": "user", "content": raw_text, "created_at": datetime.datetime.now().strftime("%H:%M")}, asst_msg)
            if cfg.get("self_learning_enabled", True):
                threading.Thread(
                    target=evolution_tool.record_task_episode,
                    args=(raw_text, task, "local-fast", asst_msg["elapsed_s"], asst_msg["tools"], st_flag != "error", ans[:220]),
                    daemon=True,
                ).start()
            if live_voice:
                _record_live_spoken(cid, ans)
            if audio_pipe is not None:
                audio_pipe.feed(ans)
            emit({"type": "answer", **asst_msg, "pending_order": pending, "usage": _structured_usage()})
            if audio_pipe is not None:
                audio_pipe.finish()
            emit({"type": "done"})
            return

        fast_hit = _try_fast_command(text, cfg)
        if fast_hit is not None:
            _, fn_name, fn_args, outcome, ans = fast_hit
            emit({"type": "status", "step": "tool", "tool": fn_name, "text": f"Running {fn_name}..."})
            emit({"type": "tool_start", "name": fn_name, "args": fn_args})
            st_flag = outcome.get("status", "ok") if isinstance(outcome, dict) else "ok"
            emit({"type": "tool_end", "name": fn_name, "args": fn_args, "status": st_flag, "result": outcome})
            with open(main.ACTION_LOG, "a", encoding="utf-8") as af:
                af.write(json.dumps({
                    "time": datetime.datetime.now().isoformat(timespec="seconds"),
                    "tool": fn_name, "args": fn_args, "result": outcome, "conversation_id": cid,
                }) + "\n")
            asst_msg = {
                "role": "assistant", "content": ans, "provider": "local-fast", "model": "instant-dispatch",
                "elapsed_s": round(time.time() - t_start, 2),
                "tools": [{"name": fn_name, "args": fn_args, "status": st_flag, "result": outcome}],
                "sources": [], "created_at": datetime.datetime.now().strftime("%H:%M"),
            }
            _append_conv_exchange(cid, {"role": "user", "content": raw_text, "created_at": datetime.datetime.now().strftime("%H:%M")}, asst_msg)
            if cfg.get("self_learning_enabled", True):
                threading.Thread(
                    target=evolution_tool.record_task_episode,
                    args=(raw_text, task, "local-fast", asst_msg["elapsed_s"], asst_msg["tools"], st_flag != "error", ans[:220]),
                    daemon=True,
                ).start()
            if live_voice:
                _record_live_spoken(cid, ans)
            if audio_pipe is not None:
                audio_pipe.feed(ans)
            emit({"type": "answer", **asst_msg, "usage": _structured_usage()})
            if audio_pipe is not None:
                audio_pipe.finish()
            emit({"type": "done"})
            return

        turn = [{"role": "user", "content": text}]
        turn_provider = (cfg.get("preferred_fast_brain") or None) if task in ("live", "simple") else None
        if not turn_provider and cfg.get("self_learning_enabled", True):
            turn_provider = evolution_tool.best_provider_for(task)
        tools_log = []
        answer = ""
        final_provider = "-"
        final_model = ""
        keep_n = 2 if live_voice else main.KEEP_TURNS

        try:
            use_compact_live = bool(live_voice and task == "live")
            sys_prompt = main._build_live_system() if use_compact_live else main._build_system()
            active_tools = main.LIVE_TOOLS if (use_compact_live or task == "simple") else main.TOOLS
            if live_voice and not use_compact_live:
                sys_prompt += (
                    "\n\n[LIVE VOICE CONVERSATION ACTIVE]\n"
                    "Answer in 1 to 2 natural spoken sentences. Never say 'My King', 'Your Majesty', 'Tarun', or 'Nani' in replies."
                )
            for _ in range(main.MAX_STEPS):
                history = [m for t in main.turns[-keep_n:] for m in t]
                messages = [{"role": "system", "content": sys_prompt}] + history + turn
                max_tok = 1500 if task in ("analysis", "best") else (220 if live_voice else 1000)

                def _on_delta(chunk: str):
                    emit({"type": "text_delta", "delta": chunk})
                    if audio_pipe is not None:
                        audio_pipe.feed(chunk)

                result = router.chat_stream(
                    messages,
                    tools=active_tools,
                    task=task,
                    max_tokens=max_tok,
                    prefer_provider=turn_provider,
                    on_text_delta=_on_delta,
                )
                if turn_provider and result["provider"] != turn_provider:
                    emit({"type": "failover", "text": f"{turn_provider} busy, switched to {result['provider']}"})
                turn_provider = result["provider"]
                final_provider = result["provider"]
                final_model = result.get("model", "")
                msg = result["message"]
                turn.append(msg)

                calls = msg.get("tool_calls")
                if not calls:
                    emit({"type": "status", "step": "writing", "text": "Writing the answer..."})
                    answer = (msg.get("content") or "").strip()
                    break

                if audio_pipe is not None:
                    audio_pipe.reset_partial()

                for call in calls:
                    raw_name = call["function"]["name"]
                    fn_name, func, fn_args = main.resolve_tool_and_args(raw_name, call["function"].get("arguments") or "{}")

                    if fn_name == "prepare_order" and not cfg.get("trading_enabled") and not cfg.get("demo_mode"):
                        outcome = {"status": "error", "error": "Trading is OFF in Settings. Enable trading in Settings to prepare orders."}
                    elif fn_name in desktop_tool.REGISTRY and not cfg.get("desktop_control_enabled", True):
                        outcome = {"status": "blocked", "error": "Desktop cursor/keyboard control is paused in Settings."}
                    elif fn_name == "send_mail" and cfg.get("confirm_before_send_mail"):
                        outcome = gmail_tool.create_draft(**{k: v for k, v in fn_args.items() if k in ("to", "subject", "body", "reply_to_id", "attachment_path")})
                        outcome["note"] = "Saved as a draft because 'confirm before sending' is ON in Settings."
                        fn_name = "create_draft"
                    else:
                        emit({"type": "status", "step": "tool", "tool": fn_name, "text": f"Using {fn_name}..."})
                        emit({"type": "tool_start", "name": fn_name, "args": fn_args})
                        if not func:
                            outcome = {"status": "error", "error": f"unknown tool {raw_name}"}
                        else:
                            try:
                                outcome = func(**fn_args)
                            except TypeError as e:
                                outcome = {"status": "error", "error": f"bad arguments: {e}"}
                            except Exception as e:
                                outcome = {"status": "error", "error": str(e)[:250]}
                        with open(main.ACTION_LOG, "a", encoding="utf-8") as af:
                            af.write(json.dumps({
                                "time": datetime.datetime.now().isoformat(timespec="seconds"),
                                "tool": fn_name, "args": fn_args, "result": outcome, "conversation_id": cid,
                            }) + "\n")

                    st_flag = outcome.get("status", "ok") if isinstance(outcome, dict) else "ok"
                    tools_log.append({"name": fn_name, "args": fn_args, "status": st_flag, "result": outcome})
                    emit({"type": "tool_end", "name": fn_name, "args": fn_args, "status": st_flag, "result": outcome})

                    if fn_name in ("market_report", "web_research", "get_updates", "read_webpage", "search_jobs", "read_mail"):
                        task = task if task == "best" else "analysis"
                    turn.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(outcome)})
            else:
                answer = "I stopped because that took too many steps."
        except RuntimeError as e:
            if audio_pipe is not None:
                audio_pipe.finish()
            emit({"type": "error", "error": str(e)})
            emit({"type": "done"})
            return

        elapsed = round(time.time() - t_start, 2)
        main.turns.append([turn[0], {"role": "assistant", "content": answer}])
        main.last_context = (text, turn, answer, final_provider)

        sources, market_data, draft_preview, sent_receipt = _extract_sources_and_cards(tools_log)
        pending = _mint_order_token(cfg)

        asst_msg = {
            "role": "assistant",
            "content": answer,
            "provider": final_provider,
            "model": final_model,
            "elapsed_s": elapsed,
            "tools": tools_log,
            "sources": sources,
            "market_data": market_data,
            "draft_preview": draft_preview,
            "sent_receipt": sent_receipt,
            "created_at": datetime.datetime.now().strftime("%H:%M"),
        }
        saved_conv = _append_conv_exchange(
            cid,
            {"role": "user", "content": raw_text, "created_at": datetime.datetime.now().strftime("%H:%M")},
            asst_msg,
        )
        if cfg.get("self_learning_enabled", True):
            threading.Thread(
                target=evolution_tool.record_task_episode,
                args=(raw_text, task, final_provider, elapsed, list(tools_log), bool(answer and not answer.startswith("Brain error:")), (answer or "")[:220]),
                daemon=True,
            ).start()
        emit({
            "type": "answer",
            **asst_msg,
            "conversation_id": cid,
            "conversation_title": saved_conv.get("title"),
            "pending_order": pending,
            "memory": memory_tool.view_memory("all"),
            "usage": _structured_usage(),
        })
        if audio_pipe is not None:
            audio_pipe.finish()

        if cfg.get("cross_check") and not live_voice and any(t["name"] in main.CROSS_CHECK_TOOLS for t in tools_log):
            emit({"type": "status", "step": "review", "text": "Second opinion..."})
            try:
                rv = main._review_if_needed(text, turn, answer, final_provider)
            except Exception as e:
                rv = {"status": "skipped", "reason": str(e)[:120]}
            if rv:
                with _conv_lock:
                    convs = _load_convs()
                    c2 = next((c for c in convs if c["id"] == cid), None)
                    if c2 and c2["messages"]:
                        c2["messages"][-1]["review"] = rv
                        _save_convs(convs)
                emit({"type": "review", "review": rv})

        emit({"type": "done"})


@app.post("/api/chat/stream")
def api_chat_stream(req: ChatRequest):
    raw_text = (req.message or "").strip()
    if not raw_text:
        return JSONResponse({"error": "Message cannot be empty."}, status_code=400)

    cfg = load_settings()
    conv, _ = _get_or_create_conv(req.conversation_id)
    cid = conv["id"]
    ev_q = queue.Queue()

    def emit(payload):
        ev_q.put(payload)

    threading.Thread(
        target=_run_agent_stream,
        args=(raw_text, cid, conv, req.mode, req.retry_stronger, req.live_voice, cfg, emit, None),
        daemon=True,
    ).start()

    def gen():
        while True:
            ev = ev_q.get()
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            if ev.get("type") == "done":
                break

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/api/live_audio/{tok}")
def api_live_audio_stream(tok: str):
    """Stream raw Edge TTS MP3 chunks directly to <audio> as soon as chunk #1 arrives."""
    with _LIVE_TTS_LOCK:
        entry = _LIVE_TTS_STREAMS.pop(tok, None)
    if not entry:
        return Response(status_code=404)
    _, first_chunk, chunk_q = entry

    def gen():
        yield first_chunk
        while True:
            try:
                ch = chunk_q.get(timeout=20)
            except Exception:
                break
            if ch is None:
                break
            yield ch

    return StreamingResponse(gen(), media_type="audio/mpeg", headers={"Cache-Control": "no-store"})


@app.websocket("/ws/gemini_live")
async def ws_gemini_live(websocket: WebSocket):
    """Real-time bidirectional Gemini Live voice session endpoint."""
    await royalty_live.handle_gemini_live_ws(
        websocket,
        load_settings=load_settings,
        get_or_create_conv=_get_or_create_conv,
        append_conv_exchange=_append_conv_exchange,
        extract_sources_and_cards=_extract_sources_and_cards,
        mint_order_token=_mint_order_token,
        structured_usage=_structured_usage,
        agent_lock=_agent_lock,
        action_lock=_action_lock,
    )


@app.post("/api/live/warmup")
def api_live_warmup():
    """Pre-warm STT, LLM, Live client/tools, cached greeting MP3 & Edge TTS connections."""
    cfg = load_settings()
    vname = cfg.get("voice_name") or "en-US-BrianNeural"
    vspeed = cfg.get("voice_speed") or "+4%"
    voice.EDGE_VOICE = vname
    voice.EDGE_RATE = vspeed
    threading.Thread(target=voice.warmup_connections, daemon=True).start()
    threading.Thread(target=router.warmup_session, daemon=True).start()
    threading.Thread(target=royalty_live.prewarm_live_client, daemon=True).start()
    threading.Thread(target=lambda: voice.get_cached_live_greeting(vname, vspeed), daemon=True).start()
    return {"status": "warming"}


@app.get("/api/live/greeting")
async def api_live_greeting():
    """Return cached MP3 for the Live greeting in the user's configured base voice."""
    cfg = load_settings()
    vname = cfg.get("voice_name") or "en-US-BrianNeural"
    vspeed = cfg.get("voice_speed") or "+4%"
    voice.EDGE_VOICE = vname
    voice.EDGE_RATE = vspeed
    with _LAST_SPOKEN_LOCK:
        _LAST_SPOKEN_MAP["__greeting__"] = (time.time(), voice.LIVE_GREETING.lower())
    try:
        mp3 = await asyncio.to_thread(voice.get_cached_live_greeting, vname, vspeed)
        if not mp3:
            return Response(status_code=204)
        return Response(content=mp3, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})
    except Exception:
        return Response(status_code=204)


@app.post("/api/live_turn")
def api_live_turn(
    audio: UploadFile = File(...),
    conversation_id: str = Form(""),
    mode: str = Form("auto"),
):
    """Single-hop streaming Live Talk pipeline: STT -> LLM token stream -> parallel sentence Edge TTS."""
    raw = audio.file.read()
    if not raw:
        return JSONResponse({"error": "Empty audio recording."}, status_code=400)

    cfg = load_settings()
    vname = cfg.get("voice_name") or "en-US-BrianNeural"
    vspeed = cfg.get("voice_speed") or "+4%"
    voice.EDGE_VOICE = vname
    voice.EDGE_RATE = vspeed

    conv, _ = _get_or_create_conv(conversation_id or None)
    cid = conv["id"]
    ev_q = queue.Queue()

    def emit(payload):
        ev_q.put(payload)

    def worker():
        try:
            try:
                norm_wav, secs, peak_rms = voice.active_rms_and_normalize_bytes(raw, trim_silence=True)
            except wave.Error:
                norm_wav, secs, peak_rms = raw, 1.0, voice.MIN_RMS
            if secs < voice.MIN_SECONDS or peak_rms < voice.MIN_RMS:
                emit({"type": "skipped", "reason": "quiet"})
                emit({"type": "done"})
                return

            try:
                transcript, backend, took = voice.transcribe_bytes(norm_wav)
            except Exception as exc:
                if "empty transcript" in str(exc).lower():
                    emit({"type": "skipped", "reason": "noise"})
                else:
                    emit({"type": "error", "error": str(exc)[:220]})
                emit({"type": "done"})
                return

            transcript = (transcript or "").strip()
            if not transcript or len(transcript) < 2:
                emit({"type": "skipped", "reason": "empty"})
                emit({"type": "done"})
                return

            if _is_self_echo(cid, transcript):
                emit({"type": "skipped", "reason": "echo"})
                emit({"type": "done"})
                return

            emit({"type": "transcript", "text": transcript, "backend": backend, "stt_s": took})

            if re.search(
                r"\b(?:end|stop|exit|close|quit|kill|disable|turn\s+off|shut\s+down|terminate)\s+(?:the\s+|this\s+)?(?:royalty\s+)?(?:live(?:\s+(?:session|mode|chat|talk|voice|call))?|listening|voice\s+(?:mode|chat))\b|\b(?:bye|goodbye)\s+(?:royalty|nani)\b|^(?:end|stop|exit|close|quit)\s+live\.?$",
                transcript,
                flags=re.IGNORECASE,
            ):
                emit({"type": "control", "action": "stop_live"})
                emit({"type": "done"})
                return

            if re.search(r"\b(buy|sell|order|trade)\b", transcript, flags=re.IGNORECASE):
                emit({"type": "control", "action": "trade_guard", "text": transcript})
                emit({"type": "done"})
                return

            pipe = _LiveAudioPipeline(emit, vname, vspeed)
            _run_agent_stream(transcript, cid, conv, mode, False, True, cfg, emit, audio_pipe=pipe)
            if main.last_context and main.last_context[2]:
                _record_live_spoken(cid, main.last_context[2])
        except Exception as exc:
            emit({"type": "error", "error": str(exc)[:220]})
            emit({"type": "done"})

    threading.Thread(target=worker, daemon=True).start()

    def gen():
        while True:
            ev = ev_q.get()
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            if ev.get("type") == "done":
                break

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/stt")
def api_stt(audio: UploadFile = File(...)):
    raw = audio.file.read()
    if not raw:
        return JSONResponse({"error": "Empty audio recording."}, status_code=400)

    try:
        norm_wav = raw
        try:
            norm_wav, secs, peak_rms = voice.active_rms_and_normalize_bytes(raw, trim_silence=True)
            if secs < voice.MIN_SECONDS:
                return JSONResponse({"error": "Recording too short. Hold a bit longer while speaking."}, status_code=400)
            if peak_rms < voice.MIN_RMS:
                return JSONResponse({"error": "I could barely hear you, try again closer to the mic."}, status_code=400)
        except wave.Error:
            pass

        text, backend, took = voice.transcribe_bytes(norm_wav)
        return {"text": text, "backend": backend, "seconds": took}
    except Exception as e:
        if "empty transcript" in str(e).lower():
            return JSONResponse({"error": "I could not catch clear words — please speak closer to the mic."}, status_code=400)
        return JSONResponse({"error": str(e)[:250]}, status_code=500)


@app.post("/api/tts")
async def api_tts(req: TTSRequest):
    cfg = load_settings()
    voice.EDGE_VOICE = cfg.get("voice_name") or "en-US-BrianNeural"
    voice.EDGE_RATE = cfg.get("voice_speed") or "+4%"
    spoken = await asyncio.to_thread(voice.speakable, req.text, smart_rewrite=False)
    if not spoken:
        return Response(status_code=204)
    try:
        mp3 = await voice.synthesize_edge_bytes(spoken)
        if not mp3:
            return Response(status_code=204)
        return Response(content=mp3, media_type="audio/mpeg")
    except Exception:
        return Response(status_code=204)


@app.post("/api/order/confirm")
def api_order_confirm(req: OrderRequest):
    global _pending_order_token, _pending_order_summary, _pending_kind
    cfg = load_settings()
    with _agent_lock:
        if _pending_kind == "laptop":
            if not system_tool.has_pending():
                _pending_order_token = None
                _pending_order_summary = ""
                return JSONResponse({"error": "Laptop command expired or none pending."}, status_code=400)
            if not _pending_order_token or req.token != _pending_order_token:
                return JSONResponse({"error": "Invalid or expired confirmation token."}, status_code=403)
            if req.cancel or req.confirmation.strip() != "YES":
                system_tool.cancel_pending()
                _pending_order_token = None
                _pending_order_summary = ""
                return {"status": "cancelled"}
            _pending_order_token = None
            _pending_order_summary = ""
            result = system_tool.execute_pending()
            main.turns.append([
                {"role": "user", "content": "(I typed YES to confirm the laptop command)"},
                {"role": "assistant", "content": f"Laptop command result: {json.dumps(result)}"},
            ])
            return {"status": "executed", "kind": "laptop", "result": result}

        if not trade_tool.has_pending():
            _pending_order_token = None
            _pending_order_summary = ""
            return JSONResponse({"error": "Order expired or no pending order."}, status_code=400)
        if not _pending_order_token or req.token != _pending_order_token:
            return JSONResponse({"error": "Invalid or expired confirmation token."}, status_code=403)
        if req.cancel or req.confirmation.strip() != "YES":
            trade_tool.cancel_pending()
            _pending_order_token = None
            _pending_order_summary = ""
            return {"status": "cancelled"}

        if cfg.get("demo_mode"):
            summary = _pending_order_summary
            trade_tool.cancel_pending()
            _pending_order_token = None
            _pending_order_summary = ""
            return {
                "status": "executed",
                "result": {
                    "status": "placed", "simulated": True,
                    "order_id": f"sim-{int(time.time())}", "market": "BTCINR",
                    "side": "buy", "summary": summary,
                    "time": datetime.datetime.now().strftime("%H:%M:%S"),
                },
            }

        if not cfg.get("trading_enabled"):
            trade_tool.cancel_pending()
            _pending_order_token = None
            return JSONResponse({"error": "Trading is disabled in Settings."}, status_code=403)

        _pending_order_token = None
        _pending_order_summary = ""
        result = trade_tool.execute_pending()
        main.turns.append([
            {"role": "user", "content": "(I typed YES to confirm the pending order)"},
            {"role": "assistant", "content": f"Order result: {json.dumps(result)}"},
        ])
        return {"status": "executed", "result": result}


@app.post("/api/mail/send")
def api_mail_send(req: MailActionRequest):
    cfg = load_settings()
    if cfg.get("demo_mode"):
        return {"status": "sent", "simulated": True, "to": req.to, "subject": req.subject, "time": datetime.datetime.now().strftime("%H:%M:%S")}
    res = gmail_tool.send_mail(req.to, req.subject, req.body, reply_to_id=req.reply_to_id)
    if res.get("status") != "sent":
        return JSONResponse(res, status_code=400)
    with open(main.ACTION_LOG, "a", encoding="utf-8") as af:
        af.write(json.dumps({"time": datetime.datetime.now().isoformat(timespec="seconds"), "tool": "send_mail", "args": {"to": req.to, "subject": req.subject}, "result": res}) + "\n")
    return res


@app.get("/api/activity")
def api_activity(filter: str = Query("all")):
    return {"entries": _activity_entries(filter_by=filter)}


@app.get("/api/dashboard/market")
def api_dash_market():
    cfg = load_settings()
    if cfg.get("demo_mode"):
        return DEMO_DATA["market"]
    try:
        ticker = coindcx_tool.get_price("BTC")
        report = coindcx_tool.market_report("BTC", interval="1h")
        if ticker.get("status") == "error":
            return JSONResponse(ticker, status_code=503)
        last = coindcx_tool._num(ticker.get("last_price")) or 0.0
        chg = coindcx_tool._num(ticker.get("change_24h_pct")) or 0.0
        # Pull recent candles cleanly from cache for sparkline + candlestick strip
        candles_out = []
        try:
            market = next((m for m in coindcx_tool._markets() if m.get("coindcx_name") == "BTCINR"), None)
            if market and market.get("pair"):
                raw = coindcx_tool._cached(
                    f"candles:{market['pair']}:1h", 120,
                    lambda: coindcx_tool._get(coindcx_tool.PUBLIC + "/market_data/candles", {"pair": market["pair"], "interval": "1h", "limit": 200}),
                )
                for c in sorted(raw, key=lambda x: x.get("time", 0))[-24:]:
                    candles_out.append({
                        "o": coindcx_tool._num(c.get("open")) or 0,
                        "h": coindcx_tool._num(c.get("high")) or 0,
                        "l": coindcx_tool._num(c.get("low")) or 0,
                        "c": coindcx_tool._num(c.get("close")) or 0,
                    })
        except Exception:
            pass

        r14 = report.get("rsi14") if isinstance(report, dict) else None
        rsi_words = "Neutral"
        if r14 is not None:
            rsi_words = f"Overbought ({r14})" if r14 > 70 else f"Oversold ({r14})" if r14 < 30 else f"Neutral ({r14})"

        wl = memory_tool.load_memory().get("watchlist", [])
        dists = []
        for w in wl:
            if w.get("symbol") == "BTCINR" and last:
                entry = {"symbol": "BTCINR"}
                if w.get("target_below"):
                    entry["target_below"] = w["target_below"]
                    entry["pct_from_below"] = round((last / w["target_below"] - 1) * 100, 2)
                if w.get("target_above"):
                    entry["target_above"] = w["target_above"]
                    entry["pct_from_above"] = round((w["target_above"] / last - 1) * 100, 2)
                dists.append(entry)

        return {
            "status": "ok", "symbol": "BTCINR", "last_price": last, "change_24h_pct": chg,
            "high_24h": coindcx_tool._num(ticker.get("high_24h")),
            "low_24h": coindcx_tool._num(ticker.get("low_24h")),
            "rsi14": r14, "rsi_words": rsi_words,
            "sma20": report.get("sma20"), "sma50": report.get("sma50"),
            "candles": candles_out, "watchlist_distance": dists, "simulated": False,
        }
    except Exception as e:
        return JSONResponse({"status": "error", "error": str(e)[:200]}, status_code=503)


@app.get("/api/dashboard/portfolio")
def api_dash_portfolio():
    cfg = load_settings()
    if cfg.get("demo_mode"):
        return DEMO_DATA["portfolio"]
    res = coindcx_tool.get_portfolio()
    if res.get("status") == "error":
        return JSONResponse(res, status_code=400)
    avail_inr = next((h["available"] for h in res.get("holdings", []) if h.get("currency") == "INR"), 0.0)
    locked_inr = sum((h.get("locked_in_orders", 0) or 0) for h in res.get("holdings", []) if h.get("currency") == "INR")
    return {
        "status": "ok",
        "total_value_inr": res.get("total_value_inr", 0.0),
        "available_inr": avail_inr,
        "locked_inr": locked_inr,
        "holdings": res.get("holdings", []),
        "simulated": False,
    }


@app.get("/api/dashboard/summary")
def api_dash_summary():
    cfg = load_settings()
    due = memory_tool.manage_tasks("due_today")
    if cfg.get("demo_mode"):
        return {
            "today": due,
            "jobs": DEMO_DATA["jobs"],
            "mail": DEMO_DATA["mail"],
            "usage": _structured_usage(),
            "activity": _activity_entries("all", limit=5),
        }
    return {
        "today": due,
        "jobs": _latest_cached_jobs(3),
        "mail": _latest_mail_summary(),
        "usage": _structured_usage(),
        "activity": _activity_entries("all", limit=5),
    }


@app.get("/api/brains")
def api_brains():
    return _structured_usage()


@app.post("/api/brains/test")
def api_brains_test():
    results = router.benchmark_providers(include_pools=False)
    return {"status": "ok", "results": results, "usage": _structured_usage()}


@app.post("/api/tasks")
def api_tasks(req: TaskRequest):
    res = memory_tool.manage_tasks(req.action, title=req.title, due_date=req.due_date, task_id=req.task_id)
    if res.get("status") != "ok":
        return JSONResponse(res, status_code=400)
    return {"result": res, "memory": memory_tool.view_memory("all")}


@app.post("/api/memory")
def api_memory(req: MemoryRequest):
    res = memory_tool.update_memory(req.section, data=req.data, mode=req.mode)
    if res.get("status") != "ok":
        return JSONResponse(res, status_code=400)
    return {"result": res, "memory": memory_tool.view_memory("all")}


@app.get("/api/memory/export")
def api_memory_export():
    data = memory_tool.load_memory()
    return Response(
        content=json.dumps(data, indent=2, ensure_ascii=False),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="royalty-memory.json"'},
    )


@app.post("/api/memory/import")
def api_memory_import(req: MemoryImportRequest):
    if not isinstance(req.data, dict):
        return JSONResponse({"error": "Invalid JSON object"}, status_code=400)
    cur = memory_tool.load_memory()
    for sec in memory_tool.DICT_SECTIONS:
        if isinstance(req.data.get(sec), dict):
            cur[sec].update({k: req.data[sec][k] for k in cur[sec] if k in req.data[sec]})
    for sec in ("watchlist", "tasks", "notes"):
        if isinstance(req.data.get(sec), list):
            cur[sec] = req.data[sec]
    memory_tool.save_memory(cur)
    return {"status": "ok", "memory": memory_tool.view_memory("all")}


@app.get("/api/export/all")
def api_export_all():
    bundle = _redact_secrets({
        "exported_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "memory": memory_tool.load_memory(),
        "conversations": _load_convs(),
        "activity": _activity_entries("all", limit=200),
        "settings": load_settings(),
    })
    return Response(
        content=json.dumps(bundle, indent=2, ensure_ascii=False),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="royalty-export-all.json"'},
    )


@app.post("/api/data/clear_history")
def api_clear_history(req: ConfirmClearRequest):
    if req.confirm.strip().upper() != "DELETE":
        return JSONResponse({"error": "Type DELETE to confirm"}, status_code=400)
    _save_convs([])
    with _agent_lock:
        main.turns.clear()
        main.last_context = None
    return {"status": "ok"}


@app.post("/api/data/clear_memory")
def api_clear_memory(req: ConfirmClearRequest):
    if req.confirm.strip().upper() != "DELETE":
        return JSONResponse({"error": "Type DELETE to confirm"}, status_code=400)
    memory_tool.save_memory(memory_tool._clone_default())
    return {"status": "ok", "memory": memory_tool.view_memory("all")}


@app.get("/api/settings")
def api_get_settings():
    return {"settings": load_settings(), "order_cap_inr": int(trade_tool.MAX_ORDER_INR)}


@app.get("/api/proactive")
def api_proactive(startup: int = 0):
    """Check important tasks, watchlist hits, unread mail, and brain health without spending AI tokens."""
    global _last_mail_check_ts
    cfg = load_settings()
    if not cfg.get("proactive_alerts", True):
        return {"has_updates": False, "alerts": []}

    mem = memory_tool.load_memory()
    name = (mem.get("profile", {}).get("name") or "").split()[0]
    hr = datetime.datetime.now().hour
    part = "Good morning" if hr < 12 else ("Good afternoon" if hr < 17 else "Good evening")
    greeting = f"{part}{', ' + name if name else ''}."

    if cfg.get("demo_mode"):
        if startup:
            alerts = [
                {"kind": "task", "text": "You have 1 simulated task due today."},
                {"kind": "mail", "text": "3 unread emails waiting; one recruiter note needs a reply."},
            ]
            msg = f"{greeting} ROYALTY is at your command. Quick heads-up: you have 1 simulated task due today, and 3 unread emails waiting including a recruiter follow-up. Want me to summarize them?"
            return {"has_updates": True, "startup": True, "alerts": alerts, "message": msg, "speak_text": msg}
        return {"has_updates": False, "alerts": []}

    alerts = []
    today = datetime.date.today().isoformat()

    # 1. Tasks due today or overdue
    due = (memory_tool.manage_tasks("due_today").get("due_or_overdue") or [])
    for t in due[:3]:
        key = f"task:{t.get('id')}:{today}"
        if startup or key not in _seen_alerts:
            _seen_alerts.add(key)
            alerts.append({"kind": "task", "text": f"Task due ({t.get('due_date')}): {t.get('title')}"})

    # 2. Watchlist target alerts (free public ticker)
    for w in mem.get("watchlist", [])[:5]:
        sym = w.get("symbol")
        if not sym:
            continue
        try:
            px = coindcx_tool.get_price(sym)
            last = coindcx_tool._num(px.get("last_price")) if px.get("status") != "error" else None
        except Exception:
            last = None
        if not last:
            continue
        if w.get("target_below") and last <= float(w["target_below"]):
            key = f"watch_low:{sym}:{w['target_below']}"
            if startup or key not in _seen_alerts:
                _seen_alerts.add(key)
                alerts.append({"kind": "market", "text": f"{sym} hit ₹{last:,.0f} (below your ₹{float(w['target_below']):,.0f} level)."})
        if w.get("target_above") and last >= float(w["target_above"]):
            key = f"watch_high:{sym}:{w['target_above']}"
            if startup or key not in _seen_alerts:
                _seen_alerts.add(key)
                alerts.append({"kind": "market", "text": f"{sym} hit ₹{last:,.0f} (above your ₹{float(w['target_above']):,.0f} level)."})

    # 3B. Daily 10-lead autonomous web scout (discovery only — never sends mails automatically)
    if not cfg.get("demo_mode") and cfg.get("daily_auto_discover", True):
        outreach_tool.auto_discover_daily_if_needed(target_count=10)

    # 3. Unread Gmail check (throttled to startup or every 10 minutes, only if read scope exists)
    now_ts = time.time()
    if (startup or now_ts - _last_mail_check_ts >= 600) and os.path.exists(gmail_tool.TOKEN_FILE):
        _last_mail_check_ts = now_ts
        try:
            from google.oauth2.credentials import Credentials
            creds = Credentials.from_authorized_user_file(gmail_tool.TOKEN_FILE)
            if creds and creds.has_scopes(["https://www.googleapis.com/auth/gmail.readonly"]):
                res = gmail_tool.search_mails("is:unread", max_results=5)
                if res.get("status") == "ok" and res.get("count", 0) > 0:
                    msgs = res.get("messages") or []
                    newest = msgs[0]
                    key = f"mail:{newest.get('id')}"
                    if startup or key not in _seen_alerts:
                        _seen_alerts.add(key)
                        sender = newest.get("from", "").split("<")[0].strip().strip('"') or "someone"
                        alerts.append({
                            "kind": "mail",
                            "text": f"{res['count']} unread email(s) — newest from {sender}: \"{newest.get('subject', '(no subject)')}\"",
                        })
        except Exception:
            pass

    # 4. Mon-Sat Attendance check (automatically skipped on Sundays)
    try:
        att_due = attendance_tool.is_due_now()
        if att_due.get("due"):
            key = f"att:{att_due['date']}:{att_due['session']}"
            if startup or key not in _seen_alerts:
                _seen_alerts.add(key)
                cls_nm = attendance_tool.load_config().get("class_name", "CSE- II C")
                alerts.append({
                    "kind": "attendance",
                    "text": f"{cls_nm} ({att_due['session']}) attendance hasn't been sent yet today — upload a sheet photo in Attendance or Chat.",
                })
    except Exception:
        pass

    # 5. Critical brain outage notice
    usage = _structured_usage()
    ready_count = sum(1 for p in usage["providers"] if p["status"] == "ready")
    if ready_count == 0:
        key = f"brains_down:{int(now_ts // 600)}"
        if key not in _seen_alerts:
            _seen_alerts.add(key)
            alerts.append({"kind": "brain", "text": "No AI brains are currently ready. Check Brains or your internet connection."})

    if not alerts and not startup:
        return {"has_updates": False, "alerts": []}

    if alerts:
        spoken_bits = " ".join(a["text"] for a in alerts[:3])
        lead = f"{greeting} I'm right here with you — quick heads-up: " if startup else f"A quick word{', ' + name if name else ''}: "
        msg = lead + spoken_bits
    else:
        msg = f"{greeting} I'm always at your side, {name or 'Your Majesty'}. Everything on your system is running cleanly — tell me where we start."

    return {
        "has_updates": bool(alerts or startup),
        "startup": bool(startup),
        "alerts": alerts,
        "message": msg,
        "speak_text": msg,
    }


@app.get("/api/laptop/status")
def api_laptop_status():
    return system_tool.laptop_status()


@app.post("/api/wake_command")
def api_wake_command(req: ChatRequest):
    """Execute a command woken by the Orb or hotkey ('Arise ...') ultra-fast without auto-opening UI."""
    text = (req.message or "").strip()
    if not text:
        return JSONResponse({"error": "Empty command"}, status_code=400)
    cfg = load_settings()
    convs = _load_convs()
    cid = req.conversation_id or (convs[0]["id"] if convs else None)
    conv, _ = _get_or_create_conv(cid)
    cid = conv["id"]

    t0 = time.time()
    fast_hit = _try_fast_command(text, cfg)
    if fast_hit is not None:
        _, tool_name, args_obj, res_obj, fast_answer = fast_hit
        tools_log = [{"name": tool_name, "args": args_obj, "status": res_obj.get("status", "ok") if isinstance(res_obj, dict) else "ok", "result": res_obj}]
        asst_msg = {
            "role": "assistant", "content": fast_answer, "provider": "fast-local", "model": "",
            "elapsed_s": round(time.time() - t0, 2), "tools": tools_log,
            "created_at": datetime.datetime.now().strftime("%H:%M"),
        }
        _append_conv_exchange(cid, {"role": "user", "content": text, "created_at": datetime.datetime.now().strftime("%H:%M")}, asst_msg)
        return {"conversation_id": cid, "answer": fast_answer, "provider": "fast-local", "pending_order": None}

    with _agent_lock:
        _sync_main_turns(conv)
        if trade_tool.has_pending():
            trade_tool.cancel_pending()
        if system_tool.has_pending():
            system_tool.cancel_pending()
        try:
            answer, provider = main.handle(text, voice_mode=True)
        except TypeError:
            answer, provider = main.handle(text)
        except RuntimeError as e:
            return JSONResponse({"error": str(e)}, status_code=503)
        ctx = main.last_context
        tools_log = []
        if ctx:
            id_map = {}
            for m in ctx[1]:
                for tc in m.get("tool_calls") or []:
                    id_map[tc["id"]] = tc
            for m in ctx[1]:
                if m.get("role") == "tool":
                    tc = id_map.get(m.get("tool_call_id")) or {}
                    fn = (tc.get("function") or {}).get("name", "tool")
                    try:
                        args = json.loads((tc.get("function") or {}).get("arguments") or "{}")
                    except Exception:
                        args = {}
                    try:
                        res = json.loads(m.get("content") or "{}")
                    except Exception:
                        res = {}
                    tools_log.append({"name": fn, "args": args, "status": res.get("status", "ok") if isinstance(res, dict) else "ok", "result": res})
        sources, market_data, draft_preview, sent_receipt = _extract_sources_and_cards(tools_log)
        pending = _mint_order_token(cfg)
        asst_msg = {
            "role": "assistant", "content": answer, "provider": provider, "model": "",
            "elapsed_s": round(time.time() - t0, 2), "tools": tools_log, "sources": sources,
            "market_data": market_data, "draft_preview": draft_preview, "sent_receipt": sent_receipt,
            "created_at": datetime.datetime.now().strftime("%H:%M"),
        }
        _append_conv_exchange(cid, {"role": "user", "content": text, "created_at": datetime.datetime.now().strftime("%H:%M")}, asst_msg)
    return {"conversation_id": cid, "answer": answer, "provider": provider, "pending_order": pending}


@app.post("/api/settings")
def api_save_settings(req: SettingsRequest):
    saved = save_settings(req.settings or {})
    return {"settings": saved, "order_cap_inr": int(trade_tool.MAX_ORDER_INR)}


class StartupRequest(BaseModel):
    action: str = "status"


@app.get("/api/startup")
def api_startup_status():
    try:
        import setup_startup
        return setup_startup.get_status()
    except Exception as exc:
        return {"installed": False, "error": str(exc)}


@app.post("/api/startup")
def api_startup_manage(req: StartupRequest):
    try:
        import setup_startup
        act = (req.action or "status").strip().lower()
        if act == "install":
            return setup_startup.install()
        if act == "uninstall":
            return setup_startup.uninstall()
        if act == "toggle":
            cur = setup_startup.get_status()
            return setup_startup.uninstall() if cur.get("installed") else setup_startup.install()
        return setup_startup.get_status()
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


class WhatsAppContactRequest(BaseModel):
    action: str = "save"
    name: str = ""
    phone: str = ""
    aliases: str = ""
    query: str = ""


class WhatsAppSendRequest(BaseModel):
    recipient: str
    message: str


@app.get("/api/whatsapp/contacts")
def api_whatsapp_contacts_list():
    data = whatsapp_tool.load_contacts()
    contacts = data.get("contacts") or []
    return {"status": "ok", "count": len(contacts), "contacts": contacts}


@app.post("/api/whatsapp/contacts")
def api_whatsapp_contacts_manage(req: WhatsAppContactRequest):
    act = (req.action or "save").strip().lower()
    if act == "save":
        res = whatsapp_tool.upsert_contact(req.name, req.phone, aliases=req.aliases, source="web_ui")
    elif act == "delete":
        res = whatsapp_tool.delete_contact(req.query or req.name or req.phone)
    elif act == "sync_google":
        res = whatsapp_tool.sync_google_contacts()
    elif act == "scan_whatsapp":
        res = whatsapp_tool.scan_whatsapp_chats()
    else:
        return JSONResponse({"status": "error", "error": f"Unknown contacts action '{act}'"}, status_code=400)
    if isinstance(res, dict) and res.get("status") == "error":
        return JSONResponse(res, status_code=400)
    contacts = whatsapp_tool.load_contacts().get("contacts") or []
    return {"status": "ok", "result": res, "contacts": contacts}


@app.post("/api/whatsapp/import")
def api_whatsapp_contacts_import(file: UploadFile = File(...)):
    raw_bytes = file.file.read()
    raw_text = raw_bytes.decode("utf-8", errors="ignore")
    res = whatsapp_tool.import_contacts_text(raw_text, filename_hint=file.filename or ".vcf")
    if res.get("status") == "error":
        return JSONResponse(res, status_code=400)
    contacts = whatsapp_tool.load_contacts().get("contacts") or []
    return {"status": "ok", "result": res, "contacts": contacts}


@app.post("/api/whatsapp/send")
def api_whatsapp_send(req: WhatsAppSendRequest):
    res = whatsapp_tool.send_whatsapp(req.recipient, req.message)
    if res.get("status") == "error":
        return JSONResponse(res, status_code=400)
    return res


class DesktopWindowRequest(BaseModel):
    action: str = "focus"
    target: str = ""


@app.get("/api/desktop/windows")
def api_desktop_windows():
    return {
        "status": "ok",
        "enabled": bool(load_settings().get("desktop_control_enabled", True)),
        "data": desktop_tool.window_action("list") if load_settings().get("desktop_control_enabled", True) else {"windows": []},
    }


@app.post("/api/desktop/window_action")
def api_desktop_window_action(req: DesktopWindowRequest):
    if not load_settings().get("desktop_control_enabled", True):
        return JSONResponse({"status": "blocked", "error": "Desktop control is paused in Settings."}, status_code=400)
    res = desktop_tool.window_action(req.action, target=req.target)
    if isinstance(res, dict) and res.get("status") in ("error", "blocked"):
        return JSONResponse(res, status_code=400)
    return res


class AttendanceConfigRequest(BaseModel):
    class_name: str = ""
    default_contacts: list[str] | str | None = None
    skip_sundays: bool | None = None


class AttendanceSendRequest(BaseModel):
    message: str = ""
    raw_text: str = ""
    image_path: str = ""
    recipients: list[str] | str | None = None
    class_name: str = ""
    date_str: str = ""
    session: str = ""
    allow_sunday: bool = False


@app.get("/api/attendance/status")
def api_attendance_status():
    cfg = attendance_tool.load_config()
    due = attendance_tool.is_due_now()
    contacts = whatsapp_tool.load_contacts().get("contacts", [])
    return {
        "status": "ok",
        "config": cfg,
        **due,
        "saved_contacts": [{"name": c.get("name"), "phone": c.get("phone")} for c in contacts[:80]],
    }


@app.post("/api/attendance/config")
def api_attendance_config(req: AttendanceConfigRequest):
    cfg = attendance_tool.load_config()
    if (req.class_name or "").strip():
        cfg["class_name"] = req.class_name.strip()
    if req.default_contacts is not None:
        cfg["default_contacts"] = attendance_tool._normalize_recipients(req.default_contacts)
    if req.skip_sundays is not None:
        cfg["skip_sundays"] = bool(req.skip_sundays)
    attendance_tool.save_config(cfg)
    return {"status": "ok", "config": cfg}


@app.post("/api/attendance/parse")
def api_attendance_parse(
    image: UploadFile | None = File(None),
    source: str = Form(""),
    raw_text: str = Form(""),
    class_name: str = Form(""),
    date_str: str = Form(""),
    session: str = Form(""),
):
    img_bytes = None
    img_path = ""
    if image is not None:
        img_bytes = image.file.read()
    elif (source or "").strip().lower() == "clipboard":
        img_path = "clipboard"
    elif (source or "").strip():
        img_path = source.strip()

    res = attendance_tool.extract_and_format(
        image_path=img_path,
        image_bytes=img_bytes,
        raw_text=raw_text,
        class_name=class_name,
        date_str=date_str,
        session=session,
    )
    if res.get("status") != "ok":
        return JSONResponse(res, status_code=400)
    return res


@app.post("/api/attendance/send")
def api_attendance_send(req: AttendanceSendRequest):
    res = attendance_tool.send_attendance(
        message=req.message,
        raw_text=req.raw_text,
        image_path=req.image_path,
        recipients=req.recipients,
        class_name=req.class_name,
        date_str=req.date_str,
        session=req.session,
        allow_sunday=req.allow_sunday,
    )
    if res.get("status") in ("error", "needs_contacts", "skipped_sunday"):
        return JSONResponse(res, status_code=400)
    return res


@app.post("/api/chat/upload_image")
def api_chat_upload_image(image: UploadFile = File(...)):
    raw = image.file.read()
    if not raw:
        return JSONResponse({"status": "error", "error": "Empty image."}, status_code=400)
    try:
        _, saved = attendance_tool._load_image_jpeg_bytes(image_bytes=raw)
        cfg = attendance_tool.load_config()
        cfg["last_image_path"] = saved
        attendance_tool.save_config(cfg)
        return {"status": "ok", "image_path": saved, "filename": os.path.basename(saved)}
    except Exception as exc:
        return JSONResponse({"status": "error", "error": str(exc)}, status_code=400)


class JobsSearchRequest(BaseModel):
    query: str = ""
    location: str = ""
    remote_only: bool = False
    max_results: int = 6


class JobsTargetRequest(BaseModel):
    company: str = ""
    role: str = ""
    job_url: str = ""
    job_index: int | None = None
    job_description: str = ""
    to_email: str = ""
    send_now: bool | None = None
    notes: str = ""


@app.get("/api/jobs/state")
def api_jobs_state():
    return jobs_tool.get_jobs_status()


@app.post("/api/jobs/search")
def api_jobs_search(req: JobsSearchRequest):
    return jobs_tool.search_and_save_jobs(
        query=req.query, location=req.location,
        remote_only=req.remote_only, max_results=req.max_results,
    )


@app.post("/api/jobs/find_emails")
def api_jobs_find_emails(req: JobsTargetRequest):
    return jobs_tool.find_hr_emails(
        company=req.company, role=req.role, job_url=req.job_url, job_index=req.job_index,
    )


@app.post("/api/jobs/tailor_resume")
def api_jobs_tailor_resume(req: JobsTargetRequest):
    return jobs_tool.prepare_tailored_resume(
        company=req.company, role=req.role, job_description=req.job_description,
        job_url=req.job_url, job_index=req.job_index,
    )


@app.post("/api/jobs/apply")
def api_jobs_apply(req: JobsTargetRequest):
    return jobs_tool.apply_to_job(
        to_email=req.to_email, company=req.company, role=req.role,
        job_url=req.job_url, job_index=req.job_index,
        send_now=req.send_now, notes=req.notes,
    )


@app.get("/api/jobs/resume/{filename}")
def api_jobs_download_resume(filename: str):
    safe_name = os.path.basename(filename or "")
    if not safe_name.lower().endswith(".pdf"):
        return JSONResponse({"error": "Invalid resume file"}, status_code=400)
    abs_p = os.path.abspath(os.path.join(jobs_tool.RESUMES_DIR, safe_name))
    resumes_root = os.path.abspath(jobs_tool.RESUMES_DIR) + os.sep
    if not abs_p.startswith(resumes_root) or not os.path.isfile(abs_p):
        return JSONResponse({"error": "Resume not found"}, status_code=404)
    with open(abs_p, "rb") as f:
        return Response(
            content=f.read(),
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
        )


class EvolutionLessonRequest(BaseModel):
    rule: str
    category: str = "playbook"
    pinned: bool = True


class EvolutionBuildToolRequest(BaseModel):
    goal: str = ""
    tool_name: str = ""
    code: str = ""


class EvolutionToggleToolRequest(BaseModel):
    tool_name: str
    enabled: bool = True


class EvolutionRollbackRequest(BaseModel):
    backup_name: str = ""


@app.get("/api/evolution/status")
def api_evolution_status():
    return evolution_tool.get_evolution_status()


@app.post("/api/evolution/reflect")
def api_evolution_reflect():
    return evolution_tool.run_self_reflection()


@app.post("/api/evolution/lesson")
def api_evolution_add_lesson(req: EvolutionLessonRequest):
    return evolution_tool.add_lesson(req.rule, category=req.category, pinned=req.pinned)


@app.delete("/api/evolution/lesson/{lesson_id}")
def api_evolution_delete_lesson(lesson_id: str):
    return evolution_tool.remove_lesson(lesson_id)


@app.post("/api/evolution/build_tool")
def api_evolution_build_tool(req: EvolutionBuildToolRequest):
    cfg = load_settings()
    if not cfg.get("auto_code_evolution", True) and not req.code.strip():
        return JSONResponse({"status": "blocked", "error": "Auto Code Evolution is disabled in Settings."}, status_code=403)
    return evolution_tool.create_dynamic_tool(goal=req.goal, tool_name=req.tool_name, code=req.code)


@app.post("/api/evolution/tool/toggle")
def api_evolution_toggle_tool(req: EvolutionToggleToolRequest):
    return evolution_tool.toggle_dynamic_tool(req.tool_name, enabled=req.enabled)


@app.delete("/api/evolution/tool/{tool_name}")
def api_evolution_delete_tool(tool_name: str):
    return evolution_tool.delete_dynamic_tool(tool_name)


@app.post("/api/evolution/rollback")
def api_evolution_rollback(req: EvolutionRollbackRequest):
    return evolution_tool.rollback_upgrade(req.backup_name)


class OutreachStartRequest(BaseModel):
    stage: str = "cold"
    mode: str = "send"
    limit: int = 10
    interval_sec: int = 120
    company: str = ""
    inbox_safe: bool = False


class OutreachDiscoverRequest(BaseModel):
    target_count: int = 10
    niches: str = ""
    custom_query: str = ""


class OutreachScheduleRequest(BaseModel):
    enabled: bool = True
    time_hhmm: str = "10:00"
    count: int = 10
    stage: str = "cold"
    inbox_safe: bool = True
    skip_sundays: bool = False


class OutreachCompanyRequest(BaseModel):
    company: str = ""
    stage: str = "cold"
    mode: str = "send"
    reply_note: str = "Replied"
    inbox_safe: bool = False


@app.get("/api/outreach/status")
def api_outreach_status():
    return outreach_tool.get_outreach_status()


@app.post("/api/outreach/discover")
def api_outreach_discover(req: OutreachDiscoverRequest):
    return outreach_tool.discover_daily_leads(
        target_count=req.target_count,
        niches=req.niches,
        custom_query=req.custom_query,
    )


@app.post("/api/outreach/preview")
def api_outreach_preview(req: OutreachCompanyRequest):
    return outreach_tool.prospect_outreach(action="preview", company=req.company, stage=req.stage, inbox_safe=req.inbox_safe)


@app.post("/api/outreach/start")
def api_outreach_start(req: OutreachStartRequest):
    return outreach_tool.start_outreach(
        stage=req.stage,
        mode=req.mode,
        limit=req.limit,
        interval_sec=req.interval_sec,
        company_filter=req.company,
        inbox_safe=req.inbox_safe,
    )


@app.post("/api/outreach/stop")
def api_outreach_stop():
    return outreach_tool.stop_outreach()


@app.post("/api/outreach/send_one")
def api_outreach_send_one(req: OutreachCompanyRequest):
    return outreach_tool.prospect_outreach(action="send_one", company=req.company, stage=req.stage, mode=req.mode, inbox_safe=req.inbox_safe)


@app.post("/api/outreach/enrich")
def api_outreach_enrich(req: OutreachStartRequest):
    return outreach_tool.enrich_missing_emails(limit=req.limit)


@app.post("/api/outreach/mark_reply")
def api_outreach_mark_reply(req: OutreachCompanyRequest):
    return outreach_tool.mark_reply(company=req.company, reply_note=req.reply_note)


@app.post("/api/outreach/schedule")
def api_outreach_schedule(req: OutreachScheduleRequest):
    return outreach_tool.set_schedule(
        enabled=req.enabled,
        time_hhmm=req.time_hhmm,
        count=req.count,
        stage=req.stage,
        inbox_safe=req.inbox_safe,
        skip_sundays=req.skip_sundays,
    )


@app.post("/api/outreach/sync_sent")
def api_outreach_sync_sent():
    return outreach_tool.sync_gmail_sent(max_check=20)


def _startup_warmup_bg():
    try:
        cfg = load_settings()
        vname = cfg.get("voice_name") or "en-US-BrianNeural"
        vspeed = cfg.get("voice_speed") or "+4%"
        royalty_live.prewarm_live_client()
        voice.warmup_connections()
        router.warmup_session()
        voice.get_cached_live_greeting(vname, vspeed)
        local_vision.warmup()
        system_tool.laptop_status(include_processes=True)
        outreach_tool.start_scheduler_thread()
    except Exception:
        pass


@app.on_event("startup")
def _on_fastapi_startup():
    threading.Thread(target=_startup_warmup_bg, daemon=True, name="RoyaltyBootWarmup").start()


if __name__ == "__main__":
    if sys.stdout is None or sys.stderr is None:
        _devnull = open(os.devnull, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = _devnull
        if sys.stderr is None:
            sys.stderr = _devnull

    parser = argparse.ArgumentParser(description="Run the ROYALTY local web interface.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("WEB_PORT", "8000") or 8000))
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    url = f"http://127.0.0.1:{args.port}"
    print(f"Starting ROYALTY Web UI at {url}")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", log_config=None)
