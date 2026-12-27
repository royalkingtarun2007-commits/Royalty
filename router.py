"""
router.py - the brain router for the personal agent.

Tries providers in priority order and moves to the next one on errors,
rate limits (429), invalid tool calls, or used-up budgets. Tracks usage and cooldowns.

Usage from other code:
    from router import chat
    result = chat([{"role": "user", "content": "Hello"}], task="simple")
    print(result["provider"], result["message"]["content"])

Tasks:
  simple   quick jobs (mail drafts, short answers): fast providers first
  analysis harder jobs (market report, research): strong providers that are not limited pools
  review   second opinion on an answer (used by cross_check.py)
  best     strongest models, including the limited NVIDIA pool (use /best in main.py)

Keys come from .env. A provider without a key is skipped automatically.
Limited pools (NVIDIA ~1,000 free credits in total) are counted in usage.json and are
only used for analysis as a last resort, and for "best". A small reserve is kept for "best".

Setup: pip install requests
"""
import os
import re
import json
import time
import hashlib
import threading
import datetime
import requests
from requests.adapters import HTTPAdapter

import env_loader  # loads keys from .env

HERE = os.path.dirname(os.path.abspath(__file__))
USAGE_FILE = os.path.join(HERE, "usage.json")
LOG_FILE = os.path.join(HERE, "router.log")
_HTTP_SESSION_LOCK = threading.Lock()
_HTTP_SESSION = None


def _llm_session():
    global _HTTP_SESSION
    with _HTTP_SESSION_LOCK:
        if _HTTP_SESSION is None:
            s = requests.Session()
            adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
            s.mount("https://", adapter)
            s.mount("http://", adapter)
            _HTTP_SESSION = s
        return _HTTP_SESSION


def _env_int(name, default):
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


