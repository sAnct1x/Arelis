"""Single Settings dialog, audio, window, allow, notify, roots, memory."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QStyleFactory,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from arelis.i18n import localize, tr
from arelis.talk_language import session_code
from arelis.ui.caption_fade import CaptionTool, watch_caption
from arelis.ui.glass import GlassFrame, advance_rim_pulse, seal_tool_window
from arelis.ui.icons import window_close_icon
from arelis.ui.panels.memory import ActiveFactsPanel
from arelis.ui.scale import available_work_area, fit_window_size
from arelis.ui.settings_dialog_access import _AccessRootsMixin
from arelis.ui.settings_dialog_media import (
    _MediaWindowMixin,
    _PageCombo,
    _PageSlider,
    _PageTabBar,
)
from arelis.ui.settings_dialog_notify import _NotifyMixin
from arelis.ui.theme import GLASS, SPACE, polish_combo_popup, space_box
from arelis.ui.window_resize import start_system_move

__all__ = ["SettingsDialog", "_PageCombo", "_PageSlider", "_PageTabBar"]


class SettingsDialog(_MediaWindowMixin, _NotifyMixin, _AccessRootsMixin, QDialog):
    """Frameless glass settings surface. Emits applied when the user accepts.

    Memory edit and forget commit immediately (not batched with Apply).
    """

    applied = Signal(dict)
    fact_decided = Signal(object, str)
    fact_edited = Signal(int, str)

    def __init__(
        self,
        config: dict[str, Any],
        *,
        always_on_top: bool = False,
        chat_font_scale: float = 1.0,
        away_rest: bool = False,
        away_rest_min: int = 45,
        active_facts: list[dict[str, object]] | None = None,
        parent: QWidget | None = None,
        on_test_mic: Callable[[], str] | None = None,
        on_test_speak: Callable[[], None] | None = None,
        on_reset_layout: Callable[[], None] | None = None,
        initial_tab: str = "",
        listen_live: bool | None = None,
        speak_live: bool | None = None,
        confirm_voice_restart: Callable[[Any], bool] | None = None,
        list_models: Callable[[], list[str]] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsDialog")
        self.setWindowTitle("Settings")
        self.setModal(True)
        self.resize(fit_window_size(560, 700, available_work_area()))
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.Window
        )
        seal_tool_window(self, round_corners=True)
        self._settings_config = config
        self._on_test_mic = on_test_mic
        self._on_test_speak = on_test_speak
        self._on_reset_layout = on_reset_layout
        self._confirm_voice_restart = confirm_voice_restart
        self._voice_restart_ok = False
        self._drag_origin: QPoint | None = None
        self._rim_pulse = QTimer(self)
        self._rim_pulse.setInterval(100)
        self._rim_pulse.timeout.connect(self._tick_rim_pulse)
        self._roots: list[dict[str, Any]] = self._load_roots(config)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Smoked settings plate — readable over the void, not a holographic TV.
        panel = GlassFrame(
            self,
            object_name="SettingsGlass",
            fill_alpha=int(GLASS.get("fill_settings", 255)),
            radius=float(GLASS["radius"]),
            pulse_rim=False,
            round_cutout=True,
        )
        outer.addWidget(panel)

        root = QVBoxLayout(panel)
        root.setContentsMargins(*space_box("plate", "inset"))
        root.setSpacing(SPACE["inset"])

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        heading = QLabel("Settings")
        heading.setObjectName("SettingsHeading")
        heading.setCursor(Qt.CursorShape.OpenHandCursor)
        heading.setToolTip("Drag to move")
        heading.installEventFilter(self)
        head.addWidget(heading, stretch=1)
        close_btn = CaptionTool()
        close_btn.setObjectName("SettingsClose")
        close_btn.setIcon(window_close_icon(12))
        close_btn.setFixedSize(28, 28)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setToolTip("Close")
        close_btn.setAccessibleName("Close")
        close_btn.setAccessibleDescription("Close settings")
        close_btn.clicked.connect(self.reject)
        head.addWidget(close_btn)
        watch_caption(self, close_btn)
        root.addLayout(head)

        lang_row = QHBoxLayout()
        lang_row.setSpacing(8)
        lang_label = QLabel(tr("Language"))
        lang_label.setObjectName("SettingsHint")
        self.language_combo = _PageCombo()
        self.language_combo.setObjectName("LanguageChoice")
        polish_combo_popup(self.language_combo)
        self.language_combo.addItem("English", "en")
        self.language_combo.addItem("简体中文", "zh")
        lang_index = self.language_combo.findData(session_code(config))
        if lang_index >= 0:
            self.language_combo.setCurrentIndex(lang_index)
        self.language_combo.setToolTip(tr("Chat, the window, and her voice follow this."))
        lang_row.addWidget(lang_label)
        lang_row.addWidget(self.language_combo, stretch=1)
        root.addLayout(lang_row)

        tabs = QTabWidget()
        tabs.setTabBar(_PageTabBar())
        tabs.setObjectName("SettingsTabs")
        tabs.setAccessibleName("Settings tabs")
        tabs.setDocumentMode(True)
        tabs.setUsesScrollButtons(False)
        self._fusion_style = QStyleFactory.create("Fusion")
        if self._fusion_style is not None:
            self._fusion_style.setParent(self)
            tabs.setStyle(self._fusion_style)
            tab_bar = tabs.tabBar()
            if tab_bar is not None:
                tab_bar.setDrawBase(False)
                tab_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        root.addWidget(tabs, stretch=1)

        self._build_audio_tab(
            tabs,
            config,
            listen_live=listen_live,
            speak_live=speak_live,
        )
        self._build_window_tab(
            tabs,
            config,
            always_on_top=always_on_top,
            chat_font_scale=chat_font_scale,
            away_rest=away_rest,
            away_rest_min=away_rest_min,
            list_models=list_models,
        )
        self._build_allow_tab(tabs, config)
        self._build_notify_tab(tabs, config)
        self._build_roots_tab(tabs)

        # --- Memory (live: forget commits immediately, not via Apply) ---
        self.memory = ActiveFactsPanel()
        self.memory.setObjectName("SettingsTabBody")
        self.memory.setAccessibleName("memory")
        self.memory.fact_decided.connect(self.fact_decided.emit)
        self.memory.fact_edited.connect(self.fact_edited.emit)
        self.memory.set_facts(list(active_facts or []))
        tabs.addTab(self.memory, "memory")
        self.tabs = tabs
        tab_bar = tabs.tabBar()
        if tab_bar is not None:
            tab_bar.setAccessibleName("Settings tabs")
        want = (initial_tab or "").strip().lower()
        if want:
            for i in range(tabs.count()):
                if tabs.tabText(i).lower() == want:
                    tabs.setCurrentIndex(i)
                    break

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.setObjectName("SettingsButtons")
        if self._fusion_style is not None:
            buttons.setStyle(self._fusion_style)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        localize(self)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._rim_pulse.start()

    def hideEvent(self, event) -> None:  # type: ignore[override]
        self._rim_pulse.stop()
        super().hideEvent(event)

    def _tick_rim_pulse(self) -> None:
        advance_rim_pulse(0.1)
        for frame in self.findChildren(GlassFrame):
            frame.update()

    def eventFilter(self, obj, event) -> bool:  # type: ignore[override]
        """Drag the frameless glass by the Settings heading."""
        name = obj.objectName() if hasattr(obj, "objectName") else ""
        if name == "SettingsHeading" and isinstance(event, QMouseEvent):
            if (
                event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                if start_system_move(self):
                    self._drag_origin = None
                    return True
                self._drag_origin = (
                    event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                )
                return True
            if (
                event.type() == QEvent.Type.MouseMove
                and self._drag_origin is not None
                and bool(event.buttons() & Qt.MouseButton.LeftButton)
            ):
                self.move(event.globalPosition().toPoint() - self._drag_origin)
                return True
            if event.type() == QEvent.Type.MouseButtonRelease:
                self._drag_origin = None
                return True
        return super().eventFilter(obj, event)

    def set_active_facts(self, facts: list[dict[str, object]]) -> None:
        """Refresh the Memory tab after a live edit or forget (or external store change)."""
        self.memory.set_facts(facts)

    def values(self) -> dict[str, Any]:
        return {
            "voice": {
                "enabled": self.voice_enabled.isChecked(),
                "input_device": str(self.mic_combo.currentData() or ""),
                "output_device": str(self.speaker_combo.currentData() or ""),
                "output_volume": self.volume_slider.value() / 100.0,
                "stt": {"enabled": self.stt_enabled.isChecked()},
                "tts": {"enabled": self.tts_enabled.isChecked()},
                "_voice_restart_confirmed": self._voice_restart_ok,
            },
            "presence": {
                "close_to_tray": self.close_to_tray.isChecked(),
            },
            "ui_prefs": {
                "always_on_top": self.always_on_top.isChecked(),
                "chat_font_scale": self.font_slider.value() / 100.0,
                "away_rest": self.away_rest.isChecked(),
                "away_rest_min": int(self.away_rest_min.currentData() or 45),
            },
            "workspace": {
                "roots": [
                    {
                        "name": str(r["name"]),
                        "path": str(r["path"]),
                        "read_only": bool(r.get("read_only", False)),
                    }
                    for r in self._roots
                ]
            },
            "ui": {
                "language": str(self.language_combo.currentData() or "en"),
                "scale": float(self.ui_scale.currentData() or 1.0),
                "expand_thinking": self.expand_thinking.isChecked(),
                "sanctuary_smoke": self.sanctuary_smoke.isChecked(),
                "notifications": {
                    "channels": {
                        key: str(combo.currentData() or "visual")
                        for key, combo in self._notify_channels.items()
                    }
                },
            },
            "mail": {
                "address": self.mail_address.text().strip(),
                "app_password": self.mail_password.text().strip(),
            },
            "agent": {
                "confirm_writes": self.confirm_writes.isChecked(),
                "confirm_image": self.confirm_image.isChecked(),
                "confirm_browser": self.confirm_browser.isChecked(),
                "confirm_desktop": self.confirm_desktop.isChecked(),
                "confirm_vision": self.confirm_vision.isChecked(),
                "confirm_send": self.confirm_send.isChecked(),
                "confirm_run": self.confirm_run.isChecked(),
                "ask_is_grant": self.ask_is_grant.isChecked(),
            },
            "llamacpp": {
                "avatar_headroom": self.avatar_headroom.isChecked(),
            },
            "models": {
                "fast": str(self.fast_model.currentData() or ""),
                "research": str(self.research_model.currentData() or ""),
                "vision": str(self.vision_model.currentData() or ""),
            },
            "tools": {
                "image": {
                    "backend": str(self.image_backend.currentData() or "sdcpp"),
                }
            },
        }

    def _accept(self) -> None:
        self.applied.emit(self.values())
        self.accept()
