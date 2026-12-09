"""Single Settings dialog, audio, window, allow, notify, roots, memory."""
from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QPoint, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStyleFactory,
    QTabBar,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from arelis.core.failure_copy import plain_reason
from arelis.i18n import localize, tr
from arelis.notify.center import CHANNELS, load_channels
from arelis.paths import expand_displayed_home, ui_display_path
from arelis.presence.lock import find_my_ingest_port
from arelis.sms_ingest import format_ingest_listen_urls, load_ingest_token
from arelis.sms_pairing import load_companion, make_ticket
from arelis.talk_language import session_code
from arelis.ui.audio import list_audio_input_names, list_audio_output_names
from arelis.ui.caption_fade import CaptionTool, watch_caption
from arelis.ui.glass import GlassFrame, advance_rim_pulse, seal_tool_window
from arelis.ui.icons import window_close_icon
from arelis.ui.panels.memory import ActiveFactsPanel
from arelis.ui.scale import (
    SCALE_PRESETS,
    available_work_area,
    fit_window_size,
    nearest_scale_preset,
    scale_from_config,
    scale_preset_label,
)
from arelis.ui.theme import GLASS, SPACE, polish_combo_popup, space_box
from arelis.ui.window_resize import start_system_move

log = logging.getLogger(__name__)


class _PageCombo(QComboBox):
    """A closed dropdown does not take the wheel. That scrolls the page."""

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        event.ignore()


class _PageSlider(QSlider):
    """A slider does not take the wheel. Drag it, or scroll the page."""

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        event.ignore()


class _PageTabBar(QTabBar):
    """The tab strip does not take the wheel. That scrolls the open page."""

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        event.ignore()