# priority: lower number = tried first; a task that is missing means "never use for this task".
# family: used so a reviewer is never the same model family as the author of an answer.
# max_chars: rough input limit. daily_limit: stop before the provider's own daily cap.
# pool: providers that share one limited total budget (see POOLS).
# NOTE: model names change often. A 404 in router.log means the model name is out of date.
PROVIDERS = [
    # ---- active immediately with GEMINI_API_KEY + GROQ_API_KEY (+ COHERE_API_KEY backup) ----
    {"name": "gemini", "family": "google", "enabled": True, "key": "GEMINI_API_KEY",
     "base": "https://generativelanguage.googleapis.com/v1beta/openai",
     "model": "gemini-3.5-flash-lite",
     "priority": {"live": 0.25, "simple": 0.40, "analysis": 1.0, "review": 5, "best": 3}, "max_chars": 400000},
    {"name": "groq-qwen", "family": "qwen", "enabled": True, "key": "GROQ_API_KEY",
     "base": "https://api.groq.com/openai/v1",
     "model": "qwen/qwen3.8-27b",
     "priority": {"live": 0.45, "simple": 0.50, "analysis": 3.5, "review": 2.0}, "max_chars": 18000},
    {"name": "groq-fast", "family": "openai", "enabled": True, "key": "GROQ_API_KEY",
     "base": "https://api.groq.com/openai/v1",
     "model": "openai/gpt-oss-20b",
     "priority": {"live": 0.65, "simple": 0.85, "analysis": 6}, "max_chars": 48000},
    {"name": "groq", "family": "openai", "enabled": True, "key": "GROQ_API_KEY",
     "base": "https://api.groq.com/openai/v1",
     "model": "openai/gpt-oss-120b",
     "priority": {"live": 1.5, "simple": 1.4, "analysis": 7.5, "review": 4}, "max_chars": 48000},
    {"name": "gemini-flash", "family": "google", "enabled": True, "key": "GEMINI_API_KEY",
     "base": "https://generativelanguage.googleapis.com/v1beta/openai",
     "model": "gemini-3.5-flash",
     "priority": {"live": 2.8, "simple": 2.4, "analysis": 2.5, "review": 3.5, "best": 1.5}, "max_chars": 400000},

    # ---- ready as soon as you add their free API key in .env ----
    {"name": "cerebras", "family": "openai", "enabled": True, "key": "CEREBRAS_API_KEY",
     "base": "https://api.cerebras.ai/v1", "model": "gpt-oss-120b",
     "priority": {"live": 0.4, "simple": 0.8, "analysis": 4, "review": 3}, "max_chars": 60000},
    {"name": "cerebras-qwen", "family": "qwen", "enabled": True, "key": "CEREBRAS_API_KEY",
     "base": "https://api.cerebras.ai/v1", "model": "qwen-3.8-27b",
     "priority": {"live": 0.6, "simple": 1.5, "analysis": 5.5, "review": 2}, "max_chars": 60000},
    {"name": "sambanova", "family": "minimax", "enabled": True, "key": "SAMBANOVA_API_KEY",
     "base": "https://api.sambanova.ai/v1", "model": "MiniMax-M3.1-Flash",
     "priority": {"live": 3.0, "simple": 3.2, "analysis": 3.5, "review": 3.2}, "max_chars": 80000},
    {"name": "sambanova-gemma", "family": "gemma", "enabled": True, "key": "SAMBANOVA_API_KEY",
     "base": "https://api.sambanova.ai/v1", "model": "gemma-4-31B-it",
     "priority": {"analysis": 4.5, "best": 4}, "max_chars": 80000},
    {"name": "mistral-large", "family": "mistral", "enabled": True, "key": "MISTRAL_API_KEY",
     "base": "https://api.mistral.ai/v1", "model": "mistral-large-latest", "id_style": "short9",
     "priority": {"analysis": 2, "review": 1, "best": 2.5}, "max_chars": 150000},
    {"name": "mistral-small", "family": "mistral", "enabled": True, "key": "MISTRAL_API_KEY",
     "base": "https://api.mistral.ai/v1", "model": "mistral-small-latest", "id_style": "short9",
     "priority": {"live": 2.5, "simple": 3}, "max_chars": 100000},
    {"name": "cohere", "family": "cohere", "enabled": True, "key": "COHERE_API_KEY",
     "base": "https://api.cohere.ai/compatibility/v1", "model": "command-a-03-2025",
     "priority": {"live": 1.4, "simple": 1.8, "analysis": 4.2, "review": 4.0}, "max_chars": 80000},
    {"name": "openrouter", "family": "openrouter", "enabled": True, "key": "OPENROUTER_API_KEY",
     "base": "https://openrouter.ai/api/v1", "model": "openrouter/free", "daily_limit": 45,
     "priority": {"live": 6, "simple": 6, "analysis": 7, "review": 4.8, "best": 7}, "max_chars": 60000},

    # ---- limited NVIDIA pool: strongest open models, saved for hard questions ----
    {"name": "nvidia-glm", "family": "zhipu", "pool": "nvidia", "enabled": True, "key": "NVIDIA_API_KEY",
     "base": "https://integrate.api.nvidia.com/v1", "model": "z-ai/glm-5.2",
     "priority": {"analysis": 8, "best": 0}, "max_chars": 120000},
    {"name": "nvidia-nemotron", "family": "nvidia", "pool": "nvidia", "enabled": True, "key": "NVIDIA_API_KEY",
     "base": "https://integrate.api.nvidia.com/v1", "model": "nvidia/nemotron-3-ultra-550b",
     "priority": {"best": 1}, "max_chars": 120000},

    # ---- optional: local offline Ollama backup (set OLLAMA_MODEL=qwen2.5:3b in .env) ----
    {"name": "ollama", "family": "local", "enabled": True, "key": "OLLAMA_MODEL",
     "model_env": "OLLAMA_MODEL", "base_env": "OLLAMA_BASE", "auth_optional": True,
     "base": "http://localhost:11434/v1", "model": "qwen2.5:3b",
     "priority": {"live": 9, "simple": 9, "analysis": 9, "review": 9}, "max_chars": 32000},

    # ---- optional, off by default (needs CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID) ----
    {"name": "cloudflare", "family": "meta", "enabled": False, "key": "CLOUDFLARE_API_TOKEN",
     "needs": ["CLOUDFLARE_ACCOUNT_ID"],
     "base": "https://api.cloudflare.com/client/v4/accounts/{CLOUDFLARE_ACCOUNT_ID}/ai/v1",
     "model": "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
     "priority": {"live": 8, "simple": 8}, "max_chars": 20000},
]

