"""Settings dialog widgets and Audio / Window tab builders."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QTabBar,
    QTabWidget,
    QWidget,
)

from arelis.core.failure_copy import plain_reason
from arelis.ui.audio import list_audio_input_names, list_audio_output_names
from arelis.ui.scale import (
    SCALE_PRESETS,
    nearest_scale_preset,
    scale_from_config,
    scale_preset_label,
)
from arelis.ui.theme import SPACE, polish_combo_popup, space_box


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


class _MediaWindowMixin:
    """Audio and Window tab construction and voice/model helpers."""

    def _build_audio_tab(
        self: Any,
        tabs: QTabWidget,
        config: dict[str, Any],
        *,
        listen_live: bool | None,
        speak_live: bool | None,
    ) -> None:
        voice = config.get("voice") or {}
        stt = voice.get("stt") or {}
        tts = voice.get("tts") or {}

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

    def _build_window_tab(
        self: Any,
        tabs: QTabWidget,
        config: dict[str, Any],
        *,
        always_on_top: bool,
        chat_font_scale: float,
        away_rest: bool,
        away_rest_min: int,
        list_models: Callable[[], list[str]] | None,
    ) -> None:
        presence = config.get("presence") or {}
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

        self.sanctuary_smoke = QCheckBox("Ambient rolling smoke in Filament")
        self.sanctuary_smoke.setChecked(
            bool((config.get("ui") or {}).get("sanctuary_smoke", False))
        )
        self.sanctuary_smoke.setToolTip(
            "Soft 2D fluid smoke around Arelis and the Filament tree. "
            "Off by default for a cleaner dark void and lower CPU usage. Takes effect immediately."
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
        win_form.addRow(self.sanctuary_smoke)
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

    def _model_combo(self: Any, current: str, installed: list[str]) -> QComboBox:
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

    def _run_test_mic(self: Any) -> None:
        if self._on_test_mic is None:
            self.test_status.setText("Microphone test unavailable.")
            return
        try:
            msg = self._on_test_mic() or "Microphone OK."
        except Exception as exc:
            msg = f"The microphone test did not run. {plain_reason(exc)}"
        self.test_status.setText(msg)

    def _run_test_speak(self: Any) -> None:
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

    def _voice_wanted(self: Any) -> tuple[bool, bool]:
        master = self.voice_enabled.isChecked()
        return (
            master and self.stt_enabled.isChecked(),
            master and self.tts_enabled.isChecked(),
        )

    def _guard_voice_toggle(self: Any, checked: bool) -> None:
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

    def _ask_voice_restart(self: Any, plan: Any) -> bool:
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

    def _run_reset_layout(self: Any) -> None:
        if self._on_reset_layout is not None:
            self._on_reset_layout()
            self.test_status.setText("Layout reset.")
