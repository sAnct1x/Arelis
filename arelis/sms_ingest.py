"""LAN ingest for the Android notification companion.

Google Messages RCS never appears in SMSGate's inbox. The companion app reads
Messages notifications on the phone and POSTs them here while the desktop UI
is open. Auth is a shared token from data/secrets.yaml.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import socket
import threading
import time
from collections import deque
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml

from arelis.contacts import load_contacts, match_contact_label, normalize_phone, resolve_contact
from arelis.core.bus import EventBus
from arelis.core.events import Event, EventType
from arelis.identity import instance_id
from arelis.mobile import MobileHub
from arelis.paths import state_dir
from arelis.sms_inbound import InboundSms, SeenMessageStore, hydrate_inbound_media

log = logging.getLogger(__name__)

SECRETS_PATH = state_dir() / "secrets.yaml"
TOKEN_ENV = "ARELIS_INGEST_TOKEN"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8765
RECENT_LIMIT = 40


# Healthy hostname lookups return in milliseconds. Two seconds is long enough
# for a slow resolver and short enough that a stuck one cannot pin the UI,
# the LAN beacon, or a test. macOS CI has hung forever inside getaddrinfo.
_HOSTNAME_LOOKUP_S = 2.0

_lookup_lock = threading.Lock()
_lookup_gen = 0
_lookup_thread: threading.Thread | None = None
_lookup_done = threading.Event()
_lookup_ips: list[str] = []
_lookup_error: BaseException | None = None
_lookup_started = 0.0
_lookup_warned = False


def _ipv4_from_hostname() -> list[str]:
    found: list[str] = []
    hostname = socket.gethostname()
    for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
        ip = str(info[4][0])
        if ip and not ip.startswith("127.") and ip not in found:
            found.append(ip)
    return found


def _reset_hostname_lookup() -> None:
    """Forget the current hostname lookup so the next call starts a new one.

    A resolver that never returns keeps its daemon thread. Bumping the
    generation stops that thread from publishing into a later lookup. Tests
    call this so one stuck getaddrinfo cannot decide the next case. The
    running app does not: after a stuck lookup, hostname addresses stay
    empty for the rest of the process and list_lan_ipv4 keeps the route.
    """
    global _lookup_gen, _lookup_thread, _lookup_done, _lookup_ips
    global _lookup_error, _lookup_started, _lookup_warned
    with _lookup_lock:
        _lookup_gen += 1
        _lookup_thread = None
        _lookup_done = threading.Event()
        _lookup_done.set()
        _lookup_ips = []
        _lookup_error = None
        _lookup_started = 0.0
        _lookup_warned = False


def _hostname_ipv4_bounded(timeout_s: float = _HOSTNAME_LOOKUP_S) -> list[str]:
    """IPv4 addresses for this hostname, or [] if the resolver does not answer.

    One daemon thread does the lookup. A second call while that thread is
    still stuck does not start another, and does not wait out the budget
    again. Hostname addresses stay empty for the rest of the process.
    list_lan_ipv4 still returns the outbound route address.
    """
    global _lookup_thread, _lookup_done, _lookup_ips, _lookup_error
    global _lookup_started, _lookup_warned

    def run(done: threading.Event, gen: int) -> None:
        global _lookup_ips, _lookup_error
        ips: list[str] = []
        error: BaseException | None = None
        try:
            ips = _ipv4_from_hostname()
        except OSError:
            ips = []
        except Exception as exc:
            error = exc
        with _lookup_lock:
            if gen == _lookup_gen:
                _lookup_ips = ips
                _lookup_error = error
        done.set()

    with _lookup_lock:
        in_flight = (
            _lookup_thread is not None
            and _lookup_thread.is_alive()
            and not _lookup_done.is_set()
        )
        if in_flight:
            done = _lookup_done
        else:
            done = threading.Event()
            _lookup_done = done
            _lookup_ips = []
            _lookup_error = None
            _lookup_started = time.monotonic()
            thread = threading.Thread(
                target=run,
                args=(done, _lookup_gen),
                name="arelis-lan-lookup",
                daemon=True,
            )
            _lookup_thread = thread
            thread.start()
        started = _lookup_started

    remaining = timeout_s - (time.monotonic() - started)
    if remaining > 0:
        finished = done.wait(remaining)
    else:
        finished = done.is_set()
    if not finished:
        with _lookup_lock:
            warn = not _lookup_warned
            _lookup_warned = True
        if warn:
            log.warning(
                "hostname lookup for LAN addresses did not finish within %.1fs",
                timeout_s,
            )
        return []

    with _lookup_lock:
        error = _lookup_error
        ips = list(_lookup_ips)
    if error is not None:
        raise error
    return ips


def _route_ipv4() -> str | None:
    """Address the OS would use for an outbound UDP packet, if it has one."""
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("8.8.8.8", 80))
            ip = probe.getsockname()[0]
        finally:
            probe.close()
    except OSError:
        return None
    if ip and not str(ip).startswith("127."):
        return str(ip)
    return None


_TAILSCALE_NET = ipaddress.IPv4Network("100.64.0.0/10")


def _is_tailscale_ipv4(ip: str) -> bool:
    try:
        return ipaddress.IPv4Address(ip) in _TAILSCALE_NET
    except ValueError:
        return False


def detect_remote_ipv4() -> str | None:
    """First Tailscale / CGNAT IPv4 (100.64.0.0/10) bound on this host, if any."""
    for ip in list_lan_ipv4():
        if _is_tailscale_ipv4(ip):
            return ip
    return None


def list_lan_ipv4() -> list[str]:
    """Best-effort private IPv4 addresses for companion URL hints.

    Non-Tailscale LAN addresses stay first; Tailscale (100.64.0.0/10) trails
    so primary LAN QR/beacon stays fast while remote auto-discovery still sees it.
    """
    found = _hostname_ipv4_bounded()
    route = _route_ipv4()
    if route and route not in found:
        found.insert(0, route)
    lan = [ip for ip in found if not _is_tailscale_ipv4(ip)]
    remote = [ip for ip in found if _is_tailscale_ipv4(ip)]
    return lan + remote


def format_ingest_listen_urls(port: int, *, host: str = DEFAULT_HOST) -> str:
    """Human-readable LAN URLs for the phone companion."""
    ips = list_lan_ipv4()
    if ips:
        return ", ".join(f"http://{ip}:{port}" for ip in ips[:3])
    if host in {"0.0.0.0", "::", ""}:
        return f"http://<this-pc-lan-ip>:{port}"
    return f"http://{host}:{port}"


def load_ingest_token(path: Path | None = None) -> str | None:
    """Shared secret for POST /inbound/sms, or None when unset."""
    env = (os.environ.get(TOKEN_ENV) or "").strip()
    if env:
        return env
    path = path or SECRETS_PATH
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return None
    except (OSError, yaml.YAMLError) as exc:
        log.warning("Could not read %s: %s", path, exc)
        return None
    section = raw.get("sms") if isinstance(raw, dict) else None
    if not isinstance(section, dict):
        return None
    token = str(section.get("ingest_token") or "").strip()
    return token or None


def save_ingest_token(token: str, *, path: Path | None = None) -> str:
    """Write sms.ingest_token without clobbering the rest of secrets.yaml."""
    value = (token or "").strip()
    if not value:
        raise ValueError("ingest token is empty")
    path = path or SECRETS_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, yaml.YAMLError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    block = raw.get("sms")
    if not isinstance(block, dict):
        block = {}
    block["ingest_token"] = value
    raw["sms"] = block
    path.write_text(
        yaml.safe_dump(raw, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return value


def ensure_ingest_token(*, path: Path | None = None) -> str:
    """Return the existing token, or mint one and save it."""
    existing = load_ingest_token(path)
    if existing:
        return existing
    import secrets

    return save_ingest_token(secrets.token_urlsafe(24), path=path)


class RecentInboundLog:
    """Ring buffer of announced inbound texts for the inbound_sms tool."""

    def __init__(self, *, limit: int = RECENT_LIMIT) -> None:
        self._items: deque[dict[str, Any]] = deque(maxlen=max(1, limit))
        self._lock = threading.Lock()

    def record(self, msg: InboundSms, *, source: str = "") -> None:
        item = msg.as_payload()
        item["source"] = source or None
        item["display_from"] = msg.display_from
        with self._lock:
            self._items.appendleft(item)

    def list(self, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._items)[: max(1, limit)]


# Process-wide log so the tool and ingest/watcher share one list.
RECENT_INBOUND = RecentInboundLog()


class CompanionPresence:
    """When the phone last spoke to this machine, and whether it ever has.

    Inbound texts ride a notification listener on the phone. Doze, a muted
    conversation, or battery optimisation can stop that listener without
    telling anyone, and on the companion path there is no PC-side fallback
    poll to notice, `AndroidSmsProvider.supports_inbox_poll` returns False
    unless an SMSGate inbox URL is also configured.

    So an empty inbox has two completely different meanings: nobody texted,
    or the bridge is dark and we cannot see. `inbound_sms` reported both as
    "No inbound texts recorded this session", which makes the second one a
    confident wrong answer about someone's messages.

    This does not prove the listener is alive, nothing here can, short of
    the phone telling us, and the listener only posts when a message arrives.
    What it records is weaker and still worth having: the phone reached this
    machine at some point, on any authenticated endpoint. If it never has,
    inbound is certainly dark. If it last did so days ago, saying "no" is a
    guess wearing a fact's clothing.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last: float | None = None
        self._last_path: str = ""

    def touch(self, path: str = "") -> None:
        with self._lock:
            self._last = time.time()
            self._last_path = path or ""

    @property
    def last_seen(self) -> float | None:
        with self._lock:
            return self._last

    def age_seconds(self) -> float | None:
        """Seconds since the phone last reached us, or None if it never has."""
        last = self.last_seen
        return None if last is None else max(0.0, time.time() - last)

    def describe(self) -> str:
        """One sentence about the bridge, for a tool to put in its answer."""
        age = self.age_seconds()
        if age is None:
            return (
                "The phone companion has not contacted this machine since "
                "Arelis started, so inbound texts may not be arriving at all."
            )
        if age < 300:
            return "The phone companion checked in moments ago."
        minutes = int(age // 60)
        if minutes < 120:
            return f"The phone companion last checked in {minutes} minutes ago."
        hours = minutes // 60
        return f"The phone companion last checked in about {hours} hours ago."

    def reset(self) -> None:
        with self._lock:
            self._last = None
            self._last_path = ""


# Process-wide, for the same reason as RECENT_INBOUND: the HTTP handler and
# the tool are in different parts of the app and must agree.
COMPANION_PRESENCE = CompanionPresence()


def resolve_inbound_sender(
    from_raw: str,
    *,
    contacts=None,
) -> InboundSms:
    """Build a resolved InboundSms shell for contact fields (id/body filled by caller)."""
    contacts = contacts if contacts is not None else load_contacts()
    raw = (from_raw or "").strip() or "(unknown)"
    contact = resolve_contact(raw, contacts) or match_contact_label(raw, contacts)
    # Prefer E.164 when we know the person; keep the notification label otherwise.
    sender = contact.e164 if contact and contact.e164 else raw
    return InboundSms(
        id="",
        sender=sender,
        body="",
        time="",
        contact_alias=contact.alias if contact else "",
        contact_name=contact.display_name if contact else "",
    )


def parse_ingest_payload(
    data: dict[str, Any],
    *,
    contacts=None,
) -> InboundSms | None:
    """Validate companion JSON into InboundSms, or None to drop."""
    from arelis.sms_media import looks_like_photo_body, save_image_b64

    contacts = contacts if contacts is not None else load_contacts()
    body = str(data.get("body") or data.get("text") or "").strip()
    from_raw = str(data.get("from") or data.get("title") or "").strip()
    image_b64 = str(
        data.get("image_jpeg") or data.get("image_b64") or data.get("media_b64") or ""
    ).strip()
    media_url = str(data.get("media_url") or data.get("image_url") or "").strip()
    if not body and not from_raw and not image_b64 and not media_url:
        return None
    if not from_raw:
        from_raw = "(unknown)"

    # Skip empty-body noise and obvious self notifications.
    me = contacts.get("me") if contacts else None
    label_digits = normalize_phone(from_raw)
    if me is not None:
        if me.digits and label_digits and me.digits == label_digits:
            return None
        if match_contact_label(from_raw, contacts) is me and not body and not image_b64:
            return None

    resolved = resolve_inbound_sender(from_raw, contacts=contacts)
    if resolved.contact_alias == "me" and not body and not image_b64:
        return None

    message_id = str(data.get("id") or "").strip()
    if not message_id:
        message_id = f"notif:{uuid4().hex}"
    time_text = str(data.get("time") or "").strip()
    if not time_text:
        time_text = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    media_path = ""
    media_kind = ""
    if image_b64:
        saved = save_image_b64(image_b64, message_id=message_id)
        if saved is not None:
            media_path = str(saved)
            media_kind = "image"
    if not media_path and media_url.startswith("http"):
        media_kind = media_kind or "image"
    if not body and (media_path or image_b64 or media_url):
        body = "Photo"
        media_kind = media_kind or "photo_chip"
    elif looks_like_photo_body(body) and not media_path:
        media_kind = media_kind or "photo_chip"

    return InboundSms(
        id=message_id,
        sender=resolved.sender,
        body=body,
        time=time_text,
        contact_alias=resolved.contact_alias,
        contact_name=resolved.contact_name,
        media_path=media_path,
        media_url=media_url if media_url.startswith("http") else "",
        media_kind=media_kind,
    )


async def publish_inbound(
    bus: EventBus,
    msg: InboundSms,
    *,
    seen: SeenMessageStore,
    source: str = "notification",
) -> bool:
    """Deduplicate, record, publish. Returns True when a new event was published."""
    from arelis.sms_inbound import inbound_is_stale
    from arelis.sms_media import (
        already_published_recent,
        inbound_fingerprint,
        remember_published,
    )

    msg = hydrate_inbound_media(msg)
    if not msg.id or seen.has(msg.id):
        return False
    fp = inbound_fingerprint(
        sender=msg.sender,
        body=msg.body,
        media=msg.media_path or msg.media_url or msg.media_kind,
    )
    if inbound_is_stale(msg) or already_published_recent(fp) or seen.has_fingerprint(fp):
        seen.mark([msg.id])
        seen.mark_fingerprint(fp)
        return False
    seen.mark([msg.id])
    seen.mark_fingerprint(fp)
    remember_published(fp)
    payload = msg.as_payload()
    payload["source"] = source
    RECENT_INBOUND.record(msg, source=source)
    await bus.publish(Event(EventType.SMS_RECEIVED, payload))
    return True


class _ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    """A server that refuses a port somebody else is already listening on.

    ``http.server.HTTPServer`` sets ``allow_reuse_address``, which becomes
    SO_REUSEADDR -- and on Windows that flag permits binding a port another
    socket is already listening on, leaving which of the two receives any given
    connection undefined. That is the worst available outcome for a service whose
    job is to receive text messages: on a shared PC, two accounts' Arelis would
    silently share :8765 and inbound texts would arrive at whichever one the
    operating system felt like, with no error anywhere.

    Refusing instead is what makes the collision visible, and a visible collision
    is what lets the caller fall forward to a port that is genuinely free (see
    ``arelis.presence.ports``).
    """

    allow_reuse_address = False
    daemon_threads = True


class InboundIngestServer:
    """Threading HTTP server that posts inbound texts onto the event bus."""

    def __init__(
        self,
        bus: EventBus,
        loop: asyncio.AbstractEventLoop,
        *,
        token: str,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        seen: SeenMessageStore | None = None,
    ) -> None:
        self.bus = bus
        self.loop = loop
        self.token = token
        self.host = host
        self.port = int(port)
        self.seen = seen or SeenMessageStore()
        self.mobile = MobileHub()
        self.mobile.remote_url_fn = self._detect_remote_url
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._announce: Any = None
        self._mobile_hooked = False

    def _detect_remote_url(self) -> str:
        if self.host not in {"0.0.0.0", "::", ""}:
            return ""
        ip = detect_remote_ipv4()
        return f"http://{ip}:{self.port}" if ip else ""

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        from arelis.sms_ingest_handler import make_ingest_handler

        self._httpd = _ExclusiveThreadingHTTPServer(
            (self.host, self.port), make_ingest_handler(self)
        )
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="arelis-sms-ingest",
            daemon=True,
        )
        self._thread.start()
        try:
            from arelis.guard import Listener, get_watch

            get_watch().register_listener(
                Listener(
                    name="ingest",
                    host=self.host,
                    port=self.port,
                    bind="loopback" if self.host in {"127.0.0.1", "::1"} else "lan",
                )
            )
        except Exception:
            # watch registration failed — logged for debugging
            log.debug("Watch did not register ingest", exc_info=True)
        if not self._mobile_hooked:
            for kind in (
                EventType.USER_MESSAGE,
                EventType.ASSISTANT_DELTA,
                EventType.ASSISTANT_RETRACT,
                EventType.ASSISTANT_DONE,
                EventType.ERROR,
                EventType.TOOL_START,
                EventType.STATUS,
                EventType.REPLY_NOTE,
                EventType.TOOL_CONFIRM,
                EventType.TOOL_CONFIRM_REPLY,
                EventType.IMAGE_READY,
                EventType.FILE_READY,
                EventType.SESSION_LOADED,
            ):
                self.bus.subscribe(kind, self.mobile.observe)
            self._mobile_hooked = True
        log.info("Inbound ingest listening on http://%s:%s", self.host, self.port)
        try:
            from arelis.lan_announce import LanAnnouncer

            self._announce = LanAnnouncer(instance=instance_id(), http_port=self.port)
            self._announce.start()
        except Exception:
            log.warning(
                "LAN announce did not start; the phone can still use stored IPs",
                exc_info=True,
            )

    def stop(self) -> None:
        try:
            from arelis.guard import get_watch

            get_watch().drop_listener("ingest")
        except Exception:
            # watch cleanup failed during shutdown, continue
            pass
        announcer = self._announce
        self._announce = None
        if announcer is not None:
            try:
                announcer.stop()
            except Exception:
                # announcer cleanup failed during shutdown, continue
                pass
        httpd = self._httpd
        self._httpd = None
        thread = self._thread
        self._thread = None
        self.mobile.close_event_streams()
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if thread is not None:
            thread.join(timeout=5)