# Shared free budgets. NVIDIA's free tier is roughly 1,000 credits in total (about one per request).
POOLS = {"nvidia": {"total": _env_int("NVIDIA_POOL_SIZE", 1000),
                    "reserve": _env_int("NVIDIA_POOL_RESERVE", 100)}}

cooldown_until = {}   # provider name -> unix time when it may be tried again
disabled_now = {}     # provider name -> reason (for this run only)
runtime_stats = {}    # provider name -> {"last_latency_ms", "avg_latency_ms", "last_ok_at", "last_error"}
_pool_warned = set()
_usage_lock = threading.Lock()


def _record_stats(name, secs=None, error=None):
    st = runtime_stats.setdefault(name, {
        "last_latency_ms": None, "avg_latency_ms": None, "last_ok_at": None, "last_error": None,
    })
    if secs is not None:
        ms = max(1, int(round(secs * 1000)))
        st["last_latency_ms"] = ms
        prev = st.get("avg_latency_ms")
        st["avg_latency_ms"] = ms if prev is None else int(round(prev * 0.6 + ms * 0.4))
        st["last_ok_at"] = datetime.datetime.now().strftime("%H:%M:%S")
        st["last_error"] = None
    if error:
        st["last_error"] = str(error)[:140]


def get_provider_stats(name):
    return dict(runtime_stats.get(name, {}))


def _task_timeout(task):
    return (3.0, 7.5) if task in ("live", "simple") else (5.0, 18.0)


def _log(text):
    line = f"{datetime.datetime.now().isoformat(timespec='seconds')}  {text}"
    print(line)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


