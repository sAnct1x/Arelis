"""Overseer HTTP snapshot/POST bridge client and HUD command resolver."""

from __future__ import annotations

import json
from typing import Any

_SNAPSHOT_HTTP_CLIENT: Any = None


def _snapshot_http_client() -> Any:
    global _SNAPSHOT_HTTP_CLIENT
    if _SNAPSHOT_HTTP_CLIENT is None:
        import httpx

        _SNAPSHOT_HTTP_CLIENT = httpx.Client(
            timeout=2.0,
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
        )
    return _SNAPSHOT_HTTP_CLIENT


def fetch_snapshot(host: str, port: int, token: str, opener: Any = None) -> dict[str, Any]:
    """GET /api/snapshot with the session token header. Never log the token."""
    if opener is not None:
        import urllib.request

        req = urllib.request.Request(
            f"http://{host}:{int(port)}/api/snapshot",
            headers={"X-Sentinel-Token": token, "Accept": "application/json"},
            method="GET",
        )
        with opener(req, timeout=2.0) as resp:
            raw = resp.read()
        data = json.loads(raw.decode("utf-8"))
    else:
        resp = _snapshot_http_client().get(
            f"http://{host}:{int(port)}/api/snapshot",
            headers={
                "X-Sentinel-Token": token,
                "Accept": "application/json",
                "Connection": "keep-alive",
            },
        )
        resp.raise_for_status()
        data = resp.json()
    if not isinstance(data, dict):
        return data
    if "egress_muted" not in data:
        from arelis.ui.overseer_freeflow import resolve_egress_muted

        data["egress_muted"] = resolve_egress_muted(data)
    return data


def coerce_hud_payload(payload: Any) -> dict[str, Any]:
    """Turn a QML hudCommand payload into a plain dict."""
    if isinstance(payload, dict):
        return payload
    to_var = getattr(payload, "toVariant", None)
    if callable(to_var):
        value = to_var()
        if isinstance(value, dict):
            return value
    return {}


