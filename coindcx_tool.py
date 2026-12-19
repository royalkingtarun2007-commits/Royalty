"""
coindcx_tool.py - READ-ONLY CoinDCX tools for the agent.

Tools:  get_price, market_report, get_portfolio
No order placement here on purpose (that comes later, with confirmation).

Keys (only get_portfolio needs them) go in .env:
  COINDCX_API_KEY=...   COINDCX_API_SECRET=...   (create a READ-ONLY key)

Test:  python coindcx_tool.py BTC          (prices + report, no key needed)
       python coindcx_tool.py portfolio    (needs keys)
"""
import env_loader  # loads keys from .env
import os
import sys
import time
import json
import hmac
import hashlib
import requests

API = "https://api.coindcx.com"
PUBLIC = "https://public.coindcx.com"
INTERVALS = ("1m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "1d", "3d", "1w", "1M")
ALIASES = {"BITCOIN": "BTC", "ETHEREUM": "ETH", "DOGECOIN": "DOGE", "SOLANA": "SOL",
           "RIPPLE": "XRP", "CARDANO": "ADA", "POLYGON": "MATIC", "LITECOIN": "LTC"}
QUOTES = ("USDT", "INR", "BTC", "ETH")

_cache = {}


def _cached(key, ttl, fetch):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    value = fetch()
    _cache[key] = (time.time(), value)
    return value


def normalize_symbol(text):
    """'btc/inr', 'BTC-INR', 'bitcoin', 'eth' -> 'BTCINR', 'BTCINR', 'BTCINR', 'ETHINR'."""
    s = "".join(ch for ch in str(text).upper() if ch.isalnum())
    s = ALIASES.get(s, s)
    for q in QUOTES:
        if s.endswith(q) and len(s) > len(q):
            return s
    return s + "INR"


def _get(url, params=None):
    r = requests.get(url, params=params, timeout=20)
    if r.status_code != 200:
        raise RuntimeError(f"CoinDCX returned {r.status_code}: {r.text[:150]}")
    return r.json()


def _tickers():
    return _cached("tickers", 20, lambda: _get(API + "/exchange/ticker"))


def _markets():
    return _cached("markets", 3600, lambda: _get(API + "/exchange/v1/markets_details"))


def _public_ip():
    """Your current public IP (used to explain IP-restriction problems)."""
    try:
        return requests.get("https://api.ipify.org", timeout=8).text.strip()
    except Exception:
        return None


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# ---------- indicators ----------
def sma(values, n):
    return sum(values[-n:]) / n if len(values) >= n else None


def rsi(closes, n=14):
    if len(closes) < n + 1:
        return None
    gains, losses = [], []
    for a, b in zip(closes, closes[1:]):
        change = b - a
        gains.append(max(change, 0))
        losses.append(max(-change, 0))
    avg_gain = sum(gains[:n]) / n
    avg_loss = sum(losses[:n]) / n
    for g, l in zip(gains[n:], losses[n:]):
        avg_gain = (avg_gain * (n - 1) + g) / n
        avg_loss = (avg_loss * (n - 1) + l) / n
    if avg_loss == 0:
        return 100.0
    return 100 - 100 / (1 + avg_gain / avg_loss)


def _r(x, digits=4):
    return None if x is None else round(x, digits)


def signed_post(path, payload=None, raw=()):
    """POST to an authenticated endpoint. Returns (status_code, parsed_json_or_text).
    Keys listed in raw hold plain-decimal strings that are sent as bare JSON numbers."""
    key, secret = os.environ.get("COINDCX_API_KEY"), os.environ.get("COINDCX_API_SECRET")
    if not key or not secret:
        raise RuntimeError("COINDCX_API_KEY / COINDCX_API_SECRET not set in .env")
    data = dict(payload or {})
    data["timestamp"] = int(time.time() * 1000)
    body = json.dumps(data, separators=(",", ":"))
    for k in raw:
        body = body.replace(json.dumps(data[k]), data[k], 1)  # "0.00008" -> 0.00008
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    r = requests.post(API + path, data=body, timeout=20,
                      headers={"Content-Type": "application/json",
                               "X-AUTH-APIKEY": key, "X-AUTH-SIGNATURE": sig})
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, r.text[:300]


# ---------- tools ----------
def get_price(symbol, **_):
    sym = normalize_symbol(symbol)
    try:
        for t in _tickers():
            if t.get("market") == sym:
                return {"symbol": sym, "last_price": t.get("last_price"),
                        "change_24h_pct": t.get("change_24_hour"),
                        "high_24h": t.get("high"), "low_24h": t.get("low"),
                        "volume_24h": t.get("volume"), "bid": t.get("bid"), "ask": t.get("ask")}
    except Exception as e:
        return {"status": "error", "error": str(e)}
    return {"status": "error", "error": f"market {sym} not found on CoinDCX"}


def market_report(symbol, interval="1h", **_):
    sym = normalize_symbol(symbol)
    if interval not in INTERVALS:
        return {"status": "error", "error": f"interval must be one of {', '.join(INTERVALS)}"}
    try:
        market = next((m for m in _markets() if m.get("coindcx_name") == sym), None)
        if not market:
            return {"status": "error", "error": f"market {sym} not found on CoinDCX"}
        pair = market.get("pair")
        if not pair:
            return {"status": "error", "error": "CoinDCX gave no candle pair name for this market"}
        raw = _cached(f"candles:{pair}:{interval}", 120,
                      lambda: _get(PUBLIC + "/market_data/candles",
                                   {"pair": pair, "interval": interval, "limit": 200}))
    except Exception as e:
        return {"status": "error", "error": str(e)}

    candles = sorted(raw, key=lambda c: c.get("time", 0))
    closes = [_num(c.get("close")) for c in candles]
    highs = [_num(c.get("high")) for c in candles]
    lows = [_num(c.get("low")) for c in candles]
    vols = [_num(c.get("volume")) or 0 for c in candles]
    pts = [i for i, c in enumerate(closes) if c is not None]
    if len(pts) < 20:
        return {"status": "error", "error": "not enough candle data"}
    closes = [closes[i] for i in pts]
    highs = [highs[i] for i in pts if highs[i] is not None] or closes
    lows = [lows[i] for i in pts if lows[i] is not None] or closes
    vols = [vols[i] for i in pts]

    last = closes[-1]
    s20, s50 = sma(closes, 20), sma(closes, 50)
    avg_vol = sum(vols[-20:]) / 20 if len(vols) >= 20 else None

    notes = []
    if s20 and s50:
        notes.append("price above both 20 and 50 averages" if last > s20 and last > s50
                     else "price below both 20 and 50 averages" if last < s20 and last < s50
                     else "price between the 20 and 50 averages (mixed)")
        notes.append("20-average above 50-average (short-term strength)" if s20 > s50
                     else "20-average below 50-average (short-term weakness)")
    r14 = rsi(closes)
    if r14 is not None:
        notes.append("RSI above 70 (often called overbought)" if r14 > 70
                     else "RSI below 30 (often called oversold)" if r14 < 30
                     else "RSI in neutral range")

    return {
        "symbol": sym, "interval": interval, "candles_used": len(closes),
        "last_close": last,
        "change_last_candle_pct": _r((last / closes[-2] - 1) * 100, 2),
        "change_over_period_pct": _r((last / closes[0] - 1) * 100, 2),
        "period_high": max(highs), "period_low": min(lows),
        "sma20": _r(s20), "sma50": _r(s50), "rsi14": _r(r14, 1),
        "last_volume_vs_20avg": _r(vols[-1] / avg_vol, 2) if avg_vol else None,
        "readings": notes,
        "note": "Indicators only. Combine with news; this is not a prediction.",
    }


def get_portfolio(**_):
    key, secret = os.environ.get("COINDCX_API_KEY"), os.environ.get("COINDCX_API_SECRET")
    if not key or not secret:
        return {"status": "error", "error": "COINDCX_API_KEY / COINDCX_API_SECRET not set in .env"}
    allowed = os.environ.get("COINDCX_ALLOWED_IP", "").strip()
    if allowed:
        ip = _public_ip()
        if ip and ip != allowed:
            return {"status": "error",
                    "error": f"Not on your trusted network (current IP {ip}, key is set for {allowed}). "
                             "Switch to your usual wifi, or update the IP in the CoinDCX dashboard and in .env."}
    body = json.dumps({"timestamp": int(time.time() * 1000)}, separators=(",", ":"))
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    try:
        r = requests.post(API + "/exchange/v1/users/balances", data=body, timeout=20,
                          headers={"Content-Type": "application/json",
                                   "X-AUTH-APIKEY": key, "X-AUTH-SIGNATURE": sig})
        if r.status_code != 200:
            msg = f"CoinDCX returned {r.status_code}: {r.text[:150]}"
            if r.status_code in (401, 403):
                msg += f" (can be a wrong key or an IP restriction; your current IP is {_public_ip()})"
            return {"status": "error", "error": msg}
        balances = r.json()
        prices = {t.get("market"): _num(t.get("last_price")) for t in _tickers()}
    except Exception as e:
        return {"status": "error", "error": str(e)}

    holdings, total, unpriced = [], 0.0, []
    for b in balances:
        locked = _num(b.get("locked_balance")) or 0
        amount = (_num(b.get("balance")) or 0) + locked
        if amount <= 0:
            continue
        cur = b.get("currency")
        price = 1.0 if cur == "INR" else prices.get(f"{cur}INR")
        if price is None:
            unpriced.append({"currency": cur, "amount": amount})
            continue
        value = amount * price
        total += value
        holdings.append({"currency": cur, "amount": _r(amount, 8),
                         "available": _r(amount - locked, 8), "locked_in_orders": _r(locked, 8),
                         "value_inr": _r(value, 2)})
    holdings.sort(key=lambda h: h["value_inr"], reverse=True)
    return {"holdings": holdings, "total_value_inr": _r(total, 2),
            "no_inr_price": unpriced, "note": "Values use current INR last price; approximate."}


# ---------- tool descriptions for the router ----------
TOOL_SPECS = [
    {"type": "function", "function": {
        "name": "get_price",
        "description": "Get the current CoinDCX price, 24h change, high, low and volume for a coin.",
        "parameters": {"type": "object",
                       "properties": {"symbol": {"type": "string", "description": "e.g. BTC or BTCINR"}},
                       "required": ["symbol"]}}},
    {"type": "function", "function": {
        "name": "market_report",
        "description": "Technical readings for a coin from CoinDCX candles: moving averages, RSI, "
                       "volume, highs and lows. Use for trend or 'how is X looking' questions.",
        "parameters": {"type": "object",
                       "properties": {"symbol": {"type": "string", "description": "e.g. BTC"},
                                      "interval": {"type": "string", "enum": list(INTERVALS),
                                                   "description": "candle size, default 1h"}},
                       "required": ["symbol"]}}},
    {"type": "function", "function": {
        "name": "get_portfolio",
        "description": "Show my CoinDCX holdings with approximate INR values.",
        "parameters": {"type": "object", "properties": {}}}},
]

REGISTRY = {"get_price": get_price, "market_report": market_report, "get_portfolio": get_portfolio}

if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "BTC"
    if arg.lower() == "portfolio":
        print(json.dumps(get_portfolio(), indent=2))
    else:
        print(json.dumps(get_price(arg), indent=2))
        print(json.dumps(market_report(arg), indent=2))