# ---------------- usage tracking ----------------
def _utc_day():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def _load_usage():
    try:
        with open(USAGE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _usage_today(name):
    return _load_usage().get(_utc_day(), {}).get(name, 0)


def _pool_used(pool):
    names = {p["name"] for p in PROVIDERS if p.get("pool") == pool}
    return sum(counts.get(n, 0) for counts in _load_usage().values() for n in names)


def _count_request(name):
    """Count one request for today (UTC day, matching provider resets)."""
    with _usage_lock:
        usage = _load_usage()
        day = usage.setdefault(_utc_day(), {})
        day[name] = day.get(name, 0) + 1
        with open(USAGE_FILE, "w", encoding="utf-8") as f:
            json.dump(usage, f, indent=2)
    for p in PROVIDERS:
        pool = p.get("pool")
        if p["name"] == name and pool and pool not in _pool_warned:
            used, total = _pool_used(pool), POOLS[pool]["total"]
            if used >= 0.8 * total:
                _pool_warned.add(pool)
                _log(f"[pool] {pool} credits {used}/{total} used. Saving the rest for /best.")


def family_of(name):
    for p in PROVIDERS:
        if p["name"] == name:
            return p.get("family")
    return None


def usage_summary():
    """Readable status of every provider (used by the /usage command)."""
    today = _load_usage().get(_utc_day(), {})
    lines = [f"{'provider':16s} {'today':>5s}  status"]
    for p in PROVIDERS:
        if not p["enabled"]:
            continue
        if not os.environ.get(p["key"], "").strip() or any(not os.environ.get(n, "").strip() for n in p.get("needs", [])):
            status = "no key (skipped)"
        elif p["name"] in disabled_now:
            status = f"off this run ({disabled_now[p['name']]})"
        elif cooldown_until.get(p["name"], 0) > time.time():
            status = f"cooling down {int(cooldown_until[p['name']] - time.time())}s"
        else:
            status = "ready"
        limit = f" / {p['daily_limit']} daily limit" if p.get("daily_limit") else ""
        lines.append(f"{p['name']:16s} {today.get(p['name'], 0):5d}  {status}{limit}")
    for pool, cfg in POOLS.items():
        used = _pool_used(pool)
        lines.append(f"{pool} pool: {used}/{cfg['total']} used, {max(0, cfg['total'] - used)} left "
                     f"({cfg['reserve']} kept in reserve for /best)")
    return "\n".join(lines)


# ---------------- message handling ----------------
def _needs_gemini_block(messages):
    """Gemini needs its thought_signature (extra_content) back on its own tool calls.
    If an assistant message has tool calls and NONE carries it, another provider wrote them,
    so Gemini cannot continue that turn. (Parallel calls from Gemini itself carry it on the first.)"""
    for m in messages or []:
        calls = m.get("tool_calls") or []
        if calls and not any("extra_content" in tc for tc in calls):
            return True
    return False


def _flatten_tool_turns(messages):
    """Convert foreign tool_calls/tool messages into plain text so larger-context models (like Gemini) can continue."""
    id_to_name = {}
    out = []
    for m in messages or []:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            parts = []
            for tc in m["tool_calls"]:
                fn = (tc.get("function") or {}).get("name", "tool")
                args = (tc.get("function") or {}).get("arguments", "{}")
                id_to_name[tc.get("id")] = fn
                parts.append(f"{fn}({args})")
            if m.get("content"):
                out.append({"role": "assistant", "content": m["content"]})
            out.append({"role": "user", "content": "[Executed tools: " + "; ".join(parts) + "]"})
        elif role == "tool":
            fn = id_to_name.get(m.get("tool_call_id"), "tool")
            out.append({"role": "user", "content": f"[Result from {fn}]:\n{m.get('content', '')}"})
        else:
            out.append(m)
    return out


ALLOWED_MSG_KEYS = {"role", "content", "tool_calls", "tool_call_id", "name"}


def _clean(messages):
    """Strip provider-specific extras (like Gemini's extra_content) that other providers reject."""
    out = []
    for m in messages:
        c = {k: v for k, v in m.items() if k in ALLOWED_MSG_KEYS}
        if c.get("tool_calls"):
            c["tool_calls"] = [{"id": t["id"], "type": t.get("type", "function"),
                                "function": {"name": t["function"]["name"],
                                             "arguments": t["function"]["arguments"]}}
                               for t in c["tool_calls"]]
        if c.get("role") == "assistant" and c.get("content") is None and not c.get("tool_calls"):
            c["content"] = ""
        out.append(c)
    return out


def _short_ids(messages):
    """Mistral only accepts tool-call ids of exactly 9 letters/digits. Map every id consistently."""
    mapping = {}

    def conv(i):
        if i not in mapping:
            mapping[i] = hashlib.sha1(str(i).encode()).hexdigest()[:9]
        return mapping[i]

    out = []
    for m in messages:
        m = dict(m)
        if m.get("tool_calls"):
            m["tool_calls"] = [dict(tc, id=conv(tc["id"])) for tc in m["tool_calls"]]
        if m.get("tool_call_id"):
            m["tool_call_id"] = conv(m["tool_call_id"])
        out.append(m)
    return out


def _valid_tool_calls(message):
    """Return True if every tool call has arguments that parse as JSON (auto-repairing minor trailing commas)."""
    for call in message.get("tool_calls") or []:
        raw = call["function"]["arguments"] or "{}"
        try:
            json.loads(raw)
        except Exception:
            repaired = re.sub(r",\s*([}\]])", r"\1", str(raw))
            try:
                json.loads(repaired)
                call["function"]["arguments"] = repaired
            except Exception:
                return False
    return True


_REFUSAL_PHRASES = (
    "i'm sorry, but i can't help with that",
    "i’m sorry, but i can’t help with that",
    "i'm sorry, i can't help with that",
    "i’m sorry, i can’t help with that",
    "i cannot help with that",
    "i'm sorry, i can't assist with that",
    "i’m sorry, i can’t assist with that",
    "i cannot assist with that",
    "i can't fulfill that request",
    "i cannot fulfill that request",
)


def _is_false_refusal(message, tools):
    """Detect canned refusal replies when a tool-enabled provider over-blocks casual user requests."""
    if not tools or message.get("tool_calls"):
        return False
    txt = (message.get("content") or "").strip().lower()
    return len(txt) < 220 and any(p in txt for p in _REFUSAL_PHRASES)


# ---------------- choosing providers ----------------
def _candidates(task, size, messages=None, prefer_provider=None,
                exclude_families=(), exclude_providers=()):
    ready = []
    for p in PROVIDERS:
        name = p["name"]
        if not p["enabled"] or name in disabled_now:
            continue
        if name in exclude_providers or p.get("family") in exclude_families:
            continue
        if not os.environ.get(p["key"], "").strip() or any(not os.environ.get(n, "").strip() for n in p.get("needs", [])):
            continue
        if p["priority"].get(task) is None or size > p["max_chars"]:
            continue
        if cooldown_until.get(name, 0) > time.time():
            continue
        if p.get("daily_limit") and _usage_today(name) >= p["daily_limit"]:
            continue
        pool = p.get("pool")
        if pool:
            used, cfg = _pool_used(pool), POOLS[pool]
            if used >= cfg["total"]:
                continue
            if used >= cfg["total"] - cfg["reserve"] and task != "best":
                continue
        ready.append(p)
    def _rank(p):
        is_pref = 0 if p["name"] == prefer_provider else 1
        base_pri = float(p["priority"][task])
        if task in ("live", "simple"):
            avg_ms = runtime_stats.get(p["name"], {}).get("avg_latency_ms")
            if avg_ms is not None:
                base_pri = base_pri * 0.7 + min(2.5, avg_ms / 1800.0)
        return (is_pref, base_pri)

    return sorted(ready, key=_rank)


def _prepare_request(p, messages, tools, task, max_tokens, stream=False):
    if p.get("family") == "google":
        # Automatically flatten foreign tool turns so Gemini can seamlessly take over mid-turn when Groq hits limits
        msgs = _flatten_tool_turns(messages) if _needs_gemini_block(messages) else messages
    else:
        msgs = _clean(messages)
        if p.get("id_style") == "short9":
            msgs = _short_ids(msgs)
    model_name = (os.environ.get(p["model_env"], "").strip() if p.get("model_env") else "") or p["model"]
    body = {
        "model": model_name,
        "messages": msgs,
        "max_tokens": max_tokens,
        "temperature": 0.1 if task == "review" else 0.55,
    }
    if stream:
        body["stream"] = True
    if tools:
        body["tools"] = tools
    api_key = "ollama" if p.get("auth_optional") else os.environ[p["key"]]
    headers = {"Authorization": "Bearer " + api_key}
    base = (os.environ.get(p["base_env"], "").strip() if p.get("base_env") else "") or p["base"]
    for env_name in p.get("needs", []):
        base = base.replace("{" + env_name + "}", os.environ[env_name])
    return model_name, body, headers, base


def _handle_http_error(p, r, reasons):
    if r.status_code == 429:
        wait = r.headers.get("retry-after")
        wait = float(wait) if wait and wait.replace(".", "").isdigit() else 60
        cooldown_until[p["name"]] = time.time() + wait
        reasons.append(f"{p['name']}: rate limited ({wait:.0f}s)")
        _record_stats(p["name"], error=f"429 rate limited ({wait:.0f}s)")
        _log(f"{p['name']} rate limited, cooldown {wait:.0f}s")
    elif r.status_code == 413:
        cooldown_until[p["name"]] = time.time() + 180
        reasons.append(f"{p['name']}: payload/TPM limit (413)")
        _record_stats(p["name"], error="413 payload limit")
        _log(f"{p['name']} error 413 (switching to next provider): {r.text[:150]}")
    elif r.status_code in (401, 403):
        disabled_now[p["name"]] = "key rejected"
        reasons.append(f"{p['name']}: key rejected")
        _record_stats(p["name"], error="key rejected")
        _log(f"{p['name']} key rejected ({r.status_code}), off for this run")
    elif r.status_code in (402, 404):
        disabled_now[p["name"]] = f"error {r.status_code}"
        reasons.append(f"{p['name']}: error {r.status_code} (check plan or model name)")
        _record_stats(p["name"], error=f"error {r.status_code}")
        _log(f"{p['name']} error {r.status_code}: {r.text[:150]}")
    else:
        cooldown_until[p["name"]] = time.time() + 30
        reasons.append(f"{p['name']}: error {r.status_code}")
        _record_stats(p["name"], error=f"error {r.status_code}")
        _log(f"{p['name']} error {r.status_code}: {r.text[:150]}")


def _select_candidates(messages, tools, task, prefer_provider, exclude_families, exclude_providers):
    size = len(json.dumps(messages)) + (len(json.dumps(tools)) if tools else 0)
    cands = _candidates(task, size, messages=messages, prefer_provider=prefer_provider,
                        exclude_families=exclude_families, exclude_providers=exclude_providers)
    if not cands and _needs_gemini_block(messages):
        messages = _flatten_tool_turns(messages)
        size = len(json.dumps(messages)) + (len(json.dumps(tools)) if tools else 0)
        cands = _candidates(task, size, messages=messages, prefer_provider=prefer_provider,
                            exclude_families=exclude_families, exclude_providers=exclude_providers)
    return messages, cands


def _soonest_cooldown_wait(task, size, exclude_families=(), exclude_providers=()):
    """If all eligible providers are temporarily cooling down, return seconds until the soonest unlocks."""
    now = time.time()
    waits = []
    for p in PROVIDERS:
        name = p["name"]
        if not p["enabled"] or name in disabled_now:
            continue
        if name in exclude_providers or p.get("family") in exclude_families:
            continue
        if not os.environ.get(p["key"], "").strip() or any(not os.environ.get(n, "").strip() for n in p.get("needs", [])):
            continue
        if p["priority"].get(task) is None or size > p["max_chars"]:
            continue
        cd = cooldown_until.get(name, 0)
        if cd > now:
            waits.append(cd - now)
    return min(waits) if waits else None


def chat(messages, tools=None, task="simple", max_tokens=1000, prefer_provider=None,
         exclude_families=(), exclude_providers=()):
    reasons = []
    messages, cands = _select_candidates(messages, tools, task, prefer_provider, exclude_families, exclude_providers)

    if not cands:
        size = len(json.dumps(messages)) + (len(json.dumps(tools)) if tools else 0)
        wait_s = _soonest_cooldown_wait(task, size, exclude_families=exclude_families, exclude_providers=exclude_providers)
        if wait_s is not None and wait_s <= 12.0:
            _log(f"All providers cooling down; waiting {wait_s:.1f}s for retry")
            time.sleep(max(0.25, wait_s + 0.15))
            messages, cands = _select_candidates(messages, tools, task, prefer_provider, exclude_families, exclude_providers)

    for p in cands:
        model_name, body, headers, base = _prepare_request(p, messages, tools, task, max_tokens, stream=False)
        start = time.time()
        try:
            r = _llm_session().post(base + "/chat/completions", headers=headers, json=body, timeout=_task_timeout(task))
        except Exception as e:
            cooldown_until[p["name"]] = time.time() + 18
            reasons.append(f"{p['name']}: network error")
            _record_stats(p["name"], error=f"timeout/network: {e}")
            _log(f"{p['name']} network error: {e}")
            continue

        secs = round(time.time() - start, 2)
        _count_request(p["name"])

        if r.status_code == 200:
            try:
                r.encoding = "utf-8"
                message = json.loads(r.content.decode("utf-8", errors="replace"))["choices"][0]["message"]
            except Exception:
                cooldown_until[p["name"]] = time.time() + 18
                reasons.append(f"{p['name']}: unreadable reply")
                _record_stats(p["name"], error="unreadable reply")
                _log(f"{p['name']} returned an unreadable reply: {r.text[:150]}")
                continue
            if not (message.get("content") or "").strip() and not message.get("tool_calls"):
                reasons.append(f"{p['name']}: empty reply")
                _record_stats(p["name"], error="empty reply")
                _log(f"{p['name']} returned empty reply, failing over to next provider")
                continue
            if tools and not _valid_tool_calls(message):
                reasons.append(f"{p['name']}: bad tool-call JSON")
                _record_stats(p["name"], error="bad tool-call JSON")
                _log(f"{p['name']} returned invalid tool-call JSON, trying next")
                continue
            if _is_false_refusal(message, tools):
                reasons.append(f"{p['name']}: refused request")
                _record_stats(p["name"], error="false refusal")
                _log(f"{p['name']} returned canned refusal, failing over to next provider")
                continue
            _record_stats(p["name"], secs=secs)
            _log(f"OK {p['name']} ({model_name}) {secs}s task={task}")
            return {"provider": p["name"], "model": model_name,
                    "message": message, "seconds": secs}

        _handle_http_error(p, r, reasons)

    raise RuntimeError("All providers failed or unavailable: " + "; ".join(reasons or ["none enabled"]))


def chat_stream(messages, tools=None, task="simple", max_tokens=1000, prefer_provider=None,
                exclude_families=(), exclude_providers=(), on_text_delta=None):
    """Stream text deltas immediately via SSE while reassembling complete messages and tool calls."""
    reasons = []
    messages, cands = _select_candidates(messages, tools, task, prefer_provider, exclude_families, exclude_providers)

    for p in cands:
        model_name, body, headers, base = _prepare_request(p, messages, tools, task, max_tokens, stream=True)
        start = time.time()
        try:
            r = _llm_session().post(base + "/chat/completions", headers=headers, json=body, timeout=_task_timeout(task), stream=True)
        except Exception as e:
            cooldown_until[p["name"]] = time.time() + 20
            reasons.append(f"{p['name']}: network error")
            _record_stats(p["name"], error=f"stream network error: {e}")
            _log(f"{p['name']} stream network error: {e}")
            continue

        _count_request(p["name"])
        if r.status_code != 200:
            _handle_http_error(p, r, reasons)
            r.close()
            continue

        content_parts = []
        tc_map = {}
        try:
            r.encoding = "utf-8"
            for raw_line in r.iter_lines(decode_unicode=False):
                if not raw_line:
                    continue
                line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, (bytes, bytearray)) else str(raw_line)
                if not line.startswith("data: "):
                    continue
                payload = line[6:].strip()
                if payload == "[DONE]":
                    break
                try:
                    d = json.loads(payload)
                except Exception:
                    continue
                ch0 = (d.get("choices") or [{}])[0]
                delta = ch0.get("delta") or {}
                txt = delta.get("content")
                if txt:
                    content_parts.append(txt)
                    if on_text_delta:
                        try:
                            on_text_delta(txt)
                        except Exception:
                            pass
                for tc in delta.get("tool_calls") or []:
                    idx = tc.get("index", 0)
                    cur = tc_map.setdefault(idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                    if tc.get("id"):
                        cur["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        cur["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        cur["function"]["arguments"] += fn["arguments"]
                    if "extra_content" in tc:
                        cur["extra_content"] = tc["extra_content"]
        except Exception as e:
            r.close()
            if content_parts or tc_map:
                break
            cooldown_until[p["name"]] = time.time() + 30
            reasons.append(f"{p['name']}: stream interrupted ({e})")
            _log(f"{p['name']} stream error: {e}")
            continue
        finally:
            r.close()

        message = {"role": "assistant", "content": "".join(content_parts)}
        if tc_map:
            message["tool_calls"] = [tc_map[k] for k in sorted(tc_map)]
        if not message["content"] and not message.get("tool_calls"):
            cooldown_until[p["name"]] = time.time() + 30
            reasons.append(f"{p['name']}: empty stream")
            continue
        if tools and not _valid_tool_calls(message):
            reasons.append(f"{p['name']}: bad tool-call JSON")
            _log(f"{p['name']} streamed invalid tool-call JSON, trying next")
            continue
        if _is_false_refusal(message, tools):
            reasons.append(f"{p['name']}: refused request")
            _log(f"{p['name']} streamed canned refusal, failing over to next provider")
            continue
        secs = round(time.time() - start, 2)
        _record_stats(p["name"], secs=secs)
        _log(f"OK {p['name']} ({model_name}) {secs}s task={task} stream")
        return {"provider": p["name"], "model": model_name, "message": message, "seconds": secs}

    raise RuntimeError("All providers failed or unavailable: " + "; ".join(reasons or ["none enabled"]))


def benchmark_providers(include_pools=False):
    """Concurrently benchmark configured providers with a tiny 1-token ping to measure live latency."""
    from concurrent.futures import ThreadPoolExecutor

    targets = []
    for p in PROVIDERS:
        if not p["enabled"]:
            continue
        if not os.environ.get(p["key"], "").strip() or any(not os.environ.get(n, "").strip() for n in p.get("needs", [])):
            continue
        if p.get("pool") and not include_pools:
            continue
        targets.append(p)

    def _probe(p):
        name = p["name"]
        try:
            cooldown_until.pop(name, None)
            model_name, body, headers, base = _prepare_request(
                p, [{"role": "user", "content": "Reply with OK"}], None, "simple", 8, stream=False
            )
            start = time.time()
            r = requests.post(base + "/chat/completions", headers=headers, json=body, timeout=(5, 12))
            secs = round(time.time() - start, 2)
            if r.status_code == 200:
                _record_stats(name, secs=secs)
                return {"name": name, "model": model_name, "status": "ok", "latency_ms": int(secs * 1000)}
            reasons = []
            _handle_http_error(p, r, reasons)
            return {"name": name, "model": model_name, "status": "error", "detail": "; ".join(reasons)}
        except Exception as e:
            _record_stats(name, error=str(e))
            return {"name": name, "model": p.get("model", ""), "status": "error", "detail": str(e)[:120]}

    if not targets:
        return []
    with ThreadPoolExecutor(max_workers=min(6, len(targets))) as ex:
        results = list(ex.map(_probe, targets))
    return sorted(results, key=lambda x: (0 if x.get("status") == "ok" else 1, x.get("latency_ms", 999999)))


def warmup_session():
    """Pre-warm fast LLM connection pools (zero token cost)."""
    gkey = os.environ.get("GROQ_API_KEY", "").strip()
    if gkey:
        try:
            _llm_session().get("https://api.groq.com/openai/v1/models", headers={"Authorization": "Bearer " + gkey}, timeout=4)
        except Exception:
            pass
    gem_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gem_key:
        try:
            _llm_session().get("https://generativelanguage.googleapis.com/v1beta/openai/models", headers={"Authorization": "Bearer " + gem_key}, timeout=4)
        except Exception:
            pass
    cb_key = os.environ.get("CEREBRAS_API_KEY", "").strip()
    if cb_key:
        try:
            _llm_session().get("https://api.cerebras.ai/v1/models", headers={"Authorization": "Bearer " + cb_key}, timeout=4)
        except Exception:
            pass


if __name__ == "__main__":
    demo_tool = [{"type": "function", "function": {
        "name": "get_price", "description": "Get a crypto price from CoinDCX",
        "parameters": {"type": "object",
                       "properties": {"symbol": {"type": "string"}},
                       "required": ["symbol"]}}}]

    out = chat([{"role": "user", "content": "Say hello in five words."}], task="simple")
    print("simple   ->", out["provider"], "|", out["message"]["content"])

    out = chat([{"role": "user", "content": "In 3 lines, what drives crypto prices?"}], task="analysis")
    print("analysis ->", out["provider"], "|", out["message"]["content"])

    out = chat([{"role": "user", "content": "What is the BTC price in INR? Use the tool."}],
               tools=demo_tool, task="simple")
    print("tools    ->", out["provider"], "|", out["message"].get("tool_calls"))

    print("\n" + usage_summary())