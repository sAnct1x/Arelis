"""Overseer HUD state: swarm rows, virtual list, inspector card, and session logs."""

from __future__ import annotations

import json
import re
import time
from collections import deque
from datetime import datetime
from typing import Any

from arelis.ui.overseer_units import (
    CASTE_COLOR,
    CASTES,
    EXTRA_CASTE_COLOR,
    _patrolling,
    snapshot_units,
)

CASTE_ROLE = {
    "warden": "Defend",
    "stalker": "Hunt",
    "harvester": "Gather",
    "sanitizer": "Quarantine",
    "tripwire": "Watch",
}
LIST_ROW_PX = 44
LIST_POOL = 6
INSPECTOR_COLLAPSE_T = 0.7
UNAVAILABLE = "unavailable"
MISSION_MODES = (
    ("multi", "Multi-source research"),
    ("arxiv", "arXiv harvest"),
    ("horizons", "JPL Horizons"),
    ("wikipedia", "Wikipedia or URL harvest"),
    ("security_audit", "Host socket and Merkle sweep"),
)
LOG_FILTERS = ("all", "threat", "sanitize", "harvest", "tripwire")

# Live inspector rows the hive may report. Missing ones go in one dashed box.
_INSPECTOR_LIVE_FIELDS = (
    ("state", "State", "state"),
    ("target", "Target", "target"),
    ("last_action", "Last action", "last_action"),
    ("time_on_task", "Time on task", "time_on_task"),
    ("eyes", "Eyes", "eyes"),
    ("tentacles", "Tentacles", "tentacles"),
    ("warrant_hash", "Warrant hash", "warrant_hash"),
    ("sparkline", "2 min activity", "sparkline"),
)

# "3-Sentinel HUNTER-SEEKER Pack (SNT-TRP-001 + SNT-TRP-002, SNT-TRP-003)"
_PACK_TAG = re.compile(r"(\d+)-Sentinel HUNTER-SEEKER Pack \([^)]*\)")
_PACK_RUN = re.compile(
    r"^(\d+)-Sentinel HUNTER-SEEKER Pack \([^)]*\) "
    r"(?:deployed for (\w+):(\w+)|finished (\w+):(\w+) \(ok=(True|False), title=(.*)\))$"
)
_OK_TAIL = re.compile(r" \(ok=(True|False), title=(.*)\)$")

REPLAY_WINDOW_S = 600.0
REPLAY_TICK_CAP = 1500
_THREAT_LEVELS = frozenset({"THREAT", "BLOCK", "CRITICAL", "ALERT", "EMP"})


def empty_task_label(state: object) -> str:
    if not state:
        return "idle"
    return str(state).replace("_", " ").lower()


def filter_swarm_units(units: list[dict[str, Any]] | None, query: str = "") -> list[dict[str, Any]]:
    rows = list(units or [])
    q = str(query or "").strip().lower()
    if not q:
        return rows
    out = []
    for unit in rows:
        hay = " ".join(
            str(unit.get(key) or "")
            for key in ("unit_id", "caste", "state", "current_task")
        ).lower()
        if q in hay:
            out.append(unit)
    return out


def _is_active(state: object) -> bool:
    """Counts toward a Swarm header's active number (and the status strip's engaged)."""
    s = str(state or "")
    return s.startswith("ENGAGED") or s in {"QUARANTINING", "VECTORING"}


def group_units(units: list[dict[str, Any]] | None, by: str = "caste") -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for unit in units or []:
        if by == "task":
            key = str(unit.get("current_task") or unit.get("state") or "idle")
        elif by == "ring":
            key = str(unit["ring"] if unit.get("ring") is not None else "unassigned")
        else:
            key = str(unit.get("caste") or "unknown")
        if key not in groups:
            groups[key] = {"key": key, "units": [], "active": 0}
            order.append(key)
        groups[key]["units"].append(unit)
        if _is_active(unit.get("state")):
            groups[key]["active"] += 1
    for key in order:
        groups[key]["units"].sort(
            key=lambda u: (
                0 if str(u.get("state") or "").startswith("ENGAGED") else 1,
                str(u.get("unit_id") or ""),
            )
        )
    return [groups[key] for key in order]


