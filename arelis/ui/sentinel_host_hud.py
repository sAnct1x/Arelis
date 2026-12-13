"""HUD wiring, command dispatch, camera evidence, and snapshot application."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from arelis import sentinel_control
from arelis.llm import token_meter
from arelis.ui import overseer_runtime

log = logging.getLogger(__name__)


class _SentinelHudMixin:
    """HUD counts, QML signal wiring, command dispatch, and snapshot updates."""

    if TYPE_CHECKING:
        _scene: Any
        _hud_bar: QWidget
        _close_mote: QPushButton
        _hud_counts_pushed: tuple[int, ...] | None
        _hud_labels: dict[str, QLabel]
        _hud_wired: bool
        _selected_id: str
        _last_snap: dict[str, Any] | None
        _hud_units: list[dict[str, Any]]
        _dispatches: list[dict[str, Any]]
        _prev_lods: dict[str, int]
        _freeflow: Any
        _scene_pushed: Any
        _log_session: overseer_runtime.LogSession
        _tok_rate_pushed: int
        _hud_pushed: dict[str, Any] | None
        _entry_timer: QTimer
        _particle_paths: list[Any]

        def width(self) -> int: ...
        def height(self) -> int: ...
        def _start_io(self, kind: str, operation: Any) -> bool: ...

    def _place_hud(self, width: int) -> None:
        bar = getattr(self, "_hud_bar", None)
        if bar is None:
            return
        bar.setFixedWidth(max(1, int(width) - 16))
        bar.move(8, 8)
        bar.hide()
        self._close_mote.raise_()

    def apply_hud_counts(self, units: list[Any]) -> None:
        """Show authenticated snapshot caste counts. Never invents numbers."""
        counts = {
            "warden": 0,
            "stalker": 0,
            "harvester": 0,
            "sanitizer": 0,
            "tripwire": 0,
        }
        for unit in units or []:
            caste = str(unit.get("caste") or "").lower()
            if caste in counts:
                counts[caste] += 1
        total = sum(counts.values())
        key = (
            total,
            counts["warden"],
            counts["stalker"],
            counts["harvester"],
            counts["sanitizer"],
            counts["tripwire"],
        )
        if key == self._hud_counts_pushed:
            return
        self._hud_counts_pushed = key
        titles = {
            "units": ("Units", total),
            "warden": ("Warden", counts["warden"]),
            "stalker": ("Stalker", counts["stalker"]),
            "harvester": ("Harvest", counts["harvester"]),
            "sanitizer": ("Sanitize", counts["sanitizer"]),
            "tripwire": ("Tripwire", counts["tripwire"]),
        }
        for caste_key, (title, n) in titles.items():
            lab = self._hud_labels.get(caste_key)
            if lab is None:
                continue
            text = f"{title} {n}"
            lab.setText(text)
            lab.setAccessibleName(text)
        self._place_hud(max(1, self.width()))

    def _qml_list_prop(self, root: Any, name: str) -> list[Any]:
        value = root.property(name) if root is not None else None
        to_var = getattr(value, "toVariant", None)
        if callable(to_var):
            value = to_var()
        if isinstance(value, list):
            return value
        if value in (None, ""):
            return []
        try:
            return list(value)
        except TypeError:
            return []

    def _wire_hud(self, root: Any) -> None:
        if getattr(self, "_hud_wired", False) or root is None:
            return
        chrome = None
        for child in root.findChildren(QObject):
            if child.objectName() == "OverseerHud":
                chrome = child
                break
        if chrome is None:
            return
        if hasattr(chrome, "hudCommand"):
            chrome.hudCommand.connect(self._on_hud_command)
        if hasattr(chrome, "unitChosen"):
            chrome.unitChosen.connect(self._on_unit_chosen)
        self._hud_wired = True

    def _on_unit_chosen(self, unit_id: str) -> None:
        """Keep the inspector on the chosen unit without waiting for the next poll."""
        scene = self._scene
        root = scene.rootObject() if scene is not None else None
        self._selected_id = str(unit_id or "")
        if root is not None and hasattr(root, "selectUnit"):
            root.selectUnit(self._selected_id)
        snap = getattr(self, "_last_snap", None)
        if isinstance(snap, dict):
            self.apply_snapshot(snap)

    def _selected_hud_unit(self, root: Any = None) -> dict[str, Any] | None:
        sid = ""
        if root is not None:
            sid = str(root.property("selectedUnitId") or "")
        for unit in getattr(self, "_hud_units", None) or []:
            if str(unit.get("unit_id") or "") == sid:
                return dict(unit)
        return None

    def _on_hud_command(self, name: str, payload: Any) -> None:
        """Forward HUD actions along existing Overseer routes only."""
        scene = self._scene
        root = scene.rootObject() if scene is not None else None
        selected = self._selected_hud_unit(root)
        plan = overseer_runtime.resolve_hud_command(
            name, payload, selected_unit=selected,
        )
        status = str(plan.get("status") or "")
        if plan.get("ok") and plan.get("path"):
            target = sentinel_control.bridge_target()
            if target is None:
                status = "Unavailable: Sentinel is not connected"
            else:
                host, port, token = target
                path, body = plan["path"], plan["body"]
                accepted = self._start_io(
                    "command",
                    lambda: overseer_runtime.post_overseer(host, port, token, path, body),
                )
                status = "Request pending" if accepted else "A request is already pending"
                if accepted and name == "dispatch":
                    sent = {"query": str(body.get("query") or ""), "at": time.time()}
                    self._dispatches = [*self._dispatches[-19:], sent]
        if name == "focus" and root is not None and hasattr(root, "focusSelectedUnit"):
            root.focusSelectedUnit()
            self._log_camera_evidence()
        if name in {"fit_swarm", "fitSwarm"} and root is not None and hasattr(root, "fitSwarm"):
            root.fitSwarm()
            self._log_camera_evidence()
        if root is not None:
            root.setProperty("hudCommandStatus", status)
            root.setProperty("lastHudCommand", name)

    def camera_report(self) -> dict[str, Any]:
        """Live camera values from QML. Empty if the scene is not up; no defaults."""
        scene = self._scene
        root = scene.rootObject() if scene is not None else None
        if root is None:
            return {}
        distance = root.property("cameraDistance")
        pitch = root.property("cameraPitch")
        tx = root.property("cameraTargetX")
        ty = root.property("cameraTargetY")
        tz = root.property("cameraTargetZ")
        target = None
        if tx is not None and ty is not None and tz is not None:
            target = (tx, ty, tz)
        sid = root.property("selectedUnitId")
        return overseer_runtime.camera_evidence(
            None if distance is None else distance,
            None if pitch is None else pitch,
            target,
            None if sid is None else str(sid),
        )

    def _log_camera_evidence(self) -> None:
        """Write live camera keys to the existing host logger. Omit missing fields."""
        report = self.camera_report()
        if not report:
            return
        parts = []
        for key in (
            "cameraDistance", "cameraPitch", "cameraTargetX",
            "cameraTargetY", "cameraTargetZ", "selectedUnitId", "framing",
        ):
            if key in report and report[key] is not None and report[key] != "":
                parts.append(f"{key}={report[key]}")
        if parts:
            log.info("overseer %s", " ".join(parts))

    def apply_snapshot(self, snap: dict[str, Any]) -> dict[str, Any]:
        """Push a live hive snapshot into the native View3D. Returns the frame."""
        units = overseer_runtime.snapshot_units(snap)
        self._last_snap = snap
        self._hud_units = list(units)
        root = None
        scene = self._scene
        if scene is not None:
            root = scene.rootObject()
        distance = overseer_runtime.DEFAULT_CAMERA_DISTANCE
        cam_target = overseer_runtime.HIVE_TARGET
        selected_id = str(getattr(self, "_selected_id", "") or "")
        if root is not None:
            raw = root.property("cameraDistance")
            if raw is not None:
                distance = float(raw)
            sid = str(root.property("selectedUnitId") or "") or selected_id
            selected_id = sid
            if selected_id:
                self._selected_id = selected_id
            tx = root.property("cameraTargetX")
            ty = root.property("cameraTargetY")
            tz = root.property("cameraTargetZ")
            if tx is not None and ty is not None and tz is not None:
                cam_target = (float(tx), float(ty), float(tz))
        # The 3D view fills the whole window (full-bleed layout).
        viewport_h = max(1, self.height())
        nodes = (snap or {}).get("nodes") if isinstance(snap, dict) else None
        fx_events = (snap or {}).get("fx_events") if isinstance(snap, dict) else None
        if self._freeflow is None:
            from arelis.ui.overseer_freeflow import FreeflowSession

            self._freeflow = FreeflowSession()
        if isinstance(snap, dict):
            snap = dict(snap)
            if "egress_muted" not in snap:
                from arelis.ui.overseer_freeflow import resolve_egress_muted

                snap["egress_muted"] = resolve_egress_muted(snap)
            snap["_freeflow_session"] = self._freeflow
        frame = overseer_runtime.build_frame(
            units,
            distance,
            float(viewport_h),
            self._prev_lods,
            target=cam_target,
            nodes=nodes if isinstance(nodes, list) else None,
            fx_events=fx_events if isinstance(fx_events, list) else None,
            receipts=(snap or {}).get("recent_receipts") if isinstance(snap, dict) else None,
            snapshot_ts=(snap or {}).get("timestamp") if isinstance(snap, dict) else None,
            selected_id=selected_id,
            snap=snap if isinstance(snap, dict) else None,
            tok_rate=token_meter.rate(),
        )
        self._prev_lods = frame["prevLods"]
        if root is not None and hasattr(root, "applyFrame"):
            # Idle lane units move in the view from their orbit, so a poll that
            # changes nothing else pushes nothing: no instance rebuild, no JS
            # garbage, 12 times a second.
            key = overseer_runtime.scene_key(frame)
            payload = {k: v for k, v in frame.items() if k not in ("units", "prevLods")}
            # Pass F motion is on the CPU; skip only when the scene and poses both match.
            poses = tuple(
                (str(u.get("unit_id")), tuple(u.get("position") or ()))
                for u in frame.get("units") or []
            )
            motion_key = (key, poses)
            if motion_key != self._scene_pushed:
                root.applyFrame(payload)
                self._scene_pushed = motion_key
        self.apply_hud_counts(units)
        if root is not None:
            self._wire_hud(root)
            hud = overseer_runtime.build_hud(
                snap,
                group_by=str(root.property("swarmGroupBy") or "caste"),
                search=str(root.property("swarmSearch") or ""),
                collapsed=self._qml_list_prop(root, "collapsedGroups"),
                selected_id=selected_id,
                log_filter=str(root.property("logFilter") or "all"),
                log_query=str(root.property("logQuery") or ""),
                camera_distance=distance,
                log_session=self._log_session,
                log_repeats=root.property("logRepeats") is not False,
                dispatches=self._dispatches,
            )
            # Tokens per second only while the model is producing them; 0 hides it.
            tok_rate = round(token_meter.rate())
            if tok_rate != self._tok_rate_pushed:
                root.setProperty("tokRate", tok_rate)
                self._tok_rate_pushed = tok_rate
            if hasattr(root, "applyHud") and hud != self._hud_pushed:
                # A new list model rebuilds every row delegate, so only on change.
                root.applyHud(hud)
                self._hud_pushed = hud
            if (
                selected_id
                and hasattr(root, "selectUnit")
                and str(root.property("selectedUnitId") or "") != selected_id
            ):
                root.selectUnit(selected_id)
        if self._entry_timer.isActive():
            self._particle_paths = overseer_runtime.particle_paths(
                units,
                width=float(max(1, self.width())),
                height=float(max(1, self.height())),
            )
        return frame
