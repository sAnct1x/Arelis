"""Settings dialog Notify tab: pairing QR, companion pack, notices, mail."""
from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from arelis.i18n import tr
from arelis.notify.center import CHANNELS, load_channels
from arelis.presence.lock import find_my_ingest_port
from arelis.sms_ingest import format_ingest_listen_urls, load_ingest_token
from arelis.sms_pairing import load_companion, make_ticket
from arelis.ui.settings_dialog_media import _PageCombo
from arelis.ui.theme import SPACE, polish_combo_popup, space_box

log = logging.getLogger(__name__)


class _NotifyMixin:
    """Notify tab construction and pairing / companion handlers."""

    def _build_notify_tab(self: Any, tabs: QTabWidget, config: dict[str, Any]) -> None:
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
            name_lbl = QLabel(labels.get(key, key))
            name_lbl.setObjectName("SettingsFieldLabel")
            combo = _PageCombo()
            combo.setObjectName("SettingsField")
            polish_combo_popup(combo, compact=True)
            combo.addItem("Off", "off")
            combo.addItem("Show", "visual")
            combo.addItem("Show and speak", "voice")
            self._select_by_data(combo, current.get(key, "visual"))
            channel_grid.addWidget(
                name_lbl,
                row,
                0,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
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

    def _notify_url_text(self: Any, config: dict[str, Any]) -> str:
        urls, _ = self._notify_urls(config)
        return urls or "(no listen address)"

    def _create_ingest_token(self: Any) -> None:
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

    def _copy_notify_url(self: Any, config: dict[str, Any]) -> None:
        _, primary = self._notify_urls(config)
        if not primary:
            return
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(primary)
        self.pair_status.setText("Copied the link.")

    def _copy_pairing_text(self: Any) -> None:
        if not self._pairing_text:
            self.pair_status.setText("No pairing ticket yet.")
            return
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(self._pairing_text)
        self.pair_status.setText("Copied. On the phone, tap Paste instead of Scan.")

    def _set_pair_qr(self: Any, pixmap: Any) -> None:
        self.pair_qr.setPixmap(pixmap)
        self.pair_qr.setContentsMargins(0, 0, 0, 0)
        self.pair_qr.setFixedSize(pixmap.size())

    def _refresh_pairing_qr(self: Any, config: dict[str, Any], *, rotate: bool = False) -> None:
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

    def _toggle_pair_more(self: Any, open_: bool) -> None:
        self.pair_more.setVisible(open_)
        self.pair_more_btn.setArrowType(
            Qt.ArrowType.DownArrow if open_ else Qt.ArrowType.RightArrow
        )

    def _refresh_companion_panel(self: Any, ticket: Any, primary: str) -> None:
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

    def _copy_install_url(self: Any) -> None:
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

    def _fetch_gemma_for_phones(self: Any) -> None:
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
