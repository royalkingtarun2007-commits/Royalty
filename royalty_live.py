"""
royalty_live.py - Real-time full-duplex ROYALTY Live WebSocket audio bridge.

Streams continuous 16kHz PCM mic frames from the browser to the native audio live
session (`gemini-3.1-flash-live-preview`), receives continuous 24kHz PCM audio +
real-time transcriptions + instant barge-in (`interrupted`), and executes ROYALTY
tools asynchronously with strict truth & confirmation guardrails.
"""
import os
import re
import json
import time
import asyncio
import datetime
import threading

from fastapi import WebSocketDisconnect
from google import genai
from google.genai import types

import env_loader  # noqa: F401 - ensure .env keys are loaded
import main
import desktop_tool
import gmail_tool
import evolution_tool
import voice

GEMINI_LIVE_MODEL = os.environ.get("GEMINI_LIVE_MODEL", "").strip() or "gemini-3.1-flash-live-preview"
LIVE_VOICES = ("Charon", "Orus", "Fenrir", "Puck", "Aoede", "Kore")

END_LIVE_RE = re.compile(
    r"\b(?:end|stop|exit|close|quit|kill|disable|turn\s+off|shut\s+down|terminate)\s+"
    r"(?:the\s+|this\s+)?(?:royalty\s+)?(?:live(?:\s+(?:session|mode|chat|talk|voice|call))?|listening|voice\s+(?:mode|chat))\b"
    r"|\b(?:bye|goodbye)\s+(?:royalty|nani)\b"
    r"|^(?:end|stop|exit|close|quit)\s+live\.?$",
    re.IGNORECASE,
)


def is_end_live_phrase(text: str) -> bool:
    return bool(END_LIVE_RE.search((text or "").strip()))


_EDGE_TO_GEMINI_VOICE = {
    "en-US-BrianNeural": "Charon",
    "en-US-AndrewNeural": "Charon",
    "en-GB-RyanNeural": "Orus",
    "en-US-ChristopherNeural": "Fenrir",
    "en-US-BrianMultilingualNeural": "Charon",
    "en-IN-PrabhatNeural": "Orus",
    "en-IN-NeerjaExpressiveNeural": "Aoede",
    "en-US-AvaMultilingualNeural": "Aoede",
    "en-IN-NeerjaNeural": "Aoede",
}


def resolve_live_voice(cfg: dict) -> str:
    """Resolve the ROYALTY Live studio voice name from saved settings."""
    v = str((cfg or {}).get("live_voice_name") or "").strip()
    if v in LIVE_VOICES:
        return v
    edge_v = str((cfg or {}).get("voice_name") or "").strip()
    return _EDGE_TO_GEMINI_VOICE.get(edge_v, "Charon")


_LIVE_SKIP_TOOLS = {"search_jobs"}
_CLIENT_CACHE = {"key": "", "client": None}
_CACHED_TOOL_PACK = None


def _get_live_client(api_key: str):
    if _CLIENT_CACHE["client"] is not None and _CLIENT_CACHE["key"] == api_key:
        return _CLIENT_CACHE["client"]
    cli = genai.Client(api_key=api_key)
    _CLIENT_CACHE["key"] = api_key
    _CLIENT_CACHE["client"] = cli
    return cli


def gemini_tool_declarations():
    """Convert ROYALTY's compact tool specs to streamlined Live FunctionDeclarations."""
    decls = []
    for t in main.LIVE_TOOLS:
        fn = t.get("function") or {}
        if fn.get("name") in _LIVE_SKIP_TOOLS:
            continue
        params = dict(fn.get("parameters") or {"type": "object", "properties": {}})
        if not params.get("properties"):
            params = {"type": "object", "properties": {}}
        decls.append(types.FunctionDeclaration(
            name=fn["name"],
            description=fn.get("description", ""),
            parameters_json_schema=params,
        ))
    return decls


def _get_cached_tools():
    global _CACHED_TOOL_PACK
    if _CACHED_TOOL_PACK is None:
        _CACHED_TOOL_PACK = [types.Tool(function_declarations=gemini_tool_declarations())]
    return _CACHED_TOOL_PACK