def swarm_rows(
    units: list[dict[str, Any]] | None,
    *,
    by: str = "caste",
    query: str = "",
    collapsed: set[str] | list[str] | None = None,
) -> list[dict[str, Any]]:
    hidden = set(collapsed or [])
    rows: list[dict[str, Any]] = []
    for group in group_units(filter_swarm_units(units, query), by):
        rows.append({
            "kind": "header",
            "key": group["key"],
            "count": len(group["units"]),
            "active": group["active"],
            "collapsed": group["key"] in hidden,
        })
        if group["key"] in hidden:
            continue
        for unit in group["units"]:
            rows.append({
                "kind": "unit",
                "key": group["key"],
                "unit_id": unit.get("unit_id"),
                "caste": unit.get("caste"),
                "role": CASTE_ROLE.get(str(unit.get("caste") or ""), unit.get("caste")),
                "state": unit.get("state"),
                "task": unit.get("current_task") or empty_task_label(unit.get("state")),
                "color": (
                    CASTE_COLOR.get(str(unit.get("caste") or "").lower())
                    or EXTRA_CASTE_COLOR.get(str(unit.get("caste") or "").lower())
                    or "#e0d4ff"
                ),
            })
    return rows


def virtual_window(
    scroll_y: float,
    viewport_h: float,
    count: int,
    row_h: int = LIST_ROW_PX,
    pool: int = LIST_POOL,
) -> dict[str, int]:
    first = max(0, int(max(0.0, float(scroll_y)) // row_h))
    visible = max(1, int((float(viewport_h) + row_h - 1) // row_h))
    last = min(int(count), first + visible + int(pool))
    span = last - first
    first = min(first, max(0, int(count) - span))
    first = max(0, first)
    last = min(int(count), first + visible + int(pool))
    return {
        "first": first,
        "last": last,
        "alive": max(0, last - first),
        "rowH": int(row_h),
        "offsetPx": first * int(row_h),
        "spacer": max(0, int(count)) * int(row_h),
    }


def inspector_collapsed(distance: float, selected: str | None) -> bool:
    """True when the dock must stay hidden. Rank 3: only while a unit is selected."""
    return not bool(selected)


def last_event(entries: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """The newest telemetry row as the status strip shows it: time and a short summary."""
    rows = [e for e in entries or [] if isinstance(e, dict)]
    if not rows:
        return None
    entry = rows[-1]
    message = str(entry.get("message") or "")
    done = re.search(r"finished (\w+):(\w+) \(ok=(True|False)", message)
    began = re.search(r"deployed for (\w+):(\w+)", message)
    if done:
        summary = f"{done[1].title()} {done[2].replace('_', ' ')}, " + (
            "ok" if done[3] == "True" else "failed"
        )
    elif began:
        summary = f"{began[1].title()} {began[2].replace('_', ' ')} started"
    else:
        summary = " ".join(message.split()[:6])
    return {
        "seq": entry.get("seq"),
        "time": str(entry.get("iso_time") or "")[:8],
        "summary": summary,
    }


def pill_counts(
    units: list[dict[str, Any]] | None,
    metrics: dict[str, Any] | None = None,
    logs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The status strip's numbers (the header blocks), all from the snapshot."""
    counts = {caste: 0 for caste in CASTES}
    engaged = {caste: 0 for caste in CASTES}
    for unit in units or []:
        caste = str(unit.get("caste") or "").lower()
        if caste in counts:
            counts[caste] += 1
            engaged[caste] += _is_active(unit.get("state"))
    pills: dict[str, Any] = {
        "units": sum(counts.values()),
        **counts,
        "engaged": engaged,
        "lastEvent": last_event(logs),
    }
    if isinstance(metrics, dict) and "warrants_minted" in metrics:
        pills["warrants"] = int(metrics.get("warrants_minted") or 0)
    else:
        pills["warrants"] = UNAVAILABLE
    if isinstance(metrics, dict) and "security_events" in metrics:
        pills["threats"] = int(metrics.get("security_events") or 0)
    else:
        pills["threats"] = UNAVAILABLE
    return pills


def _caste_capabilities(castes: list[dict[str, Any]] | None, caste: str) -> list[str]:
    wanted = str(caste or "").lower()
    for row in castes or []:
        cid = str(row.get("caste_id") or row.get("caste") or "").lower()
        if cid != wanted:
            continue
        caps = row.get("allowed_capabilities") or row.get("capabilities")
        if caps:
            return [str(item) for item in caps if str(item or "").strip()]
    return []


def _unit_warrant(receipts: list[dict[str, Any]] | None, unit_id: str) -> str | None:
    uid = str(unit_id or "")
    for row in reversed(list(receipts or [])):
        if str(row.get("unit_id") or row.get("sentinel_unit") or "") != uid:
            continue
        digest = row.get("sha256")
        if digest:
            return str(digest)
    return None


def _inspector_field_value(unit: dict[str, Any], key: str, warrant: str | None) -> object | None:
    if key == "state":
        return unit.get("state") or None
    if key == "target":
        return unit.get("target_node_id") or None
    if key == "tentacles":
        return unit["tentacles"] if "tentacles" in unit else None
    if key == "eyes":
        return unit["eyes"] if "eyes" in unit else None
    if key == "last_action":
        return unit.get("last_action") or None
    if key == "time_on_task":
        return unit.get("time_on_task") or None
    if key == "warrant_hash":
        return warrant
    if key == "sparkline":
        return unit.get("sparkline") or unit.get("activity_2m") or None
    return None


def _inspector_recent(
    unit_id: str,
    entries: list[dict[str, Any]] | None,
    *,
    limit: int = 3,
) -> list[dict[str, Any]]:
    uid = str(unit_id or "")
    if not uid:
        return []
    rows = [e for e in entries or [] if isinstance(e, dict) and str(e.get("unit_id") or "") == uid]
    out: list[dict[str, Any]] = []
    for entry in reversed(rows):
        iso = str(entry.get("iso_time") or "")
        stamp = iso[11:19] if len(iso) >= 19 and iso[10:11] in "T " else (iso[:8] if iso else "")
        out.append({
            "seq": entry.get("seq"),
            "time": stamp,
            "message": plain_log_message(entry),
            "raw": _raw_log_line(entry),
        })
        if len(out) >= limit:
            break
    return out


def inspector_card(
    unit: dict[str, Any] | None,
    *,
    castes: list[dict[str, Any]] | None = None,
    receipts: list[dict[str, Any]] | None = None,
    telemetry_log: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Dock card for the selected unit. Empty when nothing is selected.

    LIVE lists only fields the hive reported. Missing names go in one dashed
    box so the dock never repeats "unavailable". Capabilities are chips.
    Recent is the newest three log rows for this unit id.
    """
    if not unit:
        return {
            "unit_id": "",
            "caste": "",
            "role": "",
            "task": "",
            "state": "",
            "state_label": "",
            "live": [],
            "missing": [],
            "capabilities": [],
            "recent": [],
            "target": "",
            "last_action": "",
            "time_on_task": "",
            "eyes": "",
            "tentacles": "",
            "warrant_hash": "",
            "sparkline": "",
        }
    caste = str(unit.get("caste") or "")
    role = CASTE_ROLE.get(caste.lower(), "")
    state = str(unit.get("state") or "")
    warrant = _unit_warrant(receipts, str(unit.get("unit_id") or ""))
    live: list[dict[str, str]] = []
    missing: list[str] = []
    values: dict[str, object] = {}
    for key, label, _ in _INSPECTOR_LIVE_FIELDS:
        value = _inspector_field_value(unit, key, warrant)
        values[key] = value if value is not None else ""
        if value is None or value == "":
            missing.append(label)
        else:
            live.append({"key": key, "label": label, "value": str(value)})
    caps = _caste_capabilities(castes, caste)
    state_label = state.replace("_", " ").title() if state else ""
    return {
        "unit_id": unit.get("unit_id") or "",
        "caste": caste,
        "role": role,
        "task": unit.get("current_task") or empty_task_label(unit.get("state")),
        "state": state,
        "state_label": state_label,
        "live": live,
        "missing": missing,
        "capabilities": caps,
        "recent": _inspector_recent(str(unit.get("unit_id") or ""), telemetry_log),
        "target": values.get("target", ""),
        "last_action": values.get("last_action", ""),
        "time_on_task": values.get("time_on_task", ""),
        "eyes": values.get("eyes", ""),
        "tentacles": values.get("tentacles", ""),
        "warrant_hash": values.get("warrant_hash", ""),
        "sparkline": values.get("sparkline", ""),
    }


def _log_matches(entry: dict[str, Any], wanted: str, q: str) -> bool:
    level = str(entry.get("level") or "").upper()
    caste = str(entry.get("caste") or "").lower()
    src = str(entry.get("unit_id") or "").upper()
    if wanted == "threat":
        threat_levels = {"THREAT", "BLOCK", "CRITICAL", "WARDEN", "ALERT", "EMP"}
        if not (level in threat_levels or "warden" in caste):
            return False
    elif wanted == "sanitize":
        if not (level == "SANITIZE" or "sanitize" in caste or "SAN" in src):
            return False
    elif wanted == "harvest":
        if not (level in {"HARVEST", "WARRANT"} or "harvest" in caste or "HRV" in src):
            return False
    elif wanted == "tripwire":
        if not (level == "TRIPWIRE" or "tripwire" in caste or "TRP" in src):
            return False
    if q:
        hay = " ".join([
            str(entry.get("unit_id") or ""),
            str(entry.get("caste") or ""),
            str(entry.get("phase") or ""),
            str(entry.get("message") or ""),
            json.dumps(entry.get("details") or {}),
        ]).lower()
        if q not in hay:
            return False
    return True


def filter_logs(
    entries: list[dict[str, Any]] | None,
    filt: str = "all",
    query: str = "",
) -> list[dict[str, Any]]:
    wanted = str(filt or "all")
    q = str(query or "").strip().lower()
    out = [entry for entry in entries or [] if _log_matches(entry, wanted, q)]
    return list(reversed(out))


def _pack_name(caste: str, n: str) -> str:
    return f"{str(caste or 'sentinel').title()} pack of {n}"


def plain_log_message(entry: dict[str, Any]) -> str:
    """Console wording: no "title=" or "ok=True" debug text, packs named by caste."""
    message = str(entry.get("message") or "")
    caste = str(entry.get("caste") or "")
    run = _PACK_RUN.match(message)
    if run:
        n = run[1]
        if run[2]:
            return f"{_pack_name(run[2], n)} started {run[3].replace('_', ' ')}"
        tail = "ok" if run[6] == "True" else "failed" + (f": {run[7]}" if run[7] else "")
        return f"{_pack_name(run[4], n)} ran {run[5].replace('_', ' ')}, {tail}"
    message = _PACK_TAG.sub(lambda m: _pack_name(caste, m[1]), message)
    tail_match = _OK_TAIL.search(message)
    if tail_match:
        end = (
            "ok"
            if tail_match[1] == "True"
            else "failed" + (f": {tail_match[2]}" if tail_match[2] else "")
        )
        message = message[: tail_match.start()] + ", " + end
    return message


def _raw_log_line(entry: dict[str, Any]) -> str:
    return (
        f"[{entry.get('iso_time') or ''}] [{entry.get('level') or ''}] "
        f"[{entry.get('unit_id') or ''}] ({entry.get('phase') or ''}) {entry.get('message') or ''}"
    )


def replay_kind(entry: dict[str, Any]) -> str:
    """Replay tick colour: fetch, result (in), tripwire (check), threat, or other."""
    level = str(entry.get("level") or "").upper()
    caste = str(entry.get("caste") or "").lower()
    message = str(entry.get("message") or "")
    if level in _THREAT_LEVELS:
        return "threat"
    if level == "TRIPWIRE" or caste == "tripwire":
        return "tripwire"
    if level in {"HARVEST", "WARRANT"} or caste == "harvester":
        if "deployed for" in message or "Deploying" in message:
            return "fetch"
        return "result"
    return "other"


class LogSession:
    """The console's session log, kept by the host across snapshots.

    The snapshot carries only the newest 60 telemetry rows, so repeats are
    counted here, once per new seq (no rescans). Rule A: identical rows (same
    caste, unit, level, phase and text; time ignored) merge into one row with
    a count and a first-to-last range. Rule B: a pack's "deployed for X" and
    its "finished X (ok=True)" merge into "<Caste> pack of N ran X, all ok";
    a deploy not finished yet is its own "running" row, and ok=False splits
    out as its own (failed) row.
    """

    RAW_LIMIT = 200
    GROUP_LIMIT = 200

    def __init__(self) -> None:
        self._last_seq: int | None = None
        self._raw: deque[dict[str, Any]] = deque(maxlen=self.RAW_LIMIT)
        self._groups: dict[tuple, dict[str, Any]] = {}
        # Replay strip: (seq, time, kind) of every row, kept past RAW_LIMIT
        # so the strip covers its whole 10 minutes on a busy hive.
        self._ticks: deque[tuple[int, float, str]] = deque(maxlen=REPLAY_TICK_CAP)

    def reset(self) -> None:
        self._last_seq = None
        self._raw.clear()
        self._groups.clear()
        self._ticks.clear()

    def replay_ticks(self, now: float) -> list[dict[str, Any]]:
        """One tick per event of the last REPLAY_WINDOW_S seconds, oldest first."""
        start = float(now) - REPLAY_WINDOW_S
        return [{"seq": q, "t": t, "kind": k} for q, t, k in self._ticks if start <= t <= now + 5.0]

    def ingest(self, entries: list[dict[str, Any]] | None) -> None:
        rows = [e for e in entries or [] if isinstance(e, dict)]
        if any(not isinstance(e.get("seq"), int) for e in rows):
            # No usable seq: treat the list as the whole session.
            self.reset()
            rows = [dict(e, seq=i + 1) for i, e in enumerate(rows)]
        elif rows and self._last_seq is not None and max(e["seq"] for e in rows) < self._last_seq:
            self.reset()  # the hive restarted and its seq began again
        for entry in sorted(rows, key=lambda e: e["seq"]):
            if self._last_seq is not None and entry["seq"] <= self._last_seq:
                continue
            self._last_seq = entry["seq"]
            self._raw.append(entry)
            self._add(entry)
            ts = entry.get("timestamp")
            if isinstance(ts, (int, float)) and not isinstance(ts, bool):
                self._ticks.append((entry["seq"], float(ts), replay_kind(entry)))
        if len(self._groups) > self.GROUP_LIMIT:
            keep = sorted(self._groups.items(), key=lambda kv: kv[1]["seq"])[-self.GROUP_LIMIT:]
            self._groups = dict(keep)

    def _add(self, entry: dict[str, Any]) -> None:
        message = str(entry.get("message") or "")
        caste = str(entry.get("caste") or "")
        unit = str(entry.get("unit_id") or "")
        run = _PACK_RUN.match(message)
        if run and (run[2] or run[6] == "True"):
            task = (run[2] or run[4], run[3] or run[5])
            group = self._groups.setdefault(
                ("pack", caste, unit, task),
                {"count": 0, "first": None, "entry": entry, "pending": None, "seq": entry["seq"]},
            )
            group["seq"] = entry["seq"]
            if group["first"] is None:
                group["first"] = entry
            if run[2]:
                group["pending"] = entry
                return
            group["count"] += 1
            group["pending"] = None
            group["entry"] = entry
            return
        if run:  # ok=False: the deploy is over; the failure is its own row
            pack = self._groups.get(("pack", caste, unit, (run[4], run[5])))
            if pack is not None:
                pack["pending"] = None
        key = ("same", caste, unit, entry.get("level"), entry.get("phase"), message)
        group = self._groups.setdefault(
            key, {"count": 0, "first": entry, "entry": entry, "pending": None, "seq": entry["seq"]}
        )
        group["count"] += 1
        group["entry"] = entry
        group["seq"] = entry["seq"]
        group["failed"] = bool(run)

    @staticmethod
    def _row(
        entry: dict[str, Any],
        *,
        count: int = 1,
        first: dict | None = None,
        message: str | None = None,
        failed: bool = False,
        running: bool = False,
    ) -> dict[str, Any]:
        last_t = str(entry.get("iso_time") or "")[:8]
        first_t = str((first or entry).get("iso_time") or "")[:8]
        return {
            "seq": entry.get("seq"),
            "time": last_t,
            "count": count,
            "range": f"{first_t} to {last_t}" if count > 1 and first_t != last_t else "",
            "unit_id": entry.get("unit_id") or "",
            "caste": entry.get("caste") or "",
            "level": entry.get("level") or "",
            "message": message if message is not None else plain_log_message(entry),
            "raw": _raw_log_line(entry),
            "failed": failed,
            "running": running,
        }

    def rows(
        self, filt: str = "all", query: str = "", repeats: bool = True
    ) -> list[dict[str, Any]]:
        """Console rows, newest first. repeats=False shows every line again."""
        wanted = str(filt or "all")
        q = str(query or "").strip().lower()
        if not repeats:
            return [self._row(e) for e in reversed(self._raw) if _log_matches(e, wanted, q)]
        out: list[dict[str, Any]] = []
        for key, group in self._groups.items():
            entry = group["entry"]
            if key[0] == "pack":
                pending = group["pending"]
                if pending is not None and _log_matches(pending, wanted, q):
                    running = plain_log_message(pending).replace(" started ", " running ", 1)
                    out.append(self._row(pending, message=running, running=True))
                if group["count"] and _log_matches(entry, wanted, q):
                    message = plain_log_message(entry)
                    if group["count"] > 1:
                        message = message[: -len(", ok")] + ", all ok"
                    count, first = group["count"], group["first"]
                    out.append(self._row(entry, count=count, first=first, message=message))
            elif _log_matches(entry, wanted, q):
                count, first = group["count"], group["first"]
                failed = bool(group.get("failed"))
                out.append(self._row(entry, count=count, first=first, failed=failed))
        out.sort(key=lambda r: r["seq"], reverse=True)
        return out


def _session_rows(
    snap: dict[str, Any] | None,
    session: LogSession | None,
    filt: str,
    query: str,
    repeats: bool,
) -> list[dict[str, Any]]:
    session = session if session is not None else LogSession()
    session.ingest((snap or {}).get("telemetry_log") if isinstance(snap, dict) else None)
    return session.rows(filt, query, repeats)


def task_origin(unit: dict[str, Any] | None, dispatches: list[dict[str, Any]] | None) -> str:
    """'task from Dispatch at 11:58 PM' when this unit is working on a Dispatch
    sent from the open Overseer. The hive names the target in the task
    ("Extracting arxiv: sparse"), so the newest Dispatch whose query the task
    names is its origin. Anything else has no known origin and says nothing.
    """
    if not unit or not dispatches or _patrolling(unit.get("state")):
        return ""
    task = str(unit.get("current_task") or "").lower()
    for sent in reversed(dispatches):
        query = str(sent.get("query") or "").strip().lower()[:40]
        at = sent.get("at")
        if query and query in task and isinstance(at, (int, float)):
            stamp = datetime.fromtimestamp(float(at)).strftime("%I:%M %p").lstrip("0")
            return f"task from Dispatch at {stamp}"
    return ""


def build_hud(
    snap: dict[str, Any] | None,
    *,
    group_by: str = "caste",
    search: str = "",
    collapsed: set[str] | list[str] | None = None,
    selected_id: str = "",
    log_filter: str = "all",
    log_query: str = "",
    camera_distance: float = 76.0,
    log_session: LogSession | None = None,
    log_repeats: bool = True,
    dispatches: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    units = snapshot_units(snap)
    selected = next((u for u in units if u.get("unit_id") == selected_id), None)
    metrics = (snap or {}).get("metrics") if isinstance(snap, dict) else None
    status_line = "hive live · all local · sending out blocked"
    if isinstance(snap, dict):
        emp = snap.get("emp")
        banner = snap.get("active_banner")
        if isinstance(emp, dict) and emp.get("tripped"):
            reason = str(emp.get("reason") or "swarm halted")
            status_line = f"EMP EMERGENCY STOP ACTIVE — {reason}"
        elif isinstance(banner, dict) and banner.get("title"):
            b_title = str(banner.get("title") or "").strip()
            b_sub = str(banner.get("subtitle") or "").strip()
            status_line = f"{b_title}: {b_sub}" if b_sub else b_title
    session = log_session if log_session is not None else LogSession()
    inspector = inspector_card(
        selected,
        castes=(snap or {}).get("castes") if isinstance(snap, dict) else None,
        receipts=(snap or {}).get("recent_receipts") if isinstance(snap, dict) else None,
        telemetry_log=(snap or {}).get("telemetry_log") if isinstance(snap, dict) else None,
    )
    inspector["origin"] = task_origin(selected, dispatches)
    logs = _session_rows(snap, session, log_filter, log_query, log_repeats)
    return {
        "pills": pill_counts(
            units,
            metrics if isinstance(metrics, dict) else None,
            (snap or {}).get("telemetry_log") if isinstance(snap, dict) else None,
        ),
        "swarmRows": swarm_rows(units, by=group_by, query=search, collapsed=collapsed),
        "inspector": inspector,
        "inspectorCollapsed": inspector_collapsed(camera_distance, selected_id or None),
        "logs": logs,
        "ticks": session.replay_ticks(time.time()),  # the strip's clock is local time too
        "title": "Sentinels",
        "statusLine": status_line,
    }
