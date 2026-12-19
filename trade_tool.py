"""
trade_tool.py - spot trading on CoinDCX with a code-enforced confirmation.

How it works (the AI can NOT place an order by itself):
  1. The AI calls prepare_order(...). This only checks and stores a pending order.
  2. main.py prints the order and waits for YOU to type YES.
  3. Only main.py can call execute_pending(), and only when you typed exactly YES.
  Anything else you type cancels the pending order. Pending orders expire in 2 minutes.

Safety checks: INR markets only, per-order cap (MAX_ORDER_INR in .env, default 2000),
minimum size, balance check, and a limit-price sanity check (within 10% of market).
Every step is written to actions.jsonl.
"""
import env_loader  # loads keys from .env
import os
import json
import time
import datetime
from decimal import Decimal, ROUND_DOWN

import coindcx_tool as cx

HERE = os.path.dirname(os.path.abspath(__file__))
ACTION_LOG = os.path.join(HERE, "actions.jsonl")
MAX_ORDER_INR = float(os.environ.get("MAX_ORDER_INR", "2000") or 2000)
CONFIRM_SECONDS = 120

_pending = None


def _log(event, data):
    entry = {"time": datetime.datetime.now().isoformat(timespec="seconds"),
             "tool": "trade", "event": event, "data": data}
    with open(ACTION_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def has_pending():
    global _pending
    if _pending and time.time() > _pending["expires"]:
        _log("expired", {"order": _pending["summary"]})
        _pending = None
    return _pending is not None


def pending_summary():
    return _pending["summary"] if has_pending() else ""


def cancel_pending():
    global _pending
    if _pending:
        _log("cancelled", {"order": _pending["summary"]})
    _pending = None


def _err(text):
    return {"status": "error", "error": text}


def prepare_order(symbol, side, amount_inr=None, quantity=None,
                  order_type="market", limit_price=None, **_):
    """Check an order and store it as pending. Does NOT place anything."""
    global _pending
    cancel_pending()  # a new request always replaces any older pending order
    side = str(side).lower().strip()
    if side not in ("buy", "sell"):
        return _err("side must be buy or sell")
    ot = "limit_order" if str(order_type).lower().startswith("limit") else "market_order"

    sym = cx.normalize_symbol(symbol)
    if not sym.endswith("INR"):
        return _err("only INR markets are supported for now (e.g. BTC means BTCINR)")
    base = sym[:-3]

    if (amount_inr is None) == (quantity is None):
        return _err("give exactly one of amount_inr (how much money) or quantity (how many coins)")

    try:
        market = next((m for m in cx._markets() if m.get("coindcx_name") == sym), None)
        ticker = next((t for t in cx._tickers() if t.get("market") == sym), None)
    except Exception as e:
        return _err(f"could not load market data: {e}")
    if not market or not ticker:
        return _err(f"market {sym} not found on CoinDCX")
    last = cx._num(ticker.get("last_price"))
    if not last:
        return _err("could not read the current price")

    if ot == "limit_order":
        price = cx._num(limit_price)
        if not price or price <= 0:
            return _err("a limit order needs limit_price")
        if abs(price / last - 1) > 0.10:
            return _err(f"limit price {price} is more than 10% away from the current price {last}. "
                        "Check for a typo.")
    else:
        price = last

    try:
        if amount_inr is not None:
            qty = Decimal(str(amount_inr)) / Decimal(str(price))
        else:
            qty = Decimal(str(quantity))
    except Exception:
        return _err("amount or quantity is not a valid number")
    precision = int(market.get("target_currency_precision") or 8)
    qty = qty.quantize(Decimal(1).scaleb(-precision), rounding=ROUND_DOWN)
    if qty <= 0:
        return _err("quantity rounds down to zero")

    notional = float(qty) * price
    if notional > MAX_ORDER_INR:
        return _err(f"order is about INR {notional:,.2f}, above your per-order cap of "
                    f"INR {MAX_ORDER_INR:,.0f} (change MAX_ORDER_INR in .env to raise it)")
    min_q = cx._num(market.get("min_quantity"))
    if min_q and float(qty) < min_q:
        return _err(f"quantity {qty} is below the minimum {min_q} {base}")
    min_n = cx._num(market.get("min_notional"))
    if min_n and notional < min_n:
        return _err(f"order value INR {notional:,.2f} is below the minimum INR {min_n}")

    try:
        status, data = cx.signed_post("/exchange/v1/users/balances")
    except Exception as e:
        return _err(f"could not check your balance: {e}")
    if status != 200 or not isinstance(data, list):
        return _err(f"could not check your balance (CoinDCX returned {status})")
    avail = {b.get("currency"): cx._num(b.get("balance")) or 0 for b in data}
    if side == "buy" and avail.get("INR", 0) < notional * 1.01:
        return _err(f"not enough INR: need about INR {notional * 1.01:,.2f} including fees, "
                    f"you have INR {avail.get('INR', 0):,.2f}")
    if side == "sell" and avail.get(base, 0) < float(qty):
        return _err(f"not enough {base}: need {qty}, you have {avail.get(base, 0)}")

    kind = "MARKET" if ot == "market_order" else f"LIMIT at INR {price:,.2f}"
    summary = (f"{side.upper()} {format(qty, 'f')} {base} on {sym} | {kind} | "
               f"about INR {notional:,.2f} (current price INR {last:,.2f})")
    if ot == "market_order":
        summary += " | market orders fill at the live price, which can differ slightly"
    _pending = {"market": sym, "side": side, "order_type": ot, "quantity": format(qty, "f"),
                "price": format(Decimal(str(price)), "f") if ot == "limit_order" else None,
                "expires": time.time() + CONFIRM_SECONDS, "summary": summary}
    _log("prepared", {"order": summary})
    return {"status": "awaiting_confirmation", "order": summary,
            "instruction": "The order is NOT placed. Tell the user it is ready and that they must "
                           "type YES themselves to place it. You cannot confirm it."}


def execute_pending():
    """Called by main.py only, after the user typed exactly YES."""
    global _pending
    if not has_pending():
        return _err("no pending order (none prepared, or it expired)")
    p, _pending = _pending, None  # cleared first so it can never be placed twice
    body = {"side": p["side"], "order_type": p["order_type"], "market": p["market"],
            "total_quantity": p["quantity"], "client_order_id": f"agent-{int(time.time())}"}
    raw = ["total_quantity"]
    if p["price"]:
        body["price_per_unit"] = p["price"]
        raw.append("price_per_unit")
    _log("confirmed_by_user", {"order": p["summary"]})
    try:
        status, data = cx.signed_post("/exchange/v1/orders/create", body, raw=raw)
    except Exception as e:
        _log("send_failed", {"error": str(e)})
        return _err(f"connection problem, so it is UNKNOWN whether the order was placed. "
                    f"Check the CoinDCX app. ({e})")
    _log("order_response", {"status": status, "data": data})
    if status == 200 and isinstance(data, dict) and data.get("orders"):
        o = data["orders"][0]
        return {"status": "placed", "order_id": o.get("id"), "state": o.get("status"),
                "market": o.get("market"), "side": o.get("side"),
                "quantity": o.get("total_quantity"), "avg_price": o.get("avg_price"),
                "fee_amount": o.get("fee_amount")}
    return _err(f"CoinDCX returned {status}: {str(data)[:200]}. Check the CoinDCX app to be sure "
                "nothing was placed.")


TOOL_SPECS = [{"type": "function", "function": {
    "name": "prepare_order",
    "description": "Prepare a spot buy or sell order on CoinDCX (INR markets). This does NOT place it: "
                   "the user must type YES themselves afterwards. Give either amount_inr (money to spend "
                   "or receive) or quantity (coins), not both. Default is a market order.",
    "parameters": {"type": "object", "properties": {
        "symbol": {"type": "string", "description": "e.g. BTC"},
        "side": {"type": "string", "enum": ["buy", "sell"]},
        "amount_inr": {"type": "number", "description": "order value in rupees"},
        "quantity": {"type": "number", "description": "number of coins"},
        "order_type": {"type": "string", "enum": ["market", "limit"]},
        "limit_price": {"type": "number", "description": "price per coin in INR, for limit orders"}},
        "required": ["symbol", "side"]}}}]

REGISTRY = {"prepare_order": prepare_order}