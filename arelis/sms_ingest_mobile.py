"""Mobile companion HTTP GET/POST endpoints for InboundIngestServer."""

from __future__ import annotations

import asyncio
import json
import logging
import queue
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from arelis.core.events import Event, EventType
from arelis.mobile import TURN_WAIT_S, decode_data_url_or_b64, ndjson_line
from arelis.paths import state_dir

log = logging.getLogger(__name__)


def await_session_load(server: Any, payload: dict[str, Any]) -> dict[str, Any]:
    waiter = server.mobile.begin_load_wait()
    try:
        fut = asyncio.run_coroutine_threadsafe(
            server.bus.publish(Event(EventType.SESSION_LOAD, payload)),
            server.loop,
        )
        fut.result(timeout=10)
        result = waiter.get(timeout=15)
    except Exception:
        server.mobile.abandon_load_wait()
        raise
    server.mobile.abandon_load_wait()
    return result if isinstance(result, dict) else {}


def handle_mobile_get(handler: Any, server: Any, path: str) -> bool:
    """Handle GET /mobile/* endpoints. Returns True if path matched."""
    if path == "/mobile/events":
        if not handler._watch_token():
            return True
        qs = parse_qs(urlparse(handler.path).query)
        focus = unquote((qs.get("chat") or [""])[0] or "")
        q = server.mobile.subscribe_events()
        handler.protocol_version = "HTTP/1.0"
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("Connection", "keep-alive")
        handler.end_headers()
        try:
            snap = json.dumps(
                server.mobile.status(focus=focus),
                ensure_ascii=False,
                separators=(",", ":"),
            )
            handler.wfile.write(f"event: snapshot\ndata: {snap}\n\n".encode())
            handler.wfile.flush()
            while True:
                try:
                    item = q.get(timeout=25.0)
                except queue.Empty:
                    handler.wfile.write(b": ping\n\n")
                    handler.wfile.flush()
                    continue
                if item is None:
                    break
                ev_name = str(item.get("event") or "message")
                data_json = json.dumps(
                    item.get("data") or {},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                handler.wfile.write(
                    f"event: {ev_name}\ndata: {data_json}\n\n".encode()
                )
                handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            server.mobile.unsubscribe_events(q)
        return True
    if path in {"/mobile/status", "/mobile/persona", "/mobile/chats", "/mobile/memory"}:
        if not handler._watch_token():
            return True
        if path == "/mobile/status":
            qs = parse_qs(urlparse(handler.path).query)
            focus = unquote((qs.get("chat") or [""])[0] or "")
            handler._reply(200, server.mobile.status(focus=focus))
            return True
        if path == "/mobile/memory":
            if server.mobile.memory_list_fn is None:
                handler._reply(
                    503,
                    {
                        "ok": False,
                        "error": "Memory waits until the house is back.",
                    },
                )
                return True
            handler._reply(200, server.mobile.memory_snapshot())
            return True
        if path == "/mobile/chats":
            if server.mobile.chats_fn is None:
                handler._reply(
                    503,
                    {
                        "ok": False,
                        "error": "Chats wait until the house is back.",
                    },
                )
                return True
            qs = parse_qs(urlparse(handler.path).query)
            query = unquote((qs.get("q") or [""])[0] or "").strip()
            current = server.mobile.status().get("chat") or {}
            chats = (
                server.mobile.search_chats(query)
                if query
                else server.mobile.list_chats()
            )
            handler._reply(
                200,
                {
                    "ok": True,
                    "chats": chats,
                    "current": current,
                },
            )
            return True
        handler._reply(200, server.mobile.persona_payload())
        return True
    if path.startswith("/mobile/file/"):
        if not handler._watch_token():
            return True
        glance_id = path.rsplit("/", 1)[-1].strip()
        got = server.mobile.file_bytes(glance_id)
        if got is None:
            handler._reply(404, {"ok": False, "error": "gone"})
            return True
        handler._send_bytes(*got)
        return True
    if path in {"/mobile/files", "/mobile/open"}:
        if not handler._watch_token():
            return True
        qs = parse_qs(urlparse(handler.path).query)
        rel = unquote((qs.get("path") or [""])[0] or "")
        if path == "/mobile/files":
            scope = unquote((qs.get("scope") or ["workspace"])[0] or "workspace")
            fn = server.mobile.files_fn
            if fn is None:
                handler._reply(
                    503,
                    {
                        "ok": False,
                        "error": "open Arelis on the PC, files live there",
                    },
                )
                return True
            try:
                try:
                    body = fn(
                        scope,
                        rel,
                        unquote((qs.get("room") or [""])[0] or ""),
                    )
                except TypeError:
                    body = fn(scope, rel)
            except PermissionError:
                handler._reply(403, {"ok": False, "error": "outside the workspace"})
                return True
            except FileNotFoundError:
                handler._reply(404, {"ok": False, "error": "not found"})
                return True
            except Exception as exc:
                log.exception("mobile files failed")
                handler._reply(500, {"ok": False, "error": str(exc)})
                return True
            handler._reply(200, body)
            return True
        opener = server.mobile.open_fn
        if opener is None:
            handler._reply(
                503,
                {
                    "ok": False,
                    "error": "open Arelis on the PC, files live there",
                },
            )
            return True
        if not rel.strip():
            handler._reply(400, {"ok": False, "error": "missing path"})
            return True
        try:
            got = opener(rel)
        except PermissionError:
            handler._reply(403, {"ok": False, "error": "outside the workspace"})
            return True
        except FileNotFoundError:
            handler._reply(404, {"ok": False, "error": "not found"})
            return True
        except ValueError as exc:
            handler._reply(413, {"ok": False, "error": str(exc)})
            return True
        except Exception as exc:
            log.exception("mobile open failed")
            handler._reply(500, {"ok": False, "error": str(exc)})
            return True
        if got is None:
            handler._reply(404, {"ok": False, "error": "not found"})
            return True
        handler._send_bytes(*got)
        return True
    return False


def _handle_mobile_chat(handler: Any, server: Any, data: dict[str, Any]) -> None:
    action = str(data.get("action") or "").strip().lower()
    session_id = str(data.get("id") or "").strip()
    steal = bool(data.get("steal"))
    if action not in {"new", "open"}:
        handler._reply(400, {"ok": False, "error": "action must be new or open"})
        return
    if action == "open" and not session_id:
        handler._reply(400, {"ok": False, "error": "id required"})
        return
    if not steal:
        if action == "new":
            mint = server.mobile.mint_chat_fn
            if mint is None:
                handler._reply(
                    503,
                    {
                        "ok": False,
                        "error": "Chats wait until the house is back.",
                    },
                )
                return
            try:
                minted = mint() or {}
            except Exception as exc:
                handler._reply(500, {"ok": False, "error": str(exc)})
                return
            focus = str((minted.get("chat") or {}).get("id") or "")
            body = server.mobile.status(focus=focus)
            body["ok"] = True
            handler._reply(200, body)
            return
        body = server.mobile.status(focus=session_id)
        if not (body.get("chat") or {}).get("id"):
            handler._reply(404, {"ok": False, "error": "Could not open that chat."})
            return
        body["ok"] = True
        handler._reply(200, body)
        return
    if server.mobile.busy():
        handler._reply(
            409,
            {
                "ok": False,
                "error": "Finish or stop the current turn first.",
            },
        )
        return
    if not server.mobile.session_ready():
        handler._reply(
            503,
            {
                "ok": False,
                "error": "Chats wait until the house is back.",
            },
        )
        return
    payload: dict[str, Any] = {"new": True} if action == "new" else {"session_id": session_id}
    try:
        result = await_session_load(server, payload)
    except Exception as exc:
        handler._reply(500, {"ok": False, "error": str(exc)})
        return
    if not isinstance(result, dict) or not result.get("ok"):
        err = ""
        if isinstance(result, dict):
            err = str(result.get("error") or "")
        handler._reply(
            409 if "turn" in err.lower() else 404,
            {"ok": False, "error": err or "Could not open that chat."},
        )
        return
    handler._reply(200, server.mobile.status())


def _handle_mobile_sync(handler: Any, server: Any, data: dict[str, Any]) -> None:
    rows = data.get("messages") or []
    if not isinstance(rows, list):
        handler._reply(400, {"ok": False, "error": "messages must be a list"})
        return
    normalized = server.mobile.normalize_sync(rows)
    if not normalized:
        handler._reply(200, {"ok": True, "copied": 0})
        return
    if not server.mobile.session_ready():
        handler._reply(
            503,
            {
                "ok": False,
                "error": "open Arelis on the PC to copy that talk in",
            },
        )
        return
    session_id = str(data.get("session_id") or "").strip()
    current = str((server.mobile.current_chat() or {}).get("id") or "")
    if not session_id:
        mint = server.mobile.mint_chat_fn
        if mint is not None:
            try:
                minted = mint() or {}
            except Exception as exc:
                handler._reply(500, {"ok": False, "error": str(exc)})
                return
            session_id = str((minted.get("chat") or {}).get("id") or "")
        else:
            try:
                result = await_session_load(server, {"new": True})
            except Exception as exc:
                handler._reply(500, {"ok": False, "error": str(exc)})
                return
            if not result.get("ok"):
                err = str(result.get("error") or "Could not open that chat.")
                handler._reply(
                    409 if "turn" in err.lower() else 404,
                    {"ok": False, "error": err},
                )
                return
            session_id = str((server.mobile.current_chat() or {}).get("id") or "")
    foreign = bool(session_id) and session_id != current
    if foreign:
        try:
            fut = asyncio.run_coroutine_threadsafe(
                server.bus.publish(
                    Event(
                        EventType.MOBILE_SYNC,
                        {
                            "messages": normalized,
                            "session_id": session_id,
                        },
                    )
                ),
                server.loop,
            )
            fut.result(timeout=10)
        except Exception as exc:
            handler._reply(500, {"ok": False, "error": str(exc)})
            return
        body = server.mobile.status(focus=session_id)
        body["ok"] = True
        body["copied"] = len(normalized)
        handler._reply(200, body)
        return
    if server.mobile.busy():
        handler._reply(
            409,
            {
                "ok": False,
                "error": "Finish or stop the current turn first.",
            },
        )
        return
    server.mobile.apply_sync(normalized)
    try:
        fut = asyncio.run_coroutine_threadsafe(
            server.bus.publish(
                Event(
                    EventType.MOBILE_SYNC,
                    {
                        "messages": normalized,
                        "session_id": session_id or current,
                    },
                )
            ),
            server.loop,
        )
        fut.result(timeout=10)
    except Exception as exc:
        handler._reply(500, {"ok": False, "error": str(exc)})
        return
    body = server.mobile.status(focus=session_id or current)
    body["ok"] = True
    body["copied"] = len(normalized)
    handler._reply(200, body)


def handle_mobile_post(handler: Any, server: Any, path: str, data: dict[str, Any]) -> None:
    """Handle POST /mobile/* endpoints."""
    if path == "/mobile/ack":
        server.mobile.ack_notice(str(data.get("id") or ""))
        handler._reply(200, {"ok": True})
        return
    if path == "/mobile/chat":
        _handle_mobile_chat(handler, server, data)
        return
    if path == "/mobile/confirm":
        confirm_id = str(data.get("id") or "").strip()
        raw_decision = str(data.get("decision") or "").strip().lower()
        decision = "allow" if raw_decision in {"allow", "yes"} else "skip"
        if not confirm_id:
            handler._reply(400, {"ok": False, "error": "id required"})
            return
        try:
            fut = asyncio.run_coroutine_threadsafe(
                server.bus.publish(
                    Event(
                        EventType.TOOL_CONFIRM_REPLY,
                        {
                            "id": confirm_id,
                            "decision": decision,
                            "allow_turn": False,
                            "source": "mobile",
                        },
                    )
                ),
                server.loop,
            )
            fut.result(timeout=10)
        except Exception as exc:
            handler._reply(500, {"ok": False, "error": str(exc)})
            return
        server.mobile.clear_confirm(confirm_id)
        handler._reply(200, {"ok": True, "decision": decision})
        return
    if path == "/mobile/sync":
        _handle_mobile_sync(handler, server, data)
        return
    if path == "/mobile/cancel":
        try:
            fut = asyncio.run_coroutine_threadsafe(
                server.bus.publish(Event(EventType.TURN_CANCEL, {"source": "mobile"})),
                server.loop,
            )
            fut.result(timeout=10)
        except Exception as exc:
            handler._reply(500, {"ok": False, "error": str(exc)})
            return
        handler._reply(200, {"ok": True})
        return
    if path == "/mobile/memory":
        action = str(data.get("action") or "").strip().lower()
        text = str(data.get("text") or "").strip()
        try:
            fact_id = int(data.get("id") or 0)
        except (TypeError, ValueError):
            fact_id = 0
        if action not in {"add", "forget"}:
            handler._reply(400, {"ok": False, "error": "action must be add or forget"})
            return
        if action == "add" and not text:
            handler._reply(400, {"ok": False, "error": "text required"})
            return
        if action == "forget" and fact_id <= 0 and not text:
            handler._reply(400, {"ok": False, "error": "id or text required"})
            return
        if server.mobile.memory_mutate_fn is None:
            handler._reply(
                503,
                {
                    "ok": False,
                    "error": "Memory waits until the house is back.",
                },
            )
            return
        server.mobile.mutate_memory(action, text, fact_id)
        handler._reply(200, server.mobile.memory_snapshot())
        return
    if path == "/mobile/turn":
        handle_mobile_turn(handler, server, data)
        return
    handler._reply(404, {"ok": False, "error": "not found"})


def handle_mobile_turn(handler: Any, server: Any, data: dict[str, Any]) -> None:
    if not server.mobile.session_ready():
        handler._reply(
            503,
            {
                "ok": False,
                "error": "open Arelis on the PC, the house is not thinking yet",
            },
        )
        return
    if server.mobile.busy_fn is not None:
        try:
            busy = bool(server.mobile.busy_fn())
        except Exception:
            # busy check unavailable — treat as not busy
            busy = False
        if busy:
            handler._reply(
                409,
                {"ok": False, "error": "already in a turn, wait or stop on the PC"},
            )
            return
    text = str(data.get("text") or "").strip()
    attachments: list[dict[str, Any]] = []
    image_raw = str(data.get("image_jpeg") or data.get("image_b64") or "").strip()
    if image_raw:
        from arelis.attachments import stage_image_bytes

        blob = decode_data_url_or_b64(image_raw)
        staged = stage_image_bytes(blob, suffix=".jpg")
        if staged.errors:
            handler._reply(400, {"ok": False, "error": staged.errors[0]})
            return
        attachments = [item.as_dict() for item in staged.ok]
    file_raw = str(data.get("file_b64") or "").strip()
    if file_raw:
        from arelis.attachments import stage_bytes

        blob = decode_data_url_or_b64(file_raw)
        name = str(data.get("file_name") or "upload.bin")
        staged = stage_bytes(blob, name)
        if staged.errors:
            handler._reply(400, {"ok": False, "error": staged.errors[0]})
            return
        attachments.extend(item.as_dict() for item in staged.ok)
    audio_raw = str(data.get("audio_wav_b64") or data.get("audio_b64") or "").strip()
    if audio_raw:
        wav = decode_data_url_or_b64(audio_raw)
        if not wav:
            handler._reply(400, {"ok": False, "error": "audio was empty"})
            return
        transcribe = server.mobile.transcribe_fn
        if transcribe is None:
            handler._reply(
                501,
                {"ok": False, "error": "voice is off on the PC, type instead"},
            )
            return
        clip = state_dir() / "drops" / "mobile-voice.wav"
        try:
            clip.parent.mkdir(parents=True, exist_ok=True)
            clip.write_bytes(wav)
            spoken = transcribe(clip)
        except Exception as exc:
            log.exception("mobile transcribe failed")
            handler._reply(500, {"ok": False, "error": str(exc)})
            return
        spoken = (spoken or "").strip()
        if not spoken and not text and not attachments:
            handler._reply(400, {"ok": False, "error": "no speech detected"})
            return
        if spoken:
            text = spoken if not text else f"{text}\n{spoken}"
    if not text and not attachments:
        handler._reply(400, {"ok": False, "error": "empty turn"})
        return
    payload: dict[str, Any] = {"text": text, "source": "mobile"}
    from arelis.talk_language import normalize as normalize_talk_language

    lang = normalize_talk_language(data.get("language"))
    if lang:
        payload["language"] = lang
    if data.get("speak") is True:
        payload["speak"] = True
    if attachments:
        payload["attachments"] = attachments
    session_id = str(data.get("session_id") or "").strip()
    current = str((server.mobile.current_chat() or {}).get("id") or "")
    restore_id = ""
    if session_id:
        payload["session_id"] = session_id
    if session_id and current and session_id != current:
        server.mobile.set_foreign_seat(session_id)
        try:
            result = await_session_load(server, {"session_id": session_id, "silent": True})
        except Exception as exc:
            server.mobile.set_foreign_seat("")
            handler._reply(500, {"ok": False, "error": str(exc)})
            return
        if not result.get("ok"):
            server.mobile.set_foreign_seat("")
            err = str(result.get("error") or "Could not open that chat.")
            gone = "no conversation" in err.lower()
            handler._reply(
                409 if "turn" in err.lower() else 404,
                {
                    "ok": False,
                    "error": "That chat is gone." if gone else err,
                    "code": "missing_chat" if gone else "",
                },
            )
            return
        restore_id = current
        payload["foreign"] = True
    waiter = server.mobile.begin_turn_wait()
    try:
        fut = asyncio.run_coroutine_threadsafe(
            server.bus.publish(Event(EventType.USER_MESSAGE, payload)),
            server.loop,
        )
        fut.result(timeout=10)
    except Exception as exc:
        server.mobile.abandon_turn_wait()
        if restore_id:
            try:
                await_session_load(server, {"session_id": restore_id, "silent": True})
            except Exception:
                # session restore failed, already erroring out
                pass
            finally:
                server.mobile.set_foreign_seat("")
        handler._reply(500, {"ok": False, "error": str(exc)})
        return
    handler.protocol_version = "HTTP/1.0"
    handler.send_response(200)
    handler.send_header("Content-Type", "application/x-ndjson")
    handler.send_header("Cache-Control", "no-cache")
    handler.end_headers()
    try:
        while True:
            try:
                item = waiter.get(timeout=TURN_WAIT_S)
            except queue.Empty:
                handler.wfile.write(
                    ndjson_line({"type": "error", "message": "turn timed out"})
                )
                break
            if item is None:
                break
            handler.wfile.write(ndjson_line(item))
            handler.wfile.flush()
    finally:
        server.mobile.abandon_turn_wait()
        if restore_id:
            try:
                await_session_load(server, {"session_id": restore_id, "silent": True})
            except Exception:
                log.exception("restore pc seat after phone turn failed")
            finally:
                server.mobile.set_foreign_seat("")
