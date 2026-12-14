"""HTTP request handler factory for InboundIngestServer."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from arelis.sms_ingest_mobile import handle_mobile_get, handle_mobile_post

log = logging.getLogger(__name__)


def _ingest_mod() -> Any:
    return sys.modules["arelis.sms_ingest"]


def make_ingest_handler(server: Any) -> type[BaseHTTPRequestHandler]:
    """Build the BaseHTTPRequestHandler bound to ``server``."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            log.debug("ingest %s - %s", self.address_string(), fmt % args)

        def _token_ok(self) -> bool:
            mod = _ingest_mod()
            auth = self.headers.get("Authorization") or ""
            if auth.lower().startswith("bearer "):
                got = auth[7:].strip()
            else:
                got = (self.headers.get("X-Arelis-Token") or "").strip()
            try:
                expected = mod.load_ingest_token() or server.token
            except Exception:
                log.exception(
                    "Could not read pairing code from disk; using in-memory token"
                )
                expected = server.token
            ok = bool(got) and got == expected
            if ok:
                # Every authenticated request is evidence the phone can
                # still reach this machine. Recorded here rather than on
                # the inbound-text path specifically, because a text only
                # arrives when somebody sends one — the whole problem is
                # telling "quiet" apart from "deaf". A failed token is
                # deliberately not evidence: it may be anyone on the LAN.
                mod.COMPANION_PRESENCE.touch(getattr(self, "path", "") or "")
            return ok

        def _client_ip(self) -> str:
            return (self.client_address[0] if self.client_address else "") or "?"

        def _watch_admit(self) -> bool:
            from arelis.guard import get_watch

            decision = get_watch().admit_inbound(self._client_ip())
            if decision.ok:
                return True
            self._reply(
                429,
                {
                    "ok": False,
                    "error": "slow down",
                    "retry_after": decision.retry_after,
                },
            )
            return False

        def _watch_token(self) -> bool:
            from arelis.guard import get_watch

            ip = self._client_ip()
            if self._token_ok():
                get_watch().note_auth_ok(ip)
                return True
            locked = get_watch().note_auth_fail(ip)
            if not locked.ok:
                self._reply(
                    429,
                    {
                        "ok": False,
                        "error": "slow down",
                        "retry_after": locked.retry_after,
                    },
                )
                return False
            self._reply(401, {"ok": False, "error": "unauthorized"})
            return False

        def do_GET(self) -> None:
            if not self._watch_admit():
                return
            path = self.path.split("?", 1)[0]
            # No auth: lets the companion distinguish "PC unreachable" from
            # "wrong token" when Test ping fails.
            if path in {"/inbound/health", "/health"}:
                from arelis.companion_pack import status as companion_status

                try:
                    companion = companion_status().snapshot()
                except Exception:
                    log.debug("companion snapshot failed", exc_info=True)
                    # snapshot unavailable — report minimal status
                    companion = {"apk": False, "gemma": False}

                self._reply(
                    200,
                    {
                        "ok": True,
                        "service": "arelis-inbound",
                        # Which account's Arelis this is. On a shared PC the
                        # port alone cannot answer that, and treating any
                        # reply as our own is how one user's UI ended up
                        # attached to another user's core.
                        "instance": _ingest_mod().instance_id(),
                        "port": server.port,
                        "auth": "required for /inbound/ping",
                        "companion": companion,
                    },
                )
                return
            if path in {"/inbound/ping", "/ping"}:
                if not self._watch_token():
                    return
                self._reply(200, {"ok": True, "service": "arelis-inbound"})
                return
            if handle_mobile_get(self, server, path):
                return
            if path in {
                "/companion",
                "/companion/manifest",
                "/companion/apk",
                "/companion/gemma",
            }:
                self._handle_companion_get(path)
                return
            self._reply(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            if not self._watch_admit():
                return
            path = self.path.split("?", 1)[0]
            length = int(self.headers.get("Content-Length") or 0)
            from arelis.guard import get_watch

            max_body = get_watch().max_body_bytes
            if length > max_body:
                self._reply(413, {"ok": False, "error": "too large"})
                return
            raw = self.rfile.read(max(0, length)) if length else b"{}"
            if path not in {
                "/inbound/sms",
                "/inbound/message",
                "/inbound/contacts",
                "/inbound/pair",
                "/mobile/turn",
                "/mobile/confirm",
                "/mobile/sync",
                "/mobile/ack",
                "/mobile/chat",
                "/mobile/cancel",
                "/mobile/memory",
            }:
                self._reply(404, {"ok": False, "error": "not found"})
                return
            if not self._watch_token():
                return
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._reply(400, {"ok": False, "error": "invalid json"})
                return
            if not isinstance(data, dict):
                self._reply(400, {"ok": False, "error": "expected object"})
                return
            if path == "/inbound/pair":
                from arelis.sms_pairing import apply_pair

                code, body = apply_pair(data)
                if code == 200:
                    log.info(
                        "Companion radio %s listen_url=%s",
                        "updated" if body.get("updated") else "paired",
                        body.get("listen_url"),
                    )
                self._reply(code, body)
                return
            if path == "/inbound/contacts":
                from arelis.contacts import merge_phone_people

                people = data.get("people")
                if not isinstance(people, list):
                    self._reply(400, {"ok": False, "error": "expected people list"})
                    return
                try:
                    result = merge_phone_people(people)
                except Exception as exc:
                    log.exception("phone people merge failed")
                    self._reply(500, {"ok": False, "error": str(exc)})
                    return
                log.info(
                    "Phone people merged added=%s updated=%s",
                    len(result.get("added") or []),
                    len(result.get("updated") or []),
                )
                self._reply(200, result)
                return
            if path.startswith("/mobile/"):
                handle_mobile_post(self, server, path, data)
                return
            mod = _ingest_mod()
            msg = mod.parse_ingest_payload(data)
            if msg is None:
                log.info(
                    "Inbound ingest ignored (filter/empty/self) keys=%s from=sender",
                    sorted(str(k) for k in data.keys()),
                )
                self._reply(202, {"ok": True, "accepted": False, "reason": "ignored"})
                return
            source = str(data.get("source") or "notification")
            try:
                fut = asyncio.run_coroutine_threadsafe(
                    mod.publish_inbound(
                        server.bus, msg, seen=server.seen, source=source
                    ),
                    server.loop,
                )
                published = bool(fut.result(timeout=10))
            except Exception as exc:
                log.exception("Inbound ingest publish failed")
                self._reply(500, {"ok": False, "error": str(exc)})
                return
            if published:
                log.info(
                    "Inbound ingest published id=%s from=sender source=%s",
                    msg.id,
                    source,
                )
            else:
                log.info(
                    "Inbound ingest duplicate id=%s (published=false) from=sender",
                    msg.id,
                )
            self._reply(
                200,
                {
                    "ok": True,
                    "accepted": True,
                    "published": published,
                    "id": msg.id,
                },
            )

        def _companion_allowed(self, *, allow_pair: bool) -> bool:
            """Token, or the short-lived pair secret on first-install URLs.

            A browser hitting /companion with no secret is not a guessed
            token, do not count it toward the auth lock.
            """
            from arelis.sms_pairing import pair_secret_ok

            if allow_pair:
                from arelis.companion_pack import pair_from_query

                pair = pair_from_query(self.path)
                if pair:
                    if pair_secret_ok(pair):
                        return True
                    from arelis.guard import get_watch

                    locked = get_watch().note_auth_fail(self._client_ip())
                    if not locked.ok:
                        self._reply(
                            429,
                            {
                                "ok": False,
                                "error": "slow down",
                                "retry_after": locked.retry_after,
                            },
                        )
                        return False
                    self._reply(401, {"ok": False, "error": "unauthorized"})
                    return False
            if self._token_ok():
                from arelis.guard import get_watch

                get_watch().note_auth_ok(self._client_ip())
                return True
            self._reply(401, {"ok": False, "error": "unauthorized"})
            return False

        def _handle_companion_get(self, path: str) -> None:
            from arelis.companion_pack import (
                landing_html,
                pair_from_query,
            )
            from arelis.companion_pack import (
                status as companion_status,
            )
            from arelis.sms_pairing import make_ticket

            current = companion_status()
            if path == "/companion":
                if not self._companion_allowed(allow_pair=True):
                    return
                pair = pair_from_query(self.path)
                ticket = ""
                if server.token:
                    try:
                        ticket = make_ticket(
                            server.token, server.port, rotate=False
                        ).as_text()
                    except Exception:
                        # ticket creation failed — serve page without ticket
                        ticket = ""
                html = landing_html(
                    pair=pair,
                    ticket=ticket,
                    apk=current.apk,
                    arelis_version=current.arelis_version,
                )
                payload = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if path == "/companion/manifest":
                if not self._companion_allowed(allow_pair=True):
                    return
                self._reply(200, current.manifest())
                return
            if path == "/companion/apk":
                if not self._companion_allowed(allow_pair=True):
                    return
                if current.apk is None:
                    self._reply(404, {"ok": False, "error": "no companion apk"})
                    return
                name = f"Arelis-{current.apk.version_name}.apk"
                self._send_file(
                    current.apk.path,
                    "application/vnd.android.package-archive",
                    name,
                )
                return
            if path == "/companion/gemma":
                # Already-paired phones only. First-install does not need 2.6 GB.
                if not self._companion_allowed(allow_pair=False):
                    return
                if current.gemma is None:
                    self._reply(404, {"ok": False, "error": "gemma not cached"})
                    return
                self._send_file(
                    current.gemma.path,
                    "application/octet-stream",
                    current.gemma.path.name,
                )
                return
            self._reply(404, {"ok": False, "error": "not found"})

        def _send_file(self, path: Path, mime: str, name: str) -> None:
            safe = name.replace('"', "")
            size = path.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(size))
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="{safe}"',
            )
            self.end_headers()
            with path.open("rb") as fh:
                while True:
                    chunk = fh.read(64 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

        def _send_bytes(self, data: bytes, mime: str, name: str) -> None:
            safe = name.replace('"', "")
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header(
                "Content-Disposition",
                f'inline; filename="{safe}"',
            )
            self.end_headers()
            self.wfile.write(data)

        def _reply(self, code: int, body: dict[str, Any]) -> None:
            payload = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    return Handler