def resolve_hud_command(
    name: str,
    payload: Any = None,
    selected_unit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Plan a HUD action on an existing route, or refuse it.

    Recall is not caste scale-down: that can retire a different unit.
    Retask is refused: Hive._acquire_unit returns the preferred unit when
    that id is still in the hive and the caste matches, including when the
    unit is busy or not PATROLLING (sentinel/core/hive.py:579-583), but if
    the id is missing it falls through to another PATROLLING unit, a spawn,
    or any unit of that caste (:585-599). dispatch_task then recruits
    wingmen from other units (:737-739). There is no fail-closed per-unit
    route, and a UI precheck cannot close that race. Retire posts
    retire_unit for the selected id only (hive.retire_unit pops that id
    or returns False). Emergency halt never includes restore. Camera
    focus frames the selected unit locally from snapshot geometry and
    does not post a hive route. coreFocus and exit_core are also local
    view actions: they move the camera only, and never post a hive
    route or write a status under the composer.
    """
    data = coerce_hud_payload(payload)
    selected = selected_unit if isinstance(selected_unit, dict) else {}
    selected_id = str(selected.get("unit_id") or "").strip()
    payload_id = str(data.get("unit_id") or "").strip()
    name = str(name or "")

    def refuse(status: str) -> dict[str, Any]:
        return {
            "ok": False,
            "path": None,
            "body": None,
            "status": status,
            "name": name,
        }

    def accept(path: str, body: dict[str, Any], status: str) -> dict[str, Any]:
        return {
            "ok": True,
            "path": path,
            "body": body,
            "status": status,
            "name": name,
        }

    if name == "focus":
        uid = payload_id or selected_id
        if not uid:
            return refuse("Unavailable: focus needs a selected unit")
        if payload_id and selected_id and payload_id != selected_id:
            return refuse("Unavailable: focus id does not match the selected unit")
        return {
            "ok": True,
            "path": None,
            "body": None,
            "status": "",
            "name": name,
            "local": True,
        }
    if name in {"fit_swarm", "fitSwarm"}:
        return {
            "ok": True,
            "path": None,
            "body": None,
            "status": "",
            "name": name,
            "local": True,
        }
    if name in {"core_focus", "coreFocus", "exit_core", "exitCore"}:
        return {
            "ok": True,
            "path": None,
            "body": None,
            "status": "",
            "name": name,
            "local": True,
        }
    if name == "recall":
        if not selected_id:
            return refuse("Unavailable: recall requires a selected unit")
        if payload_id and payload_id != selected_id:
            return refuse(
                "Unavailable: recall would not match the selected unit"
            )
        return accept(
            "/api/overseer/recall",
            {"unit_id": selected_id},
            "Recall requested",
        )
    if name == "deploy":
        selected_caste = str(selected.get("caste") or "").strip().lower()
        payload_caste = str(data.get("caste") or "").strip().lower()
        if payload_caste and selected_caste and payload_caste != selected_caste:
            return refuse(
                "Unavailable: deploy caste does not match the selected unit"
            )
        caste = selected_caste or payload_caste
        if not caste:
            return refuse(
                "Unavailable: deploy needs a caste (existing scale-up)"
            )
        return accept(
            "/api/overseer/scale",
            {"caste": caste, "delta": 1},
            "Deploy requested",
        )
    if name in {"emp_restore", "restore"}:
        return refuse(
            "Unavailable: emergency restore is not available from this HUD"
        )
    if name == "emp_halt":
        return accept(
            "/api/overseer/emp",
            {"reason": str(data.get("reason") or "Overseer emergency stop")},
            "Emergency stop requested",
        )
    if name == "dispatch":
        return accept(
            "/api/overseer/mission",
            {
                "mode": str(data.get("mode") or "multi"),
                "query": str(data.get("query") or ""),
            },
            "Mission requested",
        )
    if name == "retire":
        if not selected_id:
            return refuse("Unavailable: retire requires a selected unit")
        if payload_id and payload_id != selected_id:
            return refuse(
                "Unavailable: retire would not match the selected unit"
            )
        return accept(
            "/api/command",
            {"op": "retire_unit", "unit_id": selected_id},
            "Retire requested",
        )
    if name == "retask":
        return refuse(
            "Unavailable: dispatch_task is not fail-closed on the selected "
            "unit; if that unit is gone the hive acquires another of the "
            "same caste or spawns one"
        )
    return refuse(f"Unavailable: no existing route for {name}")


def command_status(ok: bool, body: Any) -> str:
    """HUD status for a finished bridge request. A completed HTTP request can
    still carry a backend refusal; show the hive's reason, not a bare failure."""
    if not ok:
        return "Request failed: Sentinel did not answer"
    if isinstance(body, dict) and body.get("ok") is False:
        reason = " ".join(str(body.get("error") or "").split())[:160]
        return f"Refused: {reason}" if reason else "Refused by Sentinel"
    if not isinstance(body, dict):
        return "Request failed: Sentinel did not answer"
    return "Request completed"


def post_overseer(
    host: str,
    port: int,
    token: str,
    path: str,
    payload: dict[str, Any] | None = None,
    opener: Any = None,
) -> dict[str, Any]:
    """POST an existing Overseer route with the session token header. Never log the token."""
    import urllib.error
    import urllib.request

    dest = path if str(path).startswith("/") else f"/{path}"
    body = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        f"http://{host}:{int(port)}{dest}",
        data=body,
        headers={
            "X-Sentinel-Token": token,
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    get = opener or urllib.request.urlopen
    try:
        with get(req, timeout=4.0) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        # The bridge answers a refusal (400) with {"ok": false, "error": ...}.
        raw = exc.read()
        try:
            refused = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            refused = {}
        if not isinstance(refused, dict):
            refused = {}
        return {"ok": False, "error": str(refused.get("error") or f"HTTP {exc.code}")}
    return json.loads(raw.decode("utf-8") or "{}")