def prewarm_live_client():
    """Pre-initialize Gemini client and cached tool declarations so Live connect is instant."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        _get_live_client(api_key)
    _get_cached_tools()


def _build_live_config(cfg: dict) -> types.LiveConnectConfig:
    vname = resolve_live_voice(cfg)
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        temperature=0.35,
        max_output_tokens=450,
        thinking_config=types.ThinkingConfig(thinking_budget=0),
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=vname)
            )
        ),
        system_instruction=main._build_gemini_live_system(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                silence_duration_ms=340,
                prefix_padding_ms=140,
            ),
            activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS,
        ),
        context_window_compression=types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow()
        ),
        tools=_get_cached_tools(),
    )


async def _execute_live_tool(fn_name: str, fn_args: dict, cfg: dict, cid: str, action_lock):
    """Run a single ROYALTY tool asynchronously with self-healing tool/arg resolution & safety guardrails."""
    eff_name, func, clean_args = main.resolve_tool_and_args(fn_name, fn_args)
    if eff_name == "prepare_order" and not cfg.get("trading_enabled") and not cfg.get("demo_mode"):
        return eff_name, {"status": "error", "error": "Trading is OFF in Settings. Enable trading in Settings to prepare orders."}
    if eff_name in desktop_tool.REGISTRY and not cfg.get("desktop_control_enabled", True):
        return eff_name, {"status": "blocked", "error": "Desktop cursor/keyboard control is paused in Settings."}
    if eff_name == "send_mail" and cfg.get("confirm_before_send_mail"):
        eff_name = "create_draft"
        outcome = await asyncio.to_thread(gmail_tool.create_draft, **{k: v for k, v in clean_args.items() if k in ("to", "subject", "body", "reply_to_id", "attachment_path")})
        if isinstance(outcome, dict):
            outcome["note"] = "Saved as a draft because 'confirm before sending' is ON in Settings."
        return eff_name, outcome

    if not func:
        return eff_name, {"status": "error", "error": f"unknown tool {fn_name}"}
    try:
        outcome = await asyncio.to_thread(func, **clean_args)
    except TypeError as e:
        outcome = {"status": "error", "error": f"bad arguments: {e}"}
    except Exception as e:
        outcome = {"status": "error", "error": str(e)[:250]}

    entry = json.dumps({
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
        "tool": eff_name, "args": clean_args, "result": outcome, "conversation_id": cid,
    })

    def _log():
        with action_lock:
            with open(main.ACTION_LOG, "a", encoding="utf-8") as af:
                af.write(entry + "\n")

    await asyncio.to_thread(_log)
    return eff_name, outcome


async def handle_gemini_live_ws(
    websocket,
    *,
    load_settings,
    get_or_create_conv,
    append_conv_exchange,
    extract_sources_and_cards,
    mint_order_token,
    structured_usage,
    agent_lock,
    action_lock,
):
    """Bridge browser WebSocket PCM16/24 audio and JSON events with Gemini Live API."""
    await websocket.accept()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        await websocket.send_json({"type": "fallback", "reason": "GEMINI_API_KEY not configured"})
        await websocket.close()
        return

    try:
        init_raw = await asyncio.wait_for(websocket.receive_text(), timeout=5.0)
        init_msg = json.loads(init_raw) if init_raw else {}
    except Exception:
        init_msg = {}

    cfg = load_settings()
    cid_req = init_msg.get("conversation_id") or None
    conv, _ = get_or_create_conv(cid_req, persist_empty=False)
    cid = conv["id"]
    await websocket.send_json({"type": "conv", "conversation_id": cid, "title": conv.get("title")})

    vname = resolve_live_voice(cfg)
    live_cfg = _build_live_config(cfg)
    client = _get_live_client(api_key)
    skip_remote_greeting = bool(init_msg.get("skip_remote_greeting", False))

    try:
        async with client.aio.live.connect(model=GEMINI_LIVE_MODEL, config=live_cfg) as session:
            # Seed recent conversation turns silently
            seed_turns = []
            hist_limit = 4 if skip_remote_greeting else 8
            for m in (conv.get("messages") or [])[-hist_limit:]:
                role = "user" if m.get("role") == "user" else "model"
                txt = (m.get("content") or "").strip()[:350]
                if txt:
                    seed_turns.append(types.Content(role=role, parts=[types.Part(text=txt)]))
            if not skip_remote_greeting:
                seed_turns.append(types.Content(
                    role="user",
                    parts=[types.Part(text="[Session Start] Speak your single opening greeting aloud right now: I am at your command, my king. What can I do for you?")],
                ))
                await session.send_client_content(turns=seed_turns, turn_complete=True)
            elif seed_turns:
                await session.send_client_content(turns=seed_turns, turn_complete=False)

            await websocket.send_json({"type": "ready", "model": GEMINI_LIVE_MODEL, "voice": vname})

            stop_ev = asyncio.Event()
            state = {
                "phase": "active" if skip_remote_greeting else "greeting",
                "user_buf": "",
                "user_committed": False,
                "asst_buf": "",
                "tools_log": [],
                "turn_t0": time.time(),
            }

            async def _commit_user_if_needed():
                if state["phase"] != "greeting" and not state["user_committed"] and state["user_buf"].strip():
                    u_txt = voice._fix_mojibake(state["user_buf"]).strip()
                    state["user_committed"] = True
                    state["turn_t0"] = time.time()  # Measure response generation time from commit, not user speech start
                    await websocket.send_json({"type": "user_commit", "text": u_txt})
                    if is_end_live_phrase(u_txt):
                        await websocket.send_json({"type": "control", "action": "stop_live"})
                        stop_ev.set()
                        return True
                return False

            async def _ws_to_gemini():
                try:
                    while not stop_ev.is_set():
                        msg = await websocket.receive()
                        if msg.get("type") == "websocket.disconnect":
                            break
                        raw_bytes = msg.get("bytes")
                        if raw_bytes:
                            await session.send_realtime_input(
                                audio=types.Blob(data=raw_bytes, mime_type="audio/pcm;rate=16000")
                            )
                            continue
                        txt_msg = msg.get("text")
                        if txt_msg:
                            try:
                                ev = json.loads(txt_msg)
                            except Exception:
                                continue
                            etype = ev.get("type")
                            if etype == "stop":
                                stop_ev.set()
                                break
                            elif etype == "audio_stream_end":
                                await session.send_realtime_input(audio_stream_end=True)
                            elif etype == "text" and ev.get("text"):
                                await session.send_client_content(
                                    turns=types.Content(role="user", parts=[types.Part(text=str(ev["text"]))]),
                                    turn_complete=True,
                                )
                except WebSocketDisconnect:
                    pass
                finally:
                    stop_ev.set()

            async def _gemini_to_ws():
                try:
                    while not stop_ev.is_set():
                        async for resp in session.receive():
                            if stop_ev.is_set():
                                break
                            if getattr(resp, "tool_call", None):
                                if await _commit_user_if_needed() or stop_ev.is_set():
                                    break
                                fresps = []
                                cur_cfg = load_settings()
                                for fc in resp.tool_call.function_calls:
                                    fn_name = fc.name
                                    fn_args = dict(fc.args or {})
                                    await websocket.send_json({
                                        "type": "status", "step": "tool", "tool": fn_name, "text": f"Running {fn_name}...",
                                    })
                                    await websocket.send_json({"type": "tool_start", "name": fn_name, "args": fn_args})
                                    eff_name, outcome = await _execute_live_tool(fn_name, fn_args, cur_cfg, cid, action_lock)
                                    st_flag = outcome.get("status", "ok") if isinstance(outcome, dict) else "ok"
                                    state["tools_log"].append({"name": eff_name, "args": fn_args, "status": st_flag, "result": outcome})
                                    await websocket.send_json({
                                        "type": "tool_end", "name": eff_name, "args": fn_args, "status": st_flag, "result": outcome,
                                    })
                                    fresps.append(types.FunctionResponse(
                                        id=fc.id,
                                        name=fn_name,
                                        response=outcome if isinstance(outcome, dict) else {"result": outcome},
                                    ))
                                await session.send_tool_response(function_responses=fresps)

                            sc = getattr(resp, "server_content", None)
                            if not sc:
                                continue

                            if getattr(sc, "interrupted", False):
                                await websocket.send_json({"type": "interrupted"})
                                state["asst_buf"] = ""
                                continue

                            it = getattr(sc, "input_transcription", None)
                            if it and getattr(it, "text", None):
                                if state["phase"] == "greeting":
                                    state["phase"] = "active"
                                    state["asst_buf"] = ""
                                    state["tools_log"] = []
                                    state["turn_t0"] = time.time()
                                state["user_buf"] += voice._fix_mojibake(it.text, strip=False)
                                state["user_committed"] = False
                                cur_u = state["user_buf"].strip()
                                await websocket.send_json({"type": "user_delta", "text": cur_u})
                                if is_end_live_phrase(cur_u):
                                    await _commit_user_if_needed()
                                    break

                            ot = getattr(sc, "output_transcription", None)
                            if ot and getattr(ot, "text", None):
                                if await _commit_user_if_needed() or stop_ev.is_set():
                                    break
                                state["asst_buf"] += voice._fix_mojibake(ot.text, strip=False)
                                clean_out = (
                                    voice.sanitize_live_speech(state["asst_buf"])
                                    if state["phase"] != "greeting"
                                    else voice._fix_mojibake(state["asst_buf"])
                                )
                                await websocket.send_json({"type": "text_replace", "text": clean_out})

                            mt = getattr(sc, "model_turn", None)
                            if mt and mt.parts:
                                if await _commit_user_if_needed() or stop_ev.is_set():
                                    break
                                for p in mt.parts:
                                    ind = getattr(p, "inline_data", None)
                                    if ind and ind.data:
                                        await websocket.send_bytes(ind.data)

                            if getattr(sc, "turn_complete", False):
                                if state["phase"] == "greeting":
                                    g_txt = voice._fix_mojibake(state["asst_buf"]) or voice.LIVE_GREETING
                                    await websocket.send_json({"type": "greeting_done", "text": g_txt})
                                    state["phase"] = "active"
                                else:
                                    await _commit_user_if_needed()
                                    u_txt = voice._fix_mojibake(state["user_buf"]).strip()
                                    a_txt = voice.sanitize_live_speech(state["asst_buf"]).strip()
                                    tools_log = state["tools_log"]
                                    if u_txt or a_txt or tools_log:
                                        elapsed = round(time.time() - state["turn_t0"], 2)
                                        sources, market_data, draft_preview, sent_receipt = extract_sources_and_cards(tools_log)
                                        pending = mint_order_token(load_settings())
                                        now_hm = datetime.datetime.now().strftime("%H:%M")
                                        asst_msg = {
                                            "role": "assistant",
                                            "content": a_txt or "Done.",
                                            "provider": "royalty-live",
                                            "model": GEMINI_LIVE_MODEL,
                                            "elapsed_s": elapsed,
                                            "tools": tools_log,
                                            "sources": sources,
                                            "market_data": market_data,
                                            "draft_preview": draft_preview,
                                            "sent_receipt": sent_receipt,
                                            "created_at": now_hm,
                                        }
                                        u_msg = {"role": "user", "content": u_txt or "[Voice message]", "created_at": now_hm}
                                        updated_conv = append_conv_exchange(cid, u_msg, asst_msg)
                                        threading.Thread(
                                            target=evolution_tool.record_task_episode,
                                            args=(u_msg["content"], "live", "royalty-live", elapsed, list(tools_log), True, (a_txt or "")[:220]),
                                            daemon=True,
                                        ).start()
                                        with agent_lock:
                                            main.turns.append([
                                                {"role": "user", "content": u_msg["content"]},
                                                {"role": "assistant", "content": asst_msg["content"]},
                                            ])
                                        await websocket.send_json({
                                            "type": "answer",
                                            **asst_msg,
                                            "user_text": u_msg["content"],
                                            "conversation_title": (updated_conv or {}).get("title"),
                                            "pending_order": pending,
                                            "usage": structured_usage(),
                                        })
                                    await websocket.send_json({"type": "turn_done"})

                                state["user_buf"] = ""
                                state["user_committed"] = False
                                state["asst_buf"] = ""
                                state["tools_log"] = []
                                state["turn_t0"] = time.time()
                except WebSocketDisconnect:
                    pass
                except Exception as e:
                    if not stop_ev.is_set():
                        try:
                            ev_type = "fallback" if state["phase"] == "greeting" else "error"
                            await websocket.send_json({
                                "type": ev_type,
                                "reason" if ev_type == "fallback" else "error": str(e)[:220],
                            })
                        except Exception:
                            pass
                finally:
                    stop_ev.set()

            t1 = asyncio.create_task(_ws_to_gemini())
            t2 = asyncio.create_task(_gemini_to_ws())
            done, pending_tasks = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
            stop_ev.set()
            for pt in pending_tasks:
                pt.cancel()
            await asyncio.gather(*pending_tasks, return_exceptions=True)
    except Exception as e:
        try:
            await websocket.send_json({"type": "fallback", "reason": str(e)[:220]})
        except Exception:
            pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
