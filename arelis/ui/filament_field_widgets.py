"""Floating tile chip bar and detached Filament chat window."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from arelis.ui.filament_field_orbs import (
    _REALITY_BEAD,
    _RESTACK_TICKS,
    CAPTURE_CHAT_ENV,
    FLOATS,
    FREE_FLOATS,
    _alog,
)

if TYPE_CHECKING:
    from arelis.ui.filament_field import FilamentField


class FilamentFloatBar(QObject):
    """Gold words on the current. Click opens a plate. Not a menu target."""

    opened = Signal(str)
    hands_toggled = Signal(bool)

    def __init__(self, field: FilamentField, host: QWidget) -> None:
        super().__init__(host)
        self._field = field
        self._host = host
        self._open: set[str] = set()
        self._skip: set[str] = set()
        # place() runs on every atmosphere tick. Only the positions move per tick;
        # parent, visibility, stacking and chip size change on events, so those
        # Qt calls (raise_ restacks and repaints, adjustSize re-polishes) run
        # only when this signature changes, plus a stacking refresh now and then
        # in case another widget was raised over the floats.
        self._placed_sig: tuple | None = None
        self._placed_ticks = 0
        self._buttons: dict[str, QPushButton] = {}
        self._beads: dict[str, QPushButton] = {}
        for name, _t, _oy in FLOATS:
            btn = QPushButton(name, host)
            btn.setObjectName("FilamentFloat")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
            btn.clicked.connect(lambda _=False, n=name: self.opened.emit(n))
            btn.hide()
            self._buttons[name] = btn
            bead = QPushButton("", host)
            bead.setObjectName("FilamentBead")
            size = (_REALITY_BEAD, _REALITY_BEAD) if name in FREE_FLOATS else (40, 40)
            bead.setFixedSize(*size)
            bead.setCursor(Qt.CursorShape.PointingHandCursor)
            bead.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            bead.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
            bead.setToolTip(name)
            bead.clicked.connect(lambda _=False, n=name: self.opened.emit(n))
            bead.hide()
            self._beads[name] = bead
        win = host.window()
        chrome = getattr(win, "title_bar", None)
        chrome_hands = getattr(chrome, "hands_btn", None)
        if chrome_hands is not None:
            self.hands_btn = chrome_hands
            self._hands_on_chrome = True
            self.hands_btn.toggled.connect(self.hands_toggled.emit)
        else:
            self._hands_on_chrome = False
            self.hands_btn = QPushButton("hands", host)
            self.hands_btn.setObjectName("FilamentFloat")
            self.hands_btn.setCheckable(True)
            self.hands_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.hands_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.hands_btn.setToolTip("C920 hands. Camera tile is inspect-only.")
            self.hands_btn.toggled.connect(self.hands_toggled.emit)
            self.hands_btn.hide()

    def chips(self) -> dict[str, QPushButton]:
        return self._buttons

    def hide(self) -> None:
        self.setVisible(False)

    def setVisible(self, on: bool) -> None:
        if not on:
            for btn in self._buttons.values():
                btn.hide()
            for bead in self._beads.values():
                bead.hide()
            if not self._hands_on_chrome:
                self.hands_btn.hide()

    def set_open(self, name: str, open: bool) -> None:
        if open:
            self._open.add(name)
        else:
            self._open.discard(name)

    def skip(self, name: str, on: bool) -> None:
        if on:
            self._skip.add(name)
        else:
            self._skip.discard(name)

    def place(self, window_rect: QRect) -> None:
        host = self._host
        win = host.window()
        sig = (id(win), frozenset(self._open), frozenset(self._skip), window_rect.size().toTuple())
        self._placed_ticks += 1
        settle = sig != self._placed_sig or self._placed_ticks >= _RESTACK_TICKS
        if settle:
            self._placed_sig = sig
            self._placed_ticks = 0
        for name, _t, _oy in FLOATS:
            btn = self._buttons[name]
            bead = self._beads[name]
            # On the window, not the conversation: in Filament the conversation stops where
            # her figure starts, and a ring word drifting past that edge was cut ("da").
            parent = win if win is not None else host
            if btn.parent() is not parent:
                btn.setParent(parent)
                settle = True
            if bead.parent() is not parent:
                bead.setParent(parent)
                settle = True
            if name in self._skip:
                if not btn.isHidden():
                    btn.hide()
                if not bead.isHidden():
                    bead.hide()
                self._breath_title(btn, name, force_off=True)
                continue
            ap, p = self._field.float_points(name, window_rect)
            if parent is win:
                local_a = ap.toPoint()
                local = p.toPoint()
            else:
                local_a = host.mapFrom(win, ap.toPoint()) if win is not None else ap.toPoint()
                local = host.mapFrom(win, p.toPoint()) if win is not None else p.toPoint()
            if bead.isHidden():
                bead.show()
                settle = True
            _fade(bead, self._field.title_show())
            bx = int(local_a.x() - bead.width() / 2)
            by = int(local_a.y() - bead.height() / 2)
            if bead.x() != bx or bead.y() != by:
                bead.move(bx, by)
            if settle:
                bead.raise_()
            if name in self._open:
                if not btn.isHidden():
                    btn.hide()
                self._breath_title(btn, name, force_off=True)
                continue
            if btn.isHidden():
                btn.show()
                settle = True
            if self._breath_title(btn, name) or settle:
                btn.adjustSize()
            x = int(local.x() - btn.width() / 2)
            y = int(local.y() - btn.height() / 2)
            if btn.x() != x or btn.y() != y:
                btn.move(x, y)
            if settle:
                btn.raise_()
        self._place_hands(window_rect)

    def _place_hands(self, window_rect: QRect) -> None:
        from arelis.spatial.grant import world_stage_allowed

        allowed = world_stage_allowed()
        chrome = getattr(self._host.window(), "title_bar", None)
        if self._hands_on_chrome and chrome is not None:
            chrome.set_hands_visible(allowed)
            return
        btn = self.hands_btn
        if not allowed:
            btn.hide()
            return
        win = self._host.window()
        parent = win if win is not None else self._host
        if btn.parent() is not parent:
            btn.setParent(parent)
        home = self._field.home_rect(window_rect)
        btn.adjustSize()
        x = int(home.left() + 18)
        y = int(home.top() + 8)
        if parent is not win and win is not None:
            mapped = self._host.mapFrom(win, QPoint(x, y))
            x, y = mapped.x(), mapped.y()
        btn.show()
        if btn.x() != x or btn.y() != y:
            btn.move(x, y)
        btn.raise_()

    def set_hands_on(self, on: bool) -> None:
        if self.hands_btn.isChecked() == bool(on):
            return
        self.hands_btn.blockSignals(True)
        self.hands_btn.setChecked(bool(on))
        self.hands_btn.blockSignals(False)

    def _breath_title(self, btn: QPushButton, name: str, *, force_off: bool = False) -> bool:
        """Soft opacity clock on a live title. Not a blink. True when the chip was restyled."""
        live = (not force_off) and self._field.is_live(name)
        want = "true" if live else "false"
        restyled = btn.property("live") != want
        if restyled:
            btn.setProperty("live", want)
            style = btn.style()
            if style is not None:
                style.unpolish(btn)
                style.polish(btn)
        show = self._field.title_show()
        level = (0.62 + 0.38 * self._field.live_breath()) if live else 1.0
        _fade(btn, level * show)
        return restyled


def _fade(widget: QWidget, level: float) -> None:
    """Opacity on a chip or bead; no effect at full (an effect costs an offscreen pass)."""
    effect = widget.graphicsEffect()
    if level >= 0.999:
        if effect is not None:
            widget.setGraphicsEffect(None)  # type: ignore[arg-type]
        return
    if not isinstance(effect, QGraphicsOpacityEffect):
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
    effect.setOpacity(max(0.0, level))


class FilamentChatWindow(QWidget):
    """Chat plate. Own HWND so it can sit on any monitor."""

    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FilamentChatWindow")
        self.setWindowTitle("chat")
        self.resize(380, 400)
        self.setMinimumSize(240, 180)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.Window
        )
        from arelis.ui.caption_fade import CaptionTool, watch_caption
        from arelis.ui.glass import GlassFrame, seal_tool_window
        from arelis.ui.icons import window_close_icon
        from arelis.ui.theme import GLASS, METRICS, SPACE, space_box

        seal_tool_window(self, round_corners=True)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self._drag: QPoint | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        plate = GlassFrame(
            self,
            object_name="FilamentChatGlass",
            fill_alpha=int(GLASS.get("fill_float", 255)),
            radius=float(GLASS["radius"]),
            pulse_rim=False,
            round_cutout=True,
        )
        outer.addWidget(plate)
        root = QVBoxLayout(plate)
        root.setContentsMargins(*space_box("inset", "gap"))
        root.setSpacing(SPACE["gap"])
        head = QHBoxLayout()
        title = QLabel("chat")
        title.setObjectName("SettingsHeading")
        title.setCursor(Qt.CursorShape.OpenHandCursor)
        title.installEventFilter(self)
        head.addWidget(title, stretch=1)
        close_btn = CaptionTool()
        close_btn.setObjectName("SettingsClose")
        close_btn.setIcon(window_close_icon(12))
        close_btn.setFixedSize(METRICS["row"], METRICS["row"])
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setToolTip("hide chat: talk still works")
        # UIA: Name "Close chat" (the AutomationId stays SettingsClose for the theme rule).
        close_btn.setAccessibleName("Close chat")
        close_btn.clicked.connect(self.close)
        head.addWidget(close_btn)
        watch_caption(self, close_btn)
        root.addLayout(head)
        self.body = QWidget()
        self.body.setObjectName("FilamentChatBody")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(8)
        root.addWidget(self.body, stretch=1)
        # ARELIS_CAPTURE_CHAT=<path.png>: the tile is its own window, so a grab of the main
        # window misses it. Ctrl+Shift+F12 on the tile, and 1.5 s after each show, write the
        # tile alone to that path ("{n}" in the path numbers each capture).
        self._captures = 0
        if os.environ.get(CAPTURE_CHAT_ENV, "").strip():
            from PySide6.QtGui import QKeySequence, QShortcut

            grab = QShortcut(QKeySequence("Ctrl+Shift+F12"), self)
            grab.setContext(Qt.ShortcutContext.WindowShortcut)
            grab.activated.connect(self.capture)

    def capture(self) -> str | None:
        """Write the tile alone to ARELIS_CAPTURE_CHAT; the path written, or None when unset."""
        raw = os.environ.get(CAPTURE_CHAT_ENV, "").strip()
        if not raw:
            return None
        self._captures += 1
        path = raw.replace("{n}", str(self._captures))
        self.grab().save(path)
        _alog("chat capture", path=path)
        return path

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        from arelis.ui.window_resize import enable_win32_resize_frame

        enable_win32_resize_frame(self)
        self.setMouseTracking(True)
        if os.environ.get(CAPTURE_CHAT_ENV, "").strip():
            QTimer.singleShot(1500, self.capture)

    def changeEvent(self, event) -> None:  # type: ignore[override]
        from PySide6.QtCore import QEvent

        from arelis.ui.window_resize import enable_win32_resize_frame

        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            if not (self.isMaximized() or self.isFullScreen()):
                enable_win32_resize_frame(self)

    def nativeEvent(self, eventType, message):
        from arelis.ui.window_resize import handle_native_resize

        handled = handle_native_resize(self, eventType, message)
        if handled is not None:
            return handled
        return super().nativeEvent(eventType, message)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        from arelis.ui.window_resize import try_system_resize

        if event.button() == Qt.MouseButton.LeftButton:
            if try_system_resize(self, event.globalPosition().toPoint()):
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        from arelis.ui.window_resize import cursor_for_hit, hit_test_resize

        shape = cursor_for_hit(hit_test_resize(self))
        if shape is not None:
            self.setCursor(shape)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def eventFilter(self, obj, event):  # type: ignore[override]
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QMouseEvent

        from arelis.ui.window_resize import start_system_move, try_system_resize

        if event.type() == QEvent.Type.MouseButtonPress and isinstance(event, QMouseEvent):
            if event.button() == Qt.MouseButton.LeftButton:
                if try_system_resize(self, event.globalPosition().toPoint()):
                    return True
                if start_system_move(self):
                    self._drag = None
                    return True
                self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
        if event.type() == QEvent.Type.MouseMove and isinstance(event, QMouseEvent):
            if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
                if not (self.isMaximized() or self.isFullScreen()):
                    self.move(event.globalPosition().toPoint() - self._drag)
                return True
        if event.type() == QEvent.Type.MouseButtonRelease:
            self._drag = None
        return super().eventFilter(obj, event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        mime = event.mimeData()
        if mime is not None and mime.hasUrls() and any(u.isLocalFile() for u in mime.urls()):
            event.acceptProposedAction()
            return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        mime = event.mimeData()
        if mime is None or not mime.hasUrls():
            event.ignore()
            return
        paths = [Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile()]
        if not paths:
            event.ignore()
            return
        conv = getattr(self.parentWidget(), "conversation", None)
        if conv is None:
            from arelis.ui.panels.conversation import ConversationPanel

            conv = self.findChild(ConversationPanel)
        stage = getattr(conv, "_stage_paths", None)
        if callable(stage):
            stage(paths)
            event.acceptProposedAction()
            return
        event.ignore()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self.closed.emit()
        super().closeEvent(event)
