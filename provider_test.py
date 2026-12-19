"""
Provider test for the personal agent's brain router.

Checks each free LLM API for: (1) a basic reply and its speed,
(2) tool calling (valid JSON arguments), (3) rate-limit headers.

Setup:  pip install requests
Keys:   set the environment variables named in PROVIDERS (skip any you don't have)
Run:    python provider_test.py

IMPORTANT: model names and base URLs change often. Check each provider's
docs and update "model" / "base" below before running. A failing provider
with a 404 usually means the model name is outdated.
"""
import os
import time
import json
import requests

PROVIDERS = [
    {"name": "Gemini", "key": "GEMINI_API_KEY",
     "base": "https://generativelanguage.googleapis.com/v1beta/openai",
     "model": "gemini-3.5-flash-lite"},
    {"name": "Groq", "key": "GROQ_API_KEY",
     "base": "https://api.groq.com/openai/v1",
     "model": "openai/gpt-oss-120b"},
    {"name": "Cerebras", "key": "CEREBRAS_API_KEY",
     "base": "https://api.cerebras.ai/v1",
     "model": "gpt-oss-120b"},
    {"name": "OpenRouter", "key": "OPENROUTER_API_KEY",
     "base": "https://openrouter.ai/api/v1",
     "model": "openrouter/free"},
    {"name": "Mistral", "key": "MISTRAL_API_KEY",
     "base": "https://api.mistral.ai/v1",
     "model": "mistral-small-latest"},
    {"name": "GitHub", "key": "GITHUB_TOKEN",
     "base": "https://models.inference.ai.azure.com",
     "model": "gpt-4o-mini"},
]

TOOLS = [{
    "type": "function",
    "function": {
        "name": "get_price",
        "description": "Get the current price of a crypto coin from CoinDCX",
        "parameters": {
            "type": "object",
            "properties": {"symbol": {"type": "string", "description": "e.g. BTCINR"}},
            "required": ["symbol"],
        },
    },
}]


def call(p, messages, tools=None):
    headers = {"Authorization": "Bearer " + os.environ[p["key"]]}
    body = {"model": p["model"], "messages": messages, "max_tokens": 200}
    if tools:
        body["tools"] = tools
    start = time.time()
    r = requests.post(p["base"] + "/chat/completions", headers=headers, json=body, timeout=60)
    return r, round(time.time() - start, 2)


def limit_headers(r):
    keys = ("ratelimit", "retry-after")
    return {k: v for k, v in r.headers.items() if any(s in k.lower() for s in keys)}


def test(p):
    result = {"name": p["name"], "basic": "-", "tools": "-", "seconds": "-"}
    if p["key"] not in os.environ:
        result["basic"] = "skipped (no key)"
        return result

    # Test 1: basic reply
    try:
        r, secs = call(p, [{"role": "user", "content": "Reply with the single word: ready"}])
        result["seconds"] = secs
        if r.status_code != 200:
            result["basic"] = f"FAIL {r.status_code}: {r.text[:120]}"
            return result
        text = r.json()["choices"][0]["message"].get("content") or ""
        result["basic"] = "ok: " + text.strip()[:30]
        result["limits"] = limit_headers(r)
    except Exception as e:
        result["basic"] = f"ERROR: {e}"
        return result

    # Test 2: tool calling
    try:
        r, _ = call(p, [{"role": "user", "content": "What is the BTC price in INR right now? Use the tool."}], TOOLS)
        if r.status_code != 200:
            result["tools"] = f"FAIL {r.status_code}: {r.text[:120]}"
            return result
        msg = r.json()["choices"][0]["message"]
        calls = msg.get("tool_calls")
        if not calls:
            result["tools"] = "no tool call (answered in text)"
        else:
            args = json.loads(calls[0]["function"]["arguments"])
            result["tools"] = f"ok: {calls[0]['function']['name']}({args})"
    except Exception as e:
        result["tools"] = f"ERROR: {e}"
    return result


if __name__ == "__main__":
    for p in PROVIDERS:
        res = test(p)
        print(f"\n== {res['name']} ==")
        print("basic reply :", res["basic"], f"({res['seconds']}s)")
        print("tool calling:", res["tools"])
        if res.get("limits"):
            print("rate limits :", json.dumps(res["limits"], indent=2))