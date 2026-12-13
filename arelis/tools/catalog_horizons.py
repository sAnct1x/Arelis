"""Horizons parsing, turning-point interpolation, and Atom/query helpers for catalog."""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta, tzinfo

import httpx

from arelis.physics.constants import BODY_BY_NAME

_MAX_QUERY = 200
_MAX_HITS = 8
HORIZONS_RETRY_HTTP = frozenset({429, 502, 503, 504})
_ATOM_NS = "http://www.w3.org/2005/Atom"
_SAFE_QUERY = re.compile(r"^[A-Za-z0-9_:+.\-\"' ]{1,200}$")
_SAFE_TARGET = re.compile(r"^[A-Za-z0-9_@+.\-\s]{1,80}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_AU_KM = 149_597_870.7
_BODY_ALIASES: dict[str, str] = {
    "the moon": "301",
    "luna": "301",
    "the sun": "10",
}
_OBSERVER_ROW = re.compile(
    r"^\s*(\d{4}-[A-Za-z]{3}-\d{2})\s+(\d{2}:\d{2})"
    r"(?:\s+[A-Za-z*/]+)?"
    r"\s+([+-]?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?)"
)
_OBSERVER_ROW_CAP = 48


def _catalog_local_zone() -> tzinfo | None:
    mod = sys.modules.get("arelis.tools.catalog")
    fn = getattr(mod, "_local_zone", None) if mod is not None else None
    if callable(fn):
        return fn()
    return None


def _normalize_catalog_date(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    if text.lower() in {"today", "now"}:
        return date.today().isoformat()
    hit = re.match(r"^(\d{4}-\d{2}-\d{2})(?:[T\s].*)?$", text)
    if hit:
        return hit.group(1)
    return text


def _quoted_command(body: str) -> str:
    """Horizons COMMAND= wants a quoted id: '399', not 399."""
    return "'" + body.strip().strip("'\"") + "'"


def _named_horizons_id(text: str) -> str | None:
    """One known body named in a messy target, else None."""
    folded = text.casefold()
    found: list[str] = []
    if re.search(r"\b(moon|luna)\b", folded):
        found.append("301")
    for name, spec in BODY_BY_NAME.items():
        if re.search(rf"\b{re.escape(name.casefold())}\b", folded):
            if spec.horizons_id not in found:
                found.append(spec.horizons_id)
    if len(found) == 1:
        return found[0]
    return None


def _horizons_body_id(raw: str) -> str:
    """Map a body name to a Horizons id.

    A single number is one designation (499, 301). Two numbers, or a number
    with leftover words and no body name, is refused. Horizons reads a
    leading number in that mess as a numbered asteroid, so "301 147" became
    asteroid 301 Bavaria instead of the Moon.
    """
    text = " ".join((raw or "").split())
    if not text:
        return text
    if text.isdigit():
        return text
    key = text.casefold()
    alias = _BODY_ALIASES.get(key)
    if alias is not None:
        return alias
    for name, spec in BODY_BY_NAME.items():
        if name.casefold() == key:
            return spec.horizons_id
    numbers = re.findall(r"\d+", text)
    number_led = bool(re.match(r"\d", text))
    if len(numbers) >= 2 or number_led:
        named = _named_horizons_id(text)
        if named is not None:
            return named
        raise ValueError(
            "That is not one sky body. Name the Moon, the Sun, a planet, "
            "or one id such as 499. A pair of numbers is not the Moon."
        )
    return text


def _observer_rows(blob: str) -> tuple[str, list[str]] | None:
    """Column header and data rows, or None when $$SOE is missing."""
    if "$$SOE" not in blob:
        return None
    head, rest = blob.split("$$SOE", 1)
    block = rest.split("$$EOE", 1)[0]
    header = ""
    for line in reversed(head.splitlines()):
        text = line.strip()
        if not text or set(text) <= {"*"}:
            continue
        header = text
        break
    rows = [line.rstrip() for line in block.splitlines() if line.strip()]
    return header, rows


def _horizons_http_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except (ValueError, TypeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("message") or "").strip()


def _parse_observer_delta_rows(blob: str) -> list[tuple[datetime, float]]:
    """Parse $$SOE..$$EOE rows; first float after the clock is delta in AU."""
    if "$$SOE" not in blob or "$$EOE" not in blob:
        raise ValueError("Horizons returned no distance table.")
    block = blob.split("$$SOE", 1)[1].split("$$EOE", 1)[0]
    rows: list[tuple[datetime, float]] = []
    for line in block.splitlines():
        match = _OBSERVER_ROW.match(line)
        if not match:
            continue
        stamp = datetime.strptime(f"{match.group(1)} {match.group(2)}", "%Y-%b-%d %H:%M").replace(
            tzinfo=UTC
        )
        rows.append((stamp, float(match.group(3))))
    if not rows:
        raise ValueError("Horizons returned no distance rows.")
    return rows


def _to_local(stamp: datetime) -> datetime:
    zone = _catalog_local_zone()
    if zone is not None:
        return stamp.astimezone(zone)
    return stamp.astimezone()


def _zone_label(local: datetime) -> str:
    name = local.tzname() or ""
    if name in {"EST", "EDT", "ET"}:
        return "Eastern"
    zone = _catalog_local_zone()
    key = getattr(zone, "key", "") if zone is not None else ""
    if key == "America/New_York":
        return "Eastern"
    return name or "local"


def _format_local_stamp(stamp: datetime) -> str:
    local = _to_local(stamp)
    clock = local.strftime("%I:%M %p").lstrip("0")
    return f"{local:%b} {local.day} at about {clock} {_zone_label(local)}"


def _km_text(au: float) -> str:
    return f"{round(au * _AU_KM):,}"


def _body_plain_name(body_id: str, raw: str) -> str:
    want = (body_id or "").strip()
    for spec in BODY_BY_NAME.values():
        if spec.horizons_id == want:
            return spec.name
    text = " ".join((raw or "").split())
    if text and not text.isdigit():
        return text
    return text or want or "body"


def _sentence_name(plain: str, *, start: bool) -> str:
    key = (plain or "").strip().casefold()
    if key == "moon":
        return "The Moon" if start else "the Moon"
    if key == "sun":
        return "The Sun" if start else "the Sun"
    name = (plain or "").strip() or "body"
    if start:
        return name[:1].upper() + name[1:]
    return name


def _round_to_minute(stamp: datetime) -> datetime:
    extra = stamp.second + stamp.microsecond / 1_000_000
    stamped = stamp.replace(second=0, microsecond=0)
    if extra >= 30:
        stamped += timedelta(minutes=1)
    return stamped


def _interpolate_turn(
    rows: list[tuple[datetime, float]], i: int
) -> tuple[datetime, float]:
    """Parabola through hourly samples i-1, i, i+1. Vertex time and distance."""
    t1, d1 = rows[i]
    d0 = rows[i - 1][1]
    d2 = rows[i + 1][1]
    den = d0 - 2 * d1 + d2
    if den == 0:
        return _round_to_minute(t1), d1
    offset_h = 0.5 * (d0 - d2) / den
    dist = d1 + offset_h * (0.5 * (d2 - d0) + offset_h * (den / 2.0))
    when = t1 + timedelta(hours=offset_h)
    return _round_to_minute(when), dist


def _next_turn(
    rows: list[tuple[datetime, float]], *, lowest: bool, now: datetime
) -> tuple[datetime, float, bool] | None:
    """Next closest (or farthest) turning point. None if the window has none.

    A pass more than 30 minutes before now is skipped. Within 30 minutes is now.
    """
    values = [au for _, au in rows]
    for i in range(1, len(values) - 1):
        before, here, after = values[i - 1], values[i], values[i + 1]
        if lowest and not (before > here <= after):
            continue
        if not lowest and not (before < here >= after):
            continue
        when, au = _interpolate_turn(rows, i)
        delta = when - now
        if delta < timedelta(minutes=-30):
            continue
        if abs(delta) <= timedelta(minutes=30):
            return when, au, True
        return when, au, False
    return None


def _distance_summary(plain: str, rows: list[tuple[datetime, float]]) -> str:
    now_stamp, now_au = rows[1]
    closest = _next_turn(rows, lowest=True, now=now_stamp)
    farthest = _next_turn(rows, lowest=False, now=now_stamp)
    who = _sentence_name(plain, start=True)
    bits = [f"{who} is {_km_text(now_au)} km from Earth right now."]
    if closest is None and farthest is None:
        last_au = rows[-1][1]
        if last_au < now_au:
            bits.append(
                "It keeps getting closer for the next 30 days, so there is "
                "no closest or farthest point in that time."
            )
        elif last_au > now_au:
            bits.append(
                "It keeps getting farther for the next 30 days, so there is "
                "no closest or farthest point in that time."
            )
        else:
            bits.append(
                "It does not reach a closest or farthest point in the next 30 days."
            )
        return " ".join(bits)
    if closest is not None and closest[2]:
        bits.append("It is at its closest right now.")
    if farthest is not None and farthest[2]:
        bits.append("It is at its farthest right now.")
    c_later = closest is not None and not closest[2]
    f_later = farthest is not None and not farthest[2]
    if c_later and f_later:
        bits.append(
            f"It will be closest on {_format_local_stamp(closest[0])} "
            f"({_km_text(closest[1])} km) and farthest on "
            f"{_format_local_stamp(farthest[0])} ({_km_text(farthest[1])} km)."
        )
    elif c_later:
        bits.append(
            f"It will be closest on {_format_local_stamp(closest[0])} "
            f"({_km_text(closest[1])} km)."
        )
    elif f_later:
        bits.append(
            f"It will be farthest on {_format_local_stamp(farthest[0])} "
            f"({_km_text(farthest[1])} km)."
        )
    if closest is None:
        bits.append("It does not reach a closest point in the next 30 days.")
    elif farthest is None:
        bits.append("It does not reach a farthest point in the next 30 days.")
    return " ".join(bits)


def _horizons_retryable(response: httpx.Response) -> bool:
    if response.status_code in HORIZONS_RETRY_HTTP:
        return True
    if response.status_code != 400:
        return False
    text = (response.text or "").lower()
    ctype = (response.headers.get("content-type") or "").lower()
    return (
        "html" in ctype
        or "unavailable" in text
        or "too many" in text
        or "busy" in text
        or "overloaded" in text
        or len(text) < 120
    )


def _clean_query(raw: str, *, name: str) -> str:
    text = " ".join((raw or "").split())
    if not text:
        raise ValueError(f"Missing {name}.")
    if len(text) > _MAX_QUERY:
        raise ValueError(f"{name} is too long (max {_MAX_QUERY} characters).")
    if (
        "__" in text
        or "(" in text
        or ")" in text
        or not _SAFE_QUERY.match(text)
    ):
        raise ValueError(
            f"{name} must be plain search words, not a URL or an expression."
        )
    return text


def _day_or_today(raw: str) -> date:
    text = (raw or "").strip()
    if not text:
        return datetime.now(UTC).date()
    if not _DATE.match(text):
        raise ValueError("date must be YYYY-MM-DD.")
    return date.fromisoformat(text)


def ephemeris_day(raw: str) -> date:
    """YYYY-MM-DD, or today UTC if blank."""
    return _day_or_today(raw)


def _parse_atom(xml_text: str) -> list[dict[str, str]]:
    root = ET.fromstring(xml_text)
    hits: list[dict[str, str]] = []
    for entry in root.findall(f"{{{_ATOM_NS}}}entry"):
        title = _atom_text(entry, "title")
        summary = " ".join(_atom_text(entry, "summary").split())
        if len(summary) > 400:
            summary = summary[:400] + "…"
        published = _atom_text(entry, "published")[:10]
        ident = _atom_text(entry, "id")
        authors = [
            _atom_text(author, "name")
            for author in entry.findall(f"{{{_ATOM_NS}}}author")
        ]
        authors = [a for a in authors if a]
        who = ", ".join(authors[:4])
        if len(authors) > 4:
            who += " et al."
        pdf = ""
        for link in entry.findall(f"{{{_ATOM_NS}}}link"):
            href = (link.attrib.get("href") or "").strip()
            title_attr = (link.attrib.get("title") or "").strip().lower()
            typ = (link.attrib.get("type") or "").strip().lower()
            if title_attr == "pdf" or typ == "application/pdf":
                pdf = href
                break
        hits.append(
            {
                "id": ident,
                "title": " ".join(title.split()) or ident,
                "summary": summary,
                "published": published,
                "authors": who,
                "pdf": pdf,
            }
        )
        if len(hits) >= _MAX_HITS:
            break
    return hits


def _atom_text(parent: ET.Element, tag: str) -> str:
    node = parent.find(f"{{{_ATOM_NS}}}{tag}")
    if node is None or node.text is None:
        return ""
    return str(node.text).strip()