class SettingsDialog(QDialog):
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

        voice = config.get("voice") or {}
        stt = voice.get("stt") or {}
        tts = voice.get("tts") or {}
        presence = config.get("presence") or {}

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

        # --- Audio ---
        audio = QWidget()
        audio.setObjectName("SettingsTabBody")
        audio.setAccessibleName("audio")
        audio_form = QFormLayout(audio)
        audio_form.setContentsMargins(*space_box("inset", "plate", "inset", "inset"))
        audio_form.setSpacing(SPACE["inset"])
        audio_form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow
        )
        audio_form.setLabelAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )

        self.mic_combo = _PageCombo()
        self.mic_combo.setObjectName("SettingsField")
        polish_combo_popup(self.mic_combo)
        self.mic_combo.addItem("System default", "")
        for name in list_audio_input_names():
            self.mic_combo.addItem(name, name)
        self._select_by_data(self.mic_combo, str(voice.get("input_device") or ""))

        self.speaker_combo = _PageCombo()
        self.speaker_combo.setObjectName("SettingsField")
        polish_combo_popup(self.speaker_combo)
        self.speaker_combo.addItem("System default", "")
        for name in list_audio_output_names():
            self.speaker_combo.addItem(name, name)
        self._select_by_data(self.speaker_combo, str(voice.get("output_device") or ""))

        self.volume_slider = _PageSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setObjectName("SettingsSlider")
        self.volume_slider.setRange(0, 100)
        vol = float(voice.get("output_volume", 1.0))
        self.volume_slider.setValue(int(max(0.0, min(1.0, vol)) * 100))
        self.volume_label = QLabel(f"{self.volume_slider.value()}%")
        self.volume_label.setObjectName("SettingsHint")
        self.volume_slider.valueChanged.connect(
            lambda v: self.volume_label.setText(f"{v}%")
        )
        vol_row = QHBoxLayout()
        vol_row.addWidget(self.volume_slider, stretch=1)
        vol_row.addWidget(self.volume_label)

        _live_note = "Applies when you click Apply."
        self.voice_enabled = QCheckBox("Voice features")
        self.voice_enabled.setChecked(bool(voice.get("enabled", True)))
        self.voice_enabled.setToolTip(
            f"{_live_note} First-time hardware still needs a restart."
        )
        self.stt_enabled = QCheckBox("Listen (speech to text)")
        self.stt_enabled.setChecked(bool(stt.get("enabled", True)))
        self.stt_enabled.setToolTip(_live_note)
        self.tts_enabled = QCheckBox("Speak (text to speech)")
        self.tts_enabled.setChecked(bool(tts.get("enabled", True)))
        self.tts_enabled.setToolTip(_live_note)
        master_on = self.voice_enabled.isChecked()
        self._listen_live = (
            bool(listen_live)
            if listen_live is not None
            else master_on and self.stt_enabled.isChecked()
        )
        self._speak_live = (
            bool(speak_live)
            if speak_live is not None
            else master_on and self.tts_enabled.isChecked()
        )
        self.voice_enabled.toggled.connect(self._guard_voice_toggle)
        self.stt_enabled.toggled.connect(self._guard_voice_toggle)
        self.tts_enabled.toggled.connect(self._guard_voice_toggle)

        test_row = QHBoxLayout()
        self.test_mic_btn = QPushButton("Test mic")
        self.test_speak_btn = QPushButton("Test speak")
        self.test_status = QLabel("")
        self.test_status.setObjectName("SettingsHint")
        self.test_status.setWordWrap(True)
        self.test_mic_btn.clicked.connect(self._run_test_mic)
        self.test_speak_btn.clicked.connect(self._run_test_speak)
        test_row.addWidget(self.test_mic_btn)
        test_row.addWidget(self.test_speak_btn)
        test_row.addStretch(1)

        audio_form.addRow("Microphone", self.mic_combo)
        audio_form.addRow("Speaker", self.speaker_combo)
        audio_form.addRow("Volume", vol_row)
        audio_form.addRow(self.voice_enabled)
        audio_form.addRow(self.stt_enabled)
        audio_form.addRow(self.tts_enabled)
        audio_form.addRow(test_row)
        audio_form.addRow(self.test_status)
        tabs.addTab(audio, "audio")

        # --- Window ---
        window = QWidget()
        window.setObjectName("SettingsTabBody")
        window.setAccessibleName("window")
        win_form = QFormLayout(window)
        win_form.setContentsMargins(*space_box("inset", "plate", "inset", "inset"))
        win_form.setSpacing(SPACE["inset"])
        win_form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow
        )
        win_form.setLabelAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )

        self.always_on_top = QCheckBox("always on top")
        self.always_on_top.setChecked(always_on_top)
        self.close_to_tray = QCheckBox("close to tray")
        self.close_to_tray.setChecked(bool(presence.get("close_to_tray", True)))
        self.close_to_tray.setToolTip(
            "Closing the window leaves Arelis in the tray so inbound Notify keeps working."
        )

        self.avatar_headroom = QCheckBox("Leave CPU headroom for the avatar")
        self.avatar_headroom.setChecked(
            ((config.get("llamacpp") or {}).get("avatar_headroom")) is not False
        )
        self.avatar_headroom.setToolTip(
            "The model server uses two fewer CPU cores and runs at lower priority, "
            "so her animation stays smooth while she writes. Replies may come a little "
            "slower. On by default. Takes effect the next time Arelis starts the model server."
        )

        self.away_rest = QCheckBox("collapse unused panels")
        self.away_rest.setChecked(bool(away_rest))
        self.away_rest.setToolTip(
            "After a stretch with no click, type, send, or wake word, "
            "History and Thinking fold away. Click or talk brings them back. "
            "Mouse movement does not count."
        )
        self.away_rest_min = _PageCombo()
        self.away_rest_min.setObjectName("SettingsField")
        polish_combo_popup(self.away_rest_min, compact=True)
        for mins in (30, 45, 60):
            self.away_rest_min.addItem(f"{mins} minutes", mins)
        want_min = int(away_rest_min) if away_rest_min else 45
        idx = self.away_rest_min.findData(want_min)
        self.away_rest_min.setCurrentIndex(idx if idx >= 0 else 1)
        self.away_rest_min.setEnabled(self.away_rest.isChecked())
        self.away_rest.toggled.connect(self.away_rest_min.setEnabled)

        self.expand_thinking = QCheckBox("Show thinking automatically")
        self.expand_thinking.setChecked(
            bool((config.get("ui") or {}).get("expand_thinking", False))
        )
        self.expand_thinking.setToolTip(
            "Keep each turn's Thinking block expanded while she reasons."
        )

        self.ui_scale = _PageCombo()
        self.ui_scale.setObjectName("SettingsField")
        polish_combo_popup(self.ui_scale, compact=True)
        for step in SCALE_PRESETS:
            self.ui_scale.addItem(scale_preset_label(step), step)
        want_scale = nearest_scale_preset(scale_from_config(config))
        scale_idx = self.ui_scale.findData(want_scale)
        self.ui_scale.setCurrentIndex(scale_idx if scale_idx >= 0 else 1)
        self.ui_scale.setToolTip(
            "How large the whole window is. Windows already scales 1080p, 2K, "
            "and 4K. Leave this on follow display unless type still looks small. "
            "Needs a restart. Chat text size is just the transcript."
        )

        self.font_slider = _PageSlider(Qt.Orientation.Horizontal)
        self.font_slider.setObjectName("SettingsSlider")
        self.font_slider.setRange(75, 175)
        self.font_slider.setSingleStep(5)
        self.font_slider.setValue(round(chat_font_scale * 100))
        self.font_label = QLabel(f"{self.font_slider.value()}%")
        self.font_label.setObjectName("SettingsHint")
        self.font_slider.valueChanged.connect(
            lambda v: self.font_label.setText(f"{v}%")
        )
        font_row = QHBoxLayout()
        font_row.addWidget(self.font_slider, stretch=1)
        font_row.addWidget(self.font_label)

        self.reset_layout_btn = QPushButton("Reset layout")
        self.reset_layout_btn.setToolTip("Conversation glass only; docks closed.")
        self.reset_layout_btn.clicked.connect(self._run_reset_layout)

        models_cfg = config.get("models") or {}
        installed, models_up = self._load_installed_models(config, list_models)
        self.fast_model = self._model_combo(
            str(models_cfg.get("fast") or ""), installed
        )
        self.fast_model.setAccessibleName("Chat")
        self.research_model = self._model_combo(
            str(models_cfg.get("research") or ""), installed
        )
        self.research_model.setAccessibleName("Research")
        self.vision_model = self._model_combo(
            str(models_cfg.get("vision") or ""), installed
        )
        self.vision_model.setAccessibleName("Vision fallback")
        self._models_note = QLabel(
            "The model server is not reachable. Showing the configured names."
            if not models_up
            else "Next reply uses the new tag. Restart to pin it from boot."
        )
        self._models_note.setObjectName("SettingsHint")
        self._models_note.setWordWrap(True)
        self._models_note.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )

        win_form.addRow(self.always_on_top)
        win_form.addRow(self.close_to_tray)
        win_form.addRow(self.avatar_headroom)
        win_form.addRow(self.away_rest)
        win_form.addRow("After", self.away_rest_min)
        win_form.addRow(self.expand_thinking)
        win_form.addRow("Interface scale", self.ui_scale)
        win_form.addRow("Chat text size", font_row)
        win_form.addRow(self.reset_layout_btn)
        models_h = QLabel("Models")
        models_h.setObjectName("SettingsSection")
        win_form.addRow(models_h)
        win_form.addRow("Chat", self.fast_model)
        win_form.addRow("Research", self.research_model)
        win_form.addRow("Vision fallback", self.vision_model)
        win_form.addRow(self._models_note)

        pictures_h = QLabel("Pictures")
        pictures_h.setObjectName("SettingsSection")
        self.image_backend = QComboBox()
        self.image_backend.addItem(
            "Built-in (FLUX.2 klein 4B, local)", "sdcpp"
        )
        self.image_backend.addItem(
            "ComfyUI (if you already have it)", "comfy"
        )
        self.image_backend.setAccessibleName("Picture backend")
        current_backend = "sdcpp"
        try:
            from arelis.tools.sdcpp import resolve_backend

            image_cfg = (config.get("tools") or {}).get("image") or {}
            current_backend = resolve_backend(
                str((image_cfg or {}).get("backend") or "sdcpp")
            )
        except Exception:
            # A bad config value must not keep Settings from opening.
            current_backend = "sdcpp"
        index = self.image_backend.findData(current_backend)
        if index >= 0:
            self.image_backend.setCurrentIndex(index)
        self._image_backend_note = QLabel(
            "Pictures use the built-in tool by default. Chat pauses while a "
            "picture is made, then starts again. Choose ComfyUI only if you "
            "already run it."
        )
        self._image_backend_note.setObjectName("SettingsHint")
        self._image_backend_note.setWordWrap(True)
        win_form.addRow(pictures_h)
        win_form.addRow("Pictures", self.image_backend)
        win_form.addRow(self._image_backend_note)
        window_scroll = QScrollArea()
        window_scroll.setObjectName("SettingsWindowScroll")
        window_scroll.setWidgetResizable(True)
        window_scroll.setFrameShape(QFrame.Shape.NoFrame)
        window_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        window_scroll.setWidget(window)
        win_viewport = window_scroll.viewport()
        win_viewport.setObjectName("SettingsWindowViewport")
        win_viewport.setAutoFillBackground(False)
        self.window_scroll = window_scroll
        tabs.addTab(window_scroll, "window")

        # --- Allow ---
        allow_tab = QWidget()
        allow_tab.setObjectName("SettingsTabBody")
        allow_tab.setAccessibleName("allow")
        allow_l = QVBoxLayout(allow_tab)
        allow_l.setContentsMargins(*space_box("inset", "plate", "inset", "inset"))
        allow_l.setSpacing(SPACE["inset"])
        agent = config.get("agent") or {}

        def _allow_hint(text: str) -> QLabel:
            lab = QLabel(text)
            lab.setObjectName("SettingsHint")
            lab.setWordWrap(True)
            lab.setSizePolicy(
                QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
            )
            return lab

        def _allow_section(title: str) -> QLabel:
            lab = QLabel(title)
            lab.setObjectName("SettingsSection")
            return lab

        self.ask_is_grant = QCheckBox("the ask is the grant")
        self.ask_is_grant.setChecked(bool(agent.get("ask_is_grant", True)))
        self._allow_grant_blurb = _allow_hint("")
        allow_l.addWidget(self.ask_is_grant)
        allow_l.addWidget(self._allow_grant_blurb)

        self._allow_ask_all = QPushButton("ask me everything")
        self._allow_ask_all.setObjectName("SettingsField")
        self._allow_ask_all.setToolTip(
            "Every checked class shows Allow, even a job you named."
        )
        self._allow_ask_all.clicked.connect(self._preset_allow_everything)
        self._allow_trust_local = QPushButton("never ask about local work")
        self._allow_trust_local.setObjectName("SettingsField")
        self._allow_trust_local.setToolTip(
            "Never pause for files, pictures, her window, or seeing. "
            "Mail and programs still can."
        )
        self._allow_trust_local.clicked.connect(self._preset_allow_trust_local)
        preset_row = QHBoxLayout()
        preset_row.addWidget(self._allow_ask_all)
        preset_row.addWidget(self._allow_trust_local)
        preset_row.addStretch(1)
        allow_l.addLayout(preset_row)

        self._allow_local_h = _allow_section("On her own")
        self._allow_local_blurb = _allow_hint("")
        allow_l.addWidget(self._allow_local_h)
        allow_l.addWidget(self._allow_local_blurb)
        self.confirm_writes = QCheckBox("files, memory, calendar")
        self.confirm_writes.setChecked(bool(agent.get("confirm_writes", True)))
        self.confirm_writes.setToolTip(
            "Save, remember, calendar. Deletes always pause."
        )
        self.confirm_image = QCheckBox("pictures")
        self.confirm_image.setChecked(bool(agent.get("confirm_image", True)))
        self.confirm_image.setToolTip("Pictures she makes.")
        self.confirm_browser = QCheckBox("her window, when she offers it")
        self.confirm_browser.setChecked(bool(agent.get("confirm_browser", True)))
        self.confirm_browser.setToolTip(
            "When she offers her window. Pay still pauses when this is on."
        )
        self.confirm_desktop = QCheckBox("the desk, when she offers it")
        self.confirm_desktop.setChecked(bool(agent.get("confirm_desktop", True)))
        self.confirm_desktop.setToolTip(
            "When she offers to drive your Windows session. "
            "Delete, Pay, and Windows permission prompts still ask first when this is on."
        )
        self.confirm_vision = QCheckBox("seeing images and the screen")
        self.confirm_vision.setChecked(bool(agent.get("confirm_vision", True)))
        self.confirm_vision.setToolTip("Looking at an image or the screen.")
        for gate in (
            self.confirm_writes,
            self.confirm_image,
            self.confirm_browser,
            self.confirm_desktop,
            self.confirm_vision,
        ):
            allow_l.addWidget(gate)

        self._allow_always_h = _allow_section("Even when you named it")
        self._allow_always_blurb = _allow_hint(
            "Naming the job is never enough for these. Mail and texts always "
            "ask. Uncheck programs to never ask."
        )
        allow_l.addWidget(self._allow_always_h)
        allow_l.addWidget(self._allow_always_blurb)
        self.confirm_send = QCheckBox("mail and texts")
        self.confirm_send.setChecked(True)
        self.confirm_send.setEnabled(False)
        self.confirm_send.setToolTip(
            "Every mail and text always asks. This cannot be turned off.\n"
            "Filament (testing) is exempt."
        )
        self.confirm_run = QCheckBox("programs in the project")
        self.confirm_run.setChecked(bool(agent.get("confirm_run", True)))
        self.confirm_run.setToolTip(
            "Running a project program still needs Allow when this is on."
        )
        allow_l.addWidget(self.confirm_send)
        allow_l.addWidget(self.confirm_run)
        self.ask_is_grant.toggled.connect(self._sync_allow_copy)
        self._sync_allow_copy()
        allow_l.addStretch(1)
        tabs.addTab(allow_tab, "allow")

        # --- Notify ---
        # The page used to be a manual: listen URL, four pair buttons, two
        # build-script paragraphs, then mail. That stack was taller than the
        # dialog, so the layout crushed the QR and the URL plate painted over
        # the bottom of the code. A person pairing a phone needs the code,
        # the notice choices, and mail. The rest stays behind one disclosure,
        # and the page scrolls instead of clipping.
        notify = QWidget()
        notify.setObjectName("SettingsTabBody")
        notify.setAccessibleName("notify")
        notify.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        notify_l = QVBoxLayout(notify)
        notify_l.setContentsMargins(*space_box("plate", "plate", "plate", "inset"))
        notify_l.setSpacing(SPACE["gap"])
        notify_l.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)

        phone_h = QLabel("Phone")
        phone_h.setObjectName("SettingsSection")
        phone_blurb = QLabel("Scan with the Arelis app. Same Wi-Fi.")
        phone_blurb.setObjectName("SettingsHint")
        phone_blurb.setWordWrap(True)
        notify_l.addWidget(phone_h)
        notify_l.addWidget(phone_blurb)

        self.pair_qr = QLabel()
        self.pair_qr.setObjectName("SettingsPairQr")
        self.pair_qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pair_qr.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        self.pair_qr.setScaledContents(False)
        qr_row = QHBoxLayout()
        qr_row.addStretch(1)
        qr_row.addWidget(self.pair_qr)
        qr_row.addStretch(1)
        qr_row.setContentsMargins(0, SPACE["gap"], 0, SPACE["gap"])
        notify_l.addLayout(qr_row)

        self.pair_status = QLabel("")
        self.pair_status.setObjectName("SettingsHint")
        self.pair_status.setWordWrap(True)
        self.pair_status.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        notify_l.addWidget(self.pair_status)

        self.make_token_btn = QPushButton("Create a pairing code")
        self.make_token_btn.clicked.connect(self._create_ingest_token)
        notify_l.addWidget(self.make_token_btn, alignment=Qt.AlignmentFlag.AlignLeft)

        self.install_block = QWidget()
        install_l = QVBoxLayout(self.install_block)
        install_l.setContentsMargins(0, SPACE["gap"], 0, 0)
        install_l.setSpacing(SPACE["gap"])
        get_app_h = QLabel("Install the app")
        get_app_h.setObjectName("SettingsSection")
        self.install_blurb = QLabel("")
        self.install_blurb.setObjectName("SettingsHint")
        self.install_blurb.setWordWrap(True)
        self.install_qr = QLabel()
        self.install_qr.setObjectName("SettingsInstallQr")
        self.install_qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.install_qr.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        self.install_qr.setScaledContents(False)
        install_qr_row = QHBoxLayout()
        install_qr_row.addStretch(1)
        install_qr_row.addWidget(self.install_qr)
        install_qr_row.addStretch(1)
        install_l.addWidget(get_app_h)
        install_l.addWidget(self.install_blurb)
        install_l.addLayout(install_qr_row)
        self.install_block.hide()
        notify_l.addWidget(self.install_block)

        self.pair_more_btn = QToolButton()
        self.pair_more_btn.setObjectName("SettingsDisclosure")
        self.pair_more_btn.setText("If the scan doesn't work")
        self.pair_more_btn.setCheckable(True)
        self.pair_more_btn.setChecked(False)
        self.pair_more_btn.setAutoRaise(True)
        self.pair_more_btn.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.pair_more_btn.setArrowType(Qt.ArrowType.RightArrow)
        self.pair_more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pair_more_btn.toggled.connect(self._toggle_pair_more)
        notify_l.addWidget(
            self.pair_more_btn, alignment=Qt.AlignmentFlag.AlignLeft
        )

        self.pair_more = QWidget()
        more_l = QVBoxLayout(self.pair_more)
        more_l.setContentsMargins(0, 0, 0, 0)
        more_l.setSpacing(SPACE["gap"])
        self.notify_url = QLabel(self._notify_url_text(config))
        self.notify_url.setObjectName("SettingsNotifyUrl")
        self.notify_url.setWordWrap(True)
        self.notify_url.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        more_l.addWidget(self.notify_url)
        copy_url = QPushButton("Copy link")
        copy_url.clicked.connect(lambda: self._copy_notify_url(config))
        copy_pair = QPushButton("Copy for the phone")
        copy_pair.setToolTip("On the phone, tap Paste instead of Scan.")
        copy_pair.clicked.connect(self._copy_pairing_text)
        refresh_qr = QPushButton("New code")
        refresh_qr.clicked.connect(
            lambda: self._refresh_pairing_qr(config, rotate=True)
        )
        pair_btns = QHBoxLayout()
        pair_btns.setSpacing(8)
        pair_btns.addWidget(refresh_qr)
        pair_btns.addWidget(copy_url)
        pair_btns.addWidget(copy_pair)
        pair_btns.addStretch(1)
        more_l.addLayout(pair_btns)
        self.companion_status = QLabel("")
        self.companion_status.setObjectName("SettingsHint")
        self.companion_status.setWordWrap(True)
        more_l.addWidget(self.companion_status)
        copy_install = QPushButton("Copy install link")
        copy_install.setToolTip("Opens in the phone's browser, not the scanner.")
        copy_install.clicked.connect(self._copy_install_url)
        self.fetch_gemma_btn = QPushButton("Download offline copy")
        self.fetch_gemma_btn.setToolTip(
            "Saves a large copy on this PC so the phone can take it from here."
        )
        self.fetch_gemma_btn.clicked.connect(self._fetch_gemma_for_phones)
        install_btns = QHBoxLayout()
        install_btns.setSpacing(8)
        install_btns.addWidget(copy_install)
        install_btns.addWidget(self.fetch_gemma_btn)
        install_btns.addStretch(1)
        more_l.addLayout(install_btns)
        self.pair_more.hide()
        notify_l.addWidget(self.pair_more)

        notices_h = QLabel("Notices")
        notices_h.setObjectName("SettingsSection")
        notify_l.addWidget(notices_h)
        channel_grid = QGridLayout()
        channel_grid.setContentsMargins(0, 0, 0, 0)
        channel_grid.setHorizontalSpacing(16)
        channel_grid.setVerticalSpacing(6)
        channel_grid.setColumnStretch(1, 1)
        labels = {
            "sms": "Texts",
            "calendar": "Calendar",
            "email": "Mail",
            "job": "Jobs",
            "task": "Tasks",
            "remind": "Reminders",
            "allow": "Permission",
        }
        current = load_channels(config)
        self._notify_channels: dict[str, QComboBox] = {}
        for row, key in enumerate(CHANNELS):
            name = QLabel(labels.get(key, key))
            name.setObjectName("SettingsFieldLabel")
            combo = _PageCombo()
            combo.setObjectName("SettingsField")
            polish_combo_popup(combo, compact=True)
            combo.addItem("Off", "off")
            combo.addItem("Show", "visual")
            combo.addItem("Show and speak", "voice")
            self._select_by_data(combo, current.get(key, "visual"))
            channel_grid.addWidget(
                name, row, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
            channel_grid.addWidget(combo, row, 1)
            self._notify_channels[key] = combo
        notify_l.addLayout(channel_grid)

        mail_h = QLabel("Mail")
        mail_h.setObjectName("SettingsSection")
        notify_l.addWidget(mail_h)
        self.mail_address = QLineEdit()
        self.mail_address.setObjectName("SettingsField")
        self.mail_address.setPlaceholderText("you@example.com")
        self.mail_password = QLineEdit()
        self.mail_password.setObjectName("SettingsField")
        self.mail_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.mail_password.setPlaceholderText("app password")
        try:
            from arelis.mail import load_account

            account = load_account()
        except Exception:
            # mail account load failed, skip prefill
            account = None
        if account is not None:
            self.mail_address.setText(account.address)
            self.mail_password.setPlaceholderText("saved: type to replace")
        mail_form = QFormLayout()
        mail_form.addRow("Address", self.mail_address)
        mail_form.addRow("App password", self.mail_password)
        notify_l.addLayout(mail_form)

        notify_l.addStretch(1)
        notify_scroll = QScrollArea()
        notify_scroll.setObjectName("SettingsNotifyScroll")
        notify_scroll.setWidgetResizable(True)
        notify_scroll.setFrameShape(QFrame.Shape.NoFrame)
        notify_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        notify_scroll.setWidget(notify)
        viewport = notify_scroll.viewport()
        viewport.setObjectName("SettingsNotifyViewport")
        viewport.setAutoFillBackground(False)
        self.notify_scroll = notify_scroll
        tabs.addTab(notify_scroll, "notify")
        self._pairing_text = ""
        self._install_url = ""
        self._gemma_thread: QThread | None = None
        self._refresh_pairing_qr(config, rotate=False)

        # --- Roots (projects Arelis may read/write) ---
        roots_tab = QWidget()
        roots_tab.setObjectName("SettingsTabBody")
        roots_tab.setAccessibleName("folders")
        roots_l = QVBoxLayout(roots_tab)
        roots_l.setContentsMargins(*space_box("inset", "plate", "inset", "inset"))
        roots_l.setSpacing(SPACE["gap"])
        roots_hint = QLabel(
            "Folders Arelis may read and write. "
            "When Arelis first opens, it asks you to choose the folder it may work in. "
            "Add a folder below. "
            "Changing a file still asks you first. A read-only folder cannot be changed."
        )
        roots_hint.setObjectName("SettingsHint")
        roots_hint.setWordWrap(True)
        roots_l.addWidget(roots_hint)

        self.roots_list = QListWidget()
        self.roots_list.setObjectName("SettingsList")
        self.roots_list.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if self._fusion_style is not None:
            self.roots_list.setStyle(self._fusion_style)
        self.roots_list.currentRowChanged.connect(self._on_root_selected)
        roots_l.addWidget(self.roots_list, stretch=1)

        root_form = QFormLayout()
        root_form.setSpacing(8)
        self.root_name = QLineEdit()
        self.root_name.setObjectName("SettingsField")
        self.root_name.setPlaceholderText("arelis")
        path_row = QHBoxLayout()
        self.root_path = QLineEdit()
        self.root_path.setObjectName("SettingsField")
        self.root_path.setPlaceholderText("your folder")
        browse_btn = QPushButton("Browse")
        browse_btn.clicked.connect(self._browse_root_path)
        path_row.addWidget(self.root_path, stretch=1)
        path_row.addWidget(browse_btn)
        self.root_read_only = QCheckBox("Read-only")
        root_form.addRow("Name", self.root_name)
        root_form.addRow("Folder", path_row)
        root_form.addRow(self.root_read_only)
        roots_l.addLayout(root_form)

        root_btns = QHBoxLayout()
        add_btn = QPushButton("Add")
        update_btn = QPushButton("Update")
        remove_btn = QPushButton("Remove")
        add_btn.clicked.connect(self._add_root)
        update_btn.clicked.connect(self._update_root)
        remove_btn.clicked.connect(self._remove_root)
        root_btns.addWidget(add_btn)
        root_btns.addWidget(update_btn)
        root_btns.addWidget(remove_btn)
        root_btns.addStretch(1)
        roots_l.addLayout(root_btns)
        self._refresh_roots_list()
        tabs.addTab(roots_tab, "folders")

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

    @staticmethod
    def _load_installed_models(
        config: dict[str, Any],
        list_models: Callable[[], list[str]] | None,
    ) -> tuple[list[str], bool]:
        if list_models is None:
            return [], False
        try:
            raw = list_models() or []
        except Exception:
            # model listing failed, treat as unavailable
            return [], False
        names = [str(tag).strip() for tag in raw if str(tag).strip()]
        return names, True

    def _model_combo(self, current: str, installed: list[str]) -> QComboBox:
        combo = _PageCombo()
        combo.setObjectName("SettingsField")
        polish_combo_popup(combo)
        seen: set[str] = set()
        want = (current or "").strip()
        tags: list[str] = []
        if want:
            tags.append(want)
        for tag in installed:
            if tag not in seen and tag != want:
                tags.append(tag)
            seen.add(tag)
        if want:
            seen.add(want)
        if not tags:
            combo.addItem("(none)", "")
        else:
            for tag in tags:
                combo.addItem(tag, tag)
        if want:
            idx = combo.findData(want)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        return combo

    @staticmethod
    def _select_by_data(combo: QComboBox, value: str) -> None:
        if not value:
            combo.setCurrentIndex(0)
            return
        needle = value.strip().lower()
        for i in range(combo.count()):
            data = str(combo.itemData(i) or "")
            if data and needle in data.lower():
                combo.setCurrentIndex(i)
                return
            if data and data.lower() == needle:
                combo.setCurrentIndex(i)
                return
        # Persist a custom hint even if the device is unplugged.
        combo.addItem(value, value)
        combo.setCurrentIndex(combo.count() - 1)

    @staticmethod
    def _notify_urls(config: dict[str, Any]) -> tuple[str, str]:
        sms_cfg = (config.get("tools") or {}).get("sms") or {}
        inbound = sms_cfg.get("inbound") or {}
        ingest = inbound.get("ingest") or {}
        port = int(ingest.get("port") or 8765)
        host = str(ingest.get("host") or "0.0.0.0")
        # The port actually being served wins over the configured one. This URL
        # gets copied into a phone, and if another account on this PC already
        # holds 8765 then the configured number would point the phone at their
        # Arelis. Loopback refusals are immediate, so the scan is not a stall.
        urls = format_ingest_listen_urls(
            find_my_ingest_port(config) or port, host=host
        )
        primary = urls.split(",")[0].strip() if urls else urls
        return urls, primary

    def _notify_url_text(self, config: dict[str, Any]) -> str:
        urls, _ = self._notify_urls(config)
        return urls or "(no listen address)"

    def _create_ingest_token(self) -> None:
        try:
            from arelis.presence.inbound_runtime import create_pairing_code

            parent = self.parent()
            bus = getattr(parent, "bus", None)
            loop = getattr(parent, "loop", None)
            runtime = getattr(parent, "inbound_runtime", None)
            config = getattr(parent, "config", None) or self._settings_config
            if bus is not None and loop is not None:
                runtime = create_pairing_code(bus, loop, config, runtime)
                if parent is not None:
                    parent.inbound_runtime = runtime
                    parent.sms_ingest = runtime.ingest
                    if hasattr(parent, "_turn_busy"):
                        from arelis.ui.mobile_host import bind_mobile_hub

                        bind_mobile_hub(parent)
            else:
                import secrets

                from arelis.sms_ingest import save_ingest_token

                save_ingest_token(secrets.token_urlsafe(24))
        except Exception as exc:
            log.exception("Could not create ingest pairing token: %s", exc)
            self.pair_status.setText(tr("Couldn't make a pairing code. Try again."))
            return
        self._refresh_pairing_qr(self._settings_config, rotate=False)
        self.pair_status.setText("Pairing code ready. Scan it with the Arelis app.")

    def _copy_notify_url(self, config: dict[str, Any]) -> None:
        _, primary = self._notify_urls(config)
        if not primary:
            return
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(primary)
        self.pair_status.setText("Copied the link.")

    def _copy_pairing_text(self) -> None:
        if not self._pairing_text:
            self.pair_status.setText("No pairing ticket yet.")
            return
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(self._pairing_text)
        self.pair_status.setText("Copied. On the phone, tap Paste instead of Scan.")

    def _set_pair_qr(self, pixmap) -> None:
        self.pair_qr.setPixmap(pixmap)
        self.pair_qr.setContentsMargins(0, 0, 0, 0)
        self.pair_qr.setFixedSize(pixmap.size())

    def _refresh_pairing_qr(self, config: dict[str, Any], *, rotate: bool = False) -> None:
        token = load_ingest_token()
        if not token:
            self._pairing_text = ""
            self.pair_qr.clear()
            self.pair_qr.setFixedSize(0, 0)
            self.make_token_btn.setVisible(True)
            self.pair_status.setText("No pairing code yet.")
            self._refresh_companion_panel(None, "")
            return
        _, primary = self._notify_urls(config)
        port = find_my_ingest_port(config)
        if port is None:
            tail = primary.rsplit(":", 1)[-1] if primary else ""
            if tail.isdigit():
                port = int(tail)
            else:
                sms_cfg = (config.get("tools") or {}).get("sms") or {}
                ingest = (sms_cfg.get("inbound") or {}).get("ingest") or {}
                port = int(ingest.get("port") or 8765)
        try:
            ticket = make_ticket(token, int(port), rotate=rotate)
        except Exception as exc:
            self._pairing_text = ""
            self.pair_qr.clear()
            self.pair_qr.setFixedSize(0, 0)
            self.make_token_btn.setVisible(True)
            self.pair_status.setText(f"Could not build a pairing code: {exc}")
            self._refresh_companion_panel(None, primary)
            return
        self._pairing_text = ticket.as_text()
        companion = load_companion()
        self.make_token_btn.setVisible(False)
        if companion and companion.get("device_key"):
            self.pair_status.setText("Phone is paired.")
        else:
            self.pair_status.setText("Not paired yet.")
        try:
            from arelis.ui.qr_image import pairing_pixmap

            self._set_pair_qr(
                pairing_pixmap(self._pairing_text, scale=4, pad=16, max_side=232)
            )
        except Exception:
            # QR generation failed, user can copy text instead
            self.pair_qr.clear()
            self.pair_qr.setFixedSize(0, 0)
            self.pair_status.setText("Could not draw the code. Open the scan help and copy it.")
        self._refresh_companion_panel(ticket, primary)

    def _toggle_pair_more(self, open_: bool) -> None:
        self.pair_more.setVisible(open_)
        self.pair_more_btn.setArrowType(
            Qt.ArrowType.DownArrow if open_ else Qt.ArrowType.RightArrow
        )

    def _refresh_companion_panel(self, ticket, primary: str) -> None:
        from arelis.companion_pack import install_page_url
        from arelis.companion_pack import status as companion_status

        current = companion_status()
        self._install_url = ""
        self.install_qr.clear()
        self.install_qr.setFixedSize(0, 0)
        self.install_block.hide()
        if current.apk is None:
            line = "The phone app isn't on this computer."
            self.install_blurb.setText(line)
            self.companion_status.setText(line)
            return
        ready = f"App {current.apk.version_name} is on this computer."
        if current.gemma is None:
            ready += " Offline copy isn't saved here yet."
        else:
            ready += " Offline copy is saved here."
        self.companion_status.setText(ready)
        if not ticket or not primary:
            self.install_blurb.setText("Create a pairing code to get an install link.")
            return
        self._install_url = install_page_url(primary, ticket.pair)
        self.install_blurb.setText("Scan this with the phone camera.")
        try:
            from arelis.ui.qr_image import pairing_pixmap

            pixmap = pairing_pixmap(self._install_url, scale=4, pad=16, max_side=232)
            self.install_qr.setPixmap(pixmap)
            self.install_qr.setContentsMargins(0, 0, 0, 0)
            self.install_qr.setFixedSize(pixmap.size())
            self.install_block.show()
        except Exception:
            # QR generation failed, hide install QR
            self.install_qr.clear()
            self.install_qr.setFixedSize(0, 0)
            self.install_block.hide()

    def _copy_install_url(self) -> None:
        if not self._install_url:
            self.companion_status.setText(
                "No install link yet. The app has to be on this computer, "
                "and you need a pairing code."
            )
            return
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(self._install_url)
        self.companion_status.setText("Copied the install link.")

    def _fetch_gemma_for_phones(self) -> None:
        if self._gemma_thread is not None and self._gemma_thread.isRunning():
            return
        from arelis.companion_pack import fetch_gemma, gemma_ready

        if gemma_ready():
            self.companion_status.setText("Offline copy is already saved on this PC.")
            return
        self.fetch_gemma_btn.setEnabled(False)
        self.companion_status.setText("Downloading the offline copy…")

        class _Fetch(QThread):
            # Byte counts from Content-Length. The offline copy is about
            # 2.6 GB, past a 32-bit int. "qint64" is the Qt type name PySide
            # accepts here. There is no qint64 object to import.
            progressed = Signal("qint64", "qint64")
            finished_with = Signal(object)

            def run(self) -> None:  # pragma: no cover - UI thread
                try:
                    path = fetch_gemma(
                        progress=lambda got, total: self.progressed.emit(got, total)
                    )
                    self.finished_with.emit(path)
                except Exception as exc:
                    self.finished_with.emit(exc)

        thread = _Fetch(self)
        self._gemma_thread = thread

        def on_progress(got: int, total: int) -> None:
            if total > 0:
                pct = (got * 100) // total
                if pct < 0:
                    pct = 0
                elif pct > 100:
                    pct = 100
                self.companion_status.setText(
                    f"Downloading the offline copy… {pct}%"
                )
            else:
                # No bar on this row. A missing or zero total stays a size,
                # not a percent, which is the indeterminate case.
                mb = got / 1_000_000
                self.companion_status.setText(
                    f"Downloading the offline copy… {mb:.0f} MB"
                )

        def on_done(result: object) -> None:
            self.fetch_gemma_btn.setEnabled(True)
            if isinstance(result, Exception):
                self.companion_status.setText(
                    f"Could not download the offline copy: {result}"
                )
                return
            from arelis.sms_pairing import make_ticket

            token = load_ingest_token()
            _, primary = self._notify_urls(self._settings_config)
            ticket = None
            if token and self._pairing_text:
                try:
                    port = int(primary.rsplit(":", 1)[-1]) if primary else 8765
                    ticket = make_ticket(token, port, rotate=False)
                except Exception:
                    # ticket creation failed, skip panel refresh
                    ticket = None
            self._refresh_companion_panel(ticket, primary)
            self.companion_status.setText("Offline copy is saved on this PC.")

        thread.progressed.connect(on_progress)
        thread.finished_with.connect(on_done)
        thread.start()


    def _run_test_mic(self) -> None:
        if self._on_test_mic is None:
            self.test_status.setText("Microphone test unavailable.")
            return
        try:
            msg = self._on_test_mic() or "Microphone OK."
        except Exception as exc:
            msg = f"The microphone test did not run. {plain_reason(exc)}"
        self.test_status.setText(msg)

    def _run_test_speak(self) -> None:
        if self._on_test_speak is None:
            self.test_status.setText("Speak test unavailable.")
            return
        try:
            self._on_test_speak()
            self.test_status.setText("Speaking a short test…")
        except Exception as exc:
            self.test_status.setText(
                f"The speech test did not run. {plain_reason(exc)}"
            )

    def _voice_wanted(self) -> tuple[bool, bool]:
        master = self.voice_enabled.isChecked()
        return (
            master and self.stt_enabled.isChecked(),
            master and self.tts_enabled.isChecked(),
        )

    def _guard_voice_toggle(self, checked: bool) -> None:
        from arelis.ui.voice_host import VOICE_BLOCK, voice_settings_plan

        listen_wanted, speak_wanted = self._voice_wanted()
        plan = voice_settings_plan(
            listen_wanted=listen_wanted,
            listen_live=self._listen_live,
            speak_wanted=speak_wanted,
            speak_live=self._speak_live,
        )
        if plan.action != VOICE_BLOCK:
            if listen_wanted == self._listen_live and speak_wanted == self._speak_live:
                self._voice_restart_ok = False
            return
        if self._ask_voice_restart(plan):
            self._voice_restart_ok = True
            return
        box = self.sender()
        if box is None:
            return
        box.blockSignals(True)
        box.setChecked(not bool(checked))
        box.blockSignals(False)

    def _ask_voice_restart(self, plan: Any) -> bool:
        if self._confirm_voice_restart is not None:
            return bool(self._confirm_voice_restart(plan))
        from arelis.ui.dialog import confirm

        return confirm(
            self,
            plan.heading,
            plan.message,
            confirm_text=plan.confirm_text,
            cancel_text=plan.cancel_text,
        )

    def _run_reset_layout(self) -> None:
        if self._on_reset_layout is not None:
            self._on_reset_layout()
            self.test_status.setText("Layout reset.")

    @staticmethod
    def _load_roots(config: dict[str, Any]) -> list[dict[str, Any]]:
        workspace = config.get("workspace") or {}
        named = workspace.get("named_roots")
        if isinstance(named, list) and named:
            out: list[dict[str, Any]] = []
            for item in named:
                if not isinstance(item, dict):
                    continue
                out.append(
                    {
                        "name": str(item.get("name") or "").strip(),
                        "path": str(item.get("path") or "").strip(),
                        "read_only": bool(item.get("read_only", False)),
                    }
                )
            return out
        flat = workspace.get("roots") or ["."]
        loaded: list[dict[str, Any]] = []
        for item in flat:
            if isinstance(item, dict):
                loaded.append(
                    {
                        "name": str(item.get("name") or Path(str(item.get("path") or ".")).name),
                        "path": str(item.get("path") or ".").strip(),
                        "read_only": bool(item.get("read_only", False)),
                    }
                )
            else:
                p = str(item)
                loaded.append(
                    {"name": Path(p).name or "root", "path": p, "read_only": False}
                )
        return loaded or [{"name": "root", "path": ".", "read_only": False}]

    def _root_label(self, entry: dict[str, Any]) -> str:
        ro = " [read-only]" if entry.get("read_only") else ""
        shown = ui_display_path(str(entry.get("path") or "")) or "?"
        return f"{entry.get('name') or '?'}, {shown}{ro}"

    def _editor_path(self, stored: str) -> str:
        """Short form when saving it back lands on the same folder."""
        shown = ui_display_path(stored)
        try:
            if Path(expand_displayed_home(shown)).resolve() == Path(stored).resolve():
                return shown
        except OSError:
            return stored
        return stored

    def _refresh_roots_list(self) -> None:
        self.roots_list.blockSignals(True)
        self.roots_list.clear()
        for entry in self._roots:
            self.roots_list.addItem(self._root_label(entry))
        self.roots_list.blockSignals(False)

    def _on_root_selected(self, row: int) -> None:
        if row < 0 or row >= len(self._roots):
            return
        entry = self._roots[row]
        self.root_name.setText(str(entry.get("name") or ""))
        self.root_path.setText(self._editor_path(str(entry.get("path") or "")))
        self.root_read_only.setChecked(bool(entry.get("read_only")))

    def _browse_root_path(self) -> None:
        start = self.root_path.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Choose a folder", start)
        if chosen:
            self.root_path.setText(self._editor_path(chosen))

    def _draft_root(self) -> dict[str, Any] | None:
        name = self.root_name.text().strip()
        path = expand_displayed_home(self.root_path.text().strip())
        if not name or not path:
            self.test_status.setText("Root needs a name and a path.")
            return None
        return {
            "name": name,
            "path": path,
            "read_only": self.root_read_only.isChecked(),
        }

    def _add_root(self) -> None:
        entry = self._draft_root()
        if entry is None:
            return
        if any(r["name"] == entry["name"] for r in self._roots):
            self.test_status.setText(f"Root name `{entry['name']}` already exists.")
            return
        self._roots.append(entry)
        self._refresh_roots_list()
        self.roots_list.setCurrentRow(len(self._roots) - 1)
        self.test_status.setText(f"Added root `{entry['name']}`.")

    def _update_root(self) -> None:
        row = self.roots_list.currentRow()
        if row < 0 or row >= len(self._roots):
            self.test_status.setText("Select a root to update.")
            return
        entry = self._draft_root()
        if entry is None:
            return
        for i, other in enumerate(self._roots):
            if i != row and other["name"] == entry["name"]:
                self.test_status.setText(f"Root name `{entry['name']}` already exists.")
                return
        self._roots[row] = entry
        self._refresh_roots_list()
        self.roots_list.setCurrentRow(row)
        self.test_status.setText(f"Updated root `{entry['name']}`.")

    def _remove_root(self) -> None:
        row = self.roots_list.currentRow()
        if row < 0 or row >= len(self._roots):
            self.test_status.setText("Select a root to remove.")
            return
        if len(self._roots) <= 1:
            self.test_status.setText("Keep at least one workspace root.")
            return
        removed = self._roots.pop(row)
        self._refresh_roots_list()
        self.root_name.clear()
        self.root_path.clear()
        self.root_read_only.setChecked(False)
        self.test_status.setText(f"Removed root `{removed.get('name')}`.")

    def _sync_allow_copy(self) -> None:
        """Headings follow the grant so the page describes the live gate."""
        from arelis.ui.theme import active_theme

        grant = self.ask_is_grant.isChecked()
        if active_theme() == "filament":
            self.ask_is_grant.setToolTip(
                "filament: the spoken ask is the grant. "
                "Mail and texts go. Deletes, Pay, and programs still pause."
            )
            self._allow_grant_blurb.setText(
                "filament: saying it is the grant. Mail and texts "
                "go. Only deletes, Pay, and programs still pause."
            )
            self._allow_local_h.setText("On her own")
            self._allow_local_blurb.setText(
                "Pause if she does this without you naming it. Uncheck to never ask."
            )
            return
        if grant:
            self.ask_is_grant.setToolTip(tr(
                "When on, a job you already named does not open Allow, "
                "except mail, texts, deletes, Pay, and programs."
            ))
            self._allow_grant_blurb.setText(tr(
                "A job you named skips Allow for pictures, files, seeing, "
                "and her window. Mail, texts, deletes, Pay, and programs "
                "still pause."
            ))
            self._allow_local_h.setText(tr("On her own"))
            self._allow_local_blurb.setText(tr(
                "Pause if she does this without you naming it. Uncheck to never ask."
            ))
        else:
            self.ask_is_grant.setToolTip(tr(
                "Off: every checked class shows Allow, even a job you named."
            ))
            self._allow_grant_blurb.setText(tr(
                "Every checked class shows Allow, even a job you named."
            ))
            self._allow_local_h.setText(tr("Pause every time"))
            self._allow_local_blurb.setText(tr(
                "A checked class always shows Allow. Uncheck to never ask."
            ))

    def _preset_allow_everything(self) -> None:
        self.confirm_writes.setChecked(True)
        self.confirm_image.setChecked(True)
        self.confirm_browser.setChecked(True)
        self.confirm_desktop.setChecked(True)
        self.confirm_vision.setChecked(True)
        self.confirm_send.setChecked(True)
        self.confirm_run.setChecked(True)
        self.ask_is_grant.setChecked(False)
        self._sync_allow_copy()

    def _preset_allow_trust_local(self) -> None:
        self.confirm_writes.setChecked(False)
        self.confirm_image.setChecked(False)
        self.confirm_browser.setChecked(False)
        self.confirm_desktop.setChecked(False)
        self.confirm_vision.setChecked(False)
        self.confirm_send.setChecked(True)
        self.confirm_run.setChecked(True)
        self.ask_is_grant.setChecked(True)
        self._sync_allow_copy()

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
                "notifications": {
                    "channels": {
                        key: str(combo.currentData() or "visual")
                        for key, combo in self._notify_channels.items()
                    }
                }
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